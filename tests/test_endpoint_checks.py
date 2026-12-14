import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from abnamro_mcp.endpoint_checks import (
    _check_endpoints,
    compare_endpoints,
    probe_app_code_session,
    probe_chrome_session,
)
from abnamro_mcp.models.browser import LoginPhase
from abnamro_mcp.models.common import abn_iban_from_account_number
from abnamro_mcp.models.diagnostics import EndpointObservation, EndpointProbeReport
from abnamro_mcp.models.payments import (
    DirectDebitInstructionsView,
    PaymentScheduleView,
    ScheduledPaymentsView,
)
from abnamro_mcp.models.soft_token import SoftTokenCredentials
from abnamro_mcp.statements import StatementError


def test_endpoint_report_keeps_raw_identifiers_and_responses_out_of_output():
    iban = "NL58ABNA0000000001"
    account_key = "synthetic-private-account-key"

    async def get(endpoint):
        if endpoint.path == "/contracts":
            assert endpoint.version == "v2"
            return 200, json.dumps(
                {"contractList": [{"contract": {"accountNumber": iban, "id": account_key}}]}
            ).encode()
        if endpoint.label == "GET /mutations/{iban}":
            assert endpoint.version == "v3" and endpoint.path.endswith(iban)
            assert endpoint.parameters["includeActions"] == "BASIC"
            return 200, b"<p>Signed out</p>"
        if endpoint.label == "GET /accruedinterests/{accountKey}":
            assert endpoint.path.endswith(account_key)
            return 401, b""
        return 0, b""

    rows = asyncio.run(_check_endpoints(iban, get))
    assert rows[1].outcome == "expected_json"
    assert rows[3].outcome == "unexpected_body"
    assert rows[-1].http_status == 401 and rows[-1].outcome == "http_error"
    output = "\n".join(row.model_dump_json() for row in rows)
    assert iban not in output and account_key not in output


def test_paired_diagnostics_require_the_same_full_account_in_chrome(monkeypatch):
    target_account = "0000000001"
    iban = abn_iban_from_account_number(target_account)
    credentials = SoftTokenCredentials.model_validate({"iban": iban, "card": "018", "pin": "01234"})
    observations = []
    available = {"0123450001": object(), target_account: object()}

    async def signed_in(_page):
        return LoginPhase.SIGNED_IN

    async def noop(*_args, **_kwargs):
        return None

    async def list_accounts(_page):
        return available

    async def new_page():
        return SimpleNamespace(goto=noop, bring_to_front=noop)

    @asynccontextmanager
    async def chrome():
        yield SimpleNamespace(new_page=new_page)

    async def probe_app_code(submitted, *, extended):
        assert submitted == credentials and extended
        return EndpointProbeReport(
            observed_at=datetime.now(UTC),
            extended=extended,
            observations=[
                EndpointObservation(operation="GET /documents", http_status=302, outcome="redirect")
            ],
        )

    async def probe_chrome(_page, account_number, *, extended):
        assert account_number == target_account and extended
        observations.append(account_number)
        return [
            EndpointObservation(operation="GET /documents", http_status=403, outcome="http_error"),
            EndpointObservation(
                operation="Scheduled payments (Chrome Future page)",
                http_status=200,
                outcome="expected_json",
                scheduled_payment_rows=0,
            ),
            EndpointObservation(operation="Direct debits (Chrome overview)", outcome="view_opened"),
            EndpointObservation(
                operation="Recurring payments (Chrome overview)",
                outcome="view_opened",
                payment_schedule_view="future_view_opened",
            ),
        ]

    monkeypatch.setattr("abnamro_mcp.soft_token.prompt_for_app_code", lambda: credentials)
    monkeypatch.setattr(
        "abnamro_mcp.endpoint_checks._authenticated_app_code_report", probe_app_code
    )
    monkeypatch.setattr("abnamro_mcp.endpoint_checks._chrome", chrome)
    monkeypatch.setattr("abnamro_mcp.login._bank_phase", signed_in)
    monkeypatch.setattr("abnamro_mcp.endpoint_checks.open_transactions", noop)
    monkeypatch.setattr("abnamro_mcp.endpoint_checks.bank_accounts", list_accounts)
    monkeypatch.setattr("abnamro_mcp.endpoint_checks.probe_chrome_session", probe_chrome)

    comparison = asyncio.run(compare_endpoints(30, extended=True))
    assert comparison.extended and observations == [target_account]
    (result,) = comparison.operations
    assert result.operation == "GET /documents"
    assert result.app_code.http_status == 302 and result.chrome.http_status == 403
    assert comparison.chrome_future_page is not None
    assert comparison.chrome_future_page.scheduled_payment_rows == 0
    assert comparison.chrome_direct_debits_page is not None
    assert comparison.chrome_direct_debits_page.outcome == "view_opened"
    assert comparison.chrome_recurring_page is not None
    assert comparison.chrome_recurring_page.payment_schedule_view == "future_view_opened"
    report = comparison.model_dump_json()
    assert iban not in report and target_account not in report and "01234" not in report

    del available[target_account]
    with pytest.raises(StatementError, match="did not offer the account"):
        asyncio.run(compare_endpoints(30, extended=True))
    assert observations == [target_account]


