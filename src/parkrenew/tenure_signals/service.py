from .history import freshness, partition_observations, reconcile, select, selection_counts


class TenureSignalsObservations:
    def __init__(self, settings):
        self.settings = settings

    def append(self, permit_book_transaction, lease_record_form):
        latest = permit_book_transaction.edition('observations')
        permit_book_rows, lease_record_rejects = reconcile(latest.value or (), lease_record_form.get('rows'))
        actual = permit_book_transaction.append('observations', lease_record_form.get('expected_generation'), lease_record_form.get('effective_at'), permit_book_rows)
        return {'edition': actual.marker, 'stored': len(permit_book_rows), 'rejected': lease_record_rejects}

    def at(self, permit_book_transaction, renewal_entries, as_of):
        permit_book_version = permit_book_transaction.edition('observations',at=as_of)
        permit_book_history = partition_observations(permit_book_version,renewal_entries)
        present = {}
        for shared_hours_target in renewal_entries:
            renewal_reference = shared_hours_target.renewal_code
            present[renewal_reference] = select(permit_book_history[renewal_reference],as_of,shared_hours_target.expected_review_hours,self.settings)
        return permit_book_version.marker,present
