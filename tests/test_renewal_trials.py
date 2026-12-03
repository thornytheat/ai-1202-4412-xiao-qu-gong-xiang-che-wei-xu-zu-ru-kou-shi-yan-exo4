from dataclasses import replace
import unittest

from parkrenew.fixtures import load_scenario, load_settings
from parkrenew.lease_options.contracts import LeaseOptionsEntry
from parkrenew.permit_scope.contracts import PermitScopeDemand
from parkrenew.lease_intent.contracts import LeaseIntentInquiry
from parkrenew.lease_intent.service import token_values
from parkrenew.tenure_signals.contracts import TenureSignalsFeature
from parkrenew.renewal_recall.contracts import RenewalRecallMatch
from parkrenew.renewal_trials.contracts import RenewalTrialsCandidate, RenewalTrialsDecisionInput
from parkrenew.renewal_trials.selection import plan


class TestDecision(unittest.TestCase):
    def setUp(self):
        self.settings = load_settings()
        scenario = load_scenario()
        rows = scenario['catalog']['changes'][:3]
        self.candidates = tuple(RenewalTrialsCandidate(LeaseOptionsEntry.read(row), RenewalRecallMatch(row['identifier'],(),0.17,0.85),
                                          TenureSignalsFeature(value,'live',0,None))
                                for row, value in zip(rows, (6, 2, 9)))
        first = scenario['query']
        terms = token_values('共享车位续租')
        self.view = RenewalTrialsDecisionInput(LeaseIntentInquiry('共享车位续租', terms, (), (), (), (), {}), PermitScopeDemand.read(first,'reader'),
                                  first['at'],first['limit'],first['subject'],first['request_id'],(),{})

    def decide(self, candidates=None, view=None):
        return plan(self.candidates if candidates is None else candidates, view or self.view, self.settings)

    def test_empty_candidates_have_typed_reason(self):
        self.assertEqual(self.decide(()).reasons, {'no_candidates':1})

    def test_online_business_outcome_from_measured_inputs(self):
        result = self.decide()
        self.assertEqual(result.status, 'routed')
        self.assertTrue(result.lines)
        supplied = {item.renewal_code:item.entry.renewal_slots for item in self.candidates}
        self.assertTrue(all(0 < item.quantity <= supplied[item.candidate.renewal_code] for item in result.lines))

    def test_optional_order_is_deterministic(self):
        result = self.decide()
        backwards = self.decide(tuple(reversed(self.candidates)))
        self.assertEqual(backwards, result)

    def test_display_budget_caps_recommendations(self):
        result = self.decide(view=replace(self.view,limit=1))
        self.assertLessEqual(len(result.lines),1)

    def test_domain_edge_changes_actual_recommendation(self):
        control = replace(self.view,control={'variant':'treatment','reason':'assigned','name':'entry'})
        choice = self.decide(view=control)
        self.assertEqual(choice.details['routing']['variant'],'treatment')
        self.assertEqual(self.decide(self.candidates[1:2]).status,'no_safe_entry')

    def test_explanation_tracks_the_returned_items(self):
        result = self.decide()
        documents = result.describe()['items']
        observed = {item.renewal_code:item.feature.value for item in self.candidates}
        for item in documents:
            self.assertEqual(item['signals']['value'], observed[item['identifier']])
            self.assertTrue(item['reason'])
