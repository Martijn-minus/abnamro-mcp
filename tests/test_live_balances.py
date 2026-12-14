import asyncio
import json
from decimal import Decimal
from urllib.parse import urlsplit

import pytest

from abnamro_mcp.live_balances import PRODUCTS_URL, _parse_balance_response, read_live_balance
from abnamro_mcp.statements import StatementError

ACCOUNT_NUMBER = "0000001234"
BALANCE_ROUTE = "/my-abnamro/apis/account-balances/v3/"
BANK_BALANCE = {
    "amount": 10.1,
    "spendingBalance": -22.09,
    "sumOfReservations": 32.19,
    "currencyCode": "EUR",
}


def bank_payload(*accounts: str) -> dict:
    contracts = [{"contract": {"contractNumber": "unrelated"}}]
    contracts.extend(
        {"contract": {"accountNumber": f"NL00ABNA{account}", "balance": BANK_BALANCE}}
        for account in accounts
    )
    return {"contractList": contracts}


def test_balance_requires_exact_account_and_keeps_optional_fields():
    for accounts in [("1111111234",), (ACCOUNT_NUMBER, ACCOUNT_NUMBER)]:
        with pytest.raises(StatementError, match="one matching account"):
            _parse_balance_response(json.dumps(bank_payload(*accounts)).encode(), ACCOUNT_NUMBER)

    source = bank_payload(ACCOUNT_NUMBER)
    source["contractList"][1]["contract"]["balance"] = {"amount": 0, "currencyCode": "EUR"}
    balance = _parse_balance_response(json.dumps(source).encode(), ACCOUNT_NUMBER)
    assert (balance.balance, balance.spending_balance, balance.reservations) == (0, None, None)


def test_live_balance_observes_request_from_products_page():
    playwright = pytest.importorskip("playwright.async_api")

    async def run():
        async with playwright.async_playwright() as runtime:
            try:
                browser = await runtime.chromium.launch(channel="chrome", headless=True)
            except playwright.Error as error:
                if "not found" in str(error) or "doesn't exist" in str(error):
                    pytest.skip("Google Chrome is not installed")
                raise
            async with browser:
                page = await browser.new_page()
                requests = []

                async def bank(route):
                    path = urlsplit(route.request.url).path
                    requests.append((route.request.method, path))
                    if path == BALANCE_ROUTE:
                        await route.fulfill(json=bank_payload("1111111234", ACCOUNT_NUMBER))
                    else:
                        await route.fulfill(
                            content_type="text/html",
                            body=f"<h1>Products</h1><script>fetch('{BALANCE_ROUTE}')</script>",
                        )

                await page.route("https://www.abnamro.nl/**", bank)
                first = await read_live_balance(page, ACCOUNT_NUMBER)
                second = await read_live_balance(page, ACCOUNT_NUMBER)
                assert page.url == PRODUCTS_URL
                assert requests.count(("GET", BALANCE_ROUTE)) == 2
                assert first.account_last_four == "1234"
                assert first.balance == Decimal("10.1")
                assert first.spending_balance == Decimal("-22.09")
                assert first.reservations == Decimal("32.19")
                assert first.currency == "EUR"
                assert first.observed_at <= second.observed_at

    asyncio.run(run())
