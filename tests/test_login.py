import asyncio
from contextlib import asynccontextmanager
from hashlib import sha256
from importlib.resources import files
from shutil import which
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from abnamro_mcp.browser import BANK_DOWNLOAD_URL
from abnamro_mcp.live_balances import PRODUCTS_URL
from abnamro_mcp.login import PDF_DOWNLOAD_URL, LoginSession, _bank_phase
from abnamro_mcp.models import LoginPhase, StatementFile, StatementSummary
from abnamro_mcp.models.browser import LoginStatus, SessionContinuation, SessionExtensionRequest
from abnamro_mcp.models.payments import TransferDraftRequest, TransferFormInspection
from abnamro_mcp.pdf_statements import import_pdf_export, search_pdfs
from abnamro_mcp.server import LOGIN_CARD_URI, create_server
from abnamro_mcp.statements import StatementError, StatementStore
from abnamro_mcp.transfers import TRANSFER_URL


class Page:
    def __init__(self):
        self.url = BANK_DOWNLOAD_URL
        self.title_text = "Log in Internet Banking - ABN AMRO"
        self.navigation_visible = False
        self.context = SimpleNamespace(pages=[self])
        self.focuses = 0
        self.navigations = []

    async def title(self):
        return self.title_text

    def locator(self, _selector):
        return SimpleNamespace(first=SimpleNamespace(is_visible=self.has_navigation))

    async def has_navigation(self):
        return self.navigation_visible

    def get_by_role(self, *_args, **_kwargs):
        return SimpleNamespace(first=SimpleNamespace(is_visible=self.hidden))

    def get_by_text(self, *_args, **_kwargs):
        return SimpleNamespace(first=SimpleNamespace(is_visible=self.hidden))

    async def hidden(self):
        return False

    def is_closed(self):
        return False

    async def bring_to_front(self):
        self.focuses += 1

    async def goto(self, url, **_kwargs):
        self.navigations.append(url)
        self.url = url


async def check_login_card_resource(store):
    server = create_server(store, plugin_entrypoints=True)
    tools = {item.name: item for item in await server.list_tools()}
    assert tools["abnamro_login"].meta["ui"]["resourceUri"] == LOGIN_CARD_URI
    assert tools["abnamro_login"].meta["openai/ui"]["entrypoints"] == [
        {"type": "global"},
        {"type": "thread"},
    ]
    resources = list(await server.read_resource(LOGIN_CARD_URI))
    assert resources[0].mime_type == "text/html;profile=mcp-app"
    assert "Inloggen bij ABN AMRO" in resources[0].content
    assert "abnamro_open_login" in resources[0].content
    assert "abnamro_open_pdf_download" in resources[0].content
    assert "abnamro_open_pdf_download" in tools
    _, status = await server.call_tool("abnamro_login", {})
    assert status == {
        "phase": "closed",
        "last_session_extension_at": None,
        "last_import": None,
        "download_failed": False,
        "last_pdf_import": None,
    }


def test_login_card_resource(tmp_path):
    asyncio.run(check_login_card_resource(StatementStore(tmp_path)))


