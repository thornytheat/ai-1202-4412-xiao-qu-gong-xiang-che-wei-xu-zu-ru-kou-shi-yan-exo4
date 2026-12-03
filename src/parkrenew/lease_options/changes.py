from collections import defaultdict
from dataclasses import asdict

from ..storage import Problem, as_object, key, many, whole
from .contracts import LeaseOptionsChange, LeaseOptionsEntry


def change_feed(permit_book_rows):
    accepted = defaultdict(list)
    lease_record_rejects = []
    for line, raw in enumerate(many(permit_book_rows, 'changes'), 1):
        try:
            permit_book_row = as_object(raw, 'change')
            renewal_reference = key(permit_book_row.get('identifier'), 'identifier')
            operation = permit_book_row.get('operation')
            sequence = whole(permit_book_row.get('sequence'), 'sequence', 1)
            if operation not in ('upsert', 'withdraw'):
                raise Problem('bad_operation', 'use upsert or withdraw')
            renewal = LeaseOptionsEntry.read(permit_book_row) if operation == 'upsert' else None
            accepted[renewal_reference].append(LeaseOptionsChange(line, renewal_reference, sequence, renewal))
        except Problem as error:
            lease_record_rejects.append({'row': line, 'reason': error.code})
    return accepted, lease_record_rejects


def consolidate(permit_book_rows, permit_book_previous):
    from itertools import groupby

    renewal_candidates, faults = change_feed(permit_book_rows)
    revised = permit_book_previous.copy()
    committed = []
    changes = sorted((change for feed in renewal_candidates.values() for change in feed),
                     key=lambda change: (change.renewal_code, -change.sequence, change.row))
    for renewal_reference, batch in groupby(changes, key=lambda item: item.renewal_code):
        revisions = groupby(batch, key=lambda item: item.sequence)
        serial, newest = next(revisions)
        renewal_records = list(newest)
        wanted = renewal_records[0].entry
        if len({renewal_record.entry for renewal_record in renewal_records}) > 1:
            faults += [{'row': renewal_record.row, 'reason': 'conflicting_change'} for renewal_record in renewal_records]
            continue
        state = revised.get(renewal_reference)
        content = asdict(wanted) if wanted else None
        if state is not None and serial <= state['sequence']:
            known = LeaseOptionsEntry.from_snapshot(state['entry']) if state['entry'] else None
            if (serial, wanted) != (state['sequence'], known):
                faults.append({'row': renewal_records[0].row, 'reason': 'stale_row_sequence'})
        else:
            committed.append(renewal_reference)
            revised[renewal_reference] = dict(sequence=serial, entry=content)
    return revised, sorted(faults, key=lambda item: item['row']), committed


def restore_heads(prior, latest):
    reset = {renewal_ref: dict(permit_book_row) for renewal_ref,permit_book_row in prior.items()}
    for renewal_ref, item in latest.items():
        content = reset.get(renewal_ref)
        if content is None:
            reset[renewal_ref] = {'sequence':item['sequence'],'entry':None}
        elif content['sequence'] < item['sequence']:
            content['sequence'] = item['sequence']
    return reset


def visible_entries(permit_book_version):
    source = permit_book_version.value or {}
    return tuple(LeaseOptionsEntry.from_snapshot(item['entry']) for _, item in sorted(source.items()) if item['entry'] is not None)