def test_extended_probe_distinguishes_unverified_json_and_redirects():
    iban = "NL58ABNA0000000001"

    async def get(endpoint):
        if endpoint.path == "/contracts":
            return 200, b'{"contractList": "wrong container"}'
        if endpoint.path == "/creditcardaccounts":
            return 200, b'{"error": "synthetic private detail"}'
        if endpoint.path == "/signitems":
            return 200, b'{"signItems": [{"description": "synthetic private task"}]}'
        if endpoint.path == "/outputprofiles/v1/session":
            return 302, b"redirect body"
        return 401, b""

    core = asyncio.run(_check_endpoints(iban, get))
    extended = asyncio.run(_check_endpoints(iban, get, extended=True))
    assert len(extended) == len(core) + 12
    assert extended[: len(core)] == core
    outcomes = {row.operation: row.outcome for row in extended}
    assert outcomes["GET /contracts"] == "unexpected_body"
    assert outcomes["GET /accruedinterests/{accountKey}"] == "skipped"
    assert outcomes["GET /creditcardaccounts"] == "json_unverified"
    assert outcomes["GET /signitems"] == "json_unverified"
    assert outcomes["GET /outputprofiles/v1/session"] == "redirect"
    assert outcomes["GET /paymentinstructions/single (future)"] == "http_error"
    assert outcomes["GET /paymentinstructions/single (direct debits)"] == "http_error"
    assert outcomes["GET /mutations/{iban} (text filter)"] == "skipped"
    assert all("private" not in row.model_dump_json() for row in extended)


