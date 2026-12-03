from ..storage import Problem, fingerprint
from .adjudication import adjudicate, features_with_retractions, review_scope
from .contracts import MissedReviewOrder, MissedReviewVerdict, ObservationRetraction


class MissedReviewDesk:
    def __init__(self, settings):
        self.settings = settings

    # -- retractions -------------------------------------------------------
    def retract(self, cabinet_catalog_transaction, raw, now):
        order = ObservationRetraction.read(raw)
        record = cabinet_catalog_transaction.retractions()
        if order.record_key not in record:
            cabinet_catalog_transaction.save_retraction(order.record_key, now, order.reason)
        marker = {'record_key': order.record_key, 'retracted_at': now, 'reason': order.reason}
        return {'retraction': marker, 'duplicate': order.record_key in record}

    # -- review order ------------------------------------------------------
    def open(self, cabinet_catalog_transaction, raw, now, components):
        order = MissedReviewOrder.read(raw, now)
        digest = fingerprint({'request_id': order.request_id, 'focus': order.focus, 'at': order.at})
        existing = cabinet_catalog_transaction.review(components['keeper'], order.review_id)
        if existing is not None:
            saved_digest, verdict = existing
            if saved_digest != digest:
                raise Problem('review_conflict', 'same review_id with different parameters', 409)
            return verdict | {'duplicate': True}
        verdict = self._adjudicate(cabinet_catalog_transaction, order, now, components)
        cabinet_catalog_transaction.save_review(components['keeper'], order.review_id, digest, verdict)
        return verdict | {'duplicate': False}

    def read_back(self, cabinet_catalog_transaction, keeper, review_id):
        stored = cabinet_catalog_transaction.review(keeper, review_id)
        if stored is None:
            raise Problem('review_missing', 'no review verdict for the current reader', 404)
        return stored[1]

    def source_receipt(self, cabinet_catalog_transaction, keeper, request_id):
        """Return the signed receipt exactly as issued, even after upstream editions
        advanced. Missed-review evidence must stay readable without resurrecting the
        live-version guarantee that the normal receipt endpoint enforces."""
        stored = cabinet_catalog_transaction.receipt(keeper, request_id)
        if stored is None:
            raise Problem('receipt_missing', 'no receipt for the current reader', 404)
        _, receipt = stored
        return {'request_id': request_id, 'as_of': receipt['as_of'],
                'locker_rotation': receipt['locker_rotation'],
                'selection': receipt.get('selection'),
                'binding': receipt['binding'],
                'rejected': receipt.get('rejected', {}),
                'readback': 'as_issued'}

    # -- replay ------------------------------------------------------------
    def _adjudicate(self, tx, order, now, components):
        stored = tx.receipt(components['keeper'], order.request_id)
        if stored is None:
            raise Problem('receipt_missing', 'review must start from an issued receipt', 404)
        _, receipt = stored
        as_of = order.at if order.at is not None else receipt['as_of']
        if as_of < receipt['as_of']:
            raise Problem('review_before_decision', 'review time cannot precede the receipt decision')
        snapshot = dict(receipt.get('request_snapshot') or {})
        snapshot['at'] = as_of
        demand = components['demand'].read(snapshot, components['keeper'])

        catalog_marker, entries = components['catalog'].at(tx, as_of)
        words = components['rewrite'].prepare(tx, snapshot, as_of, tuple(receipt.get('context_terms', ())))
        gates = components['policies'].apply(tx, entries, words, demand, as_of)
        revisions = {'lexicon': words.edition, 'restrictions': gates.edition, 'catalog': catalog_marker}
        recall = components['finder'].search(words, gates.accepted, revisions)
        recall_codes = {hit.cooler_code for hit in recall.matches}
        # Features and scope cover every eligible cooler; recall membership is decided
        # per cooler in adjudication so non-recalled coolers are cleared, not hidden.
        eligible = list(gates.accepted)

        observation_edition = tx.edition('observations', at=as_of)
        head_observation_edition = tx.edition('observations')
        retractions = tx.retractions()
        features, backing, late_flags = features_with_retractions(
            head_observation_edition, observation_edition, eligible, as_of, retractions, self.settings)

        retracted_codes = sorted({key.split('|', 1)[0] for key in retractions})
        scope_codes, _scope_all = review_scope(receipt, eligible, order.focus, retracted_codes)
        cooler_verdicts = adjudicate(
            scope_codes, eligible, recall_codes, features, late_flags, backing,
            receipt, demand, as_of, self.settings, retractions)

        binding = {
            'receipt_request_id': order.request_id,
            'as_of_editions': {
                'catalog': catalog_marker,
                'lexicon': words.edition,
                'restrictions': gates.edition,
                'observations': observation_edition.marker,
            },
            'retraction_records': sorted(retractions),
            'retrieval_key': recall.context_key,
            'replayed_at': now,
        }
        retraction_view = [{'record_key': key, **detail} for key, detail in sorted(retractions.items())]
        verdict = MissedReviewVerdict(
            review_id=order.review_id, request_id=order.request_id, as_of=as_of, decided_at=now,
            issued=True, scope=scope_codes, cooler_verdicts=cooler_verdicts,
            binding=binding, retractions=tuple(retraction_view))
        return verdict.describe()
