"""Local app-code credential entry and private transaction snapshots."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import warnings
from datetime import UTC, datetime
from getpass import GetPassWarning, getpass
from hashlib import sha256
from pathlib import Path

from pydantic import ValidationError

from .app_code_client import AppCodeSession
from .endpoint_checks import probe_app_code_session
from .models import (
    FileId,
    SoftTokenCredentials,
    SoftTokenReceipt,
    SoftTokenResult,
    SoftTokenSnapshot,
)
from .models.diagnostics import EndpointProbeScope
from .models.mutations import BankAmountSearch
from .models.soft_token import PaymentModelsStatus
from .statements import FILE_ID, MAX_FILE_BYTES, StatementError, read_file


def _receipt(snapshot_id: FileId, data: SoftTokenSnapshot) -> SoftTokenReceipt:
    return SoftTokenReceipt(
        snapshot_id=snapshot_id,
        account_last_four=data.account_last_four,
        fetched_at=data.fetched_at,
        pages_read=data.pages_read,
        has_more=data.has_more,
        clear_cache_requested=data.clear_cache_requested,
        entry_count=len(data.entries),
        account_checked_rows=data.account_checked_rows,
        endpoint_report_available=data.endpoint_report is not None,
        bank_amount_search=data.bank_amount_search,
    )


class SoftTokenStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _check_directory(self) -> None:
        mode = self.directory.lstat().st_mode
        if not stat.S_ISDIR(mode) or mode & 0o077:
            raise StatementError("The soft-token snapshot directory must be private (mode 0700).")

    def save(self, data: SoftTokenSnapshot) -> SoftTokenReceipt:
        content = data.model_dump_json().encode()
        if len(content) > MAX_FILE_BYTES:
            raise StatementError("The local snapshot exceeds 20 MiB. Fetch fewer pages.")
        key = sha256(content).hexdigest()
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._check_directory()
        fd, scratch = tempfile.mkstemp(dir=self.directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
            os.replace(scratch, self.directory / f"{key}.json")
        finally:
            Path(scratch).unlink(missing_ok=True)
        return _receipt(key, data)

    def read(self, snapshot_id: FileId) -> tuple[SoftTokenReceipt, SoftTokenSnapshot]:
        if FILE_ID.fullmatch(snapshot_id) is None:
            raise StatementError("Choose a snapshot ID returned by the snapshot list.")
        path = self.directory / f"{snapshot_id}.json"
        if not path.exists():
            raise StatementError("The requested soft-token snapshot was not found.")
        self._check_directory()
        if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_mode & 0o077:
            raise StatementError("The soft-token snapshot file must be private (mode 0600).")
        content = read_file(path)
        if sha256(content).hexdigest() != snapshot_id:
            raise StatementError("The soft-token snapshot failed its integrity check.")
        try:
            data = SoftTokenSnapshot.model_validate_json(content)
        except ValidationError:
            raise StatementError("The soft-token snapshot format is invalid.") from None
        return _receipt(snapshot_id, data), data

    def list(self) -> list[SoftTokenReceipt]:
        if not self.directory.exists():
            return []
        self._check_directory()
        receipts = [
            self.read(path.stem)[0]
            for path in self.directory.glob("*.json")
            if FILE_ID.fullmatch(path.stem)
        ]
        return sorted(receipts, key=lambda receipt: receipt.fetched_at, reverse=True)


def resolve_helper(helper: Path) -> Path:
    helper = helper.expanduser().resolve()
    if not helper.is_file() or not os.access(helper, os.X_OK):
        raise StatementError("The reference helper must exist and be executable.")
    return helper


def prompt_for_app_code() -> SoftTokenCredentials:
    if not sys.stdin.isatty():
        raise StatementError("Enter the app-code details directly in a local terminal.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            return SoftTokenCredentials.model_validate(
                {
                    "iban": getpass("ABN AMRO IBAN: "),
                    "card": getpass("ABN AMRO card number (pasnummer): "),
                    "pin": getpass("Five-digit ABN AMRO app identification code: "),
                }
            )
    except (EOFError, GetPassWarning, ValueError):
        raise StatementError(
            "Enter an ABN AMRO IBAN, card number and five-digit app code locally."
        ) from None


def fetch_interactively(
    store: SoftTokenStore,
    helper: Path | None,
    pages: int,
    *,
    include_payment_models: bool = False,
    endpoint_probe: EndpointProbeScope | None = None,
) -> SoftTokenReceipt:
    if helper is not None:
        if include_payment_models:
            raise StatementError("Use the native app-code client to read payment models.")
        if endpoint_probe is not None:
            raise StatementError("Use the native app-code client for endpoint diagnostics.")
        helper = resolve_helper(helper)
    return fetch_with_credentials(
        store,
        helper,
        pages,
        prompt_for_app_code(),
        include_payment_models=include_payment_models,
        endpoint_probe=endpoint_probe,
    )


def fetch_with_credentials(
    store: SoftTokenStore,
    helper: Path | None,
    pages: int,
    credentials: SoftTokenCredentials,
    *,
    include_payment_models: bool = False,
    endpoint_probe: EndpointProbeScope | None = None,
    bank_amount_search: BankAmountSearch | None = None,
) -> SoftTokenReceipt:
    if helper is None:
        session = AppCodeSession()
        session.sign_in(credentials)
        return save_app_code_snapshot(
            store,
            session,
            credentials.iban,
            pages,
            include_payment_models=include_payment_models,
            endpoint_probe=endpoint_probe,
            bank_amount_search=bank_amount_search,
        )
    if bank_amount_search is not None:
        raise StatementError("Use the native app-code client to search by bank amount.")
    if include_payment_models:
        raise StatementError("Use the native app-code client to read payment models.")
    if endpoint_probe is not None:
        raise StatementError("Use the native app-code client for endpoint diagnostics.")
    data = _fetch_through_helper(helper, pages, credentials)
    return store.save(
        SoftTokenSnapshot(
            account_last_four=credentials.iban[-4:],
            account_number=credentials.iban[8:],
            fetched_at=datetime.now(UTC),
            **data.model_dump(),
        )
    )


def save_app_code_snapshot(
    store: SoftTokenStore,
    session: AppCodeSession,
    iban: str,
    pages: int,
    *,
    include_payment_models: bool = False,
    endpoint_probe: EndpointProbeScope | None = None,
    bank_amount_search: BankAmountSearch | None = None,
) -> SoftTokenReceipt:
    data = session.read_transactions(iban, pages, bank_amount_search=bank_amount_search)
    fetched_at = datetime.now(UTC)
    account_balance = session.read_account_balance(iban)
    payment_models = None
    payment_models_status: PaymentModelsStatus = "not_requested"
    if include_payment_models:
        payment_models = session.read_payment_models()
        payment_models_status = "available" if payment_models is not None else "unavailable"
    endpoint_report = (
        probe_app_code_session(session, iban, extended=endpoint_probe == "extended")
        if endpoint_probe is not None
        else None
    )
    return store.save(
        SoftTokenSnapshot(
            account_last_four=iban[-4:],
            account_number=iban[8:],
            fetched_at=fetched_at,
            account_balance=account_balance,
            payment_models_status=payment_models_status,
            payment_models=payment_models,
            endpoint_report=endpoint_report,
            **data.model_dump(),
        )
    )


def _fetch_through_helper(
    helper: Path, pages: int, credentials: SoftTokenCredentials
) -> SoftTokenResult:
    try:
        result = subprocess.run(
            [str(helper)],
            input=json.dumps(
                {
                    "iban": credentials.iban,
                    "card": credentials.card,
                    "pin": credentials.pin.get_secret_value(),
                    "pages": pages,
                }
            ).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=90,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise StatementError("The soft-token helper could not complete its read.") from None
    if result.returncode == 4:
        raise StatementError(
            "Soft-token login failed. Verify the app code and card before trying again."
        )
    if result.returncode != 0:
        raise StatementError("The soft-token helper could not fetch transactions from ABN AMRO.")
    try:
        return SoftTokenResult.model_validate_json(result.stdout)
    except ValidationError:
        raise StatementError(
            "The soft-token helper returned an invalid transaction result."
        ) from None
