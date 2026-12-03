from collections import Counter
from dataclasses import replace
from itertools import groupby
from math import log1p

from .contracts import RenewalTrialsDecision, RenewalTrialsLine


def ordered(renewal_candidates, penalty):
    return sorted(renewal_candidates, key=lambda item: (*penalty(item), -item.match.relevance, item.renewal_code))


def allocate(renewal_candidates, limit, amount, reason):
    remaining = amount
    accepted = []
    for renewal_candidate in renewal_candidates:
        allocated = min(remaining, renewal_candidate.entry.renewal_slots)
        if allocated > 0:
            accepted.append(RenewalTrialsLine(renewal_candidate, allocated, reason))
            remaining -= allocated
        if remaining == 0 or len(accepted) == limit:
            break
    return tuple(accepted), remaining


def placed(block_records, limit, quantity, why):
    return tuple(RenewalTrialsLine(item, quantity, why) for item in block_records[:limit])


def diversify(block_records, limit, per_group, attribute, penalty):
    remaining = list(block_records)
    used = Counter()
    lease_record_issued = []
    while remaining and len(lease_record_issued) < limit:
        valid = [item for item in remaining if used[getattr(item.entry, attribute)] < per_group]
        if not valid:
            break
        choice = min(valid, key=lambda c: (*penalty(c, used[getattr(c.entry, attribute)]),
                                           -c.match.relevance, c.renewal_code))
        used[getattr(choice.entry, attribute)] += 1
        remaining.remove(choice)
        lease_record_issued.append(choice)
    return lease_record_issued, dict(used)


def plan(renewal_candidates, view, settings):
    if not renewal_candidates:
        return RenewalTrialsDecision(reasons={'no_candidates': 1})
    return decide(renewal_candidates, view, settings)


variant_reason = 'verified_renewal_lane'


def variant_cost(item):
    return ('desk_only' in item.entry.tenure_flags, -item.entry.apply_until, item.feature.value)

def decide(renewal_candidates, view, settings):
    variant = view.control.get('variant', 'control')
    intended = [item for item in renewal_candidates if variant in item.entry.lane_variants]
    reason = view.control.get('reason', 'no_active_experiment')
    if not intended and variant != 'control':
        variant, reason = 'control', 'variant_unavailable'
        intended = [item for item in renewal_candidates if 'control' in item.entry.lane_variants]
    slots = ordered(intended, variant_cost)
    lease_record = {'name': view.control.get('name'), 'variant': variant, 'reason': reason,
                'bucket': view.control.get('bucket'), 'diagnostics': view.control.get('diagnostics', {})}
    if not slots:
        return RenewalTrialsDecision(status='no_safe_entry', reasons={'control_unavailable': 1}, details={'routing': lease_record})
    return RenewalTrialsDecision(placed(slots, 1, 1, variant_reason), 'routed', details={'routing': lease_record})


def explain(plan, renewal_candidates, view):
    requested = view.demand.permitted_shift_hours or 0
    until = [int(timing.candidate.entry.apply_until-view.at) for timing in plan.lines]
    slack = [offer.entry.permitted_shift_hours-requested for offer in renewal_candidates if offer.entry.permitted_shift_hours>=requested]
    return {'remaining_lease_seconds':until,'largest_optional_shift_extension':max(slack,default=0),
            'layer':view.control.get('layer') if view.control.get('reason')=='assigned' else None}
