from math import isfinite

from ..storage import Problem
from .contracts import RenewalTrialsCandidate, RenewalTrialsDecisionInput
from .selection import explain, plan


class RenewalTrialsDeskDecision:
    def __init__(self, settings):
        self.settings = settings

    def choose(self, renewal_entries, renewal_hits, lease_window_signals, inquiry, renewal_case_demand, renewal_case, at, handover_events, control=None):
        by_identifier = {renewal.renewal_code: renewal for renewal in renewal_entries}
        renewal_candidates = []
        for match in renewal_hits:
            item = by_identifier.get(match.renewal_code)
            lease_window_feature = lease_window_signals.get(match.renewal_code)
            if item is None or lease_window_feature is None:
                raise Problem('candidate_context_changed', 'inconsistent catalog, retrieval or feature input', 409)
            renewal_candidates.append(RenewalTrialsCandidate(item, match, lease_window_feature))
        environment = RenewalTrialsDecisionInput(inquiry, renewal_case_demand, at, renewal_case['limit'], renewal_case['subject'],
                                    renewal_case['request_id'], tuple(handover_events), control or {})
        lease_record_selection = plan(tuple(renewal_candidates), environment, self.settings)
        self.validate(lease_record_selection, by_identifier, environment)
        lease_record_selection.details['allocation_notes'] = explain(lease_record_selection, renewal_candidates, environment)
        return lease_record_selection

    def validate(self, plan_result, indexed, renewal_case):
        identifiers = [line.candidate.renewal_code for line in plan_result.lines]
        if len(identifiers) != len(set(identifiers)) or len(identifiers) > renewal_case.limit:
            raise Problem('invalid_selection_count', 'recommendations exceed the allowed display count', 409)
        for line in plan_result.lines:
            item = line.candidate
            capacity = indexed[item.renewal_code].renewal_slots
            if not 0 < line.quantity <= capacity or not isfinite(item.feature.value):
                raise Problem('invalid_selection_quantity', 'selection exceeds capacity or uses an invalid signal', 409)
        if self.settings.get('collective_amount') and sum(line.quantity for line in plan_result.lines) > renewal_case.demand.amount:
            raise Problem('invalid_selection_quantity', 'allocation exceeds requested quantity', 409)
        self.verify_evidence(plan_result,indexed)

    def verify_evidence(self, plan_result, indexed):
        identifiers = [line.candidate.renewal_code for line in plan_result.lines]
        if not self.settings['citations']:
            return
        source_ids = []
        for span in plan_result.details.get('citations', ()):
            renewal_ref = span['identifier']
            renewal = indexed.get(renewal_ref)
            if renewal is None or renewal.tenure_instructions[span['start']:span['end']] != span['quote']:
                raise Problem('citation_changed', 'citation no longer maps to its exact source', 409)
            source_ids.append(renewal_ref)
        if source_ids != identifiers:
            raise Problem('citation_missing', 'every answer must have the matching source span', 409)
