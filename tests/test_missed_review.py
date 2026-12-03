from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stallchill.desk import ChillDesk
from stallchill.fixtures import load_settings
from stallchill.storage import Problem


def entry(identifier, zone, cap=5, until=2051193600, district='北区',
          title=None, detail=None, tags=None):
    return {
        'operation': 'upsert', 'sequence': 1, 'identifier': identifier,
        'title': title if title is not None else '共享冷藏' + identifier,
        'detail': detail if detail is not None else '共享冷藏 移动摊位 周转柜',
        'source': '登记点1', 'district': district, 'category': zone,
        'tags': ['共享冷藏', '移动摊位'] if tags is None else tags, 'audience': ['public'],
        'opens': 1780000000, 'closes': until, 'capacity': cap,
        'tray_count': 3.0, 'fallback': 16, 'quality': 0.9, 'flags': [],
    }


def observation(identifier, sampled, value, received=None, schema=2, unit='min'):
    return {
        'identifier': identifier, 'field': 'turnaround', 'sampled': sampled,
        'received': received if received is not None else sampled + 25,
        'schema': schema, 'unit': unit, 'value': value, 'origin': 'registered',
    }


class MissedReviewHarness:
    def __init__(self, clock=1780000500):
        self.folder = TemporaryDirectory()
        self.settings = load_settings()
        self.desk = ChillDesk(Path(self.folder.name) / 'review.sqlite3', self.settings, lambda: clock)

    def close(self):
        self.folder.cleanup()

    def seed(self, entries, rows, draft='d'):
        with self.desk.ledger.transaction(writing=True) as tx:
            self.desk.catalog.stage(tx, {'draft': draft, 'expected_generation': 0, 'changes': entries})
            self.desk.catalog.publish(tx, {'draft': draft, 'effective_at': 1780000000})
            self.desk.rewrite.update(tx, {'expected_generation': 0, 'effective_at': 1780000000,
                                          'entries': [{'source': '摊位冷柜', 'target': '共享冷藏',
                                                       'priority': 20}]})
            self.desk.policies.update(tx, {'expected_generation': 0, 'effective_at': 1780000000, 'rules': []})
            self.desk.features.append(tx, {'expected_generation': 0, 'effective_at': 1780000000, 'rows': rows})

    def query(self, limit=2):
        return {'request_id': 'r1', 'subject': 's', 'text': '摊位冷柜', 'at': 1780000400,
                'amount': 2, 'tray_count': 3.0, 'limit': limit}

    def review(self, **options):
        body = {'review_id': 'rv1', 'request_id': 'r1'} | options
        return self.desk.review_missed(body, 'reader')

    def retract(self, identifier, sampled=1780000240, received=1780000265, reason='probe_fault'):
        return self.desk.manage('retraction', {'identifier': identifier, 'sampled': sampled,
                                               'received': received, 'origin': 'registered',
                                               'reason': reason})


def by_identifier(verdict):
    return {item['identifier']: item for item in verdict['findings']}


