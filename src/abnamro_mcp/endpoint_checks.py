"""Check a fixed set of bookkeeping endpoints without returning bank records."""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from functools import partial
from typing import TYPE_CHECKING
from urllib.error import HTTPError, URLError
from uuid import uuid4

from .app_code_client import AppCodeSession
from .bank_contracts import parse_account_balance
from .browser import BANK_DOWNLOAD_URL, _chrome
from .exports import bank_accounts, open_transactions
from .har import RouteSignature, route_signature, summarize_route_signatures
from .models import PaymentStatus
from .models.browser import LoginPhase
from .models.common import abn_iban_from_account_number
from .models.diagnostics import (
    EndpointComparison,
    EndpointComparisonReport,
    EndpointObservation,
    EndpointProbeReport,
)
from .models.mutations import SoftTokenEntry
from .models.payments import DirectDebitInstructionsView, PaymentScheduleView, ScheduledPaymentsView
from .models.soft_token import SoftTokenCredentials
from .mutations import MutationPages, bank_amount_parameters
from .origins import bank_host
from .payment_status import (
    DIRECT_DEBIT_INSTRUCTION_STATUSES,
    FUTURE_PAYMENT_STATUSES,
    direct_debit_instructions,
    open_payment_schedule,
    parse_payment_rows,
    scheduled_payments,
)
from .statements import MAX_FILE_BYTES, StatementError

_BANK = "https://www.abnamro.nl"
_CHROME_FUTURE_PAGE = "Scheduled payments (Chrome Future page)"
_CHROME_DIRECT_DEBITS_PAGE = "Direct debits (Chrome overview)"
_CHROME_RECURRING_PAGE = "Recurring payments (Chrome overview)"
_MAX_CHROME_ROUTE_OBSERVATIONS = 100

if TYPE_CHECKING:
    from playwright.async_api import Page, Request, Response


@dataclass(frozen=True)
class _Endpoint:
    label: str
    path: str
    key: str | None = None
    version: str | None = None
    parameters: dict[str, str] | None = None
    expected_type: type[dict] | type[list] = dict


_ADDITIONAL_WIKI_ROUTES = (
    _Endpoint("GET /creditcardaccounts", "/creditcardaccounts"),
    _Endpoint("GET /mul/accounts/v1", "/mul/accounts/v1"),
    _Endpoint("GET /outputprofiles/v1/session", "/outputprofiles/v1/session"),
    _Endpoint("GET /paymentevent", "/paymentevent"),
    _Endpoint("GET /paymentinstructiontypeoptions", "/paymentinstructiontypeoptions"),
    _Endpoint("GET /savingtargets", "/savingtargets"),
    _Endpoint("GET /signitems", "/signitems"),
)


async def _measure(
    endpoint: _Endpoint, get: Callable[[_Endpoint], Awaitable[tuple[int, bytes]]]
) -> tuple[EndpointObservation, object]:
    status, body = await get(endpoint)
    if not status:
        return EndpointObservation(operation=endpoint.label, outcome="unavailable"), None
    if 300 <= status < 400:
        return EndpointObservation(
            operation=endpoint.label, http_status=status, outcome="redirect"
        ), None
    if not 200 <= status < 300:
        return EndpointObservation(
            operation=endpoint.label, http_status=status, outcome="http_error"
        ), None
    try:
        data = json.loads(body, parse_float=Decimal) if len(body) <= MAX_FILE_BYTES else None
    except (ValueError, RecursionError):
        data = None
    expected = (
        endpoint.key is not None
        and isinstance(data, dict)
        and isinstance(data.get(endpoint.key), endpoint.expected_type)
    )
    outcome = "unexpected_body"
    if expected:
        outcome = "expected_json"
    elif endpoint.key is None and isinstance(data, (dict, list)):
        outcome = "json_unverified"
    return EndpointObservation(
        operation=endpoint.label,
        http_status=status,
        outcome=outcome,
    ), data if expected else None


def _account_contract_key(contracts: object, iban: str) -> str | None:
    rows = contracts.get("contractList") if isinstance(contracts, dict) else None
    if not isinstance(rows, list):
        return None
    keys = set()
    for row in rows:
        contract = row.get("contract") if isinstance(row, dict) else None
        if not isinstance(contract, dict) or contract.get("accountNumber") != iban:
            continue
        key = contract.get("id")
        if isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", key):
            keys.add(key)
    return keys.pop() if len(keys) == 1 else None


