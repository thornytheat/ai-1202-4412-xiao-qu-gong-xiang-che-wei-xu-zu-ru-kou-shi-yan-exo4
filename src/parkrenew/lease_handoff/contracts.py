from dataclasses import dataclass

from ..storage import Problem, as_object, key


@dataclass(frozen=True)
class LeaseHandoffAction:
    action_id: str
    request_id: str
    kind: str
    item_id: str
    note: str | None

    @classmethod
    def read(cls, lease_record_payload):
        permit_book_row = as_object(lease_record_payload, 'feedback')
        description = key(permit_book_row['note'], 'note', 400) if permit_book_row.get('note') else None
        kind = key(permit_book_row.get('kind'), 'kind')
        item = permit_book_row.get('item_id')
        return cls(key(permit_book_row.get('action_id'), 'action_id'), key(permit_book_row.get('request_id'), 'request_id'),
                   kind, key(item, 'item_id') if item is not None else '', description)


@dataclass(frozen=True)
class LeaseHandoffBinding:
    decision_versions: dict
    live_versions: dict
    retrieval_key: str

    def outdated(self, lease_window_observed):
        return sorted(section for section, expected in self.live_versions.items() if lease_window_observed.get(section) != expected)

    def describe(self):
        return {'query_editions': self.decision_versions, 'live_editions': self.live_versions,
                'retrieval_key': self.retrieval_key}