def test_login_card_separates_sign_in_export_and_sign_out():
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
                requests = []
                phase = "waiting"
                preferences = {}
                app_code_requests = []
                qr_requests = []
                extension_requests = []
                hold_status = False
                status_started = asyncio.Event()
                release_status = asyncio.Event()
                app_html = files("abnamro_mcp").joinpath("login_card.html").read_text()
                app_html = app_html.replace(
                    '<html lang="nl">', '<html lang="nl" data-local-card>', 1
                )

                async def respond(route):
                    nonlocal phase
                    operation = route.request.url.rsplit("/", 1)[-1]
                    requests.append(operation)
                    if operation == "card":
                        await route.fulfill(body=app_html, content_type="text/html")
                    elif operation == "abnamro_list_download_accounts":
                        await route.fulfill(
                            json={
                                "accounts": [
                                    {"account_id": "a" * 32, "name": "Demo", "last_four": "1234"}
                                ]
                            }
                        )
                    elif operation == "abnamro_export_transactions":
                        await route.fulfill(json={"statements": 1, "transactions": 2})
                    elif operation == "abnamro_sign_out":
                        phase = "closed"
                        await route.fulfill(json={"phase": phase, "bank_confirmed": True})
                    elif operation == "abnamro_soft_token_login_status":
                        await route.fulfill(json={"preferences": preferences})
                    elif operation == "abnamro_open_soft_token_login":
                        app_code_requests.append(route.request.post_data_json)
                        await route.fulfill(
                            json={"phase": "waiting", "url": "http://127.0.0.1:38765/app-code"}
                        )
                    elif operation == "abnamro_open_login":
                        qr_requests.append(route.request.post_data_json)
                        phase = "waiting"
                        await route.fulfill(json={"phase": phase})
                    elif operation == "abnamro_set_session_extension":
                        options = route.request.post_data_json
                        extension_requests.append(options)
                        if len(extension_requests) == 1:
                            await route.fulfill(json={"isError": True})
                            return
                        if hold_status and options["enabled"]:
                            status_started.set()
                            await release_status.wait()
                        await route.fulfill(
                            json={
                                "phase": phase,
                                "last_session_extension_at": "2026-12-11T15:00:00Z",
                            }
                        )
                    else:
                        await route.fulfill(json={"phase": phase})

                await page.route("http://127.0.0.1:38765/**", respond)
                await page.goto("http://127.0.0.1:38765/card")
                toggle = page.get_by_role(
                    "checkbox", name="Sessie automatisch verlengen zolang deze kaart open is"
                )
                await toggle.wait_for(state="visible")
                assert not await toggle.is_checked()
                await toggle.check()
                assert not extension_requests
                phase = "signed_in"
                await page.get_by_role("button", name="Verder in Chrome").wait_for()
                await page.get_by_text("Sessiecontrole tijdelijk mislukt.", exact=False).wait_for()
                assert await toggle.is_checked()
                await page.get_by_text("Sessie verlengd via ABN AMRO om", exact=False).wait_for()
                assert (
                    len(extension_requests) == 2 and extension_requests[0] == extension_requests[1]
                )
                assert "abnamro_list_download_accounts" not in requests
                phase = "checking"
                async with page.expect_request(
                    lambda request: request.url.endswith("/abnamro_set_session_extension")
                ):
                    await page.evaluate("""() => {
                        Object.defineProperty(document, 'hidden', { value: true, configurable: true });
                        document.dispatchEvent(new Event('visibilitychange'));
                    }""")
                await page.get_by_text("Status controleren", exact=True).wait_for()
                phase = "signed_in"
                await page.get_by_role("button", name="Verder in Chrome").wait_for()
                async with page.expect_request(
                    lambda request: (
                        request.url.endswith("/abnamro_set_session_extension")
                        and request.post_data_json["enabled"] is False
                    )
                ):
                    await toggle.uncheck()
                continuations_without_opt_in = sum(
                    options["enabled"] for options in extension_requests
                )
                await page.wait_for_timeout(2000)
                assert sum(options["enabled"] for options in extension_requests) == (
                    continuations_without_opt_in
                )
                assert extension_requests[-1] == {
                    "card_id": extension_requests[0]["card_id"],
                    "enabled": False,
                }
                await page.get_by_role("button", name="Mutaties downloaden").click()
                await page.get_by_role("button", name="Download en importeer").click()
                receipt = page.get_by_text("Laatste import:", exact=False)
                await receipt.wait_for()
                sign_out = page.get_by_role("button", name="Uitloggen")
                receipt_box = await receipt.bounding_box()
                sign_out_box = await sign_out.bounding_box()
                assert receipt_box and sign_out_box
                assert sign_out_box["y"] >= receipt_box["y"] + receipt_box["height"]
                hold_status = True
                await page.evaluate("""() => {
                    Object.defineProperty(document, 'hidden', { value: false, configurable: true });
                    document.dispatchEvent(new Event('visibilitychange'));
                }""")
                await toggle.check()
                try:
                    await asyncio.wait_for(status_started.wait(), timeout=5)
                    await sign_out.click()
                    assert await page.get_by_role("button", name="Uitloggen…").is_disabled()
                    assert "abnamro_sign_out" not in requests
                finally:
                    release_status.set()
                await page.get_by_text("Uitgelogd bij ABN AMRO.").wait_for()
                assert requests[-1] == "abnamro_sign_out"
                assert not await toggle.is_checked()
                preferences.update({"enabled": True, "save_transactions": True})
                await page.evaluate("window.dispatchEvent(new Event('focus'))")
                await page.get_by_text(
                    "Bij app-code mag de MCP rekeninggegevens lezen en mutaties lokaal opslaan."
                ).wait_for()
                assert await page.get_by_role("button", name="Inloggen met QR").is_visible()
                await page.get_by_role("button", name="Inloggen met app-code").click()
                await page.get_by_role("link", name="Open het lokale inlogvenster").wait_for()
                await page.get_by_role("button", name="App-code-instellingen").click()
                await page.get_by_role("link", name="Open het lokale inlogvenster").wait_for()
                assert app_code_requests == [
                    {"choose_after_login": True, "use_preferred": True},
                    {"choose_after_login": True, "use_preferred": False},
                ]
                phase = "checking"
                await page.reload()
                await page.get_by_role("button", name="Open bankpagina opnieuw").click()
                await page.get_by_role("button", name="Toon Chrome").wait_for()
                assert qr_requests == [{"retry_checking": True}]

    asyncio.run(verify())


