import asyncio
from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import ValidationError

from abnamro_mcp.endpoint_checks import _check_chrome_page
from abnamro_mcp.login import TASK_LIST_URL, LoginSession, _open_task_list
from abnamro_mcp.models import TransferDraftRequest
from abnamro_mcp.models.browser import LiveTransactions
from abnamro_mcp.models.common import abn_iban_from_account_number
from abnamro_mcp.models.mutations import SoftTokenEntry
from abnamro_mcp.models.payments import (
    DirectDebitInstructionsView,
    OwnAccountTransferDraftRequest,
    PaymentEvidenceRequest,
    PaymentStatusItem,
    PaymentStatusView,
    ScheduledPaymentsView,
)
from abnamro_mcp.payment_status import (
    STATUS_URL,
    direct_debit_instructions,
    open_direct_debits,
    open_payment_schedule,
    pending_and_rejected,
    scheduled_payments,
)
from abnamro_mcp.statements import StatementError, StatementStore
from abnamro_mcp.transfers import (
    TRANSFER_URL,
    fill_own_account_transfer_draft,
    fill_transfer_draft,
    inspect_transfer_form,
)

ACCOUNT_NUMBER = "0000001234"
REQUEST = {
    "account_id": "a" * 32,
    "recipient_name": "Synthetic Supplier",
    "recipient_iban": "NL 58 ABNA 0000 0000 01",
    "amount": "12.34",
    "description": "Synthetic invoice",
}


def test_transfer_draft_rejects_bad_iban():
    with pytest.raises(ValidationError, match="check digits"):
        TransferDraftRequest.model_validate({**REQUEST, "recipient_iban": "NL00ABNA0000000001"})
    with pytest.raises(ValidationError, match="future execution date"):
        TransferDraftRequest.model_validate({**REQUEST, "execution_date": "2020-01-01"})


def test_task_list_opens_read_only_and_rejects_sign_in_redirect():
    playwright = pytest.importorskip("playwright.async_api")

    async def verify():
        async with playwright.async_playwright() as runtime:
            try:
                browser = await runtime.chromium.launch(channel="chrome", headless=True)
            except playwright.Error as error:
                if "not found" in str(error) or "doesn't exist" in str(error):
                    pytest.skip("Google Chrome is not installed")
                raise
            async with browser:
                page = await browser.new_page()
                actions = []

                async def bank(route):
                    actions.append(route.request.method)
                    if route.request.url == TASK_LIST_URL:
                        await route.fulfill(
                            content_type="text/html",
                            body=(
                                "<h1>Takenlijst</h1>"
                                "<button onclick=\"document.body.dataset.sent = 'true'\">"
                                "Geselecteerde taken verzenden</button>"
                            ),
                        )
                    else:
                        await route.fulfill(
                            content_type="text/html", body="<h1>Inloggen Internet Bankieren</h1>"
                        )

                await page.route("https://www.abnamro.nl/**", bank)
                assert (await _open_task_list(page)).status == "view_opened"
                assert actions == ["GET"]
                assert await page.locator("body").get_attribute("data-sent") is None

                await page.goto("about:blank")
                await page.route(
                    TASK_LIST_URL,
                    lambda route: route.fulfill(
                        status=302, headers={"Location": "https://www.abnamro.nl/login"}
                    ),
                )
                with pytest.raises(StatementError, match="redirected away"):
                    await _open_task_list(page)

    asyncio.run(verify())


