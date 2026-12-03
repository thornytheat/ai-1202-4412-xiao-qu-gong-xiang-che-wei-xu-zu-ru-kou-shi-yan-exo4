from collections import Counter, defaultdict

from ..lease_intent.contracts import fold


def active_policy(gates, at, steward):
    suspended = defaultdict(list)
    audience = {'public'}
    for gate in gates:
        if not gate.apply_from <= at < gate.apply_until:
            continue
        if gate.kind == 'allow':
            steward_principal, role = gate.subject.split(':', 1)
            if steward_principal == steward:
                audience.add(role)
        else:
            suspended[(gate.selector, gate.subject)].append(gate.reason)
    return audience, suspended


def blocked(renewal, policies):
    # Item-level documentation wins over location-wide restrictions in explanations.
    for renewal_name in ('identifier', 'source', 'district', 'category'):
        renewal_hits = policies.get((renewal_name, getattr(renewal, {'identifier': 'renewal_code', 'district': 'parking_section', 'category': 'ownership_class'}.get(renewal_name, renewal_name))))
        if renewal_hits:
            return sorted(renewal_hits)[0]
    return None


def prefilter(renewal_entries, gates, renewal_case_terms, renewal_case_demand, at, settings):
    permissions, suspensions = active_policy(gates, at, renewal_case_demand.actor)
    visible = {renewal_record.renewal_code: renewal_record for renewal_record in renewal_entries if not permissions.isdisjoint(renewal_record.permit_roles)}
    policy_hold = {renewal_ref: blocked(renewal_record,suspensions) for renewal_ref,renewal_record in visible.items()}
    staged = {renewal_ref: rule for renewal_ref,rule in policy_hold.items() if rule}
    for renewal_ref in visible.keys() - staged.keys():
        renewal_record = visible[renewal_ref]
        denial = structural_reason(renewal_record,renewal_case_demand,renewal_case_terms,at)
        if not denial:
            denial = domain_reason(renewal_record,renewal_case_demand,settings)
        if denial is not None:
            staged[renewal_ref] = denial
    return tuple(renewal_record for renewal_ref,renewal_record in visible.items() if renewal_ref not in staged), dict(sorted(Counter(staged.values()).items()))


def structural_reason(renewal, renewal_case_demand, renewal_case_terms, at):
    if not renewal.apply_from <= at < renewal.apply_until:
        return 'window_closed'
    if renewal_case_demand.parking_section and renewal.parking_section != renewal_case_demand.parking_section:
        return 'district_mismatch'
    if renewal_case_demand.ownership_class and renewal.ownership_class != renewal_case_demand.ownership_class:
        return 'category_mismatch'
    if renewal.renewal_slots <= 0:
        return 'no_capacity'
    source = fold(' '.join((renewal.renewal_code, renewal.renewal_title, renewal.tenure_instructions, *renewal.lane_variants)))
    if renewal_case_terms.anchors and not all(anchor in source for anchor in renewal_case_terms.anchors):
        return 'wrong_model'
    if any(term in source for term in renewal_case_terms.excluded):
        return 'excluded_phrase'
    return None


def domain_reason(renewal, renewal_case_demand, settings):
    if 'ownership_review' in renewal.tenure_flags:
        return 'transfer_lock'
    if renewal_case_demand.permitted_shift_hours and renewal_case_demand.permitted_shift_hours > renewal.permitted_shift_hours:
        return 'shared_hours_mismatch'
    return None