def test_session_extension_stops_without_a_card_heartbeat(tmp_path, monkeypatch):
    async def verify():
        session = LoginSession(StatementStore(tmp_path))
        continuation_checked = asyncio.Event()

        async def status():
            return LoginStatus(phase=LoginPhase.SIGNED_IN)

        async def extend():
            continuation_checked.set()
            return SessionContinuation(phase=LoginPhase.SIGNED_IN)

        monkeypatch.setattr(session, "status", status)
        monkeypatch.setattr(session, "continue_session", extend)
        monkeypatch.setattr("abnamro_mcp.login._SESSION_EXTENSION_LEASE_SECONDS", 0.08)
        monkeypatch.setattr("abnamro_mcp.login._SESSION_EXTENSION_CHECK_SECONDS", 0.01)
        try:
            await session.set_session_extension(
                SessionExtensionRequest(card_id="a" * 32, enabled=True)
            )
            await asyncio.wait_for(continuation_checked.wait(), timeout=1)
            await asyncio.wait_for(session._extension_watch, timeout=1)
            assert not session._extension_leases
        finally:
            await session.close()

    asyncio.run(verify())


def test_live_tool_waits_for_an_authenticated_page_to_settle(tmp_path, monkeypatch):
    session = LoginSession(StatementStore(tmp_path))
    page = Page()
    session._signed_in = True
    states = iter((LoginPhase.CHECKING, LoginPhase.SIGNED_IN))
    monkeypatch.setattr(session, "_page", lambda: page)

    async def status():
        return session._snapshot(next(states))

    monkeypatch.setattr(session, "status", status)
    assert asyncio.run(session._signed_in_page()) is page


