import json
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from stallchill.desk import ChillDesk
from stallchill.fixtures import load_settings
from stallchill.server import ROOT_ROUTE, Service

from tests.test_missed_review import MissedReviewHarness, entry, observation


def ask(site, route, body=None, token=None, method=None):
    headers = {'Content-Type': 'application/json'}
    if token is not None:
        headers['Authorization'] = 'Bearer ' + token
    data = json.dumps(body).encode() if body is not None else None
    request = Request(site + route, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=5) as result:
            return result.status, json.load(result)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


class TestMissedReviewRoutes(unittest.TestCase):
    def setUp(self):
        self.harness = MissedReviewHarness()
        self.addCleanup(self.harness.close)
        self.harness.seed(
            [entry('a-1', '甲温区'), entry('a-2', '甲温区'), entry('b-1', '乙温区')],
            [observation('a-1', 1780000240, 8),
             observation('a-2', 1780000240, 9),
             observation('b-1', 1780000240, 7)])
        self.harness.desk.search(self.harness.query(), 'reader')
        self.service = Service(('127.0.0.1', 0), self.harness.desk, 'terminal-operator',
                               {'staff': 'staff-roster-demo'})
        self.thread = Thread(target=self.service.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()
        self.site = 'http://127.0.0.1:' + str(self.service.server_port)
        self.addCleanup(self._stop)

    def _stop(self):
        self.service.shutdown()
        self.thread.join(timeout=2)

    def test_routes_advertise_missed_review(self):
        status, body = ask(self.site, '/routes')
        self.assertEqual(status, 200)
        self.assertIn(f'POST {ROOT_ROUTE}/missed-review', body['routes'])

    def test_review_lifecycle_over_http(self):
        body = {'review_id': 'http-rv', 'request_id': 'r1'}
        status, first = ask(self.site, ROOT_ROUTE + '/missed-review', body)
        self.assertEqual(status, 200)
        self.assertFalse(first['duplicate'])
        self.assertEqual(first['signable'], ['a-2'])
        # Exact retry returns the stored verdict flagged as duplicate.
        status, second = ask(self.site, ROOT_ROUTE + '/missed-review', body)
        self.assertEqual(status, 200)
        self.assertTrue(second['duplicate'])
        self.assertEqual(second['signable'], ['a-2'])
        # Readback by review id.
        query = urlencode({'review_id': 'http-rv'})
        status, loaded = ask(self.site, ROOT_ROUTE + '/missed-review?' + query)
        self.assertEqual(status, 200)
        self.assertEqual(loaded['signable'], ['a-2'])

    def test_retraction_requires_operator_key(self):
        payload = {'identifier': 'a-2', 'sampled': 1780000240, 'received': 1780000265,
                   'origin': 'registered', 'reason': 'probe_fault'}
        status, body = ask(self.site, '/api/admin/retraction', payload)
        self.assertEqual(status, 401)
        status, body = ask(self.site, '/api/admin/retraction', payload, token='terminal-operator')
        self.assertEqual(status, 200)
        self.assertFalse(body['duplicate'])

    def test_source_receipt_readback_after_edition_change(self):
        self.harness.desk.manage('observations', {
            'expected_generation': 1, 'effective_at': 1780000450,
            'rows': [observation('a-2', 1780000300, 4, received=1780000450)]})
        status, _ = ask(self.site, ROOT_ROUTE + '/receipt?request_id=r1')
        self.assertEqual(status, 409)
        status, source = ask(self.site, ROOT_ROUTE + '/receipt?request_id=r1&readback=as_issued')
        self.assertEqual(status, 200)
        self.assertEqual(source['readback'], 'as_issued')
        self.assertTrue(source['locker_rotation'])

    def test_unknown_review_returns_404(self):
        query = urlencode({'review_id': 'nope'})
        status, body = ask(self.site, ROOT_ROUTE + '/missed-review?' + query)
        self.assertEqual(status, 404)
        self.assertEqual(body['error'], 'review_missing')


if __name__ == '__main__':
    unittest.main()
