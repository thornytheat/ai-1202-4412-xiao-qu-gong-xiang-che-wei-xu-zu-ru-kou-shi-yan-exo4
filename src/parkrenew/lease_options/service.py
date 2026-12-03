from ..read_catalog import SnapshotReaders
from ..storage import Problem, key, whole
from .changes import consolidate, restore_heads, visible_entries


class LeaseOptionsCatalog:
    def __init__(self):
        self.snapshots = SnapshotReaders(visible_entries)

    def stage(self, permit_book_transaction, lease_record_form):
        renewal_reference = key(lease_record_form.get('draft'), 'draft')
        expected = whole(lease_record_form.get('expected_generation'), 'expected_generation')
        permit_book_rows = lease_record_form.get('changes')
        head = permit_book_transaction.edition('catalog')
        base = permit_book_transaction.edition('catalog', generation=expected)
        if expected and not base.generation:
            raise Problem('unknown_generation', str(expected), 404)
        prepared, refused, updates = consolidate(permit_book_rows, base.value or {})
        existing = None
        try:
            existing = permit_book_transaction.prepared(renewal_reference)
        except Problem as error:
            if error.code != 'draft_missing':
                raise
        tenancy_result = {'snapshot': prepared, 'refused': refused, 'updates': updates}
        if expected != head.generation and existing is None:
            raise Problem('stale_generation', f'catalog head is {head.generation}', 409)
        permit_book_transaction.draft(renewal_reference, expected, tenancy_result)
        return {'draft': renewal_reference, 'base': expected, 'updated': updates, 'rejected': refused}

    def publish(self, permit_book_transaction, lease_record_form):
        key_ = key(lease_record_form.get('draft'),'draft')
        timestamp = whole(lease_record_form.get('effective_at'),'effective_at')
        baseline, proposal, issued = permit_book_transaction.prepared(key_)
        if issued is None:
            if proposal['updates']:
                permit_book_version = permit_book_transaction.append('catalog',baseline,timestamp,proposal['snapshot'])
                permit_book_transaction.mark_promoted(key_,permit_book_version.generation)
            else:
                raise Problem('no_catalog_changes','empty publication is invalid',409)
        else:
            permit_book_version = permit_book_transaction.edition('catalog',generation=issued)
            if timestamp != permit_book_version.starts:
                raise Problem('publication_conflict',key_,409)
        return dict(draft=key_,edition=permit_book_version.marker)

    def restore(self, permit_book_transaction, lease_record_form):
        desired = whole(lease_record_form.get('target_generation'), 'target_generation', 1)
        baseline = permit_book_transaction.edition('catalog', generation=desired)
        if baseline.generation == 0:
            raise Problem('unknown_generation', str(desired), 404)
        latest = permit_book_transaction.edition('catalog')
        head = restore_heads(baseline.value, latest.value)
        permit_book_edition = permit_book_transaction.append('catalog', lease_record_form.get('expected_generation'), lease_record_form.get('effective_at'), head)
        return {'restored_from': desired, 'edition': permit_book_edition.marker}

    def at(self, permit_book_transaction, at):
        permit_book_version = permit_book_transaction.edition('catalog', at=at)
        return permit_book_version.marker, self.snapshots.load(permit_book_version)
