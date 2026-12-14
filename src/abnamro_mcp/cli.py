import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

from . import __version__
from .browser import BrowserEvent, browse_statements, download_statement
from .har import summarize_har
from .models import SoftTokenLoginPhase
from .models.diagnostics import EndpointProbeScope
from .server import create_server
from .soft_token import SoftTokenStore, fetch_interactively
from .soft_token_login import SoftTokenLogin
from .statements import StatementError, StatementStore


def _report_browser_event(event: BrowserEvent) -> None:
    if isinstance(event, str):
        print(event, file=sys.stderr, flush=True)
    else:
        print(event.model_dump_json(), flush=True)


async def _run_soft_token_login(
    store: SoftTokenStore,
    pages: int,
    *,
    include_payment_models: bool = False,
    endpoint_probe: EndpointProbeScope | None = None,
) -> None:
    login = SoftTokenLogin(store)
    try:
        opened = await login.start(
            pages, include_payment_models=include_payment_models, endpoint_probe=endpoint_probe
        )
        print(
            f"Open the local sign-in page if your browser did not open: {opened.url}",
            file=sys.stderr,
        )
        while login.status().phase in {SoftTokenLoginPhase.WAITING, SoftTokenLoginPhase.READING}:
            await asyncio.sleep(0.2)
        status = login.status()
        if status.receipt is None:
            raise StatementError("The local sign-in did not save a transaction snapshot.")
        print(status.receipt.model_dump_json(indent=2))
    finally:
        await login.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Read your local ABN AMRO CAMT.053 statements.")
    parser.add_argument("--version", action="version", version=f"abnamro-mcp {__version__}")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(
            os.environ.get("ABNAMRO_MCP_DATA_DIR", "~/.local/share/abnamro-mcp/statements")
        ),
        help="Storage directory for private exports.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="Run the local stdio MCP server.")
    commands.add_parser("card", help="Serve the sign-in and export card on this computer.")
    importer = commands.add_parser(
        "import", help="Save a manually downloaded CAMT.053 XML or ZIP export."
    )
    importer.add_argument("path", type=Path)
    downloader = commands.add_parser(
        "download", help="Open visible Google Chrome for a bank export."
    )
    downloader.add_argument(
        "--wait", type=int, default=300, choices=range(30, 601), metavar="SECONDS"
    )
    browser = commands.add_parser(
        "browse", help="Keep visible Chrome open for multiple bank exports."
    )
    browser.add_argument("--trace", action="store_true", help="Save redacted network metadata.")
    soft_token = commands.add_parser(
        "soft-token-fetch", help="Read recent transactions using the ABN AMRO app code."
    )
    soft_token.add_argument("--pages", type=int, choices=range(1, 11), default=1)
    soft_token.add_argument(
        "--helper",
        type=Path,
        help="Use the compiled reference helper instead of the native app-code client.",
    )
    soft_login = commands.add_parser(
        "soft-token-login", help="Open a local browser form to fetch recent transactions."
    )
    soft_login.add_argument("--pages", type=int, choices=range(1, 11), default=1)
    for app_code_command in (soft_token, soft_login):
        app_code_command.add_argument(
            "--payment-models",
            action="store_true",
            help="Include saved payment models in the snapshot.",
        )
        app_code_command.add_argument(
            "--endpoint-probe",
            choices=("core", "extended"),
            help="Save a technical bank-route report in the snapshot.",
        )
    har = commands.add_parser(
        "har-summary", help="Print anonymized first-party Chrome HAR metadata."
    )
    har.add_argument("path", type=Path)
    check = commands.add_parser(
        "check-endpoints",
        help="Check read-only bank routes and report status without bank records.",
    )
    check.add_argument("--method", required=True, choices=("chrome", "app-code", "both"))
    check.add_argument(
        "--account-last-four", help="Four-digit account suffix for the Chrome check."
    )
    check.add_argument("--wait", type=int, default=180, choices=range(30, 601), metavar="SECONDS")
    check.add_argument(
        "--extended", action="store_true", help="Include additional wiki read routes."
    )
    args = parser.parse_args()
    store = StatementStore(args.data_dir)

    try:
        if args.command == "serve":
            create_server(
                store, plugin_entrypoints=os.environ.get("ABNAMRO_CODEX_PLUGIN") == "1"
            ).run(transport="stdio")
        elif args.command == "card":
            try:
                from .local_card import serve_card
            except ImportError:
                raise StatementError(
                    "Install the browser extra before starting the card."
                ) from None
            asyncio.run(serve_card(store))
        elif args.command == "import":
            print(store.import_file(args.path).model_dump_json(indent=2))
        elif args.command == "download":
            print(
                "Sign in in Google Chrome, select your account and dates, and download CAMT.053.",
                file=sys.stderr,
                flush=True,
            )
            print(asyncio.run(download_statement(store, args.wait)).model_dump_json(indent=2))
        elif args.command == "browse":
            print(
                "Sign in and download CAMT.053 exports in Google Chrome. Close the window when done.",
                file=sys.stderr,
                flush=True,
            )
            asyncio.run(browse_statements(store, trace=args.trace, report=_report_browser_event))
        elif args.command == "har-summary":
            print(
                json.dumps(
                    [row.model_dump(exclude_defaults=True) for row in summarize_har(args.path)],
                    indent=2,
                )
            )
        elif args.command == "check-endpoints":
            from .endpoint_checks import check_app_code, check_chrome, compare_endpoints

            if args.method == "chrome":
                suffix = args.account_last_four or ""
                if not re.fullmatch(r"[0-9]{4}", suffix):
                    parser.error("The Chrome check requires --account-last-four with four digits.")
                print("Confirm the sign-in in visible Chrome.", file=sys.stderr, flush=True)
                observations = asyncio.run(check_chrome(suffix, args.wait, extended=args.extended))
            elif args.method == "app-code":
                observations = asyncio.run(check_app_code(extended=args.extended))
            else:
                if args.account_last_four is not None:
                    parser.error(
                        "The paired check uses the account from the local app-code prompt."
                    )
                print(
                    "Enter your app-code details locally, then confirm the sign-in in visible Chrome.",
                    file=sys.stderr,
                    flush=True,
                )
                comparison = asyncio.run(compare_endpoints(args.wait, extended=args.extended))
                print(comparison.model_dump_json(indent=2))
                return
            print(json.dumps([row.model_dump() for row in observations], indent=2))
        elif args.command == "soft-token-fetch":
            source = SoftTokenStore(store.directory.parent / "soft-token")
            print(
                fetch_interactively(
                    source,
                    args.helper,
                    args.pages,
                    include_payment_models=args.payment_models,
                    endpoint_probe=args.endpoint_probe,
                ).model_dump_json(indent=2)
            )
        elif args.command == "soft-token-login":
            source = SoftTokenStore(store.directory.parent / "soft-token")
            asyncio.run(
                _run_soft_token_login(
                    source,
                    args.pages,
                    include_payment_models=args.payment_models,
                    endpoint_probe=args.endpoint_probe,
                )
            )
    except (StatementError, OSError) as error:
        message = (
            str(error)
            if isinstance(error, StatementError)
            else "The local storage could not be accessed."
        )
        parser.exit(1, f"{message}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Cancelled.\n")
