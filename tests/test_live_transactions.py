import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from abnamro_mcp.app_code_client import AppCodeSession
from abnamro_mcp.live_transactions import read_live_transactions
from abnamro_mcp.login import LoginSession
from abnamro_mcp.models.mutations import BankAmountSearch
from abnamro_mcp.server import create_server
from abnamro_mcp.statements import StatementError, StatementStore


def test_qr_session_live_transactions_use_read_only_account_scoped_pagination(
    tmp_path, monkeypatch
):
    requested = []
    disposed = []
    iban = "NL38ABNA0000001234"

    class Response:
        status = 200

        def __init__(self, number):
            self.number = number

        async def body(self):
            return json.dumps(
                {
                    "mutationsList": {
                        "lastMutationKey": "page-two" if self.number == 1 else None,
                        "clearCacheIndicator": self.number == 2,
                        "mutations": [
                            {
                                "mutation": {
                                    "amount": -12.34,
                                    "currencyIsoCode": "EUR",
                                    "counterAccountName": "Synthetic merchant",
                                    "descriptionLines": ["Synthetic invoice"],
                                    "transactionTimestamp": "20260102123045123",
                                    "bookDate": (
                                        int(datetime(2026, 1, 2, 23, tzinfo=UTC).timestamp() * 1000)
                                        if self.number == 1
                                        else "unknown"
                                    ),
                                    "valueDate": 0,
                                    "mutationCode": 247 if self.number == 1 else None,
                                }
                            }
                        ],
                    }
                }
            ).encode()

        async def dispose(self):
            disposed.append(self.number)

    async def get(url, *, params, headers, max_redirects, timeout):
        assert url == f"https://www.abnamro.nl/mutations/{iban}"
        assert headers == {"x-aab-serviceversion": "v3"}
        assert max_redirects == 0 and timeout == 12000
        requested.append(params)
        return Response(len(requested))

    page = SimpleNamespace(request=SimpleNamespace(get=get))
    result = asyncio.run(read_live_transactions(page, "0000001234", 2))
    assert requested == [
        {"accountNumber": iban, "includeActions": "BASIC"},
        {"accountNumber": iban, "includeActions": "BASIC", "lastMutationKey": "page-two"},
    ]
    assert disposed == [1, 2]
    assert result.account_last_four == "1234" and result.pages_read == 2
    assert not result.has_more and result.clear_cache_requested
    assert result.entries[0].amount == Decimal("-12.34")
    assert iban not in result.model_dump_json()

    async def live(_session, account_id, pages, *, bank_amount_search):
        assert account_id == "a" * 32 and pages == 2
        assert bank_amount_search is None
        return result.model_copy(update={"has_more": True})

    monkeypatch.setattr(LoginSession, "live_transactions", live)
    mcp = create_server(StatementStore(tmp_path))
    _, filtered = asyncio.run(
        mcp.call_tool(
            "abnamro_recent_transactions",
            {
                "account_id": "a" * 32,
                "pages": 2,
                "filters": {
                    "date_basis": "booking",
                    "start_date": "2026-01-03",
                    "end_date": "2026-01-03",
                    "query": "synthetic",
                    "direction": "outgoing",
                    "amount": "12.34",
                },
            },
        )
    )
    assert filtered["has_more"] is True
    assert [entry["booking_date"] for entry in filtered["entries"]] == ["2026-01-03"]
    assert filtered["entries"][0]["value_date"] is None
    assert filtered["filter_coverage"] == {
        "scanned_entries": 2,
        "date_basis": "booking",
        "matching_rows_without_date": 1,
    }
    _, coded = asyncio.run(
        mcp.call_tool(
            "abnamro_recent_transactions",
            {
                "account_id": "a" * 32,
                "pages": 2,
                "filters": {"mutation_codes": ["247", "249"]},
            },
        )
    )
    assert coded["has_more"] is True
    assert [entry["mutation_code"] for entry in coded["entries"]] == ["247"]
    assert coded["filter_coverage"]["matching_rows_without_mutation_code"] == 1


@pytest.mark.parametrize("transport", ["qr", "app-code"])
@pytest.mark.parametrize("second_amount", [-12.34, 12.34, -12.35])
def test_bank_amount_search_preserves_filter_on_each_page(transport, second_amount, monkeypatch):
    search = BankAmountSearch(amount=Decimal("12.34"), direction="outgoing")
    iban = "NL38ABNA0000001234"
    requested = []

    def body(parameters):
        requested.append(parameters)
        first = len(requested) == 1
        return json.dumps(
            {
                "mutationsList": {
                    "lastMutationKey": "next" if first else None,
                    "clearCacheIndicator": False,
                    "mutations": [
                        {
                            "mutation": {
                                "amount": -12.34 if first else second_amount,
                                "currencyIsoCode": "EUR",
                                "counterAccountName": "Synthetic account",
                                "descriptionLines": [],
                                "transactionTimestamp": "20261201103000000",
                            }
                        }
                    ],
                }
            }
        ).encode()

    def app_code_request(_self, path, *, parameters, version):
        assert path == f"/mutations/{iban}" and version == "v3"
        return body(parameters)

    async def chrome_request(url, *, params, headers, max_redirects, timeout):
        assert url == f"https://www.abnamro.nl/mutations/{iban}"
        assert headers == {"x-aab-serviceversion": "v3"} and max_redirects == 0 and timeout > 0
        payload = body(params)

        async def read_body():
            return payload

        async def dispose():
            pass

        return SimpleNamespace(status=200, body=read_body, dispose=dispose)

    def read():
        if transport == "app-code":
            monkeypatch.setattr(AppCodeSession, "_request", app_code_request)
            return AppCodeSession().read_transactions(iban, 2, bank_amount_search=search)
        page = SimpleNamespace(request=SimpleNamespace(get=chrome_request))
        return asyncio.run(read_live_transactions(page, "0000001234", 2, bank_amount_search=search))

    if second_amount == -12.34:
        result = read()
        assert result.bank_amount_search == search and not result.has_more
        assert [row.amount for row in result.entries] == [Decimal("-12.34")] * 2
    else:
        with pytest.raises(StatementError, match="outside the exact amount and direction"):
            read()
    expected = {
        "accountNumber": iban,
        "includeActions": "BASIC",
        "pageSize": "20",
        "amountFrom": "12.34",
        "amountTo": "12.34",
        "cdIndicatorAmountFrom": "DEBIT",
        "cdIndicatorAmountTo": "DEBIT",
    }
    assert requested == [expected, {**expected, "lastMutationKey": "next"}]


def test_qr_session_rejects_an_unauthorized_transaction_response_and_disposes_it():
    disposed = []

    async def dispose():
        disposed.append(True)

    async def get(_url, **_kwargs):
        return SimpleNamespace(status=403, dispose=dispose)

    page = SimpleNamespace(request=SimpleNamespace(get=get))
    with pytest.raises(StatementError, match="Check your bank sign-in"):
        asyncio.run(read_live_transactions(page, "0000001234", 1))
    assert disposed == [True]