@pytest.mark.parametrize("native_menu", [True, False])
def test_own_account_transfer_draft_verifies_full_destination(native_menu):
    async def verify():
        from playwright.async_api import async_playwright

        request = OwnAccountTransferDraftRequest(
            source_account_id="a" * 32,
            destination_account_id="b" * 32,
            amount="12.34",
            description="Synthetic savings transfer",
        )
        with pytest.raises(ValidationError, match="different source and destination"):
            OwnAccountTransferDraftRequest.model_validate(
                {**request.model_dump(), "destination_account_id": request.source_account_id}
            )
        if native_menu:
            menu = """
                <select aria-label="To account" id="destination"
                    onchange="document.body.dataset.destination = this.value">
                    <option value="">- Select an account -</option>
                    <option value="other">Another account, NL15 ABNA 1111 1112 34</option>
                    <option value="requested">Requested account, NL38 ABNA 0000 0012 34</option>
                </select>
            """
        else:
            menu = """
                <span role="combobox" id="destination" aria-controls="destination-options"
                    aria-label="To account" aria-expanded="false">- Select an account -</span>
                <ul role="listbox" id="destination-options" hidden>
                    <li role="option" data-key="other">Another account, NL15 ABNA 1111 1112 34</li>
                    <li role="option" data-key="requested">Requested account, NL38 ABNA 0000 0012 34</li>
                </ul>
                <script>
                    const picker = document.getElementById('destination');
                    const options = document.getElementById('destination-options');
                    picker.onclick = () => {
                        picker.setAttribute('aria-expanded', 'true');
                        options.hidden = false;
                    };
                    options.onclick = event => {
                        picker.textContent = event.target.textContent;
                        picker.setAttribute('aria-label', 'To account. ' + picker.textContent);
                        picker.setAttribute('aria-expanded', 'false');
                        options.hidden = true;
                        document.body.dataset.destination = event.target.dataset.key;
                    };
                </script>
            """
        timing = (
            ""
            if native_menu
            else """
                <span role="combobox" id="execution" aria-label="Execution. Immediate"
                    aria-controls="execution-options" aria-expanded="false">Immediate</span>
                <ul role="listbox" id="execution-options" hidden>
                    <li role="option">On a date</li>
                </ul>
                <input type="date" aria-label="Execution date" hidden>
                <script>
                    const execution = document.querySelector('#execution');
                    const executionOptions = document.querySelector('#execution-options');
                    execution.onclick = () => {
                        execution.setAttribute('aria-expanded', 'true');
                        executionOptions.hidden = false;
                    };
                    executionOptions.onclick = event => {
                        execution.textContent = event.target.textContent;
                        execution.setAttribute('aria-label', 'Execution. ' + execution.textContent);
                        execution.setAttribute('aria-expanded', 'false');
                        executionOptions.hidden = true;
                        document.querySelector('input[type=date]').hidden = false;
                    };
                </script>
            """
        )
        body = f"""
            <h1>Credit transfer</h1>
            <span role="combobox" aria-label="From account. NL58 ABNA 0000 0000 01">Source</span>
            {menu}
            {timing}
            <span role="combobox" aria-label="Currency">EUR</span>
            <input type="number" aria-label="Amount" value="0">
            <textarea aria-label="Description"></textarea>
            <button onclick="document.body.dataset.submitted = 'true'">Next</button>
            <button onclick="document.body.dataset.submitted = 'true'">Save and new transfer</button>
        """
        async with (
            async_playwright() as playwright,
            await playwright.chromium.launch(channel="chrome") as browser,
        ):
            page = await browser.new_page()
            await page.route(
                TRANSFER_URL.split("#", 1)[0],
                lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=body),
            )
            await page.goto(TRANSFER_URL)
            inspected = await inspect_transfer_form(page, "0000000001")
            assert (
                inspected.requested_source_selected and inspected.recipient_fields == "own_account"
            )
            assert inspected.draft_state == "blank" and inspected.currency_is_eur is True
            assert inspected.country_is_nl is None
            await page.get_by_label("Description").fill("Existing draft")
            assert (await inspect_transfer_form(page, "0000000001")).draft_state == "has_values"
            assert await page.get_by_label("Description").input_value() == "Existing draft"
            with pytest.raises(StatementError, match="already contains a transfer draft"):
                await fill_own_account_transfer_draft(page, "0000000001", ACCOUNT_NUMBER, request)
            assert await page.locator("body").get_attribute("data-destination") is None
            await page.get_by_label("Description").fill("")
            draft = await fill_own_account_transfer_draft(
                page, "0000000001", ACCOUNT_NUMBER, request
            )
            assert (draft.status, draft.account_last_four, draft.recipient_last_four) == (
                "review_in_chrome",
                "0001",
                "1234",
            )
            assert draft.execution_timing == ("unverified" if native_menu else "immediate")
            assert await page.get_by_label("Amount").input_value() == "12.34"
            assert await page.get_by_label("Description").input_value() == request.description
            assert await page.locator("body").get_attribute("data-destination") == "requested"
            assert await page.locator("body").get_attribute("data-submitted") is None
            await page.reload()
            await page.get_by_label("Amount").evaluate(
                "amount => amount.onblur = () => {"
                "document.querySelector('[aria-label=Currency]').textContent = 'USD';"
                "}"
            )
            with pytest.raises(StatementError, match="Choose EUR in Chrome"):
                await fill_own_account_transfer_draft(page, "0000000001", ACCOUNT_NUMBER, request)
            assert await page.locator("body").get_attribute("data-submitted") is None
            if not native_menu:
                await page.reload()
                execution_date = date.today() + timedelta(days=14)
                scheduled = await fill_own_account_transfer_draft(
                    page,
                    "0000000001",
                    ACCOUNT_NUMBER,
                    request.model_copy(update={"execution_date": execution_date}),
                )
                assert scheduled.execution_timing == "scheduled"
                assert scheduled.execution_date == execution_date
                assert await page.get_by_label("Execution date").input_value() == (
                    execution_date.isoformat()
                )
                assert await page.locator("body").get_attribute("data-submitted") is None

    asyncio.run(verify())


