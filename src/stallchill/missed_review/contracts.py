from dataclasses import dataclass, field

from ..storage import Problem, as_object, key, whole


@dataclass(frozen=True)
class MissedReviewOrder:
    review_id: str
    request_id: str
    at: int | None
    focus: str | None

    @classmethod
    def read(cls, raw, now):
        document = as_object(raw, 'missed review')
        unknown = sorted(document.keys() - {'review_id', 'request_id', 'at', 'focus'})
        if unknown:
            raise Problem('unrecognized_review_field', ', '.join(unknown))
        review_id = key(document.get('review_id'), 'review_id')
        request_id = key(document.get('request_id'), 'request_id')
        focus = key(document['focus'], 'focus') if document.get('focus') else None
        at = None
        if 'at' in document:
            at = whole(document['at'], 'at', high=now)
        return cls(review_id, request_id, at, focus)


@dataclass(frozen=True)
class ObservationRetraction:
    identifier: str
    sampled: int
    received: int
    origin: str
    reason: str

    @classmethod
    def read(cls, raw):
        document = as_object(raw, 'retraction')
        unknown = sorted(document.keys() - {'identifier', 'sampled', 'received', 'origin', 'reason',
                                            'expected_generation', 'effective_at'})
        if unknown:
            raise Problem('unrecognized_retraction_field', ', '.join(unknown))
        return cls(key(document.get('identifier'), 'identifier'),
                   whole(document.get('sampled'), 'sampled'),
                   whole(document.get('received'), 'received'),
                   key(document.get('origin'), 'origin'),
                   key(document.get('reason'), 'reason', 240))

    @property
    def record_key(self):
        # Mirrors TurnaroundFeedObservation.unique_key without schema/unit: a retraction
        # retires every reading delivered for the same sampling moment and origin.
        return '|'.join((self.identifier, str(self.sampled), str(self.received), self.origin))


# Verdict states, ordered so readers can tell signable findings from blocked ones.
SIGNABLE = 'missed_recommendation_confirmed'
CLEARED = 'no_missed_recommendation'
BLOCKED = 'evidence_pending'
VOIDED = 'evidence_voided'
UNVERIFIABLE = 'record_unavailable'


@dataclass(frozen=True)
class CoolerVerdict:
    identifier: str
    status: str
    zone: str
    selected_on_receipt: bool
    evidence: dict
    basis: tuple[str, ...] = ()

    def describe(self):
        return {'identifier': self.identifier, 'status': self.status, 'zone': self.zone,
                'selected_on_receipt': self.selected_on_receipt, 'evidence': self.evidence,
                'basis': list(self.basis)}

@dataclass(frozen=True)
class MissedReviewVerdict:
    review_id: str
    request_id: str
    as_of: int
    decided_at: int
    issued: bool
    scope: tuple[str, ...]
    cooler_verdicts: tuple[CoolerVerdict, ...]
    binding: dict
    retractions: tuple[dict, ...] = field(default_factory=tuple)

    def describe(self):
        findings = [item.describe() for item in self.cooler_verdicts]
        return {
            'review_id': self.review_id,
            'request_id': self.request_id,
            'as_of': self.as_of,
            'decided_at': self.decided_at,
            'issued': self.issued,
            'scope': list(self.scope),
            'findings': findings,
            'signable': [item.identifier for item in self.cooler_verdicts if item.status == SIGNABLE],
            'blocked': [item.identifier for item in self.cooler_verdicts if item.status in (BLOCKED, VOIDED)],
            'unverifiable': [item.identifier for item in self.cooler_verdicts if item.status == UNVERIFIABLE],
            'binding': self.binding,
            'retractions': list(self.retractions),
        }
