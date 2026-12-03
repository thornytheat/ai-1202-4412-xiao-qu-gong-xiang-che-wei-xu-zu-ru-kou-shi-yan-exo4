from dataclasses import dataclass

from ..storage import Problem, as_object, key, many, number, whole


@dataclass(frozen=True)
class PermitScopeGate:
    selector: str
    subject: str
    kind: str
    apply_from: int
    apply_until: int
    reason: str

    @classmethod
    def read(cls, raw):
        permit_book_row = as_object(raw, 'restriction')
        selector = permit_book_row.get('selector')
        kind = permit_book_row.get('kind')
        if selector not in ('identifier', 'source', 'district', 'category', 'audience'):
            raise Problem('unknown_selector', 'restriction selector is not recognized')
        if (kind not in ('suspend', 'allow') or (selector == 'audience') != (kind == 'allow')):
            raise Problem('unknown_rule', 'allow rules require audience and suspension requires a catalog selector')
        opens = whole(permit_book_row.get('opens'), 'opens')
        closes = whole(permit_book_row.get('closes'), 'closes')
        if opens >= closes:
            raise Problem('invalid_window', 'restriction must have a positive interval')
        return cls(selector, key(permit_book_row.get('subject'), 'subject'), kind, opens, closes,
                   key(permit_book_row.get('reason'), 'reason'))


@dataclass(frozen=True)
class PermitScopeDemand:
    parking_section: str | None
    ownership_class: str | None
    amount: int
    permitted_shift_hours: float | None
    actor: str

    @classmethod
    def read(cls, raw, steward):
        district = key(raw['district'], 'district') if 'district' in raw else None
        category = key(raw['category'], 'category') if 'category' in raw else None
        amount = whole(raw.get('amount', 1), 'amount', 1, 100_000)
        measure = number(raw['shift_hours'], 'shift_hours') if 'shift_hours' in raw else None
        return cls(district, category, amount, measure, steward)


@dataclass(frozen=True)
class PermitScopeReview:
    accepted: tuple
    reasons: dict[str, int]
    edition: dict