def test_expected_payment_checks_optional_chrome_status_for_outgoing_only(tmp_path):
    async def verify():
        session = LoginSession(StatementStore(tmp_path / "statements"))
        account_id = "a" * 32
        session._account_ids[ACCOUNT_NUMBER] = account_id
        request = PaymentEvidenceRequest(
            account_id=account_id,
            account_last_four="1234",
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 2),
            amount="152.70",
            currency="EUR",
            direction="outgoing",
            query="Demo",
        )

        failed = False
        item = PaymentStatusItem(
            status="rejected",
            counterparty="Demo, BV",
            description="Direct debit",
            date_label="2026-12-01",
            execution_date=date(2026, 12, 1),
            amount="152.70",
            amount_label="€ 152.70",
            currency="EUR",
        )

        async def status(selected):
            assert selected == account_id
            if failed:
                raise StatementError("The bank status could not be read.")
            return PaymentStatusView(
                account_last_four="1234",
                payments=[item, item.model_copy(update={"execution_date": date(2026, 11, 30)})],
            )

        session.payment_status = status
        planned = item.model_copy(update={"status": "scheduled", "description": "Scheduled"})
        planned_reads = []

        async def scheduled(selected):
            assert selected == account_id
            planned_reads.append(selected)
            return ScheduledPaymentsView(
                account_last_four="1234",
                observed_at=datetime.now(UTC),
                payments=[
                    planned,
                    planned.model_copy(update={"execution_date": date(2026, 12, 4)}),
                ],
            )

        session.scheduled_payments = scheduled
        debit_reads = []
        debit_observed_at = datetime.now(UTC)

        async def debit_instructions(selected, limit=None):
            assert selected == account_id and limit is None
            debit_reads.append(selected)
            return DirectDebitInstructionsView(
                account_last_four="1234",
                observed_at=debit_observed_at,
                sections=["rejected"],
                response_count=102,
                instructions=[item.model_copy(update={"currency": "USD"})] * 101 + [item],
            )

        session.direct_debit_instructions = debit_instructions
        result = await session.payment_evidence(request)
        assert result.live.status == "available" and result.live.candidates == [item]
        assert result.live.candidate_count == 1 and result.archive.statement_count == 0
        assert result.scheduled.status == "not_requested" and not planned_reads
        assert result.direct_debits.status == "not_requested" and not debit_reads
        failed = True
        planned_request = request.model_copy(update={"include_scheduled": True})
        result = await session.payment_evidence(planned_request)
        assert result.live.status == "unavailable"
        assert result.scheduled.status == "available" and result.scheduled.candidates == [planned]
        assert result.scheduled.candidate_count == 1 and planned_reads == [account_id]
        debit_request = request.model_copy(update={"include_direct_debits": True})
        result = await session.payment_evidence(debit_request)
        assert result.live.status == "unavailable"
        assert result.direct_debits.status == "available"
        assert result.direct_debits.observed_at == debit_observed_at
        assert result.direct_debits.response_count == 102
        assert result.direct_debits.candidate_count == 1 and result.direct_debits.candidates == [
            item
        ]
        result = await session.payment_evidence(
            planned_request.model_copy(update={"payment_reference": "SYNTHETIC-REF"})
        )
        assert result.live.status == "reference_unavailable"
        assert result.scheduled.status == "reference_unavailable" and planned_reads == [account_id]
        result = await session.payment_evidence(
            debit_request.model_copy(update={"payment_reference": "SYNTHETIC-REF"})
        )
        assert result.direct_debits.status == "reference_unavailable" and debit_reads == [
            account_id
        ]
        result = await session.payment_evidence(
            request.model_copy(update={"direction": "incoming"})
        )
        assert result.live.status == "not_applicable"
        for invalid in ({"direction": "incoming"}, {"account_id": None}):
            with pytest.raises(ValidationError, match="requires an outgoing Chrome account check"):
                PaymentEvidenceRequest.model_validate({**planned_request.model_dump(), **invalid})
            with pytest.raises(ValidationError, match="requires an outgoing Chrome account check"):
                PaymentEvidenceRequest.model_validate({**debit_request.model_dump(), **invalid})
        with pytest.raises(StatementError, match="account does not match"):
            await session.payment_evidence(request.model_copy(update={"account_last_four": "9999"}))

    asyncio.run(verify())


