"""Read the account-scoped response used by ABN AMRO's payment status page."""

import asyncio
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Literal
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, StringConstraints

from .models import PaymentStatus, PaymentStatusItem, PaymentStatusView
from .models.payments import (
    DirectDebitInstructionsView,
    DirectDebitSection,
    DirectDebitsView,
    PaymentScheduleKind,
    PaymentScheduleView,
    ScheduledPaymentsView,
)
from .origins import bank_host
from .statements import MAX_FILE_BYTES, StatementError

if TYPE_CHECKING:
    from playwright.async_api import Locator, Page, Request, Response

STATUS_URL = "https://www.abnamro.nl/my-abnamro/payments/transactions/#/pending-and-rejected"
STATUS_TAB = re.compile(
    r"^(?:in progress and rejected|in behandeling en afgekeurd)$", re.IGNORECASE
)
_TRANSACTION_PAGE_PATH = urlsplit(STATUS_URL).path
_ACCOUNT_TRIGGER = "aab-enriched-select-trigger#account-selector-trigger[role=combobox]"
_FUTURE_TAB = re.compile(r"^(?:future|toekomst)$", re.IGNORECASE)
_FUTURE_FRAGMENT = "/future"
_DIRECT_DEBITS_TAB = re.compile(r"^(?:direct debits|incasso['’]s)$", re.IGNORECASE)
_DIRECT_DEBIT_SECTIONS: dict[DirectDebitSection, re.Pattern[str]] = {
    "rejected": re.compile(r"^(?:rejected direct debits|afgekeurde incasso['’]s)$", re.IGNORECASE),
    "scheduled_and_settled": re.compile(
        r"^(?:settled direct debits|scheduled and settled direct debits|"
        r"geplande en afgeschreven incasso['’]s)$",
        re.IGNORECASE,
    ),
}
_SCHEDULE_LABELS = {
    "scheduled": re.compile(
        r"^(?:gepland(?:e overboekingen)?|(?:alleen )?ingeplande overboekingen|"
        r"scheduled(?: transfers)?)$",
        re.IGNORECASE,
    ),
    "recurring": re.compile(
        r"^(?:periodiek|(?:alleen )?periodieke overboekingen|recurring(?: transfers)?|"
        r"periodic|standing orders)$",
        re.IGNORECASE,
    ),
}
_TRANSACTION_STATUS_PATH = "/paymentinstructions/single"
_STATUS_FILTERS = frozenset({"INPROGRESS", "REJECTED"})
DIRECT_DEBIT_INSTRUCTION_STATUSES = frozenset({"REJECTED", "SCHEDULED"})
FUTURE_PAYMENT_STATUSES = _STATUS_FILTERS | {"SCHEDULED"}
_PAYMENT_STATUSES = {
    "INPROGRESS": PaymentStatus.PENDING,
    "REJECTED": PaymentStatus.REJECTED,
    "SCHEDULED": PaymentStatus.SCHEDULED,
}


class _Counterparty(BaseModel):
    name: str = ""


class _TransactionPart(BaseModel):
    execution_date_ms: Annotated[int, Field(alias="executionDate", ge=100_000_000_000)]
    description: str | None = Field(default=None, alias="remittanceInfo")
    counterparties: list[_Counterparty] = Field(default_factory=list, alias="counterParties")
    amount: Decimal
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] = Field(
        alias="currencyIsoCode"
    )


class _PaymentInstruction(BaseModel):
    status: Literal["INPROGRESS", "REJECTED", "SCHEDULED"]
    account_number: str = Field(alias="accountNumber")
    reason_code: str | None = Field(default=None, alias="statusReasonKey")
    transaction: _TransactionPart = Field(alias="paymentInstructionTransactionPart")


class _PaymentRow(BaseModel):
    payment: _PaymentInstruction = Field(alias="singlePaymentInstruction")


class _PaymentList(BaseModel):
    rows: list[_PaymentRow] = Field(alias="singlePaymentInstructions")


class _PaymentResponse(BaseModel):
    payments: _PaymentList = Field(alias="singlePaymentInstructionList")


def _transaction_page(url: str) -> bool:
    return (
        bank_host(url) in {"abnamro.nl", "www.abnamro.nl"}
        and urlsplit(url).path == _TRANSACTION_PAGE_PATH
    )


def _status_page(url: str) -> bool:
    return _transaction_page(url) and urlsplit(url).fragment == urlsplit(STATUS_URL).fragment