@pytest.mark.parametrize("transport", ["app-code", "chrome"])
def test_extended_diagnostics_validate_returned_rows_without_disclosing_records(
    transport, monkeypatch
):
    iban = "NL58ABNA0000000001"
    diagnostic_tokens = []

    def row(amount, day):
        return {
            "mutation": {
                "amount": amount,
                "currencyIsoCode": "EUR",
                "counterAccountName": "Synthetic private counterparty",
                "descriptionLines": ["Synthetic private description"],
                "transactionTimestamp": f"202612{day:02d}090000000",
                "bookDate": int(datetime(2026, 12, day, 9, tzinfo=UTC).timestamp() * 1000),
            }
        }

    sample = row(-19.87, 10)
    other = row(28.42, 9)
    sample["mutation"]["balanceAfterMutation"] = "925.71"
    other["mutation"]["balanceAfterMutation"] = {"unrecognized": "private"}

    def get(path, parameters, version):
        if path == "/contracts":
            assert version == "v2"
            return 200, json.dumps(
                {
                    "contractList": [
                        {
                            "contract": {
                                "accountNumber": iban,
                                "balance": {"amount": 927.15, "currencyCode": "EUR"},
                            }
                        }
                    ]
                }
            ).encode()
        if path == "/paymentinstructions/single":
            assert parameters["accountNumber"] == iban
            if parameters["status"] == "INPROGRESS,REJECTED":
                return 405, b""
            assert parameters["status"] in {"INPROGRESS,REJECTED,SCHEDULED", "REJECTED,SCHEDULED"}
            return 200, json.dumps(
                {
                    "singlePaymentInstructionList": {
                        "singlePaymentInstructions": [
                            {
                                "singlePaymentInstruction": {
                                    "status": status,
                                    "accountNumber": iban,
                                    "paymentInstructionTransactionPart": {
                                        "executionDate": 1800000000000,
                                        "remittanceInfo": "Synthetic private payment",
                                        "amount": 343.76,
                                        "currencyIsoCode": "EUR",
                                    },
                                }
                            }
                            for status in ("REJECTED", "SCHEDULED")
                        ]
                    }
                }
            ).encode()
        if path != f"/mutations/{iban}":
            return 401, b""
        assert version == "v3"
        assert parameters["accountNumber"] == iban
        assert parameters["includeActions"] == "BASIC"
        rows = [sample, other]
        if "searchText" in parameters:
            assert parameters["pageSize"] == "20"
            diagnostic_tokens.append(parameters["searchText"])
            rows = []
        if "amountFrom" in parameters:
            assert parameters["amountFrom"] == parameters["amountTo"] == "19.87"
            assert (
                parameters["cdIndicatorAmountFrom"] == parameters["cdIndicatorAmountTo"] == "DEBIT"
            )
            rows = [other]
        if "bookDateFrom" in parameters:
            assert parameters["bookDateFrom"] == parameters["bookDateTo"] == "2026-12-10"
            rows = []
        return 200, json.dumps(
            {"mutationsList": {"clearCacheIndicator": False, "mutations": rows}}
        ).encode()

    if transport == "app-code":

        def exchange(path, *, parameters, version, follow_redirects):
            assert not follow_redirects
            return get(path, parameters, version)

        report = probe_app_code_session(SimpleNamespace(_exchange=exchange), iban, extended=True)
        observations = report.observations
    else:
        pytest.importorskip("playwright.async_api")
        future_tab_actions = []
        future_handlers = {}

        async def close():
            future_tab_actions.append("close")

        async def new_page():
            future_tab_actions.append("open")
            return SimpleNamespace(close=close, on=future_handlers.__setitem__)

        async def scheduled(future_page, account_number, before_view):
            assert future_page.close is close and account_number == "0000000001"
            future_tab_actions.append("read")
            payment_route = "https://www.abnamro.nl/paymentinstructions/single"
            baseline_url = payment_route + "?status=REJECTED"
            baseline = SimpleNamespace(url=baseline_url, method="GET", resource_type="xhr")
            before_view()
            future_handlers["response"](
                SimpleNamespace(url=baseline_url, status=200, request=baseline)
            )
            for url, method, resource_type in [
                ("https://example.net/private", "GET", "xhr"),
                (payment_route, "POST", "fetch"),
                (payment_route, "GET", "document"),
                (payment_route + "?status=INPROGRESS%2CREJECTED", "GET", "xhr"),
                (
                    payment_route
                    + f"?accountNumber={iban}&status=SCHEDULED%2CREJECTED%2CINPROGRESS",
                    "GET",
                    "fetch",
                ),
                ("https://www.abnamro.nl/paymentmodels", "GET", "xhr"),
            ]:
                request = SimpleNamespace(url=url, method=method, resource_type=resource_type)
                future_handlers["request"](request)
                future_handlers["response"](SimpleNamespace(url=url, status=200, request=request))
            return ScheduledPaymentsView(
                account_last_four="0001", observed_at=datetime.now(UTC), payments=[]
            )

        async def read_debits(debits_page, account_number, before_view, *, limit):
            assert debits_page.close is close and account_number == "0000000001"
            assert limit == 0
            future_tab_actions.append("read_debits")
            before_view()
            url = f"https://www.abnamro.nl/accounts/{iban}/direct-debits/synthetic-debit-route"
            request = SimpleNamespace(url=url, method="GET", resource_type="xhr")
            future_handlers["request"](request)
            future_handlers["response"](SimpleNamespace(url=url, status=200, request=request))
            return DirectDebitInstructionsView(
                account_last_four="0001",
                observed_at=datetime.now(UTC),
                sections=["rejected", "scheduled_and_settled"],
                response_count=2,
                instructions=[],
            )

        async def open_recurring(schedule_page, account_number, before_view, *, schedule):
            assert schedule_page.close is close and account_number == "0000000001"
            assert schedule == "recurring"
            future_tab_actions.append("open_recurring")
            before_view()
            url = f"https://www.abnamro.nl/accounts/{iban}/standing-orders"
            request = SimpleNamespace(url=url, method="GET", resource_type="xhr")
            future_handlers["request"](request)
            asyncio.get_running_loop().call_later(
                0.01,
                future_handlers["response"],
                SimpleNamespace(url=url, status=200, request=request),
            )
            return PaymentScheduleView(account_last_four="0001", schedule=schedule)

        monkeypatch.setattr("abnamro_mcp.endpoint_checks.scheduled_payments", scheduled)
        monkeypatch.setattr("abnamro_mcp.endpoint_checks.direct_debit_instructions", read_debits)
        monkeypatch.setattr("abnamro_mcp.endpoint_checks.open_payment_schedule", open_recurring)
        monkeypatch.setattr("abnamro_mcp.endpoint_checks._MAX_CHROME_ROUTE_OBSERVATIONS", 2)

        async def request(url, *, params, headers, max_redirects, timeout):
            assert max_redirects == 0 and timeout > 0
            location = urlsplit(url)
            assert location.netloc == "www.abnamro.nl"
            status, body = get(location.path, params, (headers or {}).get("x-aab-serviceversion"))

            async def read_body():
                return body

            async def dispose():
                pass

            return SimpleNamespace(status=status, ok=status == 200, body=read_body, dispose=dispose)

        page = SimpleNamespace(
            request=SimpleNamespace(get=request), context=SimpleNamespace(new_page=new_page)
        )
        observations = asyncio.run(probe_chrome_session(page, "0000000001", extended=True))
        assert future_tab_actions == [
            "open",
            "read",
            "close",
            "open",
            "read_debits",
            "close",
            "open",
            "open_recurring",
            "close",
        ]
        future_page, direct_debits, recurring = observations[-3:]
        assert future_page.operation == "Scheduled payments (Chrome Future page)"
        assert future_page.outcome == "expected_json" and future_page.scheduled_payment_rows == 0
        assert future_page.chrome_routes_truncated is True
        assert future_page.chrome_routes is not None
        assert [row.payment_statuses for row in future_page.chrome_routes] == [
            ("INPROGRESS", "REJECTED"),
            ("INPROGRESS", "REJECTED", "SCHEDULED"),
        ]
        assert direct_debits.operation == "Direct debits (Chrome overview)"
        assert direct_debits.outcome == "expected_json" and direct_debits.http_status == 200
        assert direct_debits.payment_account_checked_rows == 2
        assert direct_debits.direct_debit_sections == ["rejected", "scheduled_and_settled"]
        assert direct_debits.chrome_routes is not None
        assert [row.route for row in direct_debits.chrome_routes] == [
            "/accounts/{segment}/direct-debits/{segment}"
        ]
        assert "synthetic-debit-route" not in direct_debits.model_dump_json()
        assert recurring.operation == "Recurring payments (Chrome overview)"
        assert recurring.payment_schedule_view == "view_opened" and recurring.http_status is None
        assert recurring.chrome_routes is not None
        assert [row.route for row in recurring.chrome_routes] == [
            "/accounts/{segment}/standing-orders"
        ]

    filters = {
        row.operation: row.filter_evidence for row in observations if " filter)" in row.operation
    }
    assert filters == {
        "GET /mutations/{iban} (text filter)": "consistent",
        "GET /mutations/{iban} (exact amount filter)": "returned_outside_filter",
        "GET /mutations/{iban} (booking-date filter)": "missing_baseline_match",
    }
    main = {row.operation: row for row in observations}
    assert main["GET /contracts"].contract_balance_found is True
    assert main["GET /mutations/{iban}"].mutation_balance_rows == 1
    future = main["GET /paymentinstructions/single (future)"]
    assert future.outcome == "expected_json"
    assert future.payment_account_checked_rows == 2 and future.scheduled_payment_rows == 1
    direct_debit_filter = main["GET /paymentinstructions/single (direct debits)"]
    assert direct_debit_filter.outcome == "expected_json"
    assert direct_debit_filter.payment_account_checked_rows == 2
    assert direct_debit_filter.scheduled_payment_rows is None
    output = "\n".join(row.model_dump_json() for row in observations)
    assert diagnostic_tokens and diagnostic_tokens[0] not in output
    assert all(
        value not in output
        for value in (
            iban,
            "Synthetic private",
            "19.87",
            "2026-12-10",
            "925.71",
            "927.15",
            "343.76",
        )
    )


def test_future_payment_probe_rejects_another_accounts_rows():
    iban = abn_iban_from_account_number("0000000001")
    other_iban = abn_iban_from_account_number("1234560001")

    async def get(endpoint):
        if endpoint.label != "GET /paymentinstructions/single (future)":
            return 401, b""
        return 200, json.dumps(
            {
                "singlePaymentInstructionList": {
                    "singlePaymentInstructions": [
                        {
                            "singlePaymentInstruction": {
                                "status": "SCHEDULED",
                                "accountNumber": other_iban,
                                "paymentInstructionTransactionPart": {
                                    "executionDate": 1800000000000,
                                    "amount": 1,
                                    "currencyIsoCode": "EUR",
                                },
                            }
                        }
                    ]
                }
            }
        ).encode()

    rows = asyncio.run(_check_endpoints(iban, get, extended=True))
    (future,) = [row for row in rows if row.operation == "GET /paymentinstructions/single (future)"]
    assert future.http_status == 200 and future.outcome == "unexpected_body"
    assert future.payment_account_checked_rows is None and future.scheduled_payment_rows is None
    assert other_iban not in future.model_dump_json()