def test_expected_payment_can_read_recent_mutations_even_when_live_status_is_unavailable(
    tmp_path, monkeypatch
):
    async def verify():
        session = LoginSession(StatementStore(tmp_path / "statements"))
        account_id = "a" * 32
        session._account_ids[ACCOUNT_NUMBER] = account_id
        request = PaymentEvidenceRequest.model_validate(
            {
                "account_id": account_id,
                "account_last_four": "1234",
                "start_date": "2026-12-01",
                "end_date": "2026-12-02",
                "direction": "outgoing",
                "amount": "152.70",
                "currency": "EUR",
                "recent_pages": 2,
            }
        )
        booking = SoftTokenEntry.model_validate(
            {
                "transaction_timestamp": "2026-11-30T18:45:00",
                "booking_date": "2026-12-01",
                "amount": "-152.70",
                "currency": "EUR",
                "counterparty": "Synthetic merchant",
                "description_lines": ["Synthetic invoice"],
            }
        )
        pending = booking.model_copy(
            update={
                "transaction_timestamp": datetime(2026, 12, 2, 10),
                "booking_date": None,
                "payment_status": "PENDING",
            }
        )
        older_rejection = booking.model_copy(
            update={"booking_date": None, "payment_status": "REJECTED"}
        )
        queried = []

        async def live_status(_account_id):
            raise StatementError("The bank status could not be read.")

        async def live_transactions(selected, pages):
            assert selected == account_id and pages == 2
            queried.append(selected)
            return LiveTransactions(
                account_last_four="1234",
                observed_at=datetime.now(UTC),
                pages_read=2,
                has_more=True,
                clear_cache_requested=False,
                entries=[
                    booking,
                    booking.model_copy(update={"booking_date": None}),
                    pending,
                    older_rejection,
                ],
            )

        monkeypatch.setattr(session, "payment_status", live_status)
        monkeypatch.setattr(session, "live_transactions", live_transactions)
        result = await session.payment_evidence(request)
        assert result.live.status == "unavailable"
        assert result.recent_mutations.status == "available"
        assert result.recent_mutations.pages_read == 2 and result.recent_mutations.has_more
        assert result.recent_mutations.candidate_count == 1
        assert result.recent_mutations.candidates == [booking]
        assert result.recent_mutations.filter_coverage.matching_rows_without_date == 3
        assert result.recent_mutations.status_candidate_count_without_booking_date == 1
        assert result.recent_mutations.status_candidates_without_booking_date == [pending]

        exact = await session.payment_evidence(
            request.model_copy(update={"payment_reference": "RF-DEMO"})
        )
        assert exact.recent_mutations.status == "reference_unavailable" and queried == [account_id]
        with pytest.raises(ValidationError, match="requires the current Chrome account ID"):
            PaymentEvidenceRequest.model_validate({**request.model_dump(), "account_id": None})

    asyncio.run(verify())


