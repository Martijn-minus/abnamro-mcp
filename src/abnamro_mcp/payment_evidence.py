"""Find evidence for an expected payment in statements and bank transaction views."""

from datetime import UTC, datetime

from .export_receipts import read_export_receipts
from .models.browser import LiveTransactions
from .models.common import FileId
from .models.mutations import MutationFilters
from .models.payments import (
    ArchivedPaymentAdjustment,
    ArchivedPaymentDetail,
    ArchivedPaymentEvidence,
    DirectDebitInstructionsView,
    LivePaymentEvidence,
    PaymentEvidenceRequest,
    PaymentStatusView,
    RecentPaymentEvidence,
    ScheduledPaymentsView,
)
from .models.soft_token import SoftTokenSnapshot
from .models.statements import ArchivedEntry
from .statement_coverage import account_statements, date_coverage, reported_period
from .statements import StatementError, StatementStore
from .transaction_filters import filter_mutations

MAX_CANDIDATES = 20
_UNBOOKED_PAYMENT_STATUSES = frozenset({"INPROGRESS", "PENDING", "REJECTED"})


def archived_payment_evidence(
    store: StatementStore, request: PaymentEvidenceRequest, *, account_number: str | None = None
) -> ArchivedPaymentEvidence:
    result = ArchivedPaymentEvidence()
    term = request.query.casefold() if request.query else None
    reference = request.payment_reference.casefold() if request.payment_reference else None
    signed_amount = (
        request.amount if request.direction == "incoming" else request.amount.copy_negate()
    )
    periods = []
    files_for_account = set()
    for file_id, statement in account_statements(
        store, request.account_last_four, request.file_ids, account_number=account_number
    ):
        summary = statement.summary
        files_for_account.add(file_id)
        result.statement_count += 1
        period = reported_period(summary)
        if period is not None and period[0] <= request.end_date and period[1] >= request.start_date:
            periods.append(period)

        for entry in statement.entries:
            if (
                entry.detail_amount_coverage == "reconciled"
                and entry.status == "BOOK"
                and entry.reversal_indicator is not True
                and entry.booking_date is not None
                and request.start_date <= entry.booking_date <= request.end_date
            ):
                for detail in entry.transaction_details:
                    if (
                        detail.amount == signed_amount
                        and detail.currency == request.currency
                        and not detail.has_return_information
                        and (term is None or detail.matches_query(term))
                        and (reference is None or detail.matches_payment_reference(reference))
                    ):
                        result.booked_detail_candidate_rows += 1
                        if len(result.booked_detail_candidates) < MAX_CANDIDATES:
                            result.booked_detail_candidates.append(
                                ArchivedPaymentDetail(
                                    file_id=file_id,
                                    statement_index=summary.index,
                                    entry_sequence=entry.sequence,
                                    booking_date=entry.booking_date,
                                    batch_amount=entry.amount,
                                    detail=detail,
                                )
                            )
            if entry.amount.copy_abs() != request.amount or entry.currency != request.currency:
                continue
            expected_direction = entry.amount == signed_amount
            marked_return = entry.reversal_indicator is True or entry.has_return_information
            if not expected_direction and not marked_return and reference is None:
                continue
            if reference is not None and not entry.matches_payment_reference(reference):
                continue
            if (
                term is not None
                and (expected_direction or reference is None)
                and not entry.matches_query(term)
            ):
                continue
            if entry.booking_date is None:
                if expected_direction:
                    result.undated_candidate_rows += 1
                continue
            if not request.start_date <= entry.booking_date <= request.end_date:
                continue
            if entry.status != "BOOK":
                if expected_direction:
                    result.other_status_candidate_rows += 1
                continue
            candidate = ArchivedEntry(
                file_id=file_id,
                statement_index=summary.index,
                account_last_four=summary.account_last_four,
                entry=entry,
            )
            if marked_return or not expected_direction:
                result.adjustment_candidate_rows += 1
                if len(result.adjustment_candidates) < MAX_CANDIDATES:
                    result.adjustment_candidates.append(
                        ArchivedPaymentAdjustment(
                            evidence="bank_marked_return"
                            if marked_return
                            else "opposite_direction_exact_reference",
                            source=candidate,
                        )
                    )
            else:
                result.booked_candidate_rows += 1
                if len(result.booked_candidates) < MAX_CANDIDATES:
                    result.booked_candidates.append(candidate)

    for file_id in sorted(files_for_account):
        try:
            receipts = read_export_receipts(store.directory, file_id)
        except (StatementError, OSError):
            result.unreadable_receipt_sources += 1
            continue
        for receipt in receipts:
            if (
                receipt.account_last_four == request.account_last_four
                and receipt.start_date <= request.end_date
                and receipt.end_date >= request.start_date
            ):
                result.overlapping_export_receipts += 1
                if len(result.export_receipts) < MAX_CANDIDATES:
                    result.export_receipts.append(receipt)

    result.overlapping_reported_periods = len(periods)
    result.reported_period_coverage, gaps = date_coverage(
        request.start_date, request.end_date, periods
    )
    result.uncovered_period_count = len(gaps)
    result.uncovered_periods = gaps[:MAX_CANDIDATES]
    return result