class TestMissedReviewAdjudication(unittest.TestCase):
    def setUp(self):
        self.harness = MissedReviewHarness()
        self.addCleanup(self.harness.close)

    def seed_zone_quota_miss(self):
        # Two coolers share 甲温区 while group_cap=1; limit=2 leaves the second
        # same-zone cooler without a slot even though it is reachable and admissible.
        self.harness.seed(
            [entry('a-1', '甲温区'), entry('a-2', '甲温区'), entry('b-1', '乙温区')],
            [observation('a-1', 1780000240, 8), observation('a-2', 1780000240, 9),
             observation('b-1', 1780000240, 7)])
        receipt = self.harness.desk.search(self.harness.query(), 'reader')
        self.assertEqual([line['identifier'] for line in receipt['locker_rotation']],
                         ['b-1', 'a-1'])
        return receipt

    def test_zone_quota_miss_is_signable_with_complete_evidence(self):
        self.seed_zone_quota_miss()
        verdict = self.harness.review()
        findings = by_identifier(verdict)
        self.assertTrue(verdict['issued'])
        self.assertEqual(findings['a-2']['status'], 'missed_recommendation_confirmed')
        self.assertEqual(verdict['signable'], ['a-2'])
        self.assertEqual(verdict['blocked'], [])
        # The finding cites the exact editions and observations it rests on.
        self.assertEqual(findings['a-2']['evidence']['backing_observations'],
                         [['registered', 1780000240]])
        self.assertIn('temperature_zones', findings['a-2']['basis'])

    def test_presented_and_filtered_coolers_are_cleared_not_signed(self):
        self.seed_zone_quota_miss()
        findings = by_identifier(self.harness.review())
        self.assertEqual(findings['a-1']['status'], 'no_missed_recommendation')
        self.assertTrue(findings['a-1']['selected_on_receipt'])
        self.assertEqual(findings['b-1']['status'], 'no_missed_recommendation')

    def test_late_arriving_observation_keeps_finding_pending_without_blocking_others(self):
        # a-2 has no as-of reading: it must not be signed on the catalog baseline.
        self.harness.seed(
            [entry('a-1', '甲温区'), entry('a-2', '甲温区'), entry('b-1', '乙温区')],
            [observation('a-1', 1780000240, 8), observation('b-1', 1780000240, 7)])
        self.harness.desk.search(self.harness.query(), 'reader')
        # The reading lands after the decision moment but is now in the stream.
        self.harness.desk.manage('observations', {
            'expected_generation': 1, 'effective_at': 1780000450,
            'rows': [observation('a-2', 1780000300, 9, received=1780000450)]})
        verdict = self.harness.review()
        findings = by_identifier(verdict)
        self.assertEqual(findings['a-2']['status'], 'evidence_pending')
        self.assertTrue(findings['a-2']['evidence']['late_observation_available'])
        # Evidence-complete coolers are still adjudicated; the whole shift is not stalled.
        self.assertEqual(findings['a-1']['status'], 'no_missed_recommendation')
        self.assertEqual(findings['b-1']['status'], 'no_missed_recommendation')
        self.assertEqual(verdict['blocked'], ['a-2'])

    def test_retracted_observation_voids_its_conclusion_but_not_the_shift(self):
        self.seed_zone_quota_miss()
        self.harness.retract('a-2')
        verdict = self.harness.review(review_id='rv-void')
        findings = by_identifier(verdict)
        self.assertEqual(findings['a-2']['status'], 'evidence_voided')
        self.assertEqual(findings['a-2']['evidence']['feature']['source'], 'retracted')
        # The in-scope selected cooler of the same zone keeps its own conclusion.
        self.assertEqual(findings['a-1']['status'], 'no_missed_recommendation')
        self.assertEqual(verdict['signable'], [])
        self.assertEqual(verdict['blocked'], ['a-2'])
        self.assertTrue(verdict['retractions'])

    def test_retraction_of_non_selected_cooler_scopes_review_to_its_zone(self):
        self.seed_zone_quota_miss()
        self.harness.retract('a-2')
        verdict = self.harness.review(review_id='rv-scope')
        # Only the retracted cooler and the coolers sharing its temperature-zone quota.
        self.assertEqual(verdict['scope'], ['a-1', 'a-2'])
        self.assertNotIn('b-1', by_identifier(verdict))

    def test_retraction_of_selected_cooler_keeps_full_shift_in_scope(self):
        self.seed_zone_quota_miss()
        self.harness.retract('a-1')
        verdict = self.harness.review(review_id='rv-full')
        # The withdrawn reading belongs to a selected cooler: no narrowing shortcut.
        self.assertEqual(verdict['scope'], ['a-1', 'a-2', 'b-1'])
        findings = by_identifier(verdict)
        self.assertEqual(findings['a-1']['status'], 'evidence_voided')
        self.assertEqual(findings['a-2']['status'], 'missed_recommendation_confirmed')

    def test_retraction_matches_legacy_schema_reading_without_schema_in_key(self):
        legacy_rows = [
            {'identifier': code, 'field': 'turnaround', 'sampled': 1780000240,
             'received': 1780000265, 'schema': 1, 'unit': 's', 'value': seconds,
             'origin': 'registered'}
            for code, seconds in (('a-1', 480), ('a-2', 540), ('b-1', 420))]
        self.harness.seed(
            [entry('a-1', '甲温区'), entry('a-2', '甲温区'), entry('b-1', '乙温区')],
            legacy_rows, draft='legacy-draft')
        self.harness.desk.search(self.harness.query(), 'reader')
        self.harness.retract('a-2')
        findings = by_identifier(self.harness.review(review_id='rv-legacy'))
        self.assertEqual(findings['a-2']['status'], 'evidence_voided')
        self.assertEqual(findings['a-2']['evidence']['feature']['source'], 'retracted')

    def test_multiple_zone_retractions_union_their_scopes(self):
        self.harness.seed(
            [entry('a-1', '甲温区'), entry('a-2', '甲温区'),
             entry('c-1', '丙温区'), entry('c-2', '丙温区')],
            [observation('a-1', 1780000240, 8), observation('a-2', 1780000240, 9),
             observation('c-1', 1780000240, 6), observation('c-2', 1780000240, 7)],
            draft='multi-zone')
        receipt = self.harness.desk.search(self.harness.query(), 'reader')
        self.assertEqual([line['identifier'] for line in receipt['locker_rotation']],
                         ['c-1', 'a-1'])
        self.harness.retract('a-2')
        self.harness.retract('c-2')
        verdict = self.harness.review(review_id='rv-multi')
        self.assertEqual(verdict['scope'], ['a-1', 'a-2', 'c-1', 'c-2'])
        findings = by_identifier(verdict)
        self.assertEqual(findings['a-2']['status'], 'evidence_voided')
        self.assertEqual(findings['c-2']['status'], 'evidence_voided')

    def test_review_scoped_by_focus_only_covers_that_zone(self):
        self.seed_zone_quota_miss()
        verdict = self.harness.review(review_id='rv-focus', focus='b-1')
        self.assertEqual(verdict['scope'], ['b-1'])
        self.assertEqual(list(by_identifier(verdict)), ['b-1'])

    def test_focus_on_absent_cooler_is_unverifiable_not_blocking(self):
        self.seed_zone_quota_miss()
        verdict = self.harness.review(review_id='rv-gone', focus='gone-cooler')
        self.assertEqual(verdict['scope'], ['gone-cooler'])
        finding = by_identifier(verdict)['gone-cooler']
        self.assertEqual(finding['status'], 'record_unavailable')
        self.assertEqual(verdict['unverifiable'], ['gone-cooler'])
        self.assertEqual(verdict['blocked'], [])
        self.assertEqual(verdict['signable'], [])

    def test_eligible_but_not_recalled_cooler_is_cleared(self):
        self.harness.seed(
            [entry('a-1', '甲温区'), entry('a-2', '甲温区'), entry('b-1', '乙温区'),
             entry('ghost', '丁温区', title='仓储货架', detail='无关设备 堆放区', tags=[])],
            [observation('a-1', 1780000240, 8), observation('a-2', 1780000240, 9),
             observation('b-1', 1780000240, 7), observation('ghost', 1780000240, 5)],
            draft='ghost-draft')
        self.harness.desk.search(self.harness.query(), 'reader')
        findings = by_identifier(self.harness.review(review_id='rv-ghost'))
        self.assertEqual(findings['ghost']['status'], 'no_missed_recommendation')
        self.assertEqual(findings['ghost']['evidence']['filter'], 'not_recalled')


