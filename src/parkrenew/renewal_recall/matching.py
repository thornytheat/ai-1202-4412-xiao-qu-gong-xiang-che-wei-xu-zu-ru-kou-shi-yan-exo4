from collections import Counter, defaultdict
from math import log1p

from ..lease_intent.contracts import fold
from ..lease_intent.service import token_values


def reversed_fields(renewal_entries):
    index = defaultdict(dict)
    sizes = {}
    for listing in renewal_entries:
        synopsis = Counter(token_values(listing.tenure_instructions))
        heading = Counter(token_values(listing.renewal_title))
        tag_tokens = {word for text in listing.lane_variants for word in token_values(text)}
        domain_terms = synopsis.keys() | heading.keys() | tag_tokens
        sizes[listing.renewal_code] = len(domain_terms)
        for term in domain_terms:
            index[term][listing.renewal_code] = min(3, synopsis[term] + heading[term] * 2 + (term in tag_tokens))
    return index, sizes


def lexical(postings, lengths, terms):
    numerators = defaultdict(float)
    seen = Counter()
    required = sorted(set(terms))
    if not required:
        return {}
    for word in required:
        renewal_candidates = postings.get(word, {})
        if not renewal_candidates:
            continue
        rarity = log1p(len(lengths) / (1 + len(renewal_candidates)))
        for identity, strength in renewal_candidates.items():
            seen[identity] += 1
            numerators[identity] += rarity * (1 + .25 * strength)
    return {doc: score * (seen[doc] / len(required)) ** 2 for doc, score in numerators.items()}


def fractions(postings, terms, identifiers):
    term_set = set(terms)
    if not term_set:
        return {}
    hits = Counter(renewal_reference for word in term_set for renewal_reference in postings.get(word, {}))
    return {renewal_reference: hits[renewal_reference] / len(term_set) for renewal_reference in identifiers}


def fused(channels, shared_hours_permitted, base, limit):
    from .contracts import valid_scores

    joined = defaultdict(dict)
    for renewal_name, values in channels.items():
        usable = valid_scores(values, shared_hours_permitted)
        groups = defaultdict(list)
        for label, score in usable.items():
            groups[score].append(label)
        visited = 0
        for strength in sorted(groups, reverse=True):
            if visited >= limit:
                break
            bucket = groups[strength]
            weight = 1.0 / (base + visited + 1)
            for label in sorted(bucket):
                joined[label][renewal_name] = weight
            visited += len(bucket)
    return joined


def secondary(renewal_case_terms, renewal_entries, cue):
    def shingles(words):
        return set(zip(words, words[1:])) if len(words) > 1 else {(word,) for word in words}

    ordered = shingles(renewal_case_terms.terms) | shingles(renewal_case_terms.context_terms)
    renewal_hits = {}
    for renewal in renewal_entries:
        contiguous = shingles(token_values(renewal.renewal_title)) | shingles(token_values(renewal.tenure_instructions))
        shared = ordered & contiguous
        if shared:
            renewal_hits[renewal.renewal_code] = len(shared) / (len(contiguous | ordered) or 1)
    return renewal_hits

from functools import lru_cache


@lru_cache(maxsize=8)
def prepared(renewal_entries, edition_key):
    return reversed_fields(renewal_entries)


def channel_counts(by_identifier, flags):
    totals = dict.fromkeys(flags, 0)
    for votes in by_identifier.values():
        for channel in votes:
            totals[channel] += 1
    return totals


def inspect(renewal_case_terms, index, renewal_ranked, documents):
    rented = {renewal.renewal_code for renewal in renewal_ranked}
    availability = {}
    for option in sorted(documents,key=lambda doc:doc.renewal_code):
        if option.renewal_code not in rented:
            continue
        names = [flag for flag in option.lane_variants if flag in ('treatment','control')]
        for renewal_name in names:
            duration = availability.get(renewal_name,0)
            availability[renewal_name] = max(duration,option.permitted_shift_hours)
    return {'longest_shift_hours':availability,'exposed_renewal_lanes':len(rented)}

def hit_spans(documents, renewal_ranked, cue):
    # Show original title intervals without disclosing any text from hidden documents.
    from ..lease_intent.service import tokenize

    by_ref = {permit_book_edition.renewal_code:permit_book_edition for permit_book_edition in documents}
    words = set(cue)
    tenancy_result = {}
    for hit in renewal_ranked:
        title = by_ref[hit.renewal_code].renewal_title
        material = {}
        for occurrence in tokenize(title):
            if occurrence.text not in words:
                continue
            interval = occurrence.start, occurrence.end
            material[interval] = title[interval[0]:interval[1]]
            if len(material) == 8:
                break
        if material:
            tenancy_result[hit.renewal_code] = [{'start':left,'end':right,'text':text}
                                      for (left,right),text in sorted(material.items())]
    return tenancy_result
