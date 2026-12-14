"""Preserve evidence of the selection accepted by the bank's Chrome export page."""

import stat
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path

from pydantic import ValidationError

from .models.browser import ExportRequest
from .models.statements import ExportArchiveObservation, ExportReceipt, StatementFile
from .statements import FILE_ID, StatementError, read_file, write_private_export

_DIRECTORY = "export-receipts"


def verified_export_period(receipt: ExportReceipt) -> tuple[date, date] | None:
    observation = receipt.archive_observation
    if (
        observation is None
        or observation.dates_outside_selection
        or observation.undated_transactions
        or receipt.start_date > receipt.end_date
    ):
        return None
    return receipt.start_date, receipt.end_date


def record_export_receipt(
    directory: Path, imported: StatementFile, account_last_four: str, request: ExportRequest
) -> ExportReceipt:
    first = min(
        (item.first_booking_date for item in imported.statements if item.first_booking_date),
        default=None,
    )
    last = max(
        (item.last_booking_date for item in imported.statements if item.last_booking_date),
        default=None,
    )
    receipt = ExportReceipt(
        file_id=imported.file_id,
        account_last_four=account_last_four,
        start_date=request.start_date,
        end_date=request.end_date,
        statements=len(imported.statements),
        transactions=sum(item.entry_count for item in imported.statements),
        archive_observation=ExportArchiveObservation(
            recorded_at=datetime.now(UTC),
            first_booking_date=first,
            last_booking_date=last,
            undated_transactions=sum(item.undated_entries for item in imported.statements),
            dates_outside_selection=(first is not None and first < request.start_date)
            or (last is not None and last > request.end_date),
        ),
    )
    data = receipt.model_dump_json().encode()
    file_name = f"{receipt.file_id}-{sha256(data).hexdigest()}.json"
    try:
        write_private_export(directory / _DIRECTORY, file_name, data)
    except StatementError:
        # The source export is already archived and remains usable without metadata.
        receipt.archive_observation = None
    return receipt


def read_export_receipts(directory: Path, file_id: str) -> list[ExportReceipt]:
    if not FILE_ID.fullmatch(file_id):
        raise StatementError("Use a file ID returned by the browser export or statement list.")
    directory = directory / _DIRECTORY
    if not directory.exists():
        return []
    mode = directory.lstat().st_mode
    if not stat.S_ISDIR(mode) or mode & 0o077:
        raise StatementError("The export receipt directory must be private (mode 0700).")
    receipts = []
    for path in sorted(directory.glob(f"{file_id}-*.json")):
        digest = path.stem.removeprefix(file_id + "-")
        if not FILE_ID.fullmatch(digest):
            continue
        if not stat.S_ISREG(path.lstat().st_mode):
            raise StatementError("A saved export receipt is not a regular file.")
        data = read_file(path)
        if sha256(data).hexdigest() != digest:
            raise StatementError("A saved export receipt failed its SHA-256 integrity check.")
        try:
            receipt = ExportReceipt.model_validate_json(data)
        except ValidationError:
            raise StatementError("A saved export receipt has an invalid format.") from None
        if receipt.file_id != file_id or receipt.archive_observation is None:
            raise StatementError("The saved export receipt does not match the archive.")
        receipts.append((receipt.archive_observation.recorded_at, receipt))
    return [receipt for _, receipt in sorted(receipts, key=lambda item: item[0], reverse=True)]
