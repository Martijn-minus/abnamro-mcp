"""Read recent transactions using the authenticated Chrome request context."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from .models.browser import LiveTransactions
from .models.common import abn_iban_from_account_number
from .models.mutations import MAX_LIVE_TRANSACTION_PAGES, BankAmountSearch
from .mutations import MutationPages
from .statements import StatementError

if TYPE_CHECKING:
    from playwright.async_api import Page

MAX_LIVE_TRANSACTION_ROWS = 150


async def read_live_transactions(
    page: "Page",
    account_number: str,
    pages: int,
    *,
    bank_amount_search: BankAmountSearch | None = None,
) -> LiveTransactions:
    if not 1 <= pages <= MAX_LIVE_TRANSACTION_PAGES:
        raise StatementError("Choose one to five pages of live transactions.")
    iban = abn_iban_from_account_number(account_number)
    result = MutationPages(iban, bank_amount_search=bank_amount_search)
    for _ in range(pages):
        response = await page.request.get(
            f"https://www.abnamro.nl/mutations/{iban}",
            params=result.request_parameters(include_actions="BASIC"),
            headers={"x-aab-serviceversion": "v3"},
            max_redirects=0,
            timeout=12000,
        )
        try:
            if response.status in {401, 403}:
                raise StatementError(
                    "Chrome could not access transactions. Check your bank sign-in."
                )
            if response.status != 200:
                raise StatementError(
                    "ABN AMRO did not return recent transactions for this account."
                )
            result.add(await response.body())
        finally:
            await response.dispose()
        if len(result.entries) > MAX_LIVE_TRANSACTION_ROWS:
            raise StatementError("Request fewer pages to keep the live transaction response small.")
        if result.cursor is None:
            break
    return LiveTransactions(
        account_last_four=account_number[-4:],
        observed_at=datetime.now(UTC),
        **result.result().model_dump(),
    )
