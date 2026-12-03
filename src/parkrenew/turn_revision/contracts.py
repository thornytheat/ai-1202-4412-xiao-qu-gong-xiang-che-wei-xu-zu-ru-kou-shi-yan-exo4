from dataclasses import dataclass

from ..storage import Problem, as_object, key, whole
from ..lease_intent.contracts import fold


@dataclass(frozen=True)
class TurnRevisionAmendment:
    """A reader's correction of the parking district carried by an earlier turn."""

    amend_id: str
    subject: str
    origin_request: str
    district: str
    expected_revision: int
    at: int | None

    @classmethod
    def read(cls, lease_record_form):
        permit_book_row = as_object(lease_record_form, 'amendment')
        at = whole(permit_book_row['at'], 'at') if 'at' in permit_book_row else None
        expected = whole(permit_book_row.get('expected_revision', 0), 'expected_revision', 0)
        return cls(
            key(permit_book_row.get('amend_id'), 'amend_id'),
            key(permit_book_row.get('subject'), 'subject'),
            key(permit_book_row.get('origin_request'), 'origin_request'),
            ' '.join(fold(key(permit_book_row.get('district'), 'district')).split()),
            expected,
            at,
        )


@dataclass(frozen=True)
class TurnRevisionHead:
    subject: str
    revision: int
    amend_id: str
    origin_request: str
    district: str
    happened: int

    @classmethod
    def from_row(cls, row):
        if row is None:
            return None
        return cls(row['subject'], row['revision'], row['amend_id'], row['origin_request'],
                   row['district'], row['happened'])


@dataclass(frozen=True)
class ConversationContext:
    """Effective filters a turn actually runs with after amendment resolution."""

    district: str | None
    district_source: str | None
    category: str | None
    shift_hours: float | None
    shift_hours_source: str | None
    revision: int

    def describe(self):
        return {
            'district': self.district,
            'district_source': self.district_source,
            'category': self.category,
            'shift_hours': self.shift_hours,
            'shift_hours_source': self.shift_hours_source,
            'revision': self.revision,
        }