class TestMissedReviewLifecycle(unittest.TestCase):
    def setUp(self):
        self.harness = MissedReviewHarness()
        self.addCleanup(self.harness.close)
        self.harness.seed(
            [entry('a-1', '甲温区'), entry('a-2', '甲温区'), entry('b-1', '乙温区')],
            [observation('a-1', 1780000240, 8), observation('a-2', 1780000240, 9),
             observation('b-1', 1780000240, 7)])
        self.harness.desk.search(self.harness.query(), 'reader')

    def test_concurrent_retries_issue_a_single_verdict(self):
        def fire(_):
            return self.harness.desk.review_missed(
                {'review_id': 'concurrent', 'request_id': 'r1'}, 'reader')

        with ThreadPoolExecutor(max_workers=5) as pool:
            replies = list(pool.map(fire, range(5)))
        self.assertEqual(sum(1 for item in replies if not item['duplicate']), 1)
        with self.harness.desk.ledger.transaction() as tx:
            count = tx.sql.execute(
                "SELECT COUNT(*) FROM review_tickets WHERE review_id='concurrent'").fetchone()[0]
        self.assertEqual(count, 1)
        # Every reply names the same signable cooler.
        self.assertTrue(all(item['signable'] == ['a-2'] for item in replies))

    def test_same_review_id_with_different_parameters_conflicts(self):
        self.harness.review()
        with self.assertRaises(Problem) as error:
            self.harness.review(focus='a-2')
        self.assertEqual(error.exception.code, 'review_conflict')
        self.assertEqual(error.exception.status, 409)

    def test_different_review_time_is_a_distinct_order(self):
        first = self.harness.review()
        later = self.harness.review(review_id='rv-later', at=1780000450)
        self.assertFalse(later['duplicate'])
        self.assertEqual(later['as_of'], 1780000450)
        self.assertEqual(first['as_of'], 1780000400)
        # Reusing the first id with a different time conflicts.
        with self.assertRaises(Problem) as error:
            self.harness.review(at=1780000450)
        self.assertEqual(error.exception.code, 'review_conflict')

    def test_review_time_cannot_precede_the_receipt(self):
        with self.assertRaises(Problem) as error:
            self.harness.review(review_id='rv-early', at=1780000100)
        self.assertEqual(error.exception.code, 'review_before_decision')

    def test_review_requires_an_issued_receipt(self):
        with self.assertRaises(Problem) as error:
            self.harness.desk.review_missed(
                {'review_id': 'orphan', 'request_id': 'never-issued'}, 'reader')
        self.assertEqual(error.exception.code, 'receipt_missing')

    def test_review_readback_returns_the_signed_verdict(self):
        issued = self.harness.review()
        loaded = self.harness.desk.review_receipt('reader', 'rv1')
        self.assertEqual(loaded['signable'], issued['signable'])
        self.assertEqual(loaded['binding']['as_of_editions']['catalog']['generation'], 1)
        with self.assertRaises(Problem) as missing:
            self.harness.desk.review_receipt('reader', 'unknown')
        self.assertEqual(missing.exception.code, 'review_missing')

    def test_original_receipt_stays_readable_after_editions_advance(self):
        before = self.harness.desk.receipt('reader', 'r1')
        # A later observation edition would make the live receipt endpoint stale.
        self.harness.desk.manage('observations', {
            'expected_generation': 1, 'effective_at': 1780000450,
            'rows': [observation('a-2', 1780000300, 4, received=1780000450)]})
        with self.assertRaises(Problem) as stale:
            self.harness.desk.receipt('reader', 'r1')
        self.assertEqual(stale.exception.code, 'edition_changed')
        source = self.harness.desk.source_receipt('reader', 'r1')
        self.assertEqual(source['readback'], 'as_issued')
        self.assertEqual([line['identifier'] for line in source['locker_rotation']],
                         [line['identifier'] for line in before['locker_rotation']])

    def test_retraction_is_idempotent_and_rejected_when_malformed(self):
        first = self.harness.retract('a-2')
        second = self.harness.retract('a-2')
        self.assertFalse(first['duplicate'])
        self.assertTrue(second['duplicate'])
        with self.assertRaises(Problem) as error:
            self.harness.desk.manage('retraction', {'identifier': 'a-2'})
        self.assertEqual(error.exception.code, 'invalid_integer')


if __name__ == '__main__':
    unittest.main()