@pytest.mark.parametrize(
    ("schedule", "label", "layout"),
    [
        ("scheduled", "Gepland", "separate"),
        ("recurring", "Periodiek", "separate"),
        ("scheduled", "Toekomst", "selected_tab"),
        ("recurring", "Future", "heading"),
        ("recurring", "Future", "network"),
        ("recurring", "Future", "wrong_account"),
    ],
)
def test_payment_overviews_open_for_the_selected_account(schedule, label, layout):
    playwright = pytest.importorskip("playwright.async_api")
    target_iban = abn_iban_from_account_number(ACCOUNT_NUMBER)
    other_iban = abn_iban_from_account_number("0001001234")
    if layout == "separate":
        schedule_controls = """
            <nav id="schedule-tabs" hidden>
                <button role="tab">Gepland</button>
                <button role="tab">Periodiek</button>
            </nav>
        """
        future_click = """
            event.currentTarget.setAttribute('aria-selected', 'true');
            setTimeout(() => { document.querySelector('#schedule-tabs').hidden = false; }, 500);
        """
        schedule_click = """
            document.querySelector('#schedule-tabs').onclick = event => {
                for (const active of document.querySelectorAll('[aria-selected=true]')) {
                    active.setAttribute('aria-selected', 'false');
                }
                event.target.setAttribute('aria-selected', 'true');
            };
        """
    elif layout == "selected_tab":
        schedule_controls = ""
        future_click = "event.currentTarget.setAttribute('aria-selected', 'true');"
        schedule_click = ""
    elif layout == "heading":
        schedule_controls = '<h1 id="future-heading" hidden>Future</h1>'
        future_click = "document.querySelector('#future-heading').hidden = false;"
        schedule_click = ""
    else:
        schedule_controls = ""
        response_account = target_iban if layout == "network" else other_iban
        future_click = f"""
            window.location.hash = '/future';
            const params = new URLSearchParams({{
                accountNumber: '{response_account}',
                status: 'INPROGRESS,REJECTED,SCHEDULED',
            }});
            fetch('/paymentinstructions/single?' + params);
        """
        schedule_click = ""
    future_label = "Future" if layout in {"heading", "network", "wrong_account"} else "Toekomst"
    debit_label = "Direct debits" if layout == "heading" else "Incasso’s"
    debit_sections = (
        ("Rejected direct debits", "Settled direct debits")
        if layout == "heading"
        else ("Afgekeurde incasso’s", "Geplande en afgeschreven incasso’s")
    )
    body = f"""
        <button role="tab" aria-selected="true">In behandeling en afgekeurd</button>
        <aab-enriched-select data-value="{other_iban}">
            <aab-enriched-select-trigger id="account-selector-trigger" role="combobox"
                aria-controls="accounts" aria-expanded="false">Account</aab-enriched-select-trigger>
            <aab-enriched-select-listbox id="accounts" role="listbox" hidden>
                <aab-enriched-select-option role="option" data-value="{target_iban}">Demo account</aab-enriched-select-option>
            </aab-enriched-select-listbox>
        </aab-enriched-select>
        <button id="future" role="tab" aria-selected="false">{future_label}</button>
        <button id="direct-debits" role="tab" aria-selected="false">{debit_label}</button>
        <section id="debit-sections" hidden><h2>{debit_sections[0]}</h2><h2>{debit_sections[1]}</h2></section>
        {schedule_controls}
        <script>
            const chooser = document.querySelector('aab-enriched-select');
            const trigger = document.querySelector('#account-selector-trigger');
            const accounts = document.querySelector('#accounts');
            trigger.onclick = () => {{ accounts.hidden = false; trigger.setAttribute('aria-expanded', 'true'); }};
            accounts.onclick = event => {{
                chooser.dataset.value = event.target.dataset.value;
                accounts.hidden = true;
            }};
            document.querySelector('#future').onclick = event => {{
                {future_click}
            }};
            document.querySelector('#direct-debits').onclick = event => {{
                document.querySelector('[aria-selected=true]').setAttribute('aria-selected', 'false');
                event.currentTarget.setAttribute('aria-selected', 'true');
                document.querySelector('#debit-sections').hidden = false;
            }};
            {schedule_click}
        </script>
    """

    async def verify():
        async with playwright.async_playwright() as runtime:
            try:
                browser = await runtime.chromium.launch(channel="chrome", headless=True)
            except playwright.Error as error:
                if "not found" in str(error) or "doesn't exist" in str(error):
                    pytest.skip("Google Chrome is not installed")
                raise
            async with browser:
                page = await browser.new_page()
                await page.route(
                    STATUS_URL.split("#", 1)[0],
                    lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=body),
                )
                await page.route("**/paymentinstructions/single?*", lambda route: route.fulfill())
                observations = []
                if layout == "wrong_account":
                    with pytest.raises(
                        StatementError, match="Future overview could not be verified"
                    ):
                        await open_payment_schedule(page, ACCOUNT_NUMBER, schedule=schedule)
                    return
                result = await open_payment_schedule(
                    page,
                    ACCOUNT_NUMBER,
                    lambda: observations.append("observing"),
                    schedule=schedule,
                )
                expected_status = "view_opened" if layout == "separate" else "future_view_opened"
                assert result.status == expected_status and result.schedule == schedule
                assert observations == (["observing"] if layout == "separate" else [])
                assert result.account_last_four == ACCOUNT_NUMBER[-4:]
                if layout == "heading":
                    assert await page.get_by_role("heading", name=label).is_visible()
                elif layout == "network":
                    assert urlsplit(page.url).fragment == "/future"
                    assert not await page.get_by_role("tab", name=label, selected=True).count()
                else:
                    assert await page.get_by_role("tab", name=label, selected=True).is_visible()
                assert (
                    await page.locator("aab-enriched-select").get_attribute("data-value")
                    == target_iban
                )
                await page.reload()
                direct_debits = await open_direct_debits(page, ACCOUNT_NUMBER)
                assert direct_debits.status == "view_opened"
                assert direct_debits.account_last_four == ACCOUNT_NUMBER[-4:]
                assert direct_debits.sections == ["rejected", "scheduled_and_settled"]
                assert await page.get_by_role("tab", name=debit_label, selected=True).is_visible()
                assert (
                    await page.locator("aab-enriched-select").get_attribute("data-value")
                    == target_iban
                )

    asyncio.run(verify())


