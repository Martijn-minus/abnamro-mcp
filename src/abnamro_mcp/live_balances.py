"""Read one account's balances from the authenticated Products page response."""

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from .bank_contracts import find_account_balance
from .models.browser import LiveBalance
from .origins import bank_host
from .statements import StatementError

if TYPE_CHECKING:
    from playwright.async_api import Page, Response

PRODUCTS_URL = "https://www.abnamro.nl/my-abnamro/my-overview/overview/index.html#/"
_BALANCE_PATH = "/my-abnamro/apis/account-balances/v3/"


def _products_page(url: str) -> bool:
    return bank_host(url) in {"abnamro.nl", "www.abnamro.nl"} and (
        urlsplit(url).path == urlsplit(PRODUCTS_URL).path
    )


def _is_balance_response(response: "Response") -> bool:
    return (
        response.request.method == "GET"
        and bank_host(response.url) in {"abnamro.nl", "www.abnamro.nl"}
        and urlsplit(response.url).path == _BALANCE_PATH
    )


def _parse_balance_response(body: bytes, account_number: str) -> LiveBalance:
    balance = find_account_balance(body, account_number)
    return LiveBalance(
        account_last_four=account_number[-4:],
        observed_at=datetime.now(UTC),
        currency=balance.currency,
        balance=balance.amount,
        spending_balance=balance.spending_balance,
        reservations=balance.reservations,
    )


async def read_live_balance(page: "Page", account_number: str) -> LiveBalance:
    if not re.fullmatch(r"[0-9]{10}", account_number):
        raise StatementError("Use a verified ABN AMRO account for the Products balance.")
    async with page.expect_response(_is_balance_response, timeout=25000) as event:
        if _products_page(page.url):
            await page.reload(wait_until="domcontentloaded", timeout=15000)
        else:
            await page.goto(PRODUCTS_URL, wait_until="domcontentloaded", timeout=15000)
        if not _products_page(page.url):
            raise StatementError("Open the login card and sign in to ABN AMRO again.")
    response = await event.value
    if response.status != 200 or not _products_page(page.url):
        raise StatementError("ABN AMRO did not return a balance in the active browser session.")
    return _parse_balance_response(await response.body(), account_number)