def _mutation_entries(
    data: object, iban: str, observation: EndpointObservation
) -> list[SoftTokenEntry] | None:
    page = MutationPages(iban)
    try:
        page.add_decoded(data)
    except StatementError:
        if observation.outcome == "expected_json":
            observation.outcome = "unexpected_body"
        return None
    observation.mutation_account_checked_rows = page.account_checked_rows
    if page.clear_cache_requested or (not page.entries and page.cursor is not None):
        return None
    return page.entries


async def _check_mutation_filters(
    endpoint: _Endpoint,
    iban: str,
    baseline: list[SoftTokenEntry],
    get: Callable[[_Endpoint], Awaitable[tuple[int, bytes]]],
) -> list[EndpointObservation]:
    token = f"abnamro-mcp-probe-{uuid4().hex}"
    booking_dates = {row.booking_date for row in baseline if row.booking_date is not None}
    booking_day = max(booking_dates, default=None)
    sample_amount = next(
        (row.amount for row in baseline if row.amount and row.currency == "EUR"), None
    )
    cases: list[tuple[str, dict[str, str], Callable[[SoftTokenEntry], bool | None]]] = [
        (
            "text filter",
            {"searchText": token},
            lambda row: any(
                token in value.casefold() for value in (row.counterparty, *row.description_lines)
            ),
        ),
        (
            "exact amount filter",
            bank_amount_parameters(
                abs(sample_amount), "incoming" if sample_amount > 0 else "outgoing"
            )
            if sample_amount is not None
            else {},
            lambda row: row.amount == sample_amount,
        ),
        (
            "booking-date filter",
            {"bookDateFrom": booking_day.isoformat(), "bookDateTo": booking_day.isoformat()}
            if booking_day
            else {},
            lambda row: row.booking_date == booking_day if row.booking_date is not None else None,
        ),
    ]
    observations = []
    for name, parameters, matches in cases:
        operation = f"{endpoint.label} ({name})"
        if not baseline or not parameters:
            observations.append(EndpointObservation(operation=operation, outcome="skipped"))
            continue
        request = replace(
            endpoint,
            label=operation,
            parameters={**(endpoint.parameters or {}), "pageSize": "20", **parameters},
        )
        observation, data = await _measure(request, get)
        if observation.outcome == "expected_json":
            entries = _mutation_entries(data, iban, observation)
            baseline_matches = {matches(row) for row in baseline}
            actual_matches = {matches(row) for row in entries} if entries is not None else set()
            if False in actual_matches:
                observation.filter_evidence = "returned_outside_filter"
            elif entries == [] and True in baseline_matches:
                observation.filter_evidence = "missing_baseline_match"
            elif entries is not None and False in baseline_matches and None not in actual_matches:
                observation.filter_evidence = "consistent"
            elif observation.outcome == "expected_json":
                observation.filter_evidence = "inconclusive"
        observations.append(observation)
    return observations


async def _check_endpoints(
    iban: str, get: Callable[[_Endpoint], Awaitable[tuple[int, bytes]]], *, extended: bool = False
) -> list[EndpointObservation]:
    mutations = _Endpoint(
        "GET /mutations/{iban}",
        f"/mutations/{iban}",
        "mutationsList",
        "v3",
        {"accountNumber": iban, "includeActions": "BASIC"},
    )
    payment_instructions = _Endpoint(
        "GET /paymentinstructions/single",
        "/paymentinstructions/single",
        "singlePaymentInstructionList",
        parameters={"accountNumber": iban, "status": "INPROGRESS,REJECTED"},
    )
    endpoints = (
        _Endpoint("GET /session", "/session", "session"),
        _Endpoint("GET /contracts", "/contracts", "contractList", "v2", expected_type=list),
        _Endpoint(
            "GET /my-abnamro/apis/account-balances/v3/",
            "/my-abnamro/apis/account-balances/v3/",
            "contractList",
            expected_type=list,
        ),
        mutations,
        payment_instructions,
        _Endpoint("GET /paymentmodels", "/paymentmodels", "paymentModelList"),
        _Endpoint("GET /documents", "/documents"),
    )
    report = []
    account_key = None
    baseline = None
    for endpoint in endpoints:
        observation, data = await _measure(endpoint, get)
        report.append(observation)
        if endpoint.path == "/contracts":
            account_key = _account_contract_key(data, iban)
            if observation.outcome == "expected_json":
                try:
                    parse_account_balance(data, iban)
                except StatementError:
                    observation.contract_balance_found = False
                else:
                    observation.contract_balance_found = True
        elif extended and endpoint is mutations:
            baseline = _mutation_entries(data, iban, observation)
            if baseline is not None:
                observation.mutation_balance_rows = sum(
                    row.balance_after_mutation is not None for row in baseline
                )
    interest_label = "GET /accruedinterests/{accountKey}"
    if account_key is None:
        report.append(EndpointObservation(operation=interest_label, outcome="skipped"))
    else:
        observation, _ = await _measure(
            _Endpoint(interest_label, f"/accruedinterests/{account_key}"), get
        )
        report.append(observation)
    if extended:
        for endpoint in _ADDITIONAL_WIKI_ROUTES:
            observation, _ = await _measure(endpoint, get)
            report.append(observation)
        for view_name, statuses in (
            ("future", FUTURE_PAYMENT_STATUSES),
            ("direct debits", DIRECT_DEBIT_INSTRUCTION_STATUSES),
        ):
            payment_view = replace(
                payment_instructions,
                label=f"{payment_instructions.label} ({view_name})",
                parameters={"accountNumber": iban, "status": ",".join(sorted(statuses))},
            )
            observation, data = await _measure(payment_view, get)
            if observation.outcome == "expected_json":
                try:
                    payments = parse_payment_rows(data, iban, statuses)
                except StatementError:
                    observation.outcome = "unexpected_body"
                else:
                    observation.payment_account_checked_rows = len(payments)
                    if view_name == "future":
                        observation.scheduled_payment_rows = sum(
                            payment.status == PaymentStatus.SCHEDULED for payment in payments
                        )
            report.append(observation)
        report.extend(await _check_mutation_filters(mutations, iban, baseline or [], get))
    return report


