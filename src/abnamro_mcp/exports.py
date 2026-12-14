"""Select an account and CAMT.053 period in the bank's own download page."""

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from .browser import BANK_DOWNLOAD_URL
from .models import ExportRequest
from .origins import bank_host
from .statements import StatementError

if TYPE_CHECKING:
    from playwright.async_api import Page

TRANSACTIONS_URL = BANK_DOWNLOAD_URL + "#/transactions"
DOWNLOAD_BUTTON = re.compile(r"^download(?:en)?\s+.+,", re.IGNORECASE)
DATE_PLACEHOLDER = re.compile(r"^(?:dd-mm-yyyy|dd-mm-jjjj)$", re.IGNORECASE)
DATE_RANGE = re.compile(
    r"^(?:choose date range|kies (?:een )?(?:periode|datumbereik))$", re.IGNORECASE
)
CAMT_FORMAT = re.compile(r"\bCAMT\.053\b", re.IGNORECASE)
FORMAT_CONTROL = re.compile(r"^(?:file type|bestandstype|bestandsformaat)$", re.IGNORECASE)
ACCOUNT_TYPES = {
    "ONDERNEMERSREKENING": "Ondernemersrekening",
    "PRIVEREKENING": "Privérekening",
    "DIRECT SPAREN": "Direct Sparen",
    "BETAALREKENING": "Betaalrekening",
    "SPAARREKENING": "Spaarrekening",
}


@dataclass(frozen=True)
class BankAccount:
    number: str
    name: str
    button_name: str


async def open_transactions(page: "Page") -> None:
    if not _is_transactions_page(page.url):
        await page.goto(TRANSACTIONS_URL, wait_until="domcontentloaded", timeout=15000)
    if not _is_transactions_page(page.url):
        raise StatementError("Open the login card and sign in to ABN AMRO again.")


async def select_camt_format(page: "Page") -> None:
    picker = page.get_by_role("combobox", name=FORMAT_CONTROL).filter(visible=True)
    # ABN AMRO's current web component renders a combobox span and a separate listbox.
    current_picker = page.locator("[role=combobox][aria-haspopup=listbox]").and_(picker)
    native_picker = page.locator("select").filter(
        has=page.locator("option").filter(has_text=CAMT_FORMAT), visible=True
    )
    control = current_picker.or_(native_picker)
    await control.wait_for(state="visible", timeout=8000)
    if await current_picker.count() == 1:
        if not CAMT_FORMAT.search(await current_picker.inner_text(timeout=3000)):
            await current_picker.click(timeout=5000)
            listbox_id = await current_picker.get_attribute("aria-controls", timeout=3000)
            if listbox_id is None or not re.fullmatch(r"[A-Za-z0-9_-]+", listbox_id):
                raise StatementError("ABN AMRO did not identify the file format menu.")
            menu = page.locator(f"#{listbox_id}").and_(page.get_by_role("listbox"))
            option = menu.get_by_role("option", name=CAMT_FORMAT)
            await option.click(timeout=5000)
        if not CAMT_FORMAT.search(await current_picker.inner_text(timeout=3000)):
            raise StatementError("ABN AMRO did not select CAMT.053.")
        return

    options = page.locator("option").filter(has_text=CAMT_FORMAT)
    option = native_picker.locator("option").and_(options)
    index = await option.evaluate("option => option.index", timeout=3000)
    await native_picker.select_option(index=index, timeout=5000)
    if not CAMT_FORMAT.search(
        await native_picker.locator("option:checked").inner_text(timeout=3000)
    ):
        raise StatementError("ABN AMRO did not select CAMT.053.")


def _is_transactions_page(url: str) -> bool:
    if bank_host(url) not in {"abnamro.nl", "www.abnamro.nl"}:
        return False
    location = urlsplit(url)
    return (
        location.path.rstrip("/") == "/my-abnamro/payments/download-overviews"
        and location.fragment == "/transactions"
    )


async def bank_accounts(page: "Page") -> dict[str, BankAccount]:
    buttons = page.get_by_role("button", name=DOWNLOAD_BUTTON).filter(visible=True)
    await buttons.first.wait_for(state="visible", timeout=8000)
    accounts: dict[str, BankAccount] = {}
    ambiguous: set[str] = set()
    for button in await buttons.all():
        if not await button.is_enabled():
            continue
        label = await button.get_attribute("aria-label") or await button.get_attribute("title")
        if not label or not DOWNLOAD_BUTTON.search(label):
            snapshot = await button.aria_snapshot(timeout=1500)
            label = snapshot.removeprefix('- button "').split('"', 1)[0]
        if not DOWNLOAD_BUTTON.search(label):
            continue
        _, _, description = label.partition(" ")
        account_type, _, _ = description.partition(",")
        number = re.sub(r"[\s.]+", "", description.rsplit(",", 1)[-1])
        if not re.fullmatch(r"[0-9]{9,10}", number):
            continue
        number = number.zfill(10)
        if number in accounts:
            ambiguous.add(number)
        accounts[number] = BankAccount(
            number=number,
            name=ACCOUNT_TYPES.get(account_type.strip().upper(), "Rekening"),
            button_name=label,
        )
    return {number: account for number, account in accounts.items() if number not in ambiguous}


async def download_transactions(page: "Page", account: BankAccount, request: ExportRequest) -> Path:
    range_option = page.get_by_role("radio", name=DATE_RANGE).filter(visible=True)
    if await range_option.count() == 1:
        await range_option.check(timeout=5000)
    dates = page.get_by_placeholder(DATE_PLACEHOLDER).filter(visible=True)
    if await dates.count() != 2:
        raise StatementError("ABN AMRO did not show the expected date fields.")
    fields = [dates.nth(0), dates.nth(1)]
    wanted = [request.start_date.strftime("%d-%m-%Y"), request.end_date.strftime("%d-%m-%Y")]
    current_end = await fields[1].input_value(timeout=3000)
    try:
        end_first = request.start_date > datetime.strptime(current_end, "%d-%m-%Y").date()
    except ValueError:
        end_first = False
    for index in (1, 0) if end_first else (0, 1):
        field = fields[index]
        await field.fill(wanted[index], timeout=5000)
        await field.press("Tab", timeout=5000)
    if [await field.input_value(timeout=3000) for field in fields] != wanted:
        raise StatementError("ABN AMRO did not accept the requested date range.")
    if not _is_transactions_page(page.url):
        raise StatementError("Open the login card and sign in to ABN AMRO again.")
    button = page.get_by_role("button", name=account.button_name, exact=True)
    async with page.expect_download(timeout=18000) as event:
        await button.click(timeout=5000)
    download = await event.value
    if bank_host(download.url) is None:
        raise StatementError("The export did not come from ABN AMRO.")
    return Path(await download.path())
