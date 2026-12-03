from dataclasses import dataclass

from ..storage import Problem, as_object, key, number, whole

LABEL = 'review_hours'
CURRENT = 'h'
LEGACY = 'min'


@dataclass(frozen=True)
class TenureSignalsObservation:
    renewal_code: str
    sampled: int
    received: int
    schema: int
    unit: str
    value: float
    origin: str

    @classmethod
    def read(cls, raw):
        permit_book_row = as_object(raw, 'observation')
        if permit_book_row.get('field') != LABEL:
            raise Problem('unknown_feature', LABEL)
        sampled = whole(permit_book_row.get('sampled'), 'sampled')
        received = whole(permit_book_row.get('received'), 'received')
        if received < sampled:
            raise Problem('observation_clock_order', 'received before sampling')
        unit = key(permit_book_row.get('unit'), 'unit')
        schema = whole(permit_book_row.get('schema'), 'schema', 1, 100)
        lease_window_value = number(permit_book_row.get('value'), 'value')
        return cls(key(permit_book_row.get('identifier'), 'identifier'), sampled, received,
                   schema, unit, lease_window_value, key(permit_book_row.get('origin'), 'origin'))

    @property
    def unique_key(self):
        return self.renewal_code, self.sampled, self.received, self.schema, self.origin


@dataclass(frozen=True)
class TenureSignalsFeature:
    value: float
    source: str
    age: int | None
    reason: str | None
    observations: tuple[tuple[str, int], ...] = ()

    def describe(self):
        return {'field': LABEL, 'value': self.value, 'unit': CURRENT, 'source': self.source,
                'age': self.age, 'reason': self.reason, 'observations': self.observations}
