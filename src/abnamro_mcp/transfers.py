"""Prepare a domestic transfer in Chrome for the account holder to review and authorize."""

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from .models.common import abn_iban_from_account_number
from .models.payments import (
    OwnAccountTransferDraftRequest,
    TransferDraft,
    TransferDraftRequest,
    TransferFormInspection,
)
from .origins import bank_host
from .statements import StatementError

if TYPE_CHECKING:
    from playwright.async_api import Locator, Page

TRANSFER_URL = "https://www.abnamro.nl/my-abnamro/payments/account/#/transfer"
TRANSFER_HEADING = re.compile(r"^(?:credit transfer|overboeken|overboeking)$", re.IGNORECASE)
SOURCE_LABEL = re.compile(r"^(?:from account|van rekening)\b", re.IGNORECASE)
DESTINATION_LABEL = re.compile(r"^(?:to account|naar rekening)\b", re.IGNORECASE)
EMPTY_DESTINATION = re.compile(
    r"^\s*[-–]?\s*(?:select an account|kies (?:een )?rekening|selecteer (?:een )?rekening)\s*[-–]?\s*$",
    re.IGNORECASE,
)
MANUAL_SOURCE = "Select the requested source account in Chrome first."
DESTINATION_UNAVAILABLE = (
    "Chrome could not verify the requested destination in the bank's own-account menu."
)
EXISTING_DRAFT = "Chrome already contains a transfer draft. Review that draft first."
AMOUNT_LABEL = re.compile(r"^(?:amount|bedrag)$", re.IGNORECASE)
DESCRIPTION_LABEL = re.compile(r"^(?:description|omschrijving)$", re.IGNORECASE)
RECIPIENT_LABEL = re.compile(r"^(?:recipient name|naam ontvanger)$", re.IGNORECASE)
IBAN_LABEL = re.compile(r"^(?:account number|rekeningnummer)$", re.IGNORECASE)
REFERENCE_LABEL = re.compile(r"^(?:payment reference|betalingskenmerk)$", re.IGNORECASE)
EXECUTION_LABEL = re.compile(r"^(?:execution|uitvoering)(?:\s*[:.]\s*.+)?$", re.IGNORECASE)
IMMEDIATE_EXECUTION = frozenset({"direct", "immediate", "immediately"})
SCHEDULED_EXECUTION = re.compile(
    r"^(?:on a date|on a specific date|on a chosen date|op een datum|op een specifieke datum)$",
    re.IGNORECASE,
)
EXECUTION_DATE_LABEL = re.compile(
    r"^(?:execution date|transfer date|date|uitvoerdatum|uitvoeringsdatum|datum)$", re.IGNORECASE
)
SCHEDULED_FORM_MESSAGE = "Chrome could not verify the execution date. Review the date in the bank."


def _transfer_page(url: str) -> bool:
    actual = urlsplit(url)
    expected = urlsplit(TRANSFER_URL)
    return (
        bank_host(url) in {"abnamro.nl", "www.abnamro.nl"}
        and actual.path == expected.path
        and actual.fragment == expected.fragment
    )


def _amount(value: str) -> Decimal:
    try:
        return Decimal(value.replace(",", ".") or "0")
    except InvalidOperation:
        raise StatementError("ABN AMRO displayed an unrecognized transfer amount.") from None


def _account_iban_pattern(account_number: str) -> str:
    try:
        iban = abn_iban_from_account_number(account_number)
    except ValueError as error:
        raise StatementError(str(error)) from None
    return r"(?<![A-Z0-9])" + r"\s*".join(iban) + r"(?![A-Z0-9]|\s+\d)"


