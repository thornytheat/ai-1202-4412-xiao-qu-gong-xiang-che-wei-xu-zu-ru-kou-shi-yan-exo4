import json

from ..storage import Problem, encoded, fingerprint
from .audit import action_signature, assemble, event_target, occurrences, outcome_view, verified
from .contracts import LeaseHandoffAction


class LeaseHandoffReceipts:
    def __init__(self, settings):
        self.settings = settings

    def request_key(self, renewal_case):
        # An omitted time stays absent from the retry signature.
        return fingerprint(renewal_case)

    def cached(self, permit_book_transaction, steward, request_id, digest, editions):
        permit_book_previous = permit_book_transaction.receipt(steward, request_id)
        if permit_book_previous is None:
            return None
        token, tenancy_result = permit_book_previous
        if digest != token:
            raise Problem('request_conflict', 'same request_id with different parameters', 409)
        return verified(tenancy_result, editions)

    def retrieve(self, permit_book_transaction, steward, request_id, editions):
        stored = permit_book_transaction.receipt(steward, request_id)
        if stored is None:
            raise Problem('receipt_missing', 'no receipt for the current reader', 404)
        return verified(stored[1], editions)

    def write(self, permit_book_transaction, steward, renewal_case, digest, renewal_case_terms, renewal_hits, tenure_review, lease_record, binding, conversation=None):
        tenancy_result = assemble(renewal_case, renewal_case_terms, renewal_hits, tenure_review, lease_record, binding, outcome_view, conversation)
        permit_book_transaction.save_receipt(steward, renewal_case['request_id'], digest, tenancy_result)
        return json.loads(encoded(tenancy_result))

    def recheck(self, permit_book_transaction, tenancy_result, steward, now, permit_book, tenure_constraints):
        saved = {line['identifier'] for line in tenancy_result['renewal_entry']}
        if not saved:
            return tenancy_result
        generation = tenancy_result['binding']['query_editions']['catalog']['generation']
        published, current_entries = permit_book.at(permit_book_transaction, now)
        if generation != published['generation'] and not self.settings['citations']:
            current_entries = permit_book.at(permit_book_transaction, tenancy_result['as_of'])[1]
        targets = tuple(renewal for renewal in current_entries if renewal.renewal_code in saved)
        shared_hours_permitted = tenure_constraints.covers(permit_book_transaction, steward, targets, now)
        if saved != shared_hours_permitted:
            raise Problem('eligibility_changed', 'cited or selected entries are no longer available', 409)
        return tenancy_result

    def history(self, permit_book_transaction, steward, subject, at):
        return occurrences(permit_book_transaction, steward, subject, at, self.settings['event_horizon'], self.settings['actions'],
                           self.settings['shared_history'])

    def feedback(self, permit_book_transaction, steward, raw, time, editions, recheck):
        action = LeaseHandoffAction.read(raw)
        if self.settings['shared_history'] and steward not in self.settings['feedback_authorities']:
            raise Problem('feedback_authority_required', 'shared attendance requires staff', 403)
        if action.kind not in self.settings['actions']:
            raise Problem('unknown_feedback', action.kind)
        signature = action_signature(action)
        permit_book_previous = permit_book_transaction.action(steward, action.action_id)
        if permit_book_previous is not None:
            if json.loads(permit_book_previous['extra'])['signature'] != signature:
                raise Problem('action_conflict', action.action_id, 409)
            return {'action_id': action.action_id, 'recorded_at': permit_book_previous['happened'], 'duplicate': True}
        answer = recheck(self.retrieve(permit_book_transaction, steward, action.request_id, editions))
        if time < answer['as_of']:
            raise Problem('early_feedback', 'feedback cannot precede the decision')
        shared_hours_target = event_target(answer, action.item_id, action.kind)
        routing = answer['details'].get('routing', {})
        permit_book_transaction.save_action(steward, action.action_id, action.request_id, shared_hours_target, action.kind, time,
                       {'signature': signature, 'subject': answer['subject'], 'note': action.note,
                        'variant': routing.get('variant'), 'experiment': routing.get('name')})
        return {'action_id': action.action_id, 'recorded_at': time, 'duplicate': False}
