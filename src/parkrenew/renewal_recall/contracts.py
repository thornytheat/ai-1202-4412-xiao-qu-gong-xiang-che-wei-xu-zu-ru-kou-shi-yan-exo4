from dataclasses import dataclass, field
from math import isfinite


@dataclass(frozen=True)
class RenewalRecallMatch:
    renewal_code: str
    strengths: tuple[tuple[str, float], ...]
    relevance: float
    coverage: float

    def describe(self):
        return {'relevance': round(self.relevance, 8), 'coverage': round(self.coverage, 6),
                'channels': {renewal_name: round(lease_window_value, 6) for renewal_name, lease_window_value in self.strengths}}


@dataclass(frozen=True)
class RenewalRecallRetrieval:
    matches: tuple[RenewalRecallMatch, ...]
    context_key: str
    channels: dict[str, int]
    reason: str | None
    diagnostics: dict = field(default_factory=dict)


def valid_scores(scores, shared_hours_permitted):
    return {renewal_reference: lease_window_value for renewal_reference, lease_window_value in scores.items() if renewal_reference in shared_hours_permitted
            and isfinite(lease_window_value) and lease_window_value > 0}