def live_payment_evidence(
    request: PaymentEvidenceRequest, view: PaymentStatusView | DirectDebitInstructionsView
) -> LivePaymentEvidence:
    if view.account_last_four != request.account_last_four:
        raise StatementError("The payment status belongs to a different account.")
    payments = view.instructions if isinstance(view, DirectDebitInstructionsView) else view.payments
    term = request.query.casefold() if request.query else None
    candidates = [
        item
        for item in payments
        if item.amount is not None
        and item.amount.copy_abs() == request.amount
        and item.currency == request.currency
        and item.execution_date is not None
        and request.start_date <= item.execution_date <= request.end_date
        and (
            term is None
            or term in item.description.casefold()
            or term in item.counterparty.casefold()
        )
    ]
    return LivePaymentEvidence(
        status="available",
        observed_at=(
            view.observed_at
            if isinstance(view, (ScheduledPaymentsView, DirectDebitInstructionsView))
            else datetime.now(UTC)
        ),
        response_count=(
            view.response_count if isinstance(view, DirectDebitInstructionsView) else len(payments)
        ),
        candidate_count=len(candidates),
        candidates=candidates[:MAX_CANDIDATES],
    )


def recent_mutation_evidence(
    request: PaymentEvidenceRequest,
    view: LiveTransactions | SoftTokenSnapshot,
    *,
    snapshot_id: FileId | None = None,
    expected_account_number: str | None = None,
) -> RecentPaymentEvidence:
    if view.account_last_four != request.account_last_four:
        raise StatementError("The recent transactions belong to a different account.")
    evidence = RecentPaymentEvidence(
        observed_at=view.observed_at if isinstance(view, LiveTransactions) else view.fetched_at,
        pages_read=view.pages_read,
        has_more=view.has_more,
        snapshot_id=snapshot_id,
        bank_amount_search=view.bank_amount_search,
        clear_cache_requested=view.clear_cache_requested,
    )
    if isinstance(view, SoftTokenSnapshot):
        evidence.account_identity = "verified" if view.account_number is not None else "suffix_only"
        if expected_account_number is not None:
            if view.account_number is None:
                evidence.status = "account_unverified"
                return evidence
            if view.account_number != expected_account_number:
                raise StatementError("The app-code snapshot belongs to a different account.")
    if view.bank_amount_search is not None and (
        view.bank_amount_search.amount != request.amount
        or view.bank_amount_search.direction != request.direction
    ):
        evidence.status = "outside_bank_amount_search"
        return evidence
    if request.payment_reference is not None:
        evidence.status = "reference_unavailable"
        return evidence
    filters = MutationFilters(
        start_date=request.start_date,
        end_date=request.end_date,
        date_basis="booking",
        query=request.query,
        direction=request.direction,
        amount=request.amount,
        currency=request.currency,
    )
    candidates, coverage = filter_mutations(view.entries, filters)
    status_candidates, _ = filter_mutations(
        [
            row
            for row in view.entries
            if row.booking_date is None and row.payment_status in _UNBOOKED_PAYMENT_STATUSES
        ],
        filters.model_copy(update={"date_basis": "transaction"}),
    )
    evidence.status = "available"
    evidence.filter_coverage = coverage
    evidence.candidate_count = len(candidates)
    evidence.candidates = candidates[:MAX_CANDIDATES]
    evidence.status_candidate_count_without_booking_date = len(status_candidates)
    evidence.status_candidates_without_booking_date = status_candidates[:MAX_CANDIDATES]
    return evidence
