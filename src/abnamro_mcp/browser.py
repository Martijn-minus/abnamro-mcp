"""Capture user-selected exports in a visible Google Chrome session."""

import asyncio
import os
import stat
import tempfile
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import IO, TYPE_CHECKING

from .har import route_signature
from .models import StatementFile
from .models.diagnostics import HarRoute
from .models.statements import PdfStatementFile
from .origins import bank_host
from .pdf_statements import import_pdf_export
from .statements import StatementError, StatementStore

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext, Download, Page, Response

BANK_DOWNLOAD_URL = "https://www.abnamro.nl/my-abnamro/payments/download-overviews/"
BrowserEvent = StatementFile | PdfStatementFile | str
BrowserReporter = Callable[[BrowserEvent], None]
PageObserver = Callable[["Page"], None]
DownloadFilter = Callable[["Download"], bool]
TRACE_RESOURCES = {"document", "fetch", "xhr"}
MAX_TRACE_RECORDS = 10_000


@asynccontextmanager
async def _chrome() -> AsyncIterator["BrowserContext"]:
    try:
        from playwright.async_api import Error, async_playwright
    except ImportError:
        raise StatementError("Install the browser extra to open Google Chrome.") from None

    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                channel="chrome", headless=False, chromium_sandbox=True
            )
            try:
                yield await browser.new_context(accept_downloads=True)
            finally:
                if browser.is_connected():
                    await browser.close()
    except Error:
        raise StatementError(
            "The browser or download could not complete. Check that Google Chrome is installed "
            "and use the bank's CAMT.053 download page."
        ) from None


async def _open_download_page(
    context: "BrowserContext",
    on_page: PageObserver | None = None,
    accept_download: DownloadFilter | None = None,
    *,
    start_url: str = BANK_DOWNLOAD_URL,
) -> "asyncio.Queue[Download | None]":
    downloads: asyncio.Queue[Download | None] = asyncio.Queue()

    def on_close(*_args: object) -> None:
        if not context.pages:
            downloads.put_nowait(None)

    def on_download(download: "Download") -> None:
        if (
            bank_host(download.page.url)
            and bank_host(download.url)
            and (accept_download is None or accept_download(download))
        ):
            downloads.put_nowait(download)

    def observe(page: "Page") -> None:
        page.on("download", on_download)
        page.on("close", on_close)
        if on_page is not None:
            on_page(page)

    context.on("close", lambda *_: downloads.put_nowait(None))
    context.on("page", observe)
    page = await context.new_page()
    await page.bring_to_front()
    await page.goto(start_url, wait_until="domcontentloaded", timeout=45_000)
    return downloads


async def download_statement(store: StatementStore, wait_seconds: int) -> StatementFile:
    async with _chrome() as context:
        downloads = await _open_download_page(context)
        try:
            download = await asyncio.wait_for(downloads.get(), wait_seconds)
        except TimeoutError:
            raise StatementError(
                "No ABN AMRO download arrived in time. Choose CAMT.053 in the visible Chrome window."
            ) from None
        if download is None:
            raise StatementError("Chrome closed before receiving an ABN AMRO export.")
        return store.import_file(Path(await download.path()))


def _attach_trace(
    context: "BrowserContext", stream: IO[str], report: BrowserReporter
) -> "Callable[[Response], None]":
    remaining = MAX_TRACE_RECORDS

    def observe(response: "Response") -> None:
        nonlocal remaining
        if remaining <= 0 or response.request.resource_type not in TRACE_RESOURCES:
            return
        signature = route_signature(response.url, response.request.method, response.status)
        if signature is None:
            return
        host, method, route, status, mime_type, statuses = signature
        record = HarRoute(
            host=host,
            method=method,
            route=route,
            status=status,
            mime_type=mime_type,
            observations=1,
            payment_statuses=statuses,
        )
        try:
            stream.write(record.model_dump_json(exclude_defaults=True) + "\n")
        except OSError:
            remaining = 0
            report("Network trace stopped because the local file could not be written.")
            return
        remaining -= 1

    context.on("response", observe)
    return observe


async def browse_statements(
    store: StatementStore,
    *,
    trace: bool,
    report: BrowserReporter,
    on_page: PageObserver | None = None,
    accept_download: DownloadFilter | None = None,
    pdf_download: DownloadFilter | None = None,
    start_url: str = BANK_DOWNLOAD_URL,
) -> None:
    """Keep the browser available for further exports until its window is closed."""
    async with _chrome() as context:
        if trace:
            directory = store.directory.parent / "traces"
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            mode = directory.lstat().st_mode
            if not stat.S_ISDIR(mode) or mode & 0o077:
                raise StatementError("The trace directory must be private (mode 0700).")
            fd, path = tempfile.mkstemp(prefix="chrome-routes-", suffix=".jsonl", dir=directory)
            with os.fdopen(fd, "w", encoding="utf-8", buffering=1) as stream:
                observer = _attach_trace(context, stream, report)
                report(f"Private network trace: {path}")
                try:
                    await _import_downloads(
                        context,
                        store,
                        report,
                        on_page,
                        accept_download,
                        pdf_download,
                        start_url=start_url,
                    )
                finally:
                    context.remove_listener("response", observer)
        else:
            await _import_downloads(
                context, store, report, on_page, accept_download, pdf_download, start_url=start_url
            )


async def _import_downloads(
    context: "BrowserContext",
    store: StatementStore,
    report: BrowserReporter,
    on_page: PageObserver | None = None,
    accept_download: DownloadFilter | None = None,
    pdf_download: DownloadFilter | None = None,
    *,
    start_url: str = BANK_DOWNLOAD_URL,
) -> None:
    from playwright.async_api import Error

    downloads = await _open_download_page(context, on_page, accept_download, start_url=start_url)
    while (download := await downloads.get()) is not None:
        try:
            is_pdf = pdf_download is not None and pdf_download(download)
            path = Path(await download.path())
            if is_pdf:
                report(import_pdf_export(store.directory.parent / "pdf-statements", path))
            else:
                report(store.import_file(path))
        except StatementError as error:
            report(str(error))
        except Error:
            report("A download failed. Chrome is available for the next export if still open.")