def test_a_live_read_leaves_the_prepared_transfer_in_its_own_tab(tmp_path, monkeypatch):
    pytest.importorskip("playwright.async_api")

    async def verify():
        ready = asyncio.Event()
        main = Page()
        main.title_text = "Transactions - ABN AMRO"
        main.navigation_visible = True

        async def new_page():
            tab = Page()
            tab.title_text = main.title_text
            tab.navigation_visible = True
            tab.context = main.context
            main.context.pages.append(tab)

            async def close_tab():
                main.context.pages.remove(tab)

            tab.close = close_tab
            return tab

        main.context.new_page = new_page

        async def open_browser(_store, *, on_page, **_kwargs):
            on_page(main)
            ready.set()
            await asyncio.Future()

        async def fill(page, number, request):
            assert number == "0000001234"
            await page.goto(TRANSFER_URL)
            page.transfer = request
            return page

        async def read(page, number):
            assert number == "0000001234"
            return page

        async def inspect(_page, number):
            assert number == "0000001234"
            return TransferFormInspection(
                account_last_four="1234",
                requested_source_selected=True,
                recipient_fields="domestic",
                draft_state="blank",
                execution_timing="immediate",
            )

        monkeypatch.setattr("abnamro_mcp.login.browse_statements", open_browser)
        monkeypatch.setattr("abnamro_mcp.login.fill_transfer_draft", fill)
        monkeypatch.setattr("abnamro_mcp.login.read_live_balance", read)
        monkeypatch.setattr("abnamro_mcp.login.inspect_transfer_form", inspect)
        session = LoginSession(StatementStore(tmp_path))
        try:
            await session.open()
            await ready.wait()
            account_id = "a" * 32
            session._account_ids["0000001234"] = account_id
            request = TransferDraftRequest(
                account_id=account_id,
                recipient_name="Synthetic recipient",
                recipient_iban="NL58ABNA0000000001",
                amount="12.34",
            )
            draft = await session.prepare_transfer(request)
            assert draft is not main and draft.url == TRANSFER_URL
            inspection = await session.inspect_transfer(account_id)
            assert inspection.draft_state == "blank"
            assert main.context.pages == [main, draft]
            assert await session.live_balance(account_id) is main
            main.context.pages.remove(main)
            replacement = await session.live_balance(account_id)
            assert replacement is not draft and replacement.url == BANK_DOWNLOAD_URL
            assert draft.url == TRANSFER_URL and draft.transfer == request
        finally:
            await session.close()

    asyncio.run(verify())


def test_local_card_uses_one_session_and_limits_browser_access(monkeypatch, tmp_path):
    pytest.importorskip("uvicorn")
    from starlette.testclient import TestClient

    from abnamro_mcp.local_card import create_card
    from abnamro_mcp.models import DownloadAccount, DownloadAccounts, ImportReceipt, LoginStatus

    session = LoginSession(StatementStore(tmp_path))
    account_id = "a" * 32
    calls = []

    async def open_login(*, retry_checking=False):
        calls.append("retry" if retry_checking else "open")
        return LoginStatus(phase=LoginPhase.WAITING)

    async def accounts():
        assert calls == ["open"]
        return DownloadAccounts(
            accounts=[DownloadAccount(account_id=account_id, name="Rekening", last_four="0123")]
        )

    async def export(request):
        assert request.account_id == account_id
        calls.append("export")
        return ImportReceipt(statements=1, transactions=3)

    monkeypatch.setattr(session, "open", open_login)
    monkeypatch.setattr(session, "accounts", accounts)
    monkeypatch.setattr(session, "export", export)
    origin = "http://127.0.0.1:8899"
    headers = {"Origin": origin, "X-ABN-AMRO-Card": "1"}
    with TestClient(create_card(session, "127.0.0.1:8899", "/card-token"), base_url=origin) as card:
        assert "data-local-card" in card.get("/card-token").text
        assert card.get("/card-token", headers={"Host": "example.org"}).status_code == 403
        open_url = "/card-token/abnamro_open_login"
        assert card.post(open_url).status_code == 403
        assert (
            card.post(open_url, headers={**headers, "Origin": "https://example.org"}).status_code
            == 403
        )
        assert card.post("/wrong-token/abnamro_open_login", headers=headers).status_code == 404
        assert calls == []
        assert card.post(open_url, headers=headers).json()["phase"] == "waiting"
        listed = card.post("/card-token/abnamro_list_download_accounts", headers=headers).json()
        assert listed["accounts"][0]["last_four"] == "0123"

        export_url = "/card-token/abnamro_export_transactions"
        assert card.post(export_url, headers=headers, content=b" " * 1025).status_code == 413
        period = {"account_id": account_id, "start_date": "2026-01-05", "end_date": "2026-01-06"}
        invalid = card.post(export_url, headers=headers, json={**period, "end_date": "2026-01-04"})
        assert invalid.status_code == 400
        assert calls == ["open"]
        assert card.post(export_url, headers=headers, json=period).json() == {
            "statements": 1,
            "transactions": 3,
        }
        assert (
            card.post(open_url, headers=headers, json={"retry_checking": "true"}).status_code == 400
        )
        assert (
            card.post(open_url, headers=headers, json={"retry_checking": True}).json()["phase"]
            == "waiting"
        )
        assert calls == ["open", "export", "retry"]


