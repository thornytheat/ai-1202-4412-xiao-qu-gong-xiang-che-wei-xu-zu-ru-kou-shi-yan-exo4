from ..storage import Problem, fingerprint
from .contracts import ConversationContext, TurnRevisionAmendment, TurnRevisionHead


class TurnRevisionLedger:
    """Records district corrections (改口) and resolves the effective turn context."""

    def amend(self, journal, steward, form, now):
        amendment = TurnRevisionAmendment.read(form)
        happened = amendment.at if amendment.at is not None else now
        # The correction must attach to a turn this reader actually owns, under the same subject.
        origin = journal.receipt(steward, amendment.origin_request)
        if origin is None:
            raise Problem('receipt_missing', 'amendment needs an earlier receipt of this reader', 404)
        if origin[1]['subject'] != amendment.subject:
            raise Problem('invalid_conversation', 'amendment subject must match the origin receipt', 409)

        duplicate = journal.turn_amendment(steward, amendment.amend_id)
        if duplicate is not None:
            # The same correction retry is idempotent and applies at most once.
            if duplicate['signature'] != fingerprint(amendment.__dict__):
                raise Problem('action_conflict', amendment.amend_id, 409)
            return TurnRevisionHead.from_row(duplicate), True

        head = TurnRevisionHead.from_row(journal.turn_head(steward, amendment.subject))
        if amendment.expected_revision != (head.revision if head else 0):
            raise Problem('stale_conversation_revision',
                          f"conversation head is {head.revision if head else 0}", 409)
        effective_district = head.district if head else origin[1]['query'].get('district')
        if amendment.district == (effective_district or None):
            raise Problem('amendment_without_change', 'the corrected district is already in effect', 409)

        next_revision = (head.revision if head else 0) + 1
        journal.save_turn_revision(steward, amendment.subject, next_revision, amendment.amend_id,
                                   amendment.origin_request, amendment.district, happened,
                                   fingerprint(amendment.__dict__))
        return TurnRevisionHead.from_row(journal.turn_head(steward, amendment.subject)), False

    def resolve(self, journal, steward, renewal_case, prior_receipt, at):
        """Merge the explicit turn, the inherited turn and any effective correction.

        An explicit district on this turn always wins. Otherwise the latest correction
        effective at ``at`` overrides whatever the old receipt carried, so a stale receipt
        can never drag a later follow-up back to a disavowed district.
        """
        prior_query = prior_receipt['query'] if prior_receipt else {}
        prior_district = prior_query.get('district')
        prior_category = prior_query.get('category')
        prior_shift = prior_receipt['selection'].get('required_hours') if prior_receipt else None

        head = TurnRevisionHead.from_row(journal.turn_head(steward, renewal_case['subject'], at=at))

        if 'district' in renewal_case:
            district, district_source = renewal_case['district'], 'current'
        elif head is not None:
            district, district_source = head.district, 'amendment'
        else:
            district, district_source = prior_district, ('prior_turn' if prior_district else None)

        category = renewal_case.get('category', prior_category)
        if 'shift_hours' in renewal_case:
            shift_hours, shift_source = renewal_case['shift_hours'], 'current'
        elif prior_shift:
            shift_hours, shift_source = prior_shift, 'prior_turn'
        else:
            shift_hours, shift_source = None, None

        return ConversationContext(district, district_source, category, shift_hours, shift_source,
                                   head.revision if head else 0)
