from dataclasses import asdict
from itertools import groupby

from ..storage import Problem, many
from .contracts import PermitScopeGate, PermitScopeReview
from .eligibility import prefilter


def compiled_gates(permit_book_rows):
    warnings = []
    parsed = []
    for position, permit_book_row in enumerate(many(permit_book_rows, 'rules'), 1):
        try:
            gate = PermitScopeGate.read(permit_book_row)
            if gate.kind == 'allow':
                parts = gate.subject.split(':')
                if len(parts) != 2 or not all(parts) or parts[0] == 'reader':
                    raise Problem('invalid_grant', 'grant subject must be principal:role')
            parsed.append(gate)
        except Problem as error:
            warnings.append({'row': position, 'reason': error.code})
    ordered = sorted(parsed, key=lambda rule: (rule.selector, rule.subject, rule.kind, rule.reason, rule.apply_from, rule.apply_until))
    compiled = []
    for permit_book_row in ordered:
        signature = (permit_book_row.selector,permit_book_row.subject,permit_book_row.kind,permit_book_row.reason)
        if compiled:
            prior = compiled[-1]
            permit_book_previous = (prior.selector,prior.subject,prior.kind,prior.reason)
            if permit_book_previous == signature and prior.apply_until >= permit_book_row.apply_from:
                compiled[-1] = PermitScopeGate(*signature[:2], signature[2], prior.apply_from, max(prior.apply_until,permit_book_row.apply_until), signature[-1])
                continue
        compiled.append(permit_book_row)
    return compiled, warnings



class PermitScopeRestrictions:
    def __init__(self, settings):
        self.settings = settings

    def update(self, permit_book_transaction, lease_record_form):
        rules = lease_record_form.get('rules')
        parsed, lease_record_rejects = compiled_gates(rules)
        # An invalid replacement must never silently drop an active closure or ACL.
        if lease_record_rejects:
            raise Problem('invalid_restrictions', f'invalid policy rows: {lease_record_rejects}')
        permit_book_edition = permit_book_transaction.append('restrictions', lease_record_form.get('expected_generation'), lease_record_form.get('effective_at'),
                            [asdict(gate) for gate in parsed])
        return {'edition': permit_book_edition.marker, 'rules': len(parsed), 'rejected': lease_record_rejects}

    def apply(self, permit_book_transaction, renewal_entries, renewal_case_terms, renewal_case_demand, at):
        permit_book_edition = permit_book_transaction.edition('restrictions', at=at)
        gates = tuple(PermitScopeGate(**rule) for rule in permit_book_edition.value or ())
        lease_record_issued, lease_record_rejects = prefilter(renewal_entries, gates, renewal_case_terms, renewal_case_demand, at, self.settings)
        return PermitScopeReview(lease_record_issued, lease_record_rejects, permit_book_edition.marker)

    def covers(self, permit_book_transaction, steward_principal, renewal_entries, at):
        from .eligibility import active_policy, blocked

        stored = permit_book_transaction.edition('restrictions', at=at)
        grants, suspended = active_policy(tuple(PermitScopeGate(**permit_book_row) for permit_book_row in stored.value or ()), at, steward_principal)
        return {renewal.renewal_code for renewal in renewal_entries if renewal.apply_from <= at < renewal.apply_until and
                grants.intersection(renewal.permit_roles) and not blocked(renewal, suspended)}