async def _select_menu_option(
    page: "Page", chooser: "Locator", label: re.Pattern[str], message: str
) -> None:
    if await chooser.count() != 1 or not _transfer_page(page.url):
        raise StatementError(message)
    if await chooser.get_attribute("aria-expanded") != "true":
        await chooser.click(timeout=3000)
    menu_id = await chooser.get_attribute("aria-controls", timeout=3000)
    if not menu_id or not re.fullmatch(r"[A-Za-z0-9_-]+", menu_id):
        raise StatementError(message)
    option = (
        page.locator(f'[id="{menu_id}"]')
        .and_(page.get_by_role("listbox"))
        .get_by_role("option", name=label)
        .filter(visible=True)
    )
    await option.wait_for(state="visible", timeout=3000)
    if not _transfer_page(page.url) or await option.count() != 1:
        raise StatementError(message)
    await option.click(timeout=3000)


async def _ensure_source_account(page: "Page", account_number: str) -> "Locator":
    from playwright.async_api import TimeoutError

    iban_pattern = _account_iban_pattern(account_number)
    selected = _source_account(page, iban_pattern)
    if await selected.count() == 1:
        return selected

    chooser = page.locator("#account-dropdown").get_by_role("combobox", name=SOURCE_LABEL)
    if await chooser.count() != 1 or not await chooser.is_visible():
        raise StatementError(MANUAL_SOURCE)
    try:
        await _select_menu_option(
            page, chooser, re.compile(iban_pattern, re.IGNORECASE), MANUAL_SOURCE
        )
        await selected.wait_for(state="visible", timeout=3000)
    except TimeoutError:
        raise StatementError(MANUAL_SOURCE) from None
    return selected


def _source_account(page: "Page", iban_pattern: str) -> "Locator":
    return page.get_by_role(
        "combobox", name=re.compile(SOURCE_LABEL.pattern + r".*?" + iban_pattern, re.IGNORECASE)
    ).filter(visible=True)


async def _require_blank(
    fields: list[tuple["Locator", str]], amount: "Locator", *, allow_missing: bool = False
) -> None:
    if not await _fields_are_blank(
        [field for field, _ in fields], amount, allow_missing=allow_missing
    ):
        raise StatementError(EXISTING_DRAFT)


async def _fields_are_blank(
    fields: list["Locator"], amount: "Locator", *, allow_missing: bool
) -> bool:
    if _amount(await amount.input_value(timeout=3000)) != 0:
        return False
    for field in fields:
        if allow_missing and await field.filter(visible=True).count() == 0:
            continue
        if (await field.input_value(timeout=3000)).strip():
            return False
    return True


async def _require_unselected_destination(page: "Page") -> None:
    if not await _destination_is_empty(page):
        raise StatementError(EXISTING_DRAFT)


async def _destination_is_empty(page: "Page") -> bool:
    picker = page.get_by_role("combobox", name=DESTINATION_LABEL).filter(visible=True)
    if await picker.count() == 0:
        return True
    selection = await picker.evaluate(
        "picker => (picker.selectedOptions?.[0]?.textContent ?? picker.textContent ?? '').trim()",
        timeout=3000,
    )
    return EMPTY_DESTINATION.fullmatch(selection) is not None


async def _require_currency(page: "Page", *, domestic_recipient: bool) -> None:
    selections = [(r"currency|valuta", "EUR")]
    if domestic_recipient:
        selections.append((r"country|land", "NL"))
    for label, expected in selections:
        picker = page.get_by_role("combobox", name=re.compile(f"^(?:{label})$", re.IGNORECASE))
        selection = await picker.evaluate(
            "picker => (picker.selectedOptions?.[0]?.textContent ?? picker.textContent).trim()",
            timeout=3000,
        )
        if selection != expected:
            raise StatementError(
                "Choose the Netherlands and EUR in Chrome for this transfer draft."
                if domestic_recipient
                else "Choose EUR in Chrome for this own-account transfer draft."
            )


async def _open_transfer_form(page: "Page") -> None:
    if not _transfer_page(page.url):
        await page.goto(TRANSFER_URL, wait_until="domcontentloaded", timeout=15000)
    await page.get_by_role("heading", name=TRANSFER_HEADING).wait_for(state="visible", timeout=8000)
    if not _transfer_page(page.url):
        raise StatementError("Open the login card and sign in to ABN AMRO again.")