def test_accounts_can_be_read_before_selecting_a_download_format():
    playwright = pytest.importorskip("playwright.async_api")
    from abnamro_mcp.exports import (
        bank_accounts,
        download_transactions,
        open_transactions,
        select_camt_format,
    )
    from abnamro_mcp.login import _continue_session_warning
    from abnamro_mcp.models import ExportRequest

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
                await page.route(
                    "https://www.abnamro.nl/**",
                    lambda route: route.fulfill(
                        content_type="text/html",
                        body="""
                        <select aria-label="Format with a name the MCP does not recognize">
                          <option value="pdf">PDF</option>
                          <option value="xml"> CAMT.053 (XML) </option>
                        </select>
                        <button hidden>Download Hidden, Demo, 122223333</button>
                        <button aria-label="Download ONDERNEMERSREKENING, Demo, 123456789">
                          Download
                        </button>
                        <aab-session-modal></aab-session-modal>
                        <script>
                          const modal = document.querySelector('aab-session-modal');
                          modal.attachShadow({mode:'open'}).innerHTML = \x60
                            <div><h2>You are about to be logged out</h2>
                              <p>You have been inactive for a while. To protect your data, we will
                                 log you out in <span>166</span> seconds. Click 'Continue' to stay logged in.</p>
                              <button onclick="this.parentElement.hidden = true">Continue</button>
                            </div>\x60;
                        </script>
                        <div role="dialog">
                          <p>Unrelated operation</p>
                          <button onclick="this.parentElement.hidden = true">Continue</button>
                        </div>
                        """,
                    ),
                )
                await open_transactions(page)
                assert await page.get_by_role("dialog").count() == 1
                assert await page.locator("select").input_value() == "pdf"
                assert list(await bank_accounts(page)) == ["0123456789"]
                assert await _continue_session_warning(page)
                assert (
                    await page.get_by_role("dialog").get_by_text("Unrelated operation").is_visible()
                )
                assert not await _continue_session_warning(page)
                assert await page.get_by_role("dialog").count() == 1
                await page.locator("body").evaluate(
                    "(body, markup) => body.insertAdjacentHTML('beforeend', markup)",
                    """
                    <aab-modal id="session-modal" role="alertdialog" aria-modal="true"
                        aria-labelledby="session-modal-title" aria-describedby="session-modal-content" is-open>
                        <h3 id="session-modal-title">U wordt bijna uitgelogd</h3>
                        <span id="session-modal-content">
                            U bent al even niet meer actief. Om uw gegevens te beschermen,
                            loggen we u over <strong>137</strong> seconden uit.
                            Klik op <strong>'Doorgaan'</strong> om ingelogd te blijven.
                        </span>
                        <aab-button id="logout-session-button">
                            <button onclick="document.body.dataset.sessionAction = 'logout'">Uitloggen</button>
                        </aab-button>
                        <aab-button id="renew-session-button">
                            <button onclick="
                                document.body.dataset.sessionAction = 'renew';
                                const modal = this.closest('aab-modal');
                                this.hidden = true;
                                setTimeout(() => modal.remove(), 750);
                            ">Doorgaan</button>
                        </aab-button>
                    </aab-modal>
                    """,
                )
                assert await _bank_phase(page) is LoginPhase.SIGNED_IN
                assert await _continue_session_warning(page)
                assert await page.locator("body").get_attribute("data-session-action") == "renew"
                assert await page.locator("#session-modal").count() == 0
                assert not await _continue_session_warning(page)
                await select_camt_format(page)
                assert await page.locator("select").input_value() == "xml"

                await page.set_content("""
                    <span role="combobox" tabindex="0" aria-label="File type"
                          aria-haspopup="listbox" aria-controls="file-formats"
                          onclick="document.getElementById('file-formats').hidden=false">PDF</span>
                    <ul id="file-formats" role="listbox" hidden>
                        <li role="option">PDF</li>
                        <li role="option" onclick="document.querySelector('[role=combobox]').textContent = this.textContent; this.parentElement.hidden = true">CAMT.053</li>
                    </ul>
                    <label><input type="radio" name="period">Choose date range</label>
                    <input id="start" placeholder="dd-mm-yyyy" value="01-01-2026">
                    <input id="end" placeholder="dd-mm-yyyy" value="05-01-2026">
                    <button aria-label="Download ONDERNEMERSREKENING, Demo, 123456789"
                            onclick="if (document.querySelector('[role=combobox]').textContent === 'CAMT.053') {
                                location.href = '/export.xml?from=' + document.getElementById('start').value + '&to=' + document.getElementById('end').value;
                            }">Download</button>
                    """)
                # The bank rejects a start date later than the date currently selected as end.
                await page.locator("#start").evaluate("""start => start.addEventListener('blur', () => {
                    const iso = value => value.split('-').reverse().join('-');
                    if (iso(start.value) > iso(document.getElementById('end').value)) start.value='01-01-2026';
                })""")

                async def export(route):
                    assert route.request.url.endswith("from=06-01-2026&to=07-01-2026")
                    await route.fulfill(
                        content_type="application/xml",
                        headers={"Content-Disposition": 'attachment; filename="export.xml"'},
                        body="<test />",
                    )

                await page.route("https://www.abnamro.nl/export.xml?*", export)
                account = (await bank_accounts(page))["0123456789"]
                await select_camt_format(page)
                await select_camt_format(page)
                assert (
                    await page.get_by_role("combobox", name="File type").inner_text() == "CAMT.053"
                )
                request = ExportRequest.model_validate(
                    {
                        "account_id": "a" * 32,
                        "start_date": "2026-01-06",
                        "end_date": "2026-01-07",
                    }
                )
                assert (
                    await download_transactions(page, account, request)
                ).read_text() == "<test />"

    asyncio.run(run())