def _matching_iban(iban: str, account_number: str) -> bool:
    return re.fullmatch(r"NL[0-9]{2}ABNA[0-9]{10}", iban) is not None and iban[8:] == account_number


def _response_account(
    response: "Response", account_number: str, statuses: frozenset[str]
) -> str | None:
    return _request_account(response.url, response.request.method, account_number, statuses)


def _request_account(
    url: str, method: str, account_number: str, statuses: frozenset[str]
) -> str | None:
    if bank_host(url) not in {"abnamro.nl", "www.abnamro.nl"}:
        return None
    location = urlsplit(url)
    if method != "GET" or location.path != _TRANSACTION_STATUS_PATH:
        return None
    query = parse_qs(location.query)
    accounts, requested_statuses = query.get("accountNumber", []), query.get("status", [])
    if len(accounts) != 1 or len(requested_statuses) != 1:
        return None
    if set(requested_statuses[0].split(",")) != statuses or not _matching_iban(
        accounts[0], account_number
    ):
        return None
    return accounts[0]


async def _select_account(page: "Page", account_number: str) -> str:
    from playwright.async_api import TimeoutError

    trigger = page.locator(_ACCOUNT_TRIGGER)
    chooser = _account_chooser(page)
    await chooser.wait_for(state="visible", timeout=8000)
    selected_iban = await chooser.get_attribute("data-value")
    if selected_iban and _matching_iban(selected_iban, account_number):
        return selected_iban

    if await trigger.get_attribute("aria-expanded") != "true":
        await trigger.click(timeout=5000)
    listbox_id = await trigger.get_attribute("aria-controls", timeout=3000)
    if listbox_id is None or not re.fullmatch(r"[A-Za-z0-9_-]+", listbox_id):
        raise StatementError("ABN AMRO did not identify its payment status account list.")
    option = page.locator(f'aab-enriched-select-listbox[id="{listbox_id}"]').locator(
        f'aab-enriched-select-option[role=option][data-value^="NL"][data-value$="ABNA{account_number}"]'
    )
    try:
        await option.wait_for(state="visible", timeout=4000)
    except TimeoutError:
        raise StatementError(
            "The requested account is unavailable on the payment status page."
        ) from None
    iban = await option.get_attribute("data-value")
    if not iban or not _matching_iban(iban, account_number):
        raise StatementError("ABN AMRO did not identify the requested payment account.")
    await option.click(timeout=5000)
    current = chooser.and_(page.locator(f'[data-value="{iban}"]'))
    await current.wait_for(state="visible", timeout=8000)
    return iban


def _account_chooser(page: "Page") -> "Locator":
    return page.locator("aab-enriched-select[data-value^=NL]").filter(
        has=page.locator(_ACCOUNT_TRIGGER)
    )


def _navigation_control(page: "Page", label: re.Pattern[str]) -> "Locator":
    return (
        page.get_by_role("tab", name=label)
        .or_(page.get_by_role("link", name=label))
        .or_(page.get_by_role("button", name=label))
        .filter(visible=True)
    )


def _active_view(page: "Page", label: re.Pattern[str]) -> "Locator":
    return (
        _navigation_control(page, label)
        .and_(page.locator('[aria-selected="true"], [aria-current="page"], [aria-current="true"]'))
        .or_(page.get_by_role("heading", name=label))
        .filter(visible=True)
    )


async def _open_status_account(page: "Page", account_number: str, *, reload: bool = False) -> str:
    if not re.fullmatch(r"[0-9]{10}", account_number):
        raise StatementError("Use a verified ABN AMRO account for payment status.")
    if _status_page(page.url):
        if reload:
            await page.reload(wait_until="domcontentloaded", timeout=15000)
    else:
        await page.goto(STATUS_URL, wait_until="domcontentloaded", timeout=15000)
    await page.get_by_role("tab", name=STATUS_TAB, selected=True).wait_for(
        state="visible", timeout=8000
    )
    if not _status_page(page.url):
        raise StatementError("Open the login card and sign in to ABN AMRO again.")
    return await _select_account(page, account_number)