def _execution_picker(page: "Page") -> "Locator":
    return page.get_by_role("combobox", name=EXECUTION_LABEL).filter(visible=True)


async def _execution_selection(page: "Page") -> str | None:
    picker = _execution_picker(page)
    count = await picker.count()
    if count == 0:
        return None
    if count != 1 or not _transfer_page(page.url):
        raise StatementError("Chrome could not identify the transfer's execution setting.")
    return await picker.evaluate(
        "picker => (picker.selectedOptions?.[0]?.textContent ?? picker.innerText ?? '').trim()",
        timeout=3000,
    )


async def _check_execution_timing(page: "Page") -> Literal["immediate", "unverified"]:
    selection = await _execution_selection(page)
    if not selection:
        return "unverified"
    if selection.casefold() not in IMMEDIATE_EXECUTION:
        raise StatementError(
            "Chrome has a different execution setting. Review that setting before preparing the transfer."
        )
    return "immediate"


def _execution_date_input(page: "Page") -> "Locator":
    return (
        page.get_by_label(EXECUTION_DATE_LABEL)
        .and_(page.locator('input[type="date"]'))
        .filter(visible=True)
    )


async def _set_execution_date(page: "Page", execution_date: date) -> None:
    picker = _execution_picker(page)
    await picker.wait_for(state="visible", timeout=3000)
    if not _transfer_page(page.url) or await picker.count() != 1:
        raise StatementError(SCHEDULED_FORM_MESSAGE)
    native = picker.and_(page.locator("select"))
    if await native.count() == 1:
        option = native.get_by_role("option", name=SCHEDULED_EXECUTION)
        if await option.count() != 1:
            raise StatementError(SCHEDULED_FORM_MESSAGE)
        await native.select_option(
            index=await option.evaluate("option => option.index", timeout=3000), timeout=3000
        )
    else:
        await _select_menu_option(page, picker, SCHEDULED_EXECUTION, SCHEDULED_FORM_MESSAGE)
    field = _execution_date_input(page)
    await field.wait_for(state="visible", timeout=4000)
    if not _transfer_page(page.url) or not SCHEDULED_EXECUTION.fullmatch(
        await _execution_selection(page) or ""
    ):
        raise StatementError(SCHEDULED_FORM_MESSAGE)
    await field.fill(execution_date.isoformat(), timeout=3000)
    await field.blur(timeout=3000)
    await _verified_execution_timing(page, execution_date)


async def _verified_execution_timing(
    page: "Page", execution_date: date | None
) -> Literal["immediate", "scheduled", "unverified"]:
    if execution_date is None:
        return await _check_execution_timing(page)
    field = _execution_date_input(page)
    if (
        not _transfer_page(page.url)
        or not SCHEDULED_EXECUTION.fullmatch(await _execution_selection(page) or "")
        or await field.count() != 1
        or await field.input_value(timeout=3000) != execution_date.isoformat()
        or not await field.evaluate("element => element.validity.valid", timeout=3000)
    ):
        raise StatementError(SCHEDULED_FORM_MESSAGE)
    return "scheduled"