def probe_app_code_session(
    session: AppCodeSession, iban: str, *, extended: bool
) -> EndpointProbeReport:
    """Use on the blocking app-code worker so its authenticated cookie jar stays local."""

    async def get(endpoint: _Endpoint) -> tuple[int, bytes]:
        try:
            return session._exchange(
                endpoint.path,
                parameters=endpoint.parameters,
                version=endpoint.version,
                follow_redirects=False,
            )
        except HTTPError as error:
            return error.code, b""
        except (URLError, OSError, StatementError):
            return 0, b""

    observations = asyncio.run(_check_endpoints(iban, get, extended=extended))
    return EndpointProbeReport(
        observed_at=datetime.now(UTC), extended=extended, observations=observations
    )


async def _authenticated_app_code_report(
    credentials: SoftTokenCredentials, *, extended: bool
) -> EndpointProbeReport:
    session = AppCodeSession()
    await asyncio.to_thread(session.sign_in, credentials)
    return await asyncio.to_thread(
        probe_app_code_session, session, credentials.iban, extended=extended
    )


async def check_app_code(*, extended: bool = False) -> list[EndpointObservation]:
    from .soft_token import prompt_for_app_code

    report = await _authenticated_app_code_report(prompt_for_app_code(), extended=extended)
    return report.observations


async def _check_chrome_page(
    page: "Page",
    account_number: str,
    operation: str,
    check: Callable[
        ["Page", str, Callable[[], None]],
        Awaitable[ScheduledPaymentsView | DirectDebitInstructionsView | PaymentScheduleView],
    ],
) -> EndpointObservation:
    from playwright.async_api import Error

    signatures: list[RouteSignature] = []
    read_requests: dict[int, Request] = {}
    first_route = asyncio.Event()
    truncated = False

    def observe_request(request: "Request") -> None:
        nonlocal truncated
        if (
            request.method != "GET"
            or request.resource_type not in {"fetch", "xhr"}
            or not bank_host(request.url)
        ):
            return
        if len(read_requests) < _MAX_CHROME_ROUTE_OBSERVATIONS:
            read_requests[id(request)] = request
        else:
            truncated = True

    def observe_response(response: "Response") -> None:
        if id(response.request) not in read_requests:
            return
        signature = route_signature(response.url, "GET", response.status)
        if signature is not None:
            signatures.append(signature)
            first_route.set()

    observation = EndpointObservation(operation=operation, outcome="unavailable")
    try:
        diagnostic_page = await page.context.new_page()
        try:

            def start_observing() -> None:
                diagnostic_page.on("request", observe_request)
                diagnostic_page.on("response", observe_response)

            result = await check(diagnostic_page, account_number, start_observing)
            if isinstance(result, PaymentScheduleView) and result.status == "view_opened":
                try:
                    async with asyncio.timeout(2):
                        await first_route.wait()
                except TimeoutError:
                    pass
        finally:
            await diagnostic_page.close()
    except (Error, StatementError):
        pass
    else:
        if isinstance(result, PaymentScheduleView):
            observation.outcome = "view_opened"
            observation.payment_schedule_view = result.status
        elif isinstance(result, ScheduledPaymentsView):
            observation.http_status = 200
            observation.outcome = "expected_json"
            observation.scheduled_payment_rows = len(result.payments)
        else:
            observation.http_status = 200
            observation.outcome = "expected_json"
            observation.payment_account_checked_rows = result.response_count
            observation.direct_debit_sections = result.sections
    observation.chrome_routes = summarize_route_signatures(signatures)
    observation.chrome_routes_truncated = truncated
    return observation


