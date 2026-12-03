from dataclasses import replace
from time import time

from .storage import RenewLedger, Problem, as_object, fingerprint, key, number, whole
from .lease_intent.service import LeaseIntentRewriter
from .lease_options.service import LeaseOptionsCatalog
from .permit_scope.contracts import PermitScopeDemand
from .permit_scope.service import PermitScopeRestrictions
from .renewal_recall.service import RenewalRecallFinder
from .tenure_signals.service import TenureSignalsObservations, freshness, selection_counts
from .renewal_trials.service import RenewalTrialsDeskDecision
from .lease_handoff.contracts import LeaseHandoffBinding
from .lease_handoff.service import LeaseHandoffReceipts
from .renewal_trials.trials import Experiments
from .turn_revision.service import TurnRevisionLedger


class RenewDesk:
    def __init__(self, path, settings, clock=None):
        self.clock = clock or (lambda: int(time()))
        self.settings = settings
        self.ledger = RenewLedger(path)
        self.rewrite = LeaseIntentRewriter()
        self.catalog = LeaseOptionsCatalog()
        self.policies = PermitScopeRestrictions(settings)
        self.finder = RenewalRecallFinder(settings)
        self.features = TenureSignalsObservations(settings)
        self.decider = RenewalTrialsDeskDecision(settings)
        self.receipts = LeaseHandoffReceipts(settings)
        self.revisions = TurnRevisionLedger()
        self.experiments = Experiments()
        self.commands = {'stage': self.catalog.stage, 'publish': self.catalog.publish, 'restore': self.catalog.restore,
                         'lexicon': self.rewrite.update, 'restrictions': self.policies.update,
                         'observations': self.features.append}
        self.streams = ['catalog', 'lexicon', 'restrictions', 'observations']
        if self.experiments is not None:
            self.streams.append('experiments')
            self.commands['experiment'] = self.experiments.update

    def manage(self, action, lease_record_form):
        tenure_endpoint = self.commands.get(action)
        if tenure_endpoint is None:
            raise Problem('operation_missing', action, 404)
        with self.ledger.transaction(writing=True) as permit_book_transaction:
            return tenure_endpoint(permit_book_transaction, as_object(lease_record_form, 'administrative document'))

    def editions(self):
        with self.ledger.transaction() as permit_book_transaction:
            now = self.clock()
            return {renewal_name: {'active': permit_book_transaction.edition(renewal_name, at=now).marker, 'head': permit_book_transaction.edition(renewal_name).marker}
                    for renewal_name in self.streams}

    def amend(self, lease_record_form, steward):
        steward = key(steward, 'actor')
        with self.ledger.transaction(writing=True) as permit_book_transaction:
            now = self.clock()
            head, duplicate = self.revisions.amend(permit_book_transaction, steward, lease_record_form, now)
            return {'subject': head.subject, 'revision': head.revision, 'amend_id': head.amend_id,
                    'origin_request': head.origin_request, 'district': head.district,
                    'effective_at': head.happened, 'duplicate': duplicate}

    def _live(self, permit_book_transaction, now):
        live = {renewal_name: permit_book_transaction.edition(renewal_name, at=now).marker for renewal_name in self.streams}
        return live | {'settings': fingerprint(self.settings)}

    def _request(self, lease_record_form, now):
        permit_book_data = as_object(lease_record_form, 'query')
        shared_hours_permitted = {'text', 'scope', 'request_id', 'subject', 'at', 'amount', 'limit', 'district', 'category',
                   'shift_hours', 'from_request', 'experiment'}
        unknown = sorted(permit_book_data.keys() - shared_hours_permitted)
        if unknown:
            raise Problem('unrecognized_query_field', ', '.join(unknown))
        tenancy_result = {renewal_name: key(permit_book_data[renewal_name], renewal_name) for renewal_name in ('scope', 'district', 'category', 'from_request', 'experiment') if renewal_name in permit_book_data}
        tenancy_result['request_id'] = key(permit_book_data.get('request_id'), 'request_id')
        tenancy_result['subject'] = key(permit_book_data.get('subject', tenancy_result['request_id']), 'subject')
        tenancy_result['text'] = key(permit_book_data.get('text'), 'text', 420)
        tenancy_result['limit'] = whole(permit_book_data.get('limit', 4), 'limit', 1, self.settings['display_limit'])
        tenancy_result['amount'] = whole(permit_book_data.get('amount', 1), 'amount', 1, self.settings['max_request'])
        if 'shift_hours' in permit_book_data:
            tenancy_result['shift_hours'] = number(permit_book_data['shift_hours'], 'shift_hours')
        if 'at' in permit_book_data:
            tenancy_result['at'] = whole(permit_book_data['at'], 'at', high=now)
        return tenancy_result

    def search(self, lease_record_form, steward):
        steward = key(steward, 'actor')
        with self.ledger.transaction(writing=True) as permit_book_transaction:
            now = self.clock()
            renewal_case = self._request(lease_record_form, now)
            digest = self.receipts.request_key(renewal_case)
            renewal_case.setdefault('at', now)
            live = self._live(permit_book_transaction, now)
            existing = self.receipts.cached(permit_book_transaction, steward, renewal_case['request_id'], digest, live)
            if existing is not None:
                return self.receipts.recheck(permit_book_transaction, existing, steward, now, self.catalog, self.policies)
            return self.execute(permit_book_transaction, steward, renewal_case, now, live, digest)

    def candidates_at(self, permit_book_transaction, renewal_case_demand, as_of, now):
        permit_book_version, renewal_entries = self.catalog.at(permit_book_transaction, as_of)
        if as_of != now:
            # Grant history is usable only when the principal still has access.
            permitted = self.policies.covers(permit_book_transaction, renewal_case_demand.actor, renewal_entries, now)
            renewal_entries = tuple(item for item in renewal_entries if item.renewal_code in permitted)
            if self.settings['citations']:
                lane_current = {item.renewal_code: item for item in self.catalog.at(permit_book_transaction, now)[1]}
                renewal_entries = tuple(item for item in renewal_entries if lane_current.get(item.renewal_code) == item)
        return permit_book_version, renewal_entries

    def execute(self, journal, steward_principal, renewal_case, seen, live, digest):
        # One SQL snapshot covers every work stage, including the receipt at the end.
        instant = renewal_case['at']
        prior_receipt = self.previous_turn(journal, steward_principal, renewal_case, seen, live)
        conversation = self.revisions.resolve(journal, steward_principal, renewal_case, prior_receipt, instant)
        effective_demand = dict(renewal_case)
        if conversation.district is not None and 'district' not in effective_demand:
            effective_demand['district'] = conversation.district
        if conversation.category is not None and 'category' not in effective_demand:
            effective_demand['category'] = conversation.category
        if conversation.shift_hours is not None and 'shift_hours' not in effective_demand:
            effective_demand['shift_hours'] = conversation.shift_hours
        actor_request = PermitScopeDemand.read(effective_demand, steward_principal)
        published, renewal_entries = self.candidates_at(journal, actor_request, instant, seen)
        memory = prior_receipt['context_terms'] if prior_receipt is not None else ()
        renewal_case_terms = self.rewrite.prepare(journal,renewal_case,instant,memory)
        clearance = self.policies.apply(journal,renewal_entries,renewal_case_terms,actor_request,instant)
        versions = dict(zip(('catalog','lexicon','restrictions'),(published,renewal_case_terms.edition,clearance.edition)))
        results = self.finder.search(renewal_case_terms,clearance.accepted,versions)
        relevant = {card.renewal_code for card in results.matches}
        renewal_candidates = tuple(filter(lambda item: item.renewal_code in relevant,clearance.accepted))
        lease_window_signals, feature_map = self.features.at(journal,renewal_candidates,instant)
        versions.update(observations=lease_window_signals)
        lease_record_selection = self.decide_live(journal, actor_request, renewal_case, live, versions, seen, renewal_case_terms, results, renewal_candidates, feature_map)
        binding = LeaseHandoffBinding(versions,live,results.context_key)
        return self.receipts.write(journal,steward_principal,renewal_case,digest,renewal_case_terms,results,clearance,lease_record_selection,binding,conversation)


    def previous_turn(self, journal, reader, renewal_case, now, versions):
        renewal_ref = renewal_case.get('from_request')
        if renewal_ref is None:
            return None
        cached = self.receipts.retrieve(journal,reader,renewal_ref,versions)
        checked = self.receipts.recheck(journal,cached,reader,now,self.catalog,self.policies)
        if checked['as_of'] > renewal_case['at'] or checked['subject'] != renewal_case['subject']:
            raise Problem('invalid_conversation','previous turn must refer to same earlier subject',409)
        return checked

    def decide_live(self, permit_book_transaction, renewal_case_demand, renewal_case, live, revisions, now, words, recall, renewal_entries, values):
        when = renewal_case['at']
        handover_events = self.receipts.history(permit_book_transaction, renewal_case_demand.actor, renewal_case['subject'], when)
        trial = self.experiments
        control = trial.assignment(permit_book_transaction, renewal_case, renewal_case_demand, when, now) if trial else None
        picked = self.decider.choose(renewal_entries,recall.matches,values,words,renewal_case_demand,renewal_case,when,handover_events,control)
        if trial and picked.lines:
            revisions['experiments'] = live['experiments']
            trial.log_display(permit_book_transaction,control,picked.details['routing'],now)
        picked.details['signal_summary'] = selection_counts(values)
        picked.details['signal_freshness'] = freshness(values,self.settings['feature_ttl'])
        return picked

    def receipt(self, steward, request_id):
        with self.ledger.transaction() as permit_book_transaction:
            now = self.clock()
            tenancy_result = self.receipts.retrieve(permit_book_transaction, steward, key(request_id, 'request_id'), self._live(permit_book_transaction, now))
            return self.receipts.recheck(permit_book_transaction, tenancy_result, steward, now, self.catalog, self.policies)

    def feedback(self, steward, lease_record_form):
        with self.ledger.transaction(writing=True) as permit_book_transaction:
            now = self.clock()
            return self.receipts.feedback(permit_book_transaction, steward, lease_record_form, now, self._live(permit_book_transaction, now),
                                          lambda tenancy_result: self.receipts.recheck(permit_book_transaction, tenancy_result, steward, now, self.catalog, self.policies))