async def inspect_transfer_form(page: "Page", account_number: str) -> TransferFormInspection:
    await _open_transfer_form(page)
    recipient = page.get_by_label(RECIPIENT_LABEL).filter(visible=True)
    iban = page.get_by_label(IBAN_LABEL).filter(visible=True)
    destination = page.get_by_role("combobox", name=DESTINATION_LABEL).filter(visible=True)
    control_counts = await recipient.count(), await iban.count(), await destination.count()
    recipient_fields: Literal["domestic", "own_account", "unverified"] = "unverified"
    if control_counts == (1, 1, 0):
        recipient_fields = "domestic"
    elif control_counts == (0, 0, 1):
        recipient_fields = "own_account"

    amount = page.get_by_label(AMOUNT_LABEL).filter(visible=True)
    text_fields = [
        recipient,
        iban,
        page.get_by_label(DESCRIPTION_LABEL).filter(visible=True),
        page.get_by_label(REFERENCE_LABEL).filter(visible=True),
    ]
    draft_state: Literal["blank", "has_values", "unverified"] = "unverified"
    if recipient_fields != "unverified" and await amount.count() == 1:
        try:
            blank = await _fields_are_blank(text_fields, amount, allow_missing=True)
        except StatementError:
            pass
        else:
            draft_state = "blank" if blank and await _destination_is_empty(page) else "has_values"

    async def has_selection(label: str, expected: str) -> bool | None:
        picker = page.get_by_role(
            "combobox", name=re.compile(f"^(?:{label})$", re.IGNORECASE)
        ).filter(visible=True)
        if await picker.count() != 1:
            return None
        value = await picker.evaluate(
            "picker => (picker.selectedOptions?.[0]?.textContent ?? picker.textContent).trim()",
            timeout=3000,
        )
        return value == expected if value else None

    selection = await _execution_selection(page)
    execution_timing: Literal["immediate", "requires_review", "unverified"] = "unverified"
    if selection:
        execution_timing = (
            "immediate" if selection.casefold() in IMMEDIATE_EXECUTION else "requires_review"
        )
    source = _source_account(page, _account_iban_pattern(account_number))
    inspection = TransferFormInspection(
        account_last_four=account_number[-4:],
        requested_source_selected=await source.count() == 1,
        recipient_fields=recipient_fields,
        draft_state=draft_state,
        currency_is_eur=await has_selection("currency|valuta", "EUR"),
        country_is_nl=await has_selection("country|land", "NL"),
        execution_timing=execution_timing,
    )
    if not _transfer_page(page.url):
        raise StatementError("The bank's transfer form changed during inspection.")
    return inspection


async def fill_transfer_draft(
    page: "Page", account_number: str, request: TransferDraftRequest
) -> TransferDraft:
    await _open_transfer_form(page)
    name = page.get_by_label(RECIPIENT_LABEL)
    iban = page.get_by_label(IBAN_LABEL)
    amount = page.get_by_label(AMOUNT_LABEL)
    description = page.get_by_label(DESCRIPTION_LABEL)
    reference = page.get_by_label(REFERENCE_LABEL)
    inputs = [
        (name, request.recipient_name),
        (iban, request.recipient_iban),
        (description, request.description),
        (reference, request.payment_reference),
    ]
    await _require_blank(inputs, amount, allow_missing=True)
    await _require_unselected_destination(page)
    await _check_execution_timing(page)
    account = await _ensure_source_account(page, account_number)
    await _require_currency(page, domestic_recipient=True)
    await _require_blank(inputs, amount)
    await _check_execution_timing(page)
    if request.execution_date is not None:
        await _set_execution_date(page, request.execution_date)

    # Only fill the blank form. The bank's Next and Save controls are owned by the user.
    for field, value in inputs:
        if value:
            await field.fill(value, timeout=4000)
    await amount.fill(format(request.amount, ".2f"), timeout=4000)
    await amount.blur(timeout=3000)

    received_iban = re.sub(r"\s+", "", await iban.input_value(timeout=3000)).upper()
    if (
        not _transfer_page(page.url)
        or await account.count() != 1
        or received_iban != request.recipient_iban
        or _amount(await amount.input_value(timeout=3000)) != request.amount
    ):
        raise StatementError(
            "Chrome could not verify the prepared transfer fields. Review the form."
        )
    for field, value in (
        (name, request.recipient_name),
        (description, request.description),
        (reference, request.payment_reference),
    ):
        if (await field.input_value(timeout=3000)).strip() != value.strip():
            raise StatementError(
                "Chrome could not verify the prepared transfer fields. Review the form."
            )

    await _require_currency(page, domestic_recipient=True)
    return TransferDraft(
        account_last_four=account_number[-4:],
        recipient_last_four=request.recipient_iban[-4:],
        amount=request.amount,
        execution_timing=await _verified_execution_timing(page, request.execution_date),
        execution_date=request.execution_date,
    )


