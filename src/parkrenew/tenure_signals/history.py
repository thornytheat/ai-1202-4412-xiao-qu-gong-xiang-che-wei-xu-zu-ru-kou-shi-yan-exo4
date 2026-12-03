from collections import Counter, defaultdict
from dataclasses import asdict

from ..storage import Problem, many
from .contracts import CURRENT, LEGACY, TenureSignalsFeature, TenureSignalsObservation


def reconcile(existing, supplied):
    catalogue = {}
    historical = {}
    broken = set()
    lease_record_rejects = {}
    positions = defaultdict(list)
    for content in existing:
        lease_window_sample = TenureSignalsObservation(**content)
        historical[lease_window_sample.unique_key] = lease_window_sample
    for line, content in enumerate(many(supplied, 'rows'), 1):
        try:
            item = TenureSignalsObservation.read(content)
        except Problem as error:
            lease_record_rejects[line] = error.code
            continue
        renewal_ref = item.unique_key
        positions[renewal_ref].append(line)
        original = historical.get(renewal_ref, catalogue.get(renewal_ref))
        if original is None:
            catalogue[renewal_ref] = item
        elif original != item:
            broken.add(renewal_ref)
    reject = {position:'conflicting_observation' for code in broken for position in positions[code]}
    for renewal_ref in broken:
        catalogue.pop(renewal_ref, None)
    complete = historical | catalogue
    return [asdict(complete[identity]) for identity in sorted(complete)], [
        {'row':num,'reason':msg} for num,msg in sorted((reject|lease_record_rejects).items())]


def normalized(permit_book_row, settings):
    if permit_book_row.schema == 2 and permit_book_row.unit == CURRENT:
        lease_window_value = permit_book_row.value
    elif permit_book_row.schema == 1 and permit_book_row.unit == LEGACY:
        lease_window_value = permit_book_row.value * settings['legacy_factor']
    else:
        return None
    if not 0 <= lease_window_value <= settings['signal_max']:
        return None
    return round(lease_window_value, 8)


def select(permit_book_history, at, lease_window_baseline, settings):
    eligible = [permit_book_row for permit_book_row in permit_book_history if permit_book_row.sampled <= at and permit_book_row.received <= at]
    if not eligible:
        return TenureSignalsFeature(lease_window_baseline, 'baseline', None, 'no_observation_as_of')
    lane_current = [permit_book_row for permit_book_row in eligible if at - permit_book_row.sampled < settings['feature_ttl']]
    if not lane_current:
        return TenureSignalsFeature(lease_window_baseline, 'baseline', None, 'expired_observation')
    converted = [(permit_book_row, normalized(permit_book_row, settings)) for permit_book_row in lane_current]
    usable = [(permit_book_row, lease_window_value) for permit_book_row, lease_window_value in converted if lease_window_value is not None]
    if not usable:
        return TenureSignalsFeature(lease_window_baseline, 'baseline', None, 'incompatible_schema')
    return live_feature(usable, at, settings)


def live_feature(usable, at, settings):
    permit_book_row, amount = max(usable, key=lambda pair: (pair[0].sampled, pair[0].schema, pair[0].received, pair[0].origin))
    return TenureSignalsFeature(amount, 'live' if permit_book_row.schema == 2 else 'converted', at - permit_book_row.sampled, None,
                   ((permit_book_row.origin, permit_book_row.sampled),))


def partition_observations(permit_book_version, requested):
    """Bridge one edition to the current possible items and drop all unrelated histories."""
    renewal_candidates = {renewal.renewal_code: [] for renewal in requested}
    for snapshot in permit_book_version.value or ():
        renewal_ref = snapshot['renewal_code']
        if renewal_ref in renewal_candidates:
            renewal_candidates[renewal_ref].append(TenureSignalsObservation(**snapshot))
    return renewal_candidates


def selection_counts(lease_window_signals):
    active = {key: lease_window_feature for key, lease_window_feature in lease_window_signals.items() if lease_window_feature.reason is None}
    unavailable = [key for key in sorted(lease_window_signals) if key not in active]
    report = {'desk_uses_default_schedule': unavailable}
    measured = sorted(item.value for item in active.values())
    report['renewal_review_hours'] = {'minimum':measured[0], 'maximum':measured[-1]} if measured else None
    phases = []
    for renewal_ref, reading in active.items():
        if len(reading.observations) >= 2:
            phases.append((reading.age,renewal_ref))
    report['tenure_desks_with_corroboration'] = [renewal_ref for _,renewal_ref in sorted(phases)]
    waits = [permit_book_row.value for permit_book_row in lease_window_signals.values() if permit_book_row.reason is not None]
    report['slowest_default_review_hours'] = max(waits,default=None)
    report['distinct_forecast_desks'] = len(lease_window_signals)
    return report


def freshness(lease_window_signals, horizon):
    updated = []
    near_expiry = []
    unsampled = []
    for reference, measurement in sorted(lease_window_signals.items()):
        if measurement.age is None:
            unsampled.append(reference)
            continue
        if measurement.age * 2 >= horizon:
            near_expiry.append(reference)
        else:
            updated.append(reference)
    return {'within_half_ttl': updated, 'older_readings': near_expiry, 'baseline_only': unsampled}