async def probe_chrome_session(
    page: "Page", account_number: str, *, extended: bool = False
) -> list[EndpointObservation]:
    from playwright.async_api import Error

    async def get(endpoint: _Endpoint) -> tuple[int, bytes]:
        try:
            response = await page.request.get(
                _BANK + endpoint.path,
                headers={"x-aab-serviceversion": endpoint.version} if endpoint.version else None,
                params=endpoint.parameters,
                max_redirects=0,
                timeout=12000,
            )
            try:
                return response.status, await response.body() if response.ok else b""
            finally:
                await response.dispose()
        except Error:
            return 0, b""

    observations = await _check_endpoints(
        abn_iban_from_account_number(account_number), get, extended=extended
    )
    if extended:
        observations.append(
            await _check_chrome_page(page, account_number, _CHROME_FUTURE_PAGE, scheduled_payments)
        )
        observations.append(
            await _check_chrome_page(
                page,
                account_number,
                _CHROME_DIRECT_DEBITS_PAGE,
                partial(direct_debit_instructions, limit=0),
            )
        )
        observations.append(
            await _check_chrome_page(
                page,
                account_number,
                _CHROME_RECURRING_PAGE,
                partial(open_payment_schedule, schedule="recurring"),
            )
        )
    return observations


async def check_chrome(
    account_last_four: str,
    wait_seconds: int,
    *,
    extended: bool = False,
    expected_account_number: str | None = None,
) -> list[EndpointObservation]:
    from .login import _bank_phase

    async with _chrome() as context:
        page = await context.new_page()
        await page.bring_to_front()
        await page.goto(BANK_DOWNLOAD_URL, wait_until="domcontentloaded", timeout=45000)
        try:
            async with asyncio.timeout(wait_seconds):
                while await _bank_phase(page) is not LoginPhase.SIGNED_IN:
                    await asyncio.sleep(0.5)
        except TimeoutError:
            raise StatementError(
                "Chrome did not receive an ABN AMRO sign-in confirmation."
            ) from None
        await open_transactions(page)
        accounts = await bank_accounts(page)
        if expected_account_number is not None:
            if expected_account_number not in accounts:
                raise StatementError("Chrome did not offer the account used for app-code sign-in.")
            return await probe_chrome_session(page, expected_account_number, extended=extended)
        matching = [number for number in accounts if number.endswith(account_last_four)]
        if len(matching) != 1:
            raise StatementError(
                "Choose a suffix that matches exactly one available ABN AMRO account."
            )
        return await probe_chrome_session(page, matching[0], extended=extended)


async def compare_endpoints(wait_seconds: int, *, extended: bool) -> EndpointComparisonReport:
    from .soft_token import prompt_for_app_code

    credentials = prompt_for_app_code()
    account_number = credentials.iban[8:]
    app_code = await _authenticated_app_code_report(credentials, extended=extended)
    del credentials
    chrome = await check_chrome(
        account_number[-4:], wait_seconds, extended=extended, expected_account_number=account_number
    )
    chrome_by_operation = {row.operation: row for row in chrome}
    chrome_future_page = chrome_by_operation.pop(_CHROME_FUTURE_PAGE, None)
    chrome_direct_debits_page = chrome_by_operation.pop(_CHROME_DIRECT_DEBITS_PAGE, None)
    chrome_recurring_page = chrome_by_operation.pop(_CHROME_RECURRING_PAGE, None)
    if chrome_by_operation.keys() != {row.operation for row in app_code.observations}:
        raise StatementError("The two diagnostic runs did not report the same operations.")
    return EndpointComparisonReport(
        extended=extended,
        chrome_observed_at=datetime.now(UTC),
        app_code_observed_at=app_code.observed_at,
        chrome_future_page=chrome_future_page,
        chrome_direct_debits_page=chrome_direct_debits_page,
        chrome_recurring_page=chrome_recurring_page,
        operations=[
            EndpointComparison(
                operation=row.operation, chrome=chrome_by_operation[row.operation], app_code=row
            )
            for row in app_code.observations
        ],
    )
