from collections import Counter
from dataclasses import asdict
import json

from ..storage import Problem, fingerprint
from .contracts import LeaseHandoffBinding


OUTPUT = 'renewal_entry'


def assemble(renewal_case, renewal_case_terms, renewal_hits, tenure_review, lease_record, binding, lookup, conversation=None):
    tenancy_result = lease_record.describe()
    receipts = dict(as_of=renewal_case['at'],request_id=renewal_case['request_id'],subject=renewal_case['subject'],
                    outcome=tenancy_result.pop('status'),details=tenancy_result,eligible_count=len(tenure_review.accepted))
    views = tenancy_result.pop('items')
    receipts['renewal_entry'] = views
    receipts['selection'] = lookup(views,renewal_case,tenancy_result)
    receipts['binding'] = binding.describe()
    receipts['rejected'] = tenure_review.reasons
    receipts['retrieval'] = dict(fallback=renewal_hits.reason,channels=renewal_hits.channels,diagnostics=renewal_hits.diagnostics)
    receipts['query'] = {key:lease_window_value for key,lease_window_value in zip(('normalized','replacements','anchors'),(renewal_case_terms.text,renewal_case_terms.replacements,renewal_case_terms.anchors))}
    # Keep the explicit filters a turn declared, so later follow-ups inherit the same demand.
    for filter_name in ('district','category','shift_hours'):
        if filter_name in renewal_case:
            receipts['query'][filter_name] = renewal_case[filter_name]
    receipts['context_terms'] = list(dict.fromkeys(renewal_case_terms.terms+renewal_case_terms.context_terms))
    receipts['referenced_receipt'] = renewal_case.get('from_request') if renewal_case_terms.continuation else None
    if conversation is not None:
        receipts['conversation'] = conversation.describe()
    return receipts


def verified(tenancy_result, versions):
    lease_record_form = tenancy_result['binding']
    holder = LeaseHandoffBinding(lease_record_form['query_editions'], lease_record_form['live_editions'], lease_record_form['retrieval_key'])
    outdated = holder.outdated(versions)
    if outdated:
        raise Problem('edition_changed', ', '.join(outdated), 409)
    return tenancy_result


def event_target(tenancy_result, item, kind):
    if kind == 'zero_results':
        if item or tenancy_result[OUTPUT]:
            raise Problem('unexpected_result_feedback', 'zero_results requires an empty result')
        return ''
    if item not in {line['identifier'] for line in tenancy_result[OUTPUT]}:
        raise Problem('item_not_presented', 'item is not part of this receipt')
    return tenancy_result['details'].get('delivery_keys', {}).get(item, item)


def occurrences(permit_book_transaction, steward, subject, at, window, kinds, global_events):
    marks = ','.join('?' for _ in kinds)
    audience = '' if global_events else " AND principal=? AND json_extract(extra,'$.subject')=?"
    venue_args = () if global_events else (steward,subject)
    audit = permit_book_transaction.sql.execute('SELECT kind,item_id,happened FROM actions WHERE happened>? AND happened<=? '
                           f'AND kind IN ({marks})'+audience+' ORDER BY happened DESC,action_id LIMIT 4000',
                           (max(0, at-window),at,*kinds,*venue_args))
    return tuple(map(dict,audit))


def action_signature(action):
    return fingerprint(asdict(action))


def pick_totals(picks):
    lease_record_chosen = Counter()
    allocated = 0
    for item in picks:
        lease_record_chosen[item['source']] += 1
        allocated += item['quantity']
    return lease_record_chosen, allocated


def outcome_view(picks, renewal_case, permit_book_data):
    hours = renewal_case.get('shift_hours', 0)
    return {'renewal_lane': picks[0]['identifier'] if picks else None, 'required_hours': hours,
            'review_until': picks[0]['until'] if picks else None}