def test_login_lifecycle_reuses_window_and_reports_only_counts(tmp_path, monkeypatch):
    pytest.importorskip("playwright.async_api")

    async def run():
        started = asyncio.Event()
        stop = asyncio.Event()
        page = Page()
        reports = []
        window_states = []

        async def open_browser(_store, *, trace, report, on_page, **_kwargs):
            assert trace is False
            reports.append(report)
            on_page(page)
            started.set()
            await stop.wait()

        async def open_transactions(_page):
            assert _page is page

        async def list_accounts(_page):
            return {"0123456789": SimpleNamespace(name="Ondernemersrekening")}

        async def change_window(_page, state):
            window_states.append(state)
            return True

        warning_was_open = True

        async def continue_warning(_page):
            nonlocal warning_was_open
            assert _page is page
            was_open = warning_was_open
            warning_was_open = False
            return was_open

        monkeypatch.setattr("abnamro_mcp.login.browse_statements", open_browser)
        monkeypatch.setattr("abnamro_mcp.login.open_transactions", open_transactions)
        monkeypatch.setattr("abnamro_mcp.login.bank_accounts", list_accounts)
        monkeypatch.setattr("abnamro_mcp.login._change_window", change_window)
        monkeypatch.setattr("abnamro_mcp.login._continue_session_warning", continue_warning)
        session = LoginSession(StatementStore(tmp_path))
        try:
            assert (await session.open()).phase is LoginPhase.OPENING
            await started.wait()
            assert (await session.status()).phase is LoginPhase.WAITING
            assert (await session.open()).phase is LoginPhase.WAITING
            assert len(reports) == 1 and page.focuses == 1 and page.navigations == []

            page.title_text = "Transactions - ABN AMRO"
            page.navigation_visible = True
            authenticated = await session.status()
            assert authenticated.phase is LoginPhase.SIGNED_IN
            assert authenticated.last_session_extension_at is None
            continuation = await session.continue_session()
            assert continuation.continued and continuation.last_session_extension_at is not None
            another_check = await session.continue_session()
            assert not another_check.continued
            assert another_check.last_session_extension_at == continuation.last_session_extension_at
            assert (await session.status()).last_session_extension_at == (
                continuation.last_session_extension_at
            )
            assert window_states == []
            accounts = await session.accounts()
            assert accounts.accounts[0].last_four == "6789"
            assert window_states == ["minimized"]
            await session.open()
            assert await session.accounts() == accounts
            assert window_states == ["minimized", "normal"]
            reports[0](
                StatementFile(
                    file_id="a" * 64,
                    statements=[
                        StatementSummary(
                            index=1,
                            account_last_four="1234",
                            period_start=None,
                            period_end=None,
                            first_booking_date=None,
                            last_booking_date=None,
                            entry_count=3,
                            undated_entries=0,
                            balances=[],
                        )
                    ],
                )
            )
            status = await session.status()
            assert status.last_import.model_dump() == {"statements": 1, "transactions": 3}
            assert (await session.open(retry_checking=True)).phase is LoginPhase.SIGNED_IN
            assert page.navigations == []

            page.navigation_visible = False
            assert (await session.open()).phase is LoginPhase.CHECKING
            assert page.navigations == []
            assert (await session.open(retry_checking=True)).phase is LoginPhase.CHECKING
            assert page.navigations == [PRODUCTS_URL]
            page.navigation_visible = True
            assert (await session.status()).phase is LoginPhase.SIGNED_IN

            page.title_text = "Log in Internet Banking - ABN AMRO"
            assert (await session.status()).phase is LoginPhase.EXPIRED
            reopened = await session.open()
            assert (
                reopened.phase is LoginPhase.WAITING and reopened.last_session_extension_at is None
            )
            assert page.navigations == [PRODUCTS_URL, PRODUCTS_URL]
            assert len(reports) == 1
        finally:
            await session.close()
        assert (await session.status()).phase is LoginPhase.CLOSED

    asyncio.run(run())


