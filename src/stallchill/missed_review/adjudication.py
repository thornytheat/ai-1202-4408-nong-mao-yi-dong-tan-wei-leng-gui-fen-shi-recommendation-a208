"""Adjudication engine for missed-recommendation reviews.

A review replays the original shift decision at the receipt's own ``as_of`` time.
The signed receipt is never rewritten; the verdict is a separate document that
cites the exact editions and observations its findings rest on.
"""
from collections import defaultdict
from dataclasses import replace

from ..turnaround_feed.contracts import TurnaroundFeedObservation
from ..turnaround_feed.history import select
from .contracts import BLOCKED, CLEARED, SIGNABLE, UNVERIFIABLE, VOIDED, CoolerVerdict


def _retraction_key(observation):
    # ObservationRetraction.record_key uses the same fields minus schema/unit.
    return '|'.join((observation.cooler_code, str(observation.sampled),
                     str(observation.received), observation.origin))


def features_with_retractions(head_edition, as_of_edition, cooler_entries, as_of, retractions, settings):
    """Recompute the as-of feature view while treating retracted readings as absent.

    ``as_of_edition`` supplies the decision-time view; ``head_edition`` (the current
    observation stream) lets the verdict detect readings that only landed after the
    decision. Returns ``(features, backing, late)``.
    """
    def series_from(edition):
        grouped = defaultdict(list)
        for snapshot in edition.value or ():
            grouped[snapshot['cooler_code']].append(TurnaroundFeedObservation(**snapshot))
        return grouped

    grouped = series_from(as_of_edition)
    head_grouped = series_from(head_edition)
    features, backing, late = {}, {}, {}
    for item in cooler_entries:
        series = grouped.get(item.cooler_code, ())
        feature = select(series, as_of, item.planned_turnaround, settings)
        retracted_hits, arrived_after = [], []
        for signal in head_grouped.get(item.cooler_code, ()):
            key = _retraction_key(signal)
            if key in retractions:
                retracted_hits.append(signal)
                continue
            if max(signal.sampled, signal.received) > as_of:
                arrived_after.append(signal)
        cited = tuple((origin, sampled) for origin, sampled in feature.observations)
        backing[item.cooler_code] = [list(pair) for pair in cited]
        if retracted_hits and any((obs.origin, obs.sampled) in cited for obs in retracted_hits):
            # The as-of decision leaned on a reading that has since been withdrawn.
            feature = replace(feature, source='retracted', reason='observation_retracted')
        features[item.cooler_code] = feature
        late[item.cooler_code] = bool(arrived_after)
    return features, backing, late


def _admissible(cooler, feature, demand, at):
    """Mirror StallRotation selection eligibility without the zone diversification cap."""
    if cooler.free_tray_sets < demand.amount:
        return False, 'not_enough_capacity'
    if cooler.trading_until - at <= 60 * feature.value:
        return False, 'window_too_short'
    return True, None


def _zone_capacity_blocked(zone, selected_zones, group_cap):
    """A same-zone cooler lost its slot only when the zone already filled its quota."""
    return selected_zones.count(zone) >= group_cap


def adjudicate(scope_codes, entries, recall_codes, features, late_flags, backing,
               receipt, demand, at, settings, retractions):
    by_code = {item.cooler_code: item for item in entries}
    selected = {line['identifier']: line for line in receipt['locker_rotation']}
    selected_codes = set(selected)
    selected_zones = [by_code[code].temperature_zone for code in selected_codes if code in by_code]
    verdicts = []
    for code in sorted(scope_codes):
        cooler = by_code.get(code)
        if cooler is None:
            # Catalog withdrawal after the shift: no current record supports a finding.
            verdicts.append(CoolerVerdict(code, UNVERIFIABLE, '', code in selected_codes,
                                          {'reason': 'catalog_record_missing'}, ('catalog',)))
            continue
        feature = features[code]
        evidence = {
            'feature': feature.describe(),
            'backing_observations': list(backing.get(code, ())),
            'late_observation_available': late_flags.get(code, False),
        }
        if code in selected_codes:
            # Presented coolers cannot be "missed"; confirm the evidence still stands.
            status = VOIDED if feature.reason == 'observation_retracted' else CLEARED
            verdicts.append(CoolerVerdict(code, status, cooler.temperature_zone, True, evidence,
                                          ('receipt.locker_rotation',)))
            continue
        if code not in recall_codes:
            verdicts.append(CoolerVerdict(code, CLEARED, cooler.temperature_zone, False,
                                          evidence | {'filter': 'not_recalled'}, ('retrieval',)))
            continue
        if feature.reason == 'observation_retracted':
            verdicts.append(CoolerVerdict(code, VOIDED, cooler.temperature_zone, False, evidence,
                                          ('observations.retraction',)))
            continue
        admissible, why = _admissible(cooler, feature, demand, at)
        if not admissible:
            verdicts.append(CoolerVerdict(code, CLEARED, cooler.temperature_zone, False,
                                          evidence | {'filter': why}, ('eligibility',)))
            continue
        # Reachable and admissible yet absent: the only remaining gate is the zone quota.
        if _zone_capacity_blocked(cooler.temperature_zone, selected_zones, settings['group_cap']):
            if feature.source == 'baseline' or late_flags.get(code):
                # No trustworthy as-of measurement: the whole-shift finding waits.
                verdicts.append(CoolerVerdict(code, BLOCKED, cooler.temperature_zone, False,
                                              evidence | {'filter': 'awaiting_evidence'},
                                              ('observations',)))
            else:
                verdicts.append(CoolerVerdict(code, SIGNABLE, cooler.temperature_zone, False, evidence,
                                              ('eligibility', 'retrieval', 'temperature_zones')))
        else:
            verdicts.append(CoolerVerdict(code, CLEARED, cooler.temperature_zone, False,
                                          evidence | {'filter': 'within_display_limit'},
                                          ('selection',)))
    return tuple(verdicts)


def review_scope(receipt, entries, focus, retracted_codes):
    """Narrow the review so a withdrawn non-selected reading only pulls in the
    cooler itself and the other coolers sharing its temperature-zone quota."""
    selected = {line['identifier'] for line in receipt['locker_rotation']}
    by_code = {item.cooler_code: item for item in entries}
    if focus:
        if focus not in by_code:
            # A filtered or withdrawn focus cooler is still adjudicated on its own.
            return (focus,), False
        zone = by_code[focus].temperature_zone
        return tuple(sorted({code for code in by_code
                             if code == focus or by_code[code].temperature_zone == zone})), False
    non_selected_retractions = sorted(code for code in retracted_codes if code not in selected)
    if non_selected_retractions:
        zones = {by_code[code].temperature_zone for code in non_selected_retractions if code in by_code}
        scope = set(non_selected_retractions)
        scope.update(code for code in selected if by_code.get(code) and by_code[code].temperature_zone in zones)
        scope.update(code for code in by_code if by_code[code].temperature_zone in zones)
        return tuple(sorted(scope)), False
    return tuple(sorted(by_code)), True
