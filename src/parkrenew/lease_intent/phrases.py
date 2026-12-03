from collections import defaultdict
from unicodedata import category

from .contracts import LeaseIntentLexeme, fold


def tokenize(text):
    source = []
    for position, character in enumerate(text):
        if source and (category(character).startswith('M') or character in '\ufe0f\u200d'):
            begin, _, fragment = source[-1]
            source[-1] = (begin, position + 1, fragment + character)
        else:
            source.append((position, position + 1, character))
    tokens = []
    word = []
    for start, end, fragment in source:
        for character in fold(fragment):
            alphabet = character.isascii() and character.isalnum()
            if alphabet:
                word.append((character, start, end))
                continue
            if word:
                tokens.append(LeaseIntentLexeme(''.join(char for char, _, _ in word), word[0][1], word[-1][2]))
                word.clear()
            if character.isalnum() or category(character).startswith('S'):
                tokens.append(LeaseIntentLexeme(character, start, end))
    if word:
        tokens.append(LeaseIntentLexeme(''.join(char for char, _, _ in word), word[0][1], word[-1][2]))
    # A compatibility glyph can expand into several characters at the same offset.
    return tuple(tokens)


def token_values(text):
    return tuple(token.text for token in tokenize(text))


def match_table(tokens, rules):
    indices = defaultdict(set)
    for offset, fragment in enumerate(tokens):
        indices[fragment.text].add(offset)
    results = defaultdict(list)
    for phrase in rules:
        words = token_values(phrase.source)
        if not words:
            continue
        renewal_candidates = set.intersection(*(set(i-offset for i in indices[word]) for offset,word in enumerate(words)))
        for left in sorted(renewal_candidates):
            end = left + len(words)
            if left and tokens[left-1].end > tokens[left].start:
                continue
            if end < len(tokens) and tokens[end-1].end > tokens[end].start:
                continue
            results[left].append((end,phrase))
    return results


def compile_rules(permit_book_rows):
    active = {}
    for rule in permit_book_rows:
        signature = (rule.scope, token_values(rule.source))
        old = active.get(signature)
        if old is None or (-rule.priority, rule.target, rule.source) < (-old.priority, old.target, old.source):
            active[signature] = rule
    return tuple(active[k] for k in sorted(active))


def rewrite_spans(tokens, rules):
    """Resolve legacy naming chains without changing immutable source coordinates."""
    table = match_table(tokens, rules)
    edges = {token_values(rule.source): rule.target for rule in rules}
    lease_record_chosen = []
    position = 0
    while position < len(tokens):
        renewal_candidates = table.get(position, ())
        if not renewal_candidates:
            position += 1
            continue
        end, alias = max(renewal_candidates, key=lambda option: (option[1].priority, option[0], option[1].target))
        renewal_name = alias.target
        visited = {token_values(alias.source): alias.source}
        while token_values(renewal_name) in edges:
            canonical = token_values(renewal_name)
            if canonical in visited:
                renewal_name = min(visited[canonical], renewal_name)
                break
            visited[canonical] = renewal_name
            renewal_name = edges[canonical]
        lease_record_chosen.append((tokens[position].start, tokens[end - 1].end, renewal_name))
        position = end
    return lease_record_chosen
