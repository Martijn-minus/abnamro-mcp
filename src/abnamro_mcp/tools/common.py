from datetime import date
from typing import Annotated

from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ..models.common import FileId
from ..statements import Statement, StatementError, StatementStore

READ_LOCAL = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
IMPORT_LOCAL = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
BROWSER_DOWNLOAD = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
)
SearchText = Annotated[str, Field(min_length=1, max_length=200)]


def _select(store: StatementStore, file_id: FileId, statement_index: int) -> Statement:
    try:
        statements = store.statements(file_id)
        if 1 <= statement_index <= len(statements):
            return statements[statement_index - 1]
    except StatementError as error:
        raise ToolError(str(error)) from None
    raise ToolError("Use a statement index returned by the import or statement list.")


def _search_term(start_date: date | None, end_date: date | None, query: str | None) -> str | None:
    if start_date and end_date and start_date > end_date:
        raise ToolError("The start date must be on or before the end date.")
    term = query.strip().casefold() if query is not None else None
    if term == "":
        raise ToolError("Enter a nonblank search term.")
    return term