async def _select_own_destination(page: "Page", account_number: str) -> "Locator":
    from playwright.async_api import Error

    picker = page.get_by_role("combobox", name=DESTINATION_LABEL).filter(visible=True)
    iban_pattern = _account_iban_pattern(account_number)
    iban_name = re.compile(iban_pattern, re.IGNORECASE)
    try:
        await picker.wait_for(state="visible", timeout=3000)
        native = picker.and_(page.locator("select"))
        if await native.count() == 1:
            option = native.get_by_role("option", name=iban_name)
            if await option.count() != 1 or not _transfer_page(page.url):
                raise StatementError(DESTINATION_UNAVAILABLE)
            index = await option.evaluate("option => option.index", timeout=3000)
            await native.select_option(index=index, timeout=3000)
            selected = option.and_(page.locator("option:checked"))
        else:
            await _select_menu_option(page, picker, iban_name, DESTINATION_UNAVAILABLE)
            selected = picker.and_(
                page.get_by_role(
                    "combobox",
                    name=re.compile(
                        DESTINATION_LABEL.pattern + r".*?" + iban_pattern, re.IGNORECASE
                    ),
                )
            )
        await selected.wait_for(state="attached", timeout=3000)
    except Error:
        raise StatementError(DESTINATION_UNAVAILABLE) from None
    return selected


async def fill_own_account_transfer_draft(
    page: "Page",
    source_number: str,
    destination_number: str,
    request: OwnAccountTransferDraftRequest,
) -> TransferDraft:
    if source_number == destination_number:
        raise StatementError("Choose different source and destination accounts.")
    await _open_transfer_form(page)
    amount = page.get_by_label(AMOUNT_LABEL)
    description = page.get_by_label(DESCRIPTION_LABEL)
    # A previous domestic draft can be on the same tab.
    inputs = [
        (description, request.description),
        (page.get_by_label(RECIPIENT_LABEL), ""),
        (page.get_by_label(IBAN_LABEL), ""),
        (page.get_by_label(REFERENCE_LABEL), ""),
    ]
    await _require_blank(inputs, amount, allow_missing=True)
    await _require_unselected_destination(page)
    await _check_execution_timing(page)
    source = await _ensure_source_account(page, source_number)
    await _require_currency(page, domestic_recipient=False)
    await _require_blank(inputs, amount, allow_missing=True)
    await _require_unselected_destination(page)
    destination = await _select_own_destination(page, destination_number)
    if not _transfer_page(page.url) or await source.count() != 1:
        raise StatementError(MANUAL_SOURCE)
    await _require_currency(page, domestic_recipient=False)
    await _require_blank(inputs, amount, allow_missing=True)
    await _check_execution_timing(page)
    if request.execution_date is not None:
        await _set_execution_date(page, request.execution_date)

    if request.description:
        await description.fill(request.description, timeout=4000)
    await amount.fill(format(request.amount, ".2f"), timeout=4000)
    await amount.blur(timeout=3000)
    if (
        not _transfer_page(page.url)
        or await source.count() != 1
        or await destination.count() != 1
        or _amount(await amount.input_value(timeout=3000)) != request.amount
        or (await description.input_value(timeout=3000)).strip() != request.description.strip()
    ):
        raise StatementError(
            "Chrome could not verify the prepared transfer fields. Review the form."
        )
    await _require_currency(page, domestic_recipient=False)
    return TransferDraft(
        account_last_four=source_number[-4:],
        recipient_last_four=destination_number[-4:],
        amount=request.amount,
        execution_timing=await _verified_execution_timing(page, request.execution_date),
        execution_date=request.execution_date,
    )