async def open_payment_schedule(
    page: "Page",
    account_number: str,
    before_view: Callable[[], None] | None = None,
    *,
    schedule: PaymentScheduleKind,
) -> PaymentScheduleView:
    iban = await _open_status_account(page, account_number)
    label = _SCHEDULE_LABELS[schedule]
    shortcut = _navigation_control(page, label)
    if not await shortcut.count() and not await _open_future_for_schedule(
        page, account_number, iban, shortcut
    ):
        return PaymentScheduleView(
            account_last_four=account_number[-4:],
            schedule=schedule,
            status="future_view_opened",
        )
    if before_view is not None:
        before_view()
    await shortcut.click(timeout=5000)
    await _verify_payment_view(page, iban, _active_view(page, label))
    return PaymentScheduleView(account_last_four=account_number[-4:], schedule=schedule)


async def _open_future_for_schedule(
    page: "Page", account_number: str, iban: str, shortcut: "Locator"
) -> bool:
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError

    confirmed_response = asyncio.Event()

    def observe_response(response: "Response") -> None:
        if (
            response.status == 200
            and _response_account(response, account_number, FUTURE_PAYMENT_STATUSES) == iban
        ):
            confirmed_response.set()

    page.on("response", observe_response)
    try:
        await _navigation_control(page, _FUTURE_TAB).click(timeout=5000)
        try:
            await shortcut.first.wait_for(state="visible", timeout=3500)
        except PlaywrightTimeoutError:
            future = _active_view(page, _FUTURE_TAB)
            if await future.first.is_visible():
                await _verify_payment_view(page, iban, future)
            else:
                try:
                    async with asyncio.timeout(2):
                        await confirmed_response.wait()
                except TimeoutError:
                    raise StatementError(
                        "The bank's Future overview could not be verified."
                    ) from None
                await _verify_payment_view(page, iban)
                if urlsplit(page.url).fragment != _FUTURE_FRAGMENT:
                    raise StatementError("The bank's Future overview could not be verified.")
            return False
        return True
    finally:
        page.remove_listener("response", observe_response)


async def open_direct_debits(
    page: "Page", account_number: str, before_view: Callable[[], None] | None = None
) -> DirectDebitsView:
    _, sections = await _open_direct_debits_view(page, account_number, before_view)
    return DirectDebitsView(account_last_four=account_number[-4:], sections=sections)


async def _open_direct_debits_view(
    page: "Page", account_number: str, before_view: Callable[[], None] | None = None
) -> tuple[str, list[DirectDebitSection]]:
    from playwright.async_api import TimeoutError

    iban = await _open_status_account(page, account_number)
    if before_view is not None:
        before_view()
    await _navigation_control(page, _DIRECT_DEBITS_TAB).click(timeout=5000)
    active = _active_view(page, _DIRECT_DEBITS_TAB)
    await _verify_payment_view(page, iban, active)
    sections = {
        section: page.get_by_text(label, exact=True).filter(visible=True)
        for section, label in _DIRECT_DEBIT_SECTIONS.items()
    }
    try:
        await (
            sections["rejected"]
            .or_(sections["scheduled_and_settled"])
            .first.wait_for(state="visible", timeout=4500)
        )
    except TimeoutError:
        pass
    await _verify_payment_view(page, iban, active)
    return iban, [section for section, locator in sections.items() if await locator.count()]


async def direct_debit_instructions(
    page: "Page",
    account_number: str,
    before_view: Callable[[], None] | None = None,
    *,
    limit: int | None,
) -> DirectDebitInstructionsView:
    requests: list[Request] = []
    listening = False

    def observe(request: "Request") -> None:
        if _request_account(
            request.url, request.method, account_number, DIRECT_DEBIT_INSTRUCTION_STATUSES
        ):
            requests.append(request)

    def begin() -> None:
        nonlocal listening
        page.on("request", observe)
        listening = True
        if before_view is not None:
            before_view()

    try:
        async with page.expect_response(
            lambda response: (
                any(response.request is request for request in requests)
                and _response_account(response, account_number, DIRECT_DEBIT_INSTRUCTION_STATUSES)
                is not None
            ),
            timeout=30000,
        ) as event:
            iban, sections = await _open_direct_debits_view(page, account_number, begin)
        response = await event.value
    finally:
        if listening:
            page.remove_listener("request", observe)
    if (
        response.status != 200
        or _response_account(response, account_number, DIRECT_DEBIT_INSTRUCTION_STATUSES) != iban
        or not _transaction_page(page.url)
    ):
        raise StatementError(
            "ABN AMRO did not return direct debit instructions for the selected account."
        )
    instructions = _parse_payment_response(
        await response.body(), iban, DIRECT_DEBIT_INSTRUCTION_STATUSES
    )
    return DirectDebitInstructionsView(
        account_last_four=account_number[-4:],
        observed_at=datetime.now(UTC),
        sections=sections,
        response_count=len(instructions),
        instructions=instructions[:limit],
    )


