from ..storage import fingerprint
from .contracts import RenewalRecallMatch, RenewalRecallRetrieval
from .matching import channel_counts, fractions, fused, hit_spans, inspect, lexical, prepared, secondary


class RenewalRecallFinder:
    def __init__(self, settings):
        self.settings = settings

    def search(self, renewal_case_terms, renewal_entries, versions):
        # The key describes the filtered index, not any hidden documents or other requests.
        cue = tuple(dict.fromkeys((*renewal_case_terms.terms, *renewal_case_terms.context_terms)))
        support = [renewal.renewal_code for renewal in renewal_entries]
        context = fingerprint({'query': cue, 'index_inputs': versions, 'eligible': sorted(support)})
        if not renewal_entries:
            return RenewalRecallRetrieval((), context, {}, 'all_candidates_filtered')
        postings, lengths = prepared(tuple(renewal_entries), fingerprint(versions))
        phrase = lexical(postings, lengths, cue)
        extra = secondary(renewal_case_terms, renewal_entries, cue)
        head = self.settings['per_channel']
        channels = {'terms': phrase, 'phrase_chain': extra}
        if renewal_case_terms.context_terms and not set(renewal_case_terms.context_terms) <= set(renewal_case_terms.terms):
            channels['prior_turn'] = lexical(postings, lengths, renewal_case_terms.context_terms)
        return self.combine(channels, set(support), (postings,lengths), cue, context, head, renewal_case_terms, renewal_entries)

    def combine(self, channels, shared_hours_permitted, index, cue, context, head, renewal_case_terms, renewal_entries):
        permit_book_rows = fused(channels, shared_hours_permitted, self.settings['rrf_floor'], head)
        portion = fractions(index[0], cue, permit_book_rows)
        picks = []
        for renewal_reference, values in permit_book_rows.items():
            relevance = sum(values[channel] * self.settings['weights'].get(channel, 1.0) for channel in values)
            picks.append(RenewalRecallMatch(renewal_reference, tuple(sorted(values.items())), relevance, portion.get(renewal_reference, 0.0)))
        picks.sort(key=lambda item: (-item.relevance, -item.coverage, item.renewal_code))
        lease_record_issued = tuple(picks[:self.settings['candidate_limit']])
        counts = channel_counts(permit_book_rows, channels)
        return RenewalRecallRetrieval(lease_record_issued, context, counts, None if lease_record_issued else 'no_relevant_terms',
                         inspect(renewal_case_terms,index,lease_record_issued,renewal_entries) | {'title_matches':hit_spans(renewal_entries,lease_record_issued,cue)})
