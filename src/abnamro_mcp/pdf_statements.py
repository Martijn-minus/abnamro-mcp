"""Search locally archived ABN AMRO PDF statements with Poppler."""

import stat
import subprocess
from collections.abc import Iterator
from hashlib import sha256
from io import BytesIO
from os import X_OK, access
from pathlib import Path
from shutil import which
from zipfile import BadZipFile, ZipFile
from zlib import error as DecompressionError

from .models import PdfStatementMatch, PdfStatementSearchPage
from .models.statements import PdfStatementFile
from .statements import (
    FILE_ID,
    MAX_FILE_BYTES,
    ZIP_PREFIXES,
    StatementError,
    read_file,
    write_private_export,
)


def _documents(data: bytes, suffix: str) -> Iterator[bytes]:
    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise StatementError("Choose a valid local PDF statement.")
        yield data
        return
    try:
        with ZipFile(BytesIO(data)) as archive:
            if len(archive.infolist()) > 50:
                raise StatementError("A statement ZIP can contain at most 50 files.")
            remaining = MAX_FILE_BYTES
            for item in archive.infolist():
                if item.is_dir():
                    continue
                if not item.filename.lower().endswith(".pdf") or item.file_size > remaining:
                    raise StatementError("Use a PDF-only statement ZIP under 20 MiB uncompressed.")
                with archive.open(item) as stream:
                    pdf = stream.read(remaining + 1)
                if not pdf.startswith(b"%PDF-") or len(pdf) > remaining:
                    raise StatementError("Use a valid PDF-only statement ZIP under 20 MiB.")
                remaining -= len(pdf)
                yield pdf
    except (BadZipFile, DecompressionError, EOFError, OSError, RuntimeError):
        raise StatementError("Choose a readable, unencrypted PDF statement ZIP.") from None


def import_pdf_export(directory: Path, path: Path) -> PdfStatementFile:
    data = read_file(path)
    suffix = ".zip" if data.startswith(ZIP_PREFIXES) else ".pdf"
    document_count = sum(1 for _ in _documents(data, suffix))
    if not document_count:
        raise StatementError("The statement ZIP does not contain any PDFs.")
    file_id = sha256(data).hexdigest()
    archive = f"{file_id}{suffix}"
    write_private_export(directory, archive, data)
    return PdfStatementFile(
        file_id=file_id, archive=archive, size_bytes=len(data), document_count=document_count
    )


def search_pdfs(
    directory: Path, term: str, offset: int, limit: int, *, file_id: str | None = None
) -> PdfStatementSearchPage:
    paths = []
    if directory.exists():
        mode = directory.lstat().st_mode
        if not stat.S_ISDIR(mode) or mode & 0o077:
            raise StatementError("The PDF statements directory must be private (mode 0700).")
        paths = sorted(
            path
            for path in directory.iterdir()
            if path.suffix in {".pdf", ".zip"}
            and (file_id is None or path.stem == file_id)
            and stat.S_ISREG(path.lstat().st_mode)
        )
    if not paths:
        if file_id is not None:
            raise StatementError("No PDF archive was found for that file ID.")
        return PdfStatementSearchPage(total_matches=0, next_offset=None, matches=[])
    pdf_to_text = which("pdftotext")
    if pdf_to_text is None:
        pdf_to_text = next(
            (
                str(path)
                for path in (Path("/opt/homebrew/bin/pdftotext"), Path("/usr/local/bin/pdftotext"))
                if path.is_file() and access(path, X_OK)
            ),
            None,
        )
    if pdf_to_text is None:
        raise StatementError("Install Poppler (pdftotext) to search archived PDF statements.")

    matches: list[PdfStatementMatch] = []
    total = 0
    for path in paths:
        data = read_file(path)
        if FILE_ID.fullmatch(path.stem) and sha256(data).hexdigest() != path.stem:
            raise StatementError("A saved PDF export failed its SHA-256 integrity check.")
        for document_index, pdf in enumerate(_documents(data, path.suffix), 1):
            try:
                result = subprocess.run(
                    [pdf_to_text, "-layout", "-enc", "UTF-8", "-", "-"],
                    input=pdf,
                    capture_output=True,
                    timeout=15,
                    check=True,
                )
            except (subprocess.SubprocessError, OSError):
                raise StatementError("A local PDF statement could not be read.") from None
            for page_number, page in enumerate(
                result.stdout.decode("utf-8", "replace").split("\f"), 1
            ):
                for line in page.splitlines():
                    text = " ".join(line.split())
                    position = text.casefold().find(term)
                    if position < 0:
                        continue
                    if offset <= total < offset + limit:
                        start = max(position - 100, 0)
                        matches.append(
                            PdfStatementMatch(
                                archive=path.name,
                                document_index=document_index,
                                page_number=page_number,
                                text=text[start : start + 320],
                            )
                        )
                    total += 1
    return PdfStatementSearchPage(
        total_matches=total,
        next_offset=offset + limit if offset + limit < total else None,
        matches=matches,
    )