async def _verify_payment_view(page: "Page", iban: str, active: "Locator | None" = None) -> None:
    verified_account = _account_chooser(page).and_(page.locator(f'[data-value="{iban}"]'))
    await verified_account.wait_for(state="visible", timeout=5000)
    if active is not None:
        await active.first.wait_for(state="visible", timeout=8000)
    if not _transaction_page(page.url):
        raise StatementError("The bank's payment overview could not be verified.")
    if not await verified_account.is_visible():
        raise StatementError("ABN AMRO changed the selected payment account.")


def _parse_payment_response(
    body: bytes, iban: str, statuses: frozenset[str]
) -> list[PaymentStatusItem]:
    if len(body) > MAX_FILE_BYTES:
        raise StatementError("The payment status response exceeded the local size limit.")
    try:
        data = json.loads(body, parse_float=Decimal)
    except (ValueError, RecursionError):
        raise StatementError("The bank returned an unrecognized payment status response.") from None
    return parse_payment_rows(data, iban, statuses)


def parse_payment_rows(
    data: object, iban: str, statuses: frozenset[str]
) -> list[PaymentStatusItem]:
    try:
        response = _PaymentResponse.model_validate(data)
        local_time = ZoneInfo("Europe/Amsterdam")
        results = []
        for row in response.payments.rows:
            payment = row.payment
            if payment.account_number != iban:
                raise StatementError("The bank returned payment status for a different account.")
            if payment.status not in statuses:
                raise StatementError("The bank returned a payment outside the requested statuses.")
            item = payment.transaction
            execution_date = (
                datetime.fromtimestamp(item.execution_date_ms // 1000, tz=UTC)
                .astimezone(local_time)
                .date()
            )
            currency_label = "€" if item.currency == "EUR" else item.currency
            results.append(
                PaymentStatusItem(
                    status=_PAYMENT_STATUSES[payment.status],
                    counterparty=", ".join(
                        party.name for party in item.counterparties if party.name
                    ),
                    description=item.description or "",
                    date_label=execution_date.isoformat(),
                    amount_label=f"{currency_label} {item.amount:.2f}",
                    execution_date=execution_date,
                    amount=item.amount,
                    currency=item.currency,
                    reason_code=payment.reason_code,
                )
            )
        return results
    except StatementError:
        raise
    except (ValueError, OverflowError, OSError):
        raise StatementError("The bank returned an unrecognized payment status response.") from None


async def pending_and_rejected(page: "Page", account_number: str) -> PaymentStatusView:
    # Listen before navigating or selecting an account. The selected tab also requests
    # a pending-only count, which is not the account's combined list.
    async with page.expect_response(
        lambda response: _response_account(response, account_number, _STATUS_FILTERS) is not None,
        timeout=30000,
    ) as event:
        iban = await _open_status_account(page, account_number, reload=True)

    response = await event.value
    if (
        response.status != 200
        or _response_account(response, account_number, _STATUS_FILTERS) != iban
    ):
        raise StatementError("ABN AMRO did not return payment status for the selected account.")
    return PaymentStatusView(
        account_last_four=account_number[-4:],
        payments=_parse_payment_response(await response.body(), iban, _STATUS_FILTERS),
    )


async def scheduled_payments(
    page: "Page", account_number: str, before_view: Callable[[], None] | None = None
) -> ScheduledPaymentsView:
    async with page.expect_response(
        lambda response: (
            _response_account(response, account_number, FUTURE_PAYMENT_STATUSES) is not None
        ),
        timeout=30000,
    ) as event:
        iban = await _open_status_account(page, account_number, reload=True)
        if before_view is not None:
            before_view()
        await _navigation_control(page, _FUTURE_TAB).click(timeout=5000)
    response = await event.value
    if (
        response.status != 200
        or _response_account(response, account_number, FUTURE_PAYMENT_STATUSES) != iban
        or not _transaction_page(page.url)
    ):
        raise StatementError("ABN AMRO did not return scheduled payments for the selected account.")
    payments = _parse_payment_response(await response.body(), iban, FUTURE_PAYMENT_STATUSES)
    return ScheduledPaymentsView(
        account_last_four=account_number[-4:],
        observed_at=datetime.now(UTC),
        payments=[payment for payment in payments if payment.status == PaymentStatus.SCHEDULED],
    )
