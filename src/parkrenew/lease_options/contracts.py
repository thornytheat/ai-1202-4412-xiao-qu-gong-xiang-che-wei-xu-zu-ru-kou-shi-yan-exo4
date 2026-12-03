from dataclasses import dataclass

from ..storage import Problem, as_object, key, many, number, whole

MEASURE = 'shift_hours'


def words(permit_book_row, field, default=None):
    supplied = permit_book_row.get(field, [] if default is None else default)
    return tuple(sorted({key(lease_window_value, field) for lease_window_value in many(supplied, field, 64)}))


@dataclass(frozen=True)
class LeaseOptionsEntry:
    renewal_code: str
    renewal_title: str
    tenure_instructions: str
    source: str
    parking_section: str
    ownership_class: str
    lane_variants: tuple[str, ...]
    permit_roles: tuple[str, ...]
    apply_from: int
    apply_until: int
    renewal_slots: int
    permitted_shift_hours: float
    expected_review_hours: float
    tenure_grade: float
    tenure_flags: tuple[str, ...]
    tenure_partner: str

    @classmethod
    def read(cls, raw):
        permit_book_row = as_object(raw, 'catalog entry')
        opens = whole(permit_book_row.get('opens'), 'opens')
        closes = whole(permit_book_row.get('closes'), 'closes')
        if closes <= opens:
            raise Problem('invalid_window', 'entry closes must be after opens')
        return cls(
            renewal_code=key(permit_book_row.get('identifier'), 'identifier'), renewal_title=key(permit_book_row.get('title'), 'title', 240),
            tenure_instructions=key(permit_book_row.get('detail'), 'detail', 3000), source=key(permit_book_row.get('source'), 'source'),
            parking_section=key(permit_book_row.get('district'), 'district'), ownership_class=key(permit_book_row.get('category'), 'category'),
            lane_variants=words(permit_book_row, 'tags'), permit_roles=words(permit_book_row, 'audience', ['public']),
            apply_from=opens, apply_until=closes, renewal_slots=whole(permit_book_row.get('capacity'), 'capacity', 0, 1_000_000),
            permitted_shift_hours=number(permit_book_row.get(MEASURE), MEASURE), expected_review_hours=number(permit_book_row.get('fallback'), 'fallback'),
            tenure_grade=number(permit_book_row.get('quality'), 'quality', 0.0, 1.0), tenure_flags=words(permit_book_row, 'flags'),
            tenure_partner=key(permit_book_row.get('partner', permit_book_row.get('source')), 'partner'),
        )

    @classmethod
    def from_snapshot(cls, permit_book_row):
        return cls(**(permit_book_row | {field: tuple(permit_book_row[field]) for field in ('lane_variants', 'permit_roles', 'tenure_flags')}))


@dataclass(frozen=True)
class LeaseOptionsChange:
    row: int
    renewal_code: str
    sequence: int
    entry: LeaseOptionsEntry | None