def test_bank_pdf_download_archives_original_and_reports_it(tmp_path, monkeypatch):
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
                context = await browser.new_context(accept_downloads=True)
                generator = await context.new_page()
                await generator.set_content("<h1>Synthetic financial annual overview</h1>")
                pdf = await generator.pdf()
                await generator.close()

                @asynccontextmanager
                async def chrome():
                    yield context

                redirect_pdf_to_login = True

                async def route_bank(route):
                    if redirect_pdf_to_login and route.request.url == PDF_DOWNLOAD_URL:
                        await route.fulfill(
                            status=302,
                            headers={"Location": "/my-abnamro/authentication/login/"},
                        )
                    elif route.request.url.endswith("/synthetic-overview.pdf"):
                        await route.fulfill(
                            body=pdf,
                            content_type="application/pdf",
                            headers={"Content-Disposition": 'attachment; filename="test.pdf"'},
                        )
                    else:
                        await route.fulfill(
                            content_type="text/html",
                            body=(
                                "<a href='/my-abnamro/my-overview/overview/'>Overview</a>"
                                "<a href='/synthetic-overview.pdf'>Download PDF</a>"
                                "<button onclick=\"document.title = 'You are logged out'\">Uitloggen</button>"
                            ),
                        )

                await context.route("https://www.abnamro.nl/**", route_bank)
                monkeypatch.setattr("abnamro_mcp.browser._chrome", chrome)
                store = StatementStore(tmp_path / "statements")
                session = LoginSession(store)
                try:
                    await session.open()
                    async with asyncio.timeout(5):
                        while (await session.status()).phase is not LoginPhase.SIGNED_IN:
                            await asyncio.sleep(0.05)
                    assert context.pages[0].url == PRODUCTS_URL
                    with pytest.raises(StatementError, match="PDF download page did not open"):
                        await session.open_pdf_download()
                    redirect_pdf_to_login = False
                    await session.open_pdf_download()
                    page = context.pages[-1]
                    assert page.url == PDF_DOWNLOAD_URL
                    await session.open_pdf_download()
                    assert len(context.pages) == 2
                    await page.get_by_role("link", name="Download PDF").click()
                    async with asyncio.timeout(5):
                        while (status := await session.status()).last_pdf_import is None:
                            await asyncio.sleep(0.05)
                    receipt = status.last_pdf_import
                    assert receipt.file_id == sha256(pdf).hexdigest()
                    assert receipt.document_count == 1 and receipt.size_bytes == len(pdf)
                    saved = tmp_path / "pdf-statements" / receipt.archive
                    assert saved.read_bytes() == pdf
                    assert saved.stat().st_mode & 0o777 == 0o600
                    assert not store.directory.exists()
                    assert status.last_import is None and not status.download_failed
                    if which("pdftotext"):
                        report = search_pdfs(
                            saved.parent,
                            "synthetic financial annual overview",
                            0,
                            10,
                            file_id=receipt.file_id,
                        )
                        assert report.total_matches == 1
                        assert report.matches[0].page_number == 1
                        saved.write_bytes(pdf + b"\n")
                        with pytest.raises(StatementError, match="SHA-256 integrity"):
                            search_pdfs(saved.parent, "synthetic", 0, 10, file_id=receipt.file_id)
                    signed_out = await session.sign_out()
                    assert signed_out.phase is LoginPhase.CLOSED and signed_out.bank_confirmed
                    assert signed_out.last_pdf_import == receipt
                finally:
                    await session.close()

    asyncio.run(verify())


