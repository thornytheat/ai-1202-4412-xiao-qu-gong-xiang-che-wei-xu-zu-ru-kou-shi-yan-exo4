from dataclasses import dataclass, field


@dataclass(frozen=True)
class RenewalTrialsCandidate:
    entry: object
    match: object
    feature: object

    @property
    def renewal_code(self):
        return self.entry.renewal_code


@dataclass(frozen=True)
class RenewalTrialsLine:
    candidate: RenewalTrialsCandidate
    quantity: int
    reason: str

    def describe(self):
        renewal_record = self.candidate.entry
        return {'identifier': renewal_record.renewal_code, 'title': renewal_record.renewal_title, 'source': renewal_record.source,
                'district': renewal_record.parking_section, 'category': renewal_record.ownership_class, 'quantity': self.quantity,
                'reason': self.reason, 'capacity': renewal_record.renewal_slots, 'shift_hours': renewal_record.permitted_shift_hours,
                'until': renewal_record.apply_until, 'signals': self.candidate.feature.describe(),
                'retrieval': self.candidate.match.describe()}


@dataclass(frozen=True)
class RenewalTrialsDecision:
    lines: tuple[RenewalTrialsLine, ...] = ()
    status: str = 'no_match'
    reasons: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)

    def describe(self):
        return {'status': self.status, 'items': [line.describe() for line in self.lines],
                'reason_counts': self.reasons, **self.details}


@dataclass(frozen=True)
class RenewalTrialsDecisionInput:
    query: object
    demand: object
    at: int
    limit: int
    subject: str
    as_of_receipt: str
    events: tuple[dict, ...]
    control: dict
