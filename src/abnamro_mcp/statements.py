"""Validate and store original ABN AMRO CAMT.053 exports in the local archive."""

import os
import re
import stat
import tempfile
from collections.abc import Iterator
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from zlib import error as DecompressionError

from .camt053 import Statement, StatementError, parse_statement
from .models.statements import StatementFile

__all__ = ["Statement", "StatementError", "StatementStore", "parse_statement"]

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_ZIP_MEMBERS = 1024
ZIP_PREFIXES = (b"PK\x03\x04", b"PK\x05\x06")
FILE_ID = re.compile(r"[a-f0-9]{64}")


def _zip_documents(data: bytes) -> Iterator[bytes]:
    try:
        with ZipFile(BytesIO(data)) as archive:
            items = archive.infolist()
            if len(items) > MAX_ZIP_MEMBERS:
                raise StatementError(
                    "The CAMT.053 ZIP contains too many files. Export a shorter period."
                )
            remaining = MAX_FILE_BYTES
            for item in items:
                if item.is_dir():
                    continue
                if not item.filename.lower().endswith(".xml"):
                    raise StatementError("The CAMT.053 ZIP must contain only XML documents.")
                if item.file_size > remaining:
                    raise StatementError(
                        "The uncompressed CAMT.053 ZIP exceeds 20 MiB. Export a shorter period."
                    )
                with archive.open(item) as stream:
                    document = stream.read(remaining + 1)
                if len(document) > remaining:
                    raise StatementError(
                        "The uncompressed CAMT.053 ZIP exceeds 20 MiB. Export a shorter period."
                    )
                remaining -= len(document)
                yield document
    except (BadZipFile, DecompressionError, EOFError, OSError, RuntimeError):
        raise StatementError("Choose a readable, unencrypted CAMT.053 ZIP export.") from None


def _parse_export(data: bytes, *, include_source: bool = False) -> list[Statement]:
    if not data.startswith(ZIP_PREFIXES):
        return parse_statement(data, include_source=include_source)
    statements: list[Statement] = []
    seen: set[bytes] = set()
    for document in _zip_documents(data):
        checksum = sha256(document).digest()
        if checksum in seen:
            continue
        seen.add(checksum)
        for item in parse_statement(document, include_source=include_source):
            item.summary.index = len(statements) + 1
            statements.append(item)
    if not statements:
        raise StatementError("The CAMT.053 ZIP contains no statements.")
    return statements


def read_file(path: Path) -> bytes:
    try:
        if not path.is_file():
            raise StatementError("Select an existing local export file.")
        with path.open("rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
    except OSError:
        raise StatementError("The local file could not be read.") from None
    if len(data) > MAX_FILE_BYTES:
        raise StatementError("The local file exceeds 20 MiB. Export a shorter period.")
    return data


def write_private_export(directory: Path, filename: str, data: bytes) -> None:
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        mode = directory.lstat().st_mode
        if not stat.S_ISDIR(mode) or mode & 0o077:
            raise StatementError(
                "The export directory must be private. Choose a directory with mode 0700."
            )
        fd, scratch = tempfile.mkstemp(dir=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
            os.replace(scratch, directory / filename)
        finally:
            Path(scratch).unlink(missing_ok=True)
    except OSError:
        raise StatementError("The private export directory could not be written.") from None


class StatementStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory.expanduser()

    def import_file(self, path: Path, *, expected_account: str | None = None) -> StatementFile:
        data = read_file(path.expanduser())
        statements = _parse_export(data)
        if expected_account is not None and any(
            statement.account_number != expected_account for statement in statements
        ):
            raise StatementError("The downloaded file does not match the selected account.")
        file_id = sha256(data).hexdigest()
        suffix = ".zip" if data.startswith(ZIP_PREFIXES) else ".xml"
        write_private_export(self.directory, f"{file_id}{suffix}", data)
        return StatementFile(file_id=file_id, statements=[item.summary for item in statements])

    def statements(self, file_id: str, *, include_source: bool = False) -> list[Statement]:
        if not FILE_ID.fullmatch(file_id):
            raise StatementError("Use a file ID returned by the import or statement list.")
        path = self.directory / f"{file_id}.xml"
        if not path.exists():
            path = path.with_suffix(".zip")
        data = read_file(path)
        if sha256(data).hexdigest() != file_id:
            raise StatementError("The saved export failed its SHA-256 integrity check.")
        return _parse_export(data, include_source=include_source)

    def file_ids(self) -> list[str]:
        return sorted(
            {
                path.stem
                for suffix in (".xml", ".zip")
                for path in self.directory.glob(f"*{suffix}")
                if FILE_ID.fullmatch(path.stem)
            }
        )