def test_pdf_export_checks_all_zip_members_before_saving(tmp_path):
    source = tmp_path / "download"
    directory = tmp_path / "pdf-statements"
    pdf = b"%PDF-1.4\n%%EOF\n"
    with ZipFile(source, "w") as archive:
        archive.writestr("one.pdf", pdf)
        archive.writestr("two.xml", b"<statement/>")
    with pytest.raises(StatementError, match="PDF-only"):
        import_pdf_export(directory, source)
    assert not directory.exists()

    with ZipFile(source, "w") as archive:
        archive.writestr("one.pdf", pdf)
        archive.writestr("two.pdf", pdf)
    receipt = import_pdf_export(directory, source)
    assert receipt.document_count == 2
    assert (directory / receipt.archive).read_bytes() == source.read_bytes()
    assert import_pdf_export(directory, source) == receipt
    assert len(list(directory.iterdir())) == 1


def test_login_requires_bank_origin_and_authenticated_navigation():
    async def run():
        page = Page()
        page.title_text = "Transactions"
        assert await _bank_phase(page) is LoginPhase.CHECKING
        page.navigation_visible = True
        page.url = "https://www.abnamro.nl.example.org/my-abnamro/"
        assert await _bank_phase(page) is LoginPhase.CHECKING

    asyncio.run(run())
