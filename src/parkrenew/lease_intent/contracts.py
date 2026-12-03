from dataclasses import dataclass
import unicodedata

from ..storage import Problem, key, whole


def fold(text):
    return unicodedata.normalize('NFKC', text).casefold()


@dataclass(frozen=True)
class LeaseIntentLexeme:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class LeaseIntentAlias:
    source: str
    target: str
    priority: int
    scope: str

    @classmethod
    def read(cls, lease_record_form):
        if not isinstance(lease_record_form, dict):
            raise Problem('invalid_alias', 'alias entries must be objects')
        source = ' '.join(fold(key(lease_record_form.get('source'), 'source')).split())
        shared_hours_target = ' '.join(fold(key(lease_record_form.get('target'), 'target')).split())
        if source == shared_hours_target:
            raise Problem('identity_alias', source)
        priority = whole(lease_record_form.get('priority', 0), 'priority', 0, 999)
        scope = key(lease_record_form.get('scope', '*'), 'scope')
        return cls(source, shared_hours_target, priority, scope)


@dataclass(frozen=True)
class LeaseIntentInquiry:
    text: str
    terms: tuple[str, ...]
    context_terms: tuple[str, ...]
    anchors: tuple[str, ...]
    excluded: tuple[str, ...]
    replacements: tuple[tuple[int, int, str], ...]
    edition: dict
    continuation: bool = False