def test_payment_status_and_transfer_draft_in_browser():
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
                context = await browser.new_context()
                page = await context.new_page()
                response_account_override = None

                async def bank(route):
                    location = urlsplit(route.request.url)
                    if location.path == "/paymentinstructions/single":
                        query = parse_qs(location.query)
                        iban = query["accountNumber"][0]
                        rows = []
                        if query["status"] != ["INPROGRESS"]:
                            records = [("REJECTED", 152.70), ("INPROGRESS", 11)]
                            if query["status"] == ["INPROGRESS,REJECTED,SCHEDULED"]:
                                records.append(("SCHEDULED", 30.25))
                            elif query["status"] == ["REJECTED,SCHEDULED"]:
                                records = [("REJECTED", 152.70), ("SCHEDULED", 30.25)]
                            for status, amount in records:
                                rows.append(
                                    {
                                        "singlePaymentInstruction": {
                                            "status": status,
                                            "accountNumber": response_account_override or iban,
                                            "statusReasonKey": "DEMO"
                                            if status == "REJECTED"
                                            else None,
                                            "paymentInstructionTransactionPart": {
                                                "executionDate": 1796079600000,
                                                "remittanceInfo": "Direct debit",
                                                "counterParties": [
                                                    {
                                                        "name": "Demo, BV"
                                                        if iban.endswith("1234")
                                                        else "Wrong account"
                                                    }
                                                ],
                                                "amount": amount,
                                                "currencyIsoCode": "EUR",
                                            },
                                        }
                                    }
                                )
                        await route.fulfill(
                            json={
                                "singlePaymentInstructionList": {"singlePaymentInstructions": rows}
                            }
                        )
                        return
                    if "/payments/transactions/" in location.path:
                        body = """
                        <button role="tab" aria-selected="true">In progress and rejected</button>
                        <button id="future">Future</button>
                            <button id="direct-debits" role="tab" aria-selected="false">Direct debits</button>
                            <h2 id="rejected-direct-debits" hidden>Rejected direct debits</h2>
                        <aab-enriched-select data-value="NL00ABNA0000001235">
                            <aab-enriched-select-trigger id="account-selector-trigger" role="combobox"
                                aria-controls="accounts" aria-expanded="false" tabindex="0">Account</aab-enriched-select-trigger>
                            <aab-enriched-select-listbox id="accounts" role="listbox" hidden>
                                <aab-enriched-select-option role="option" data-value="NL00ABNA0000001234">Requested demo account</aab-enriched-select-option>
                            </aab-enriched-select-listbox>
                        </aab-enriched-select>
                        <button>Old payment from the first account</button>
                        <script>
                            const chooser = document.querySelector('aab-enriched-select');
                            const trigger = document.querySelector('[role=combobox]');
                            const options = document.getElementById('accounts');
                            function read(accountNumber) {
                                for (const status of ['INPROGRESS', 'INPROGRESS,REJECTED']) {
                                    fetch('/paymentinstructions/single?' + new URLSearchParams({accountNumber, status}));
                                }
                            }
                            trigger.onclick = () => { options.hidden = false; trigger.setAttribute('aria-expanded', 'true'); };
                            options.onclick = event => {
                                chooser.dataset.value = event.target.dataset.value;
                                options.hidden = true;
                                trigger.setAttribute('aria-expanded', 'false');
                                read(chooser.dataset.value);
                            };
                            document.querySelector('#future').onclick = () => {
                                document.body.dataset.activeView = 'future';
                                const parameters = new URLSearchParams({
                                    accountNumber: chooser.dataset.value,
                                    status: 'INPROGRESS,REJECTED,SCHEDULED'
                                });
                                fetch('/paymentinstructions/single?' + parameters);
                            };
                                document.querySelector('#direct-debits').onclick = event => {
                                    document.querySelector('[aria-selected=true]').setAttribute('aria-selected', 'false');
                                    event.currentTarget.setAttribute('aria-selected', 'true');
                                    document.querySelector('#rejected-direct-debits').hidden = false;
                                    const parameters = new URLSearchParams({
                                        accountNumber: chooser.dataset.value,
                                        status: 'REJECTED,SCHEDULED'
                                    });
                                    fetch('/paymentinstructions/single?' + parameters);
                                };
                            read(chooser.dataset.value);
                        </script>
                        """
                    else:
                        body = """
                        <h1>Credit transfer</h1>
                        <div id="account-dropdown">
                            <span role="combobox" tabindex="0" aria-expanded="false"
                                aria-controls="account-dropdown_list"
                                aria-label="From account. N L 1 5 A B N A 1 1 1 1 1 1 1 2 3 4.">Account</span>
                            <ul role="listbox" id="account-dropdown_list" hidden>
                                <li role="option" aria-label="Wrong account, NL15 ABNA 1111 1112 34">Other</li>
                                <li role="option" aria-label="Wrong check digits, NL00 ABNA 0000 0012 34">Invalid</li>
                                <li role="option" aria-label="Requested account, NL38 ABNA 0000 0012 34">Requested</li>
                            </ul>
                        </div>
                        <select aria-label="To account" id="own-destination">
                            <option value="">- Select an account -</option>
                            <option value="own">Synthetic own account</option>
                        </select>
                        <span role="combobox" aria-label="Currency">EUR</span>
                        <select aria-label="Uitvoering" onchange="
                            document.querySelector('input[type=date]').hidden = this.value !== 'future';
                        ">
                            <option value="direct">Direct</option>
                            <option value="future">Op een datum</option>
                            <option value="recurring">Periodieke overboeking</option>
                        </select>
                        <input type="date" aria-label="Uitvoerdatum" hidden>
                        <div id="external-recipient" hidden>
                            <span role="combobox" aria-label="Country">NL</span>
                            <input aria-label="Recipient name">
                            <input aria-label="Account number">
                            <input aria-label="Payment reference">
                        </div>
                        <input type="number" aria-label="Amount" value="0">
                        <textarea aria-label="Description"></textarea>
                        <button onclick="document.body.dataset.submitted = 'true'">Next</button>
                        <button onclick="document.body.dataset.submitted = 'true'">
                            Save and new transfer
                        </button>
                        <script>
                            const trigger = document.querySelector('#account-dropdown [role=combobox]');
                            const list = document.getElementById('account-dropdown_list');
                            trigger.onclick = () => { list.hidden = false; trigger.setAttribute('aria-expanded', 'true'); };
                            list.onclick = event => {
                                document.body.dataset.source = event.target.textContent;
                                trigger.setAttribute('aria-label', 'From account. ' + event.target.getAttribute('aria-label'));
                                trigger.setAttribute('aria-expanded', 'false');
                                list.hidden = true;
                                document.getElementById('own-destination').hidden = true;
                                document.getElementById('external-recipient').hidden = false;
                            };
                        </script>
                        """
                    await route.fulfill(content_type="text/html; charset=utf-8", body=body)

                await page.context.route("https://www.abnamro.nl/**", bank)
                await page.goto(STATUS_URL)
                status = await pending_and_rejected(page, ACCOUNT_NUMBER)
                assert status.account_last_four == "1234"
                assert [item.status.value for item in status.payments] == ["rejected", "pending"]
                assert status.payments[0].counterparty == "Demo, BV"
                assert status.payments[0].amount_label == "€ 152.70"
                assert status.payments[0].reason_code == "DEMO"
                assert status.payments[0].execution_date.isoformat() == "2026-12-01"
                scheduled = await scheduled_payments(page, ACCOUNT_NUMBER)
                assert scheduled.account_last_four == "1234"
                (future_payment,) = scheduled.payments
                assert future_payment.status.value == "scheduled"
                assert future_payment.amount_label == "€ 30.25"
                assert await page.locator("body").get_attribute("data-active-view") == "future"
                trace = await _check_chrome_page(page, ACCOUNT_NUMBER, "Future", scheduled_payments)
                assert trace.outcome == "expected_json"
                assert trace.chrome_routes is not None
                assert [row.payment_statuses for row in trace.chrome_routes] == [
                    ("INPROGRESS", "REJECTED", "SCHEDULED")
                ]
                debits = await direct_debit_instructions(page, ACCOUNT_NUMBER, limit=1)
                assert debits.account_last_four == "1234" and debits.response_count == 2
                assert debits.sections == ["rejected"]
                assert [item.status.value for item in debits.instructions] == ["rejected"]
                await page.reload()
                response_account_override = "NL00ABNA0000001235"
                with pytest.raises(StatementError, match="different account"):
                    await pending_and_rejected(page, ACCOUNT_NUMBER)
                with pytest.raises(StatementError, match="different account"):
                    await scheduled_payments(page, ACCOUNT_NUMBER)
                with pytest.raises(StatementError, match="different account"):
                    await direct_debit_instructions(page, ACCOUNT_NUMBER, limit=50)

                request = TransferDraftRequest.model_validate(REQUEST)
                await page.goto(TRANSFER_URL)
                await page.get_by_label("To account").select_option("own")
                with pytest.raises(StatementError, match="already contains a transfer draft"):
                    await fill_transfer_draft(page, ACCOUNT_NUMBER, request)
                assert await page.locator("body").get_attribute("data-source") is None
                assert await page.get_by_label("To account").input_value() == "own"
                await page.get_by_label("To account").select_option("")
                for selection in ("future", "recurring"):
                    await page.get_by_label("Uitvoering").select_option(selection)
                    inspected = await inspect_transfer_form(page, ACCOUNT_NUMBER)
                    assert not inspected.requested_source_selected
                    assert inspected.recipient_fields == "own_account"
                    assert inspected.draft_state == "blank"
                    assert inspected.execution_timing == "requires_review"
                    with pytest.raises(StatementError, match="different execution setting"):
                        await fill_transfer_draft(page, ACCOUNT_NUMBER, request)
                    assert await page.get_by_label("Uitvoering").input_value() == selection
                    assert await page.get_by_label("Amount").input_value() == "0"
                    assert await page.locator("body").get_attribute("data-source") is None
                    if selection == "future":
                        existing_date = date.today() + timedelta(days=7)
                        await page.get_by_label("Uitvoerdatum").fill(existing_date.isoformat())
                        date_request = request.model_copy(
                            update={"execution_date": existing_date + timedelta(days=1)}
                        )
                        with pytest.raises(StatementError, match="different execution setting"):
                            await fill_transfer_draft(page, ACCOUNT_NUMBER, date_request)
                        assert await page.get_by_label("Uitvoerdatum").input_value() == (
                            existing_date.isoformat()
                        )
                await page.get_by_label("Uitvoering").select_option("direct")
                draft = await fill_transfer_draft(page, ACCOUNT_NUMBER, request)
                assert page.url == TRANSFER_URL
                assert draft.status == "review_in_chrome"
                assert draft.execution_timing == "immediate"
                inspected = await inspect_transfer_form(page, ACCOUNT_NUMBER)
                assert (
                    inspected.requested_source_selected and inspected.recipient_fields == "domestic"
                )
                assert inspected.draft_state == "has_values" and inspected.country_is_nl is True
                assert (
                    await page.get_by_label("Account number").input_value()
                    == request.recipient_iban
                )
                assert await page.get_by_label("Amount").input_value() == "12.34"
                assert await page.locator("body").get_attribute("data-source") == "Requested"
                assert await page.locator("body").get_attribute("data-submitted") is None
                with pytest.raises(StatementError, match="already contains a transfer draft"):
                    await fill_transfer_draft(page, "1111111234", request)
                assert await page.locator("body").get_attribute("data-source") == "Requested"
                await page.reload()
                await page.get_by_label("Amount").evaluate(
                    "amount => amount.onblur = () => {"
                    "document.querySelector('[aria-label=Country]').textContent = 'BE';"
                    "}"
                )
                with pytest.raises(
                    StatementError, match="Choose the Netherlands and EUR in Chrome"
                ):
                    await fill_transfer_draft(page, ACCOUNT_NUMBER, request)
                assert await page.locator("body").get_attribute("data-submitted") is None
                await page.reload()
                execution_date = date.today() + timedelta(days=14)
                scheduled_request = TransferDraftRequest.model_validate(
                    {**REQUEST, "execution_date": execution_date}
                )
                scheduled_draft = await fill_transfer_draft(page, ACCOUNT_NUMBER, scheduled_request)
                assert scheduled_draft.execution_timing == "scheduled"
                assert scheduled_draft.execution_date == execution_date
                assert await page.get_by_label("Uitvoerdatum").input_value() == (
                    execution_date.isoformat()
                )
                assert await page.locator("body").get_attribute("data-submitted") is None
                await page.reload()
                await page.get_by_label("Amount").evaluate(
                    "amount => amount.onblur = () => {"
                    "document.querySelector('input[type=date]').value = '';"
                    "}"
                )
                with pytest.raises(StatementError, match="verify the execution date"):
                    await fill_transfer_draft(page, ACCOUNT_NUMBER, scheduled_request)
                assert await page.locator("body").get_attribute("data-submitted") is None

    asyncio.run(run())
