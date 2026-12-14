import asyncio
import json
import stat
import sys
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.memory import create_connected_server_and_client_session

from abnamro_mcp import __version__
from abnamro_mcp.browser import _attach_trace, _import_downloads
from abnamro_mcp.export_receipts import record_export_receipt
from abnamro_mcp.har import summarize_har
from abnamro_mcp.login import LoginSession
from abnamro_mcp.models import ExportRequest
from abnamro_mcp.models.browser import LoginPhase, LoginStatus
from abnamro_mcp.models.mutations import BankAmountSearch
from abnamro_mcp.models.soft_token import SoftTokenSnapshot
from abnamro_mcp.origins import bank_host
from abnamro_mcp.server import create_server
from abnamro_mcp.soft_token import SoftTokenStore
from abnamro_mcp.statements import StatementError, StatementStore, parse_statement


def test_stdio_handshake_reports_the_package_version(tmp_path):
    async def verify():
        runner = StdioServerParameters(
            command=sys.executable,
            args=[
                "-c",
                "from abnamro_mcp.cli import main; main()",
                "--data-dir",
                str(tmp_path),
                "serve",
            ],
        )
        async with (
            stdio_client(runner) as (read, write),
            ClientSession(read, write) as client,
        ):
            handshake = await client.initialize()
            details = await client.call_tool("abnamro_server_info", {})
            assert handshake.serverInfo.version == __version__
            assert details.structuredContent["server_version"] == __version__

    asyncio.run(verify())


def test_local_card_uses_the_mcp_login_and_closes_with_the_server(monkeypatch, tmp_path):
    async def open_login(self, *, retry_checking=False):
        self._signed_in = True
        return await self.status()

    async def status(self):
        return LoginStatus(phase=LoginPhase.SIGNED_IN if self._signed_in else LoginPhase.CLOSED)

    monkeypatch.setattr(LoginSession, "open", open_login)
    monkeypatch.setattr(LoginSession, "status", status)

    async def verify():
        server = create_server(StatementStore(tmp_path))
        async with httpx.AsyncClient(timeout=3, trust_env=False) as http:
            async with create_connected_server_and_client_session(server) as client:
                initial = await client.call_tool("abnamro_login_status", {})
                assert initial.structuredContent["phase"] == "closed"
                first, second = await asyncio.gather(
                    client.call_tool("abnamro_local_login_card", {}),
                    client.call_tool("abnamro_local_login_card", {}),
                )
                url = first.structuredContent["url"]
                assert second.structuredContent["url"] == url
                location = urlsplit(url)
                assert location.scheme == "http" and location.hostname == "127.0.0.1"
                page = await http.get(url)
                assert page.status_code == 200 and "data-local-card" in page.text
                headers = {
                    "Origin": f"{location.scheme}://{location.netloc}",
                    "X-ABN-AMRO-Card": "1",
                }
                response = await http.post(url + "/abnamro_open_login", headers=headers, json={})
                assert response.json()["phase"] == "signed_in"
                mcp_status = await client.call_tool("abnamro_login_status", {})
                assert mcp_status.structuredContent["phase"] == "signed_in"
            with pytest.raises(httpx.TransportError):
                await http.get(url)

    asyncio.run(verify())


SYNTHETIC_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08">
  <BkToCstmrStmt>
    <Stmt>
      <Id>SYNTHETIC-2026</Id>
      <FrToDt><FrDtTm>2026-01-01T00:00:00</FrDtTm><ToDtTm>2026-01-31T23:59:59</ToDtTm></FrToDt>
      <Acct><Id><IBAN>NL00ABNA0000001234</IBAN></Id></Acct>
      <Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp>
        <Amt Ccy="EUR">100.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-01-01</Dt></Dt>
      </Bal>
      <Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp>
        <Amt Ccy="EUR">94.15</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-01-31</Dt></Dt>
      </Bal>
      <Ntry>
        <Amt Ccy="EUR">15.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts><Cd>BOOK</Cd></Sts>
        <BookgDt><Dt>2026-01-05</Dt></BookgDt><ValDt><Dt>2026-01-04</Dt></ValDt>
        <AcctSvcrRef>synthetic-credit</AcctSvcrRef>
        <NtryDtls><TxDtls><RmtInf><Ustrd>Synthetic credit</Ustrd></RmtInf></TxDtls></NtryDtls>
      </Ntry>
      <Ntry>
        <Amt Ccy="EUR">20.85</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts>BOOK</Sts>
        <BookgDt><DtTm>2026-01-06T14:00:00+01:00</DtTm></BookgDt>
        <NtryDtls>
          <TxDtls><RmtInf><Ustrd>Batch item A</Ustrd></RmtInf></TxDtls>
          <TxDtls><RmtInf><Ustrd>Batch item B</Ustrd></RmtInf></TxDtls>
        </NtryDtls>
      </Ntry>
    </Stmt>
    <Stmt><Id>SECOND</Id><Acct><Id><IBAN>NL00ABNA0000004321</IBAN></Id></Acct></Stmt>
  </BkToCstmrStmt>
</Document>
"""


@pytest.fixture
def source(tmp_path):
    download = tmp_path / "synthetic.xml"
    download.write_bytes(SYNTHETIC_XML)
    return download


@pytest.fixture
def store(tmp_path):
    return StatementStore(tmp_path / "statements")


def call(server, tool, parameters):
    _, data = asyncio.run(server.call_tool(tool, parameters))
    return data


def test_stdio_tools_import_list_and_read(source, store):
    server = create_server(store)
    index = call(server, "abnamro_import_statement", {"path": str(source)})
    file_id = index["file_id"]
    first, second = index["statements"]
    assert first["account_last_four"] == "1234" and second["account_last_four"] == "4321"
    assert first["period_start"] == "2026-01-01" and first["period_end"] == "2026-01-31"
    assert first["entry_count"] == 2 and second["entry_count"] == 0
    assert call(server, "abnamro_list_statements", {})["files"] == [index]
    args = {"file_id": file_id, "statement_index": 1}
    balance = call(server, "abnamro_balances", args)
    assert [(row["kind"], row["amount"]) for row in balance["balances"]] == [
        ("OPBD", "100.00"),
        ("CLBD", "94.15"),
    ]
    initial = call(server, "abnamro_transactions", {**args, "limit": 1})
    assert initial["next_offset"] == 1 and initial["total_matches"] == 2
    credit = initial["entries"][0]
    assert (credit["amount"], credit["value_date"]) == ("15.00", "2026-01-04")
    filtered = call(
        server,
        "abnamro_transactions",
        {**args, "start_date": "2026-01-06", "end_date": "2026-01-06"},
    )
    (debit,) = filtered["entries"]
    assert debit["amount"] == "-20.85" and debit["detail_count"] == 2
    assert debit["description"] == "Batch item A | Batch item B"
    with pytest.raises(ToolError, match="start date"):
        call(
            server,
            "abnamro_transactions",
            {**args, "start_date": "2026-02-01", "end_date": "2026-01-01"},
        )


def test_private_idempotent_storage_detects_corruption(source, store):
    entry = store.import_file(source)
    assert store.import_file(source) == entry
    (file,) = store.directory.iterdir()
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.directory.stat().st_mode) == 0o700
    file.write_bytes(b"unexpected change")
    with pytest.raises(StatementError, match="integrity check"):
        store.statements(entry.file_id)
    with pytest.raises(StatementError, match="file ID"):
        store.statements("../private")


def test_search_direction_and_totals(source, store):
    file_id = store.import_file(source).file_id
    server = create_server(store)
    all_totals = call(server, "abnamro_transaction_totals", {"file_id": file_id})
    assert all_totals["total_matches"] == 2
    assert all_totals["currencies"] == [
        {
            "currency": "EUR",
            "entry_count": 2,
            "incoming": "15.00",
            "outgoing": "20.85",
            "net": "-5.85",
        }
    ]
    search = {"file_id": file_id, "query": "  SYNTHETIC-CREDIT ", "direction": "incoming"}
    assert call(server, "abnamro_transactions", search)["entries"][0]["sequence"] == 1
    assert call(server, "abnamro_transaction_totals", search)["currencies"][0]["net"] == "15.00"
    search.update(query="batch item b", direction="outgoing", start_date="2026-01-06")
    assert call(server, "abnamro_transactions", search)["entries"][0]["sequence"] == 2
    assert (
        call(server, "abnamro_transaction_totals", search)["currencies"][0]["outgoing"] == "20.85"
    )
    search["direction"] = "incoming"
    assert call(server, "abnamro_transaction_totals", search)["currencies"] == []

    money = {"direction": "outgoing", "amount": "20.850", "currency": "EUR"}
    assert (
        call(server, "abnamro_transaction_totals", {"file_id": file_id, **money})["total_matches"]
        == 1
    )
    found = call(server, "abnamro_search_transactions", {"account_last_four": "1234", **money})
    assert found["total_matches"] == 1 and found["entries"][0]["entry"]["amount"] == "-20.85"
    assert (
        call(server, "abnamro_search_transactions", {**money, "currency": "USD"})["total_matches"]
        == 0
    )


def test_archive_totals_remove_proven_overlaps_and_keep_unreferenced_rows(source, store, tmp_path):
    original = store.import_file(source).file_id
    copied = tmp_path / "other-wrapper.zip"
    with ZipFile(copied, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("same-bank-statement.xml", SYNTHETIC_XML)
    copy = store.import_file(copied).file_id
    source.write_bytes(SYNTHETIC_XML.replace(b"SYNTHETIC-2026", b"ANOTHER-EXPORT-2026"))
    another = store.import_file(source).file_id
    server = create_server(store)
    params = {"account_last_four": "1234", "start_date": "2026-01-01", "end_date": "2026-01-31"}
    exact_copy = call(
        server, "abnamro_archive_transaction_totals", {**params, "file_ids": [original, copy]}
    )
    assert exact_copy["booked_rows_found"] == 4 and exact_copy["duplicate_rows_removed"] == 2
    assert exact_copy["unreferenced_rows_counted"] == 1
    assert exact_copy["currencies"][0]["net"] == "-5.85"

    result = call(
        server,
        "abnamro_archive_transaction_totals",
        {**params, "file_ids": [original, copy, another]},
    )
    assert result["booked_rows_found"] == 6 and result["duplicate_rows_removed"] == 3
    assert result["unreferenced_rows_counted"] == 2
    assert result["conflicting_rows_excluded"] == 0
    assert result["currencies"][0]["entry_count"] == 3
    assert result["currencies"][0]["net"] == "-26.70"


def test_archive_totals_report_inconsistent_references_and_reject_suffix_collisions(source, store):
    original = store.import_file(source).file_id
    source.write_bytes(
        SYNTHETIC_XML.replace(b"15.00", b"16.00").replace(b">BOOK</Sts>", b">PDNG</Sts>")
    )
    differing = store.import_file(source).file_id
    server = create_server(store)
    params = {"account_last_four": "1234", "start_date": "2026-01-01", "end_date": "2026-01-31"}
    result = call(server, "abnamro_archive_transaction_totals", params)
    assert result["conflicting_reference_groups"] == 1
    assert result["conflicting_rows_excluded"] == 2
    assert result["pending_or_informational_rows"] == 1
    assert result["duplicate_rows_removed"] == 0
    assert result["currencies"][0]["net"] == "-20.85"
    assert {row["file_id"] for row in result["conflict_examples"][0]} == {original, differing}

    source.write_bytes(SYNTHETIC_XML.replace(b"NL00ABNA0000001234", b"NL00ABNA0000011234"))
    store.import_file(source)
    with pytest.raises(ToolError, match="Several accounts share that suffix"):
        call(server, "abnamro_archive_transaction_totals", params)


def test_search_across_archives_reports_source_and_paginates(source, store):
    first = store.import_file(source).file_id
    source.write_bytes(SYNTHETIC_XML.replace(b"SYNTHETIC-2026", b"SYNTHETIC-OTHER"))
    second = store.import_file(source).file_id
    source.write_bytes(SYNTHETIC_XML.replace(b"0000001234", b"0000009876"))
    store.import_file(source)
    server = create_server(store)
    filters = {
        "account_last_four": "1234",
        "start_date": "2026-01-05",
        "end_date": "2026-01-06",
        "query": "synthetic-credit",
        "direction": "incoming",
        "limit": 1,
    }
    a = call(server, "abnamro_search_transactions", filters)
    b = call(server, "abnamro_search_transactions", {**filters, "offset": a["next_offset"]})
    assert a["total_matches"] == b["total_matches"] == 2
    assert b["next_offset"] is None
    assert {a["entries"][0]["file_id"], b["entries"][0]["file_id"]} == {first, second}
    for row in a["entries"] + b["entries"]:
        assert row["statement_index"] == 1
        assert row["account_last_four"] == "1234"
        assert row["entry"]["amount"] == "15.00"


def test_find_payment_evidence_distinguishes_booking_status_and_source_period(source, store):
    original = store.import_file(source).file_id
    source.write_bytes(
        SYNTHETIC_XML.replace(b"<Cd>BOOK</Cd>", b"<Cd>PDNG</Cd>").replace(
            b"2026-01-31T23:59:59", b"2026-01-29T23:59:59"
        )
    )
    pending = store.import_file(source).file_id
    server = create_server(store)
    request = {
        "account_last_four": "1234",
        "start_date": "2026-01-01",
        "end_date": "2026-01-31",
        "direction": "incoming",
        "amount": "15.00",
        "currency": "EUR",
        "query": "synthetic-credit",
    }
    result = call(server, "abnamro_find_payment_evidence", {"request": request})
    archive = result["archive"]
    assert archive["reported_period_coverage"] == "full"
    assert archive["uncovered_period_count"] == 0
    assert archive["booked_candidate_rows"] == archive["other_status_candidate_rows"] == 1
    assert archive["booked_candidates"][0]["file_id"] == original
    assert result["live"]["status"] == "not_requested"

    result = call(
        server, "abnamro_find_payment_evidence", {"request": {**request, "file_ids": [pending]}}
    )
    assert result["archive"]["reported_period_coverage"] == "partial"
    assert result["archive"]["uncovered_periods"] == [
        {"start_date": "2026-01-30", "end_date": "2026-01-31"}
    ]
    assert not result["archive"]["booked_candidates"]

    result = call(
        server,
        "abnamro_find_payment_evidence",
        {"request": {**request, "account_last_four": "4321"}},
    )
    assert result["archive"]["reported_period_coverage"] == "unproven"
    assert result["archive"]["statement_count"] == 2
    assert result["archive"]["uncovered_periods"] == [
        {"start_date": "2026-01-01", "end_date": "2026-01-31"}
    ]


def test_batch_details_match_their_own_reference_and_reconcile_to_the_booking(source, store):
    batch = SYNTHETIC_XML.replace(
        b"<TxDtls><RmtInf><Ustrd>Batch item A",
        b'<Btch><NbOfTxs>2</NbOfTxs></Btch><TxDtls><AmtDtls><TxAmt><Amt Ccy="EUR">8.00'
        b"</Amt></TxAmt></AmtDtls><RmtInf><Ustrd>Kenmerk: INV-8 Omschrijving: Installment A",
    ).replace(
        b"<TxDtls><RmtInf><Ustrd>Batch item B",
        b'<TxDtls><Amt Ccy="EUR">12.85</Amt><CdtDbtInd>DBIT</CdtDbtInd>'
        b"<RmtInf><Ustrd>Kenmerk: INV-12 Omschrijving: Installment B",
    )
    source.write_bytes(batch)
    valid_id = store.import_file(source).file_id
    source.write_bytes(batch.replace(b"12.85", b"12.86"))
    different_amount_id = store.import_file(source).file_id
    source.write_bytes(batch.replace(b"<NbOfTxs>2", b"<NbOfTxs>3"))
    missing_detail_id = store.import_file(source).file_id

    server = create_server(store)
    arguments = {"file_id": valid_id, "entry_sequence": 2, "limit": 1}
    first = call(server, "abnamro_transaction_details", arguments)
    second = call(server, "abnamro_transaction_details", {**arguments, "offset": 1})
    assert first["next_offset"] == 1 and second["next_offset"] is None
    assert first["source"]["entry"]["amount"] == "-20.85"
    assert first["detail_amount_coverage"] == "reconciled"
    (first_detail,) = first["details"]
    (second_detail,) = second["details"]
    assert (first_detail["amount"], first_detail["amount_source"]) == (
        "-8.00",
        "transaction_amount",
    )
    assert (second_detail["amount"], second_detail["amount_source"]) == ("-12.85", "detail_amount")
    for file_id, coverage in [
        (different_amount_id, "does_not_reconcile"),
        (missing_detail_id, "incomplete"),
    ]:
        details = call(server, "abnamro_transaction_details", {**arguments, "file_id": file_id})
        assert details["detail_amount_coverage"] == coverage

    request = {
        "account_last_four": "1234",
        "start_date": "2026-01-06",
        "end_date": "2026-01-06",
        "direction": "outgoing",
        "amount": "8.00",
        "currency": "EUR",
        "payment_reference": "INV-8",
    }
    evidence = call(server, "abnamro_find_payment_evidence", {"request": request})["archive"]
    assert evidence["booked_candidate_rows"] == 0
    assert evidence["booked_detail_candidate_rows"] == 1
    assert evidence["booked_detail_candidates"] == [
        {
            "file_id": valid_id,
            "statement_index": 1,
            "entry_sequence": 2,
            "booking_date": "2026-01-06",
            "batch_amount": "-20.85",
            "detail": first_detail,
        }
    ]
    wrong_reference = call(
        server,
        "abnamro_find_payment_evidence",
        {"request": {**request, "payment_reference": "INV-12"}},
    )["archive"]
    assert wrong_reference["booked_detail_candidate_rows"] == 0

    async def verify_protocol():
        async with create_connected_server_and_client_session(create_server(store)) as client:
            details = await client.call_tool("abnamro_transaction_details", arguments)
            assert not details.isError and details.structuredContent == first
            search = await client.call_tool("abnamro_find_payment_evidence", {"request": request})
            assert not search.isError and search.structuredContent["archive"] == evidence

    asyncio.run(verify_protocol())


def test_find_payment_evidence_reports_marked_returns_and_exact_reference_offsets(source, store):
    def row(direction, date, label, *, indicator="", reference="PAY-42", return_info=""):
        return f"""<Ntry>
            <Amt Ccy="EUR">15.00</Amt><CdtDbtInd>{direction}</CdtDbtInd>{indicator}
            <Sts>BOOK</Sts><BookgDt><Dt>{date}</Dt></BookgDt>
            <NtryDtls><TxDtls><Refs><EndToEndId>{reference}</EndToEndId></Refs>
            <RmtInf><Ustrd>{label}</Ustrd></RmtInf>{return_info}
            </TxDtls></NtryDtls>
        </Ntry>""".encode()

    entries = b"".join(
        [
            row("DBIT", "2026-01-05", "Invoice paid", indicator="<RvslInd>false</RvslInd>"),
            row("CRDT", "2026-01-06", "Original reversed", indicator="<RvslInd>1</RvslInd>"),
            row("CRDT", "2026-01-07", "Possible offset"),
            row("CRDT", "2026-01-08", "Unrelated offset", reference="PAY-420"),
            row(
                "DBIT",
                "2026-01-09",
                "Invoice returned",
                return_info="<RtrInf><Rsn><Cd>MS03</Cd></Rsn></RtrInf>",
            ),
            row("CRDT", "2026-02-01", "Outside the period", indicator="<RvslInd>true</RvslInd>"),
        ]
    )
    beginning, _, rest = SYNTHETIC_XML.partition(b"<Ntry>")
    _, ending = rest.split(b"</Stmt>", 1)
    source.write_bytes(beginning + entries + b"</Stmt>" + ending)
    file_id = store.import_file(source).file_id
    server = create_server(store)
    request = {
        "account_last_four": "1234",
        "start_date": "2026-01-01",
        "end_date": "2026-01-31",
        "direction": "outgoing",
        "amount": "15.00",
        "currency": "EUR",
    }
    result = call(
        server,
        "abnamro_find_payment_evidence",
        {"request": {**request, "query": "Invoice", "payment_reference": "PAY-42"}},
    )["archive"]
    assert result["booked_candidate_rows"] == 1
    assert result["booked_candidates"][0]["entry"]["reversal_indicator"] is False
    assert result["adjustment_candidate_rows"] == 3
    assert [item["evidence"] for item in result["adjustment_candidates"]] == [
        "bank_marked_return",
        "opposite_direction_exact_reference",
        "bank_marked_return",
    ]
    sources = [item["source"] for item in result["adjustment_candidates"]]
    assert all(item["file_id"] == file_id for item in sources)
    assert sources[0]["entry"]["reversal_indicator"] is True
    assert sources[2]["entry"]["has_return_information"] is True
    assert [item["entry"]["sequence"] for item in sources] == [2, 3, 5]
    without_reference = call(server, "abnamro_find_payment_evidence", {"request": request})[
        "archive"
    ]
    assert without_reference["adjustment_candidate_rows"] == 2


def test_statement_chain_checks_matching_gaps_conflicts_and_duplicate_anchors(source, store):
    rows = [
        ("2025-12-31", "2026-01-02", 100, 110, 10),
        ("2026-01-02", "2026-01-04", 110, 113, 3),
        ("2026-01-02", "2026-01-04", 110, 113, 3),
        ("2026-01-04", "2026-01-05", 113, 115, 2),
        ("2026-01-06", "2026-01-07", 115, 120, 5),
        ("2026-01-07", "2026-01-08", 119, 122, 3),
        ("2026-01-08", "2026-01-09", 122, 126, 4),
        ("2026-01-08", "2026-01-09", 122, 127, 5),
        ("2026-01-09", "2026-01-10", 126, 130, 3),
        ("2026-01-10", "2026-01-11", 130, 131, 1),
        ("2026-01-11", "2026-01-12", 131, 133, 2),
    ]
    statements = []
    for index, (opening_date, closing_date, opening, closing, credit) in enumerate(rows):
        statements.append(
            f"""
            <Stmt>
              <Id>synthetic-{index}</Id><Acct><Id><IBAN>NL00ABNA0000001234</IBAN></Id></Acct>
              <Bal>
                <Tp><CdOrPrtry><Cd>PRCD</Cd></CdOrPrtry></Tp>
                <Amt Ccy="EUR">{opening}</Amt><CdtDbtInd>CRDT</CdtDbtInd>
                <Dt><Dt>{opening_date}</Dt></Dt>
              </Bal>
              <Bal>
                <Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp>
                <Amt Ccy="EUR">{closing}</Amt><CdtDbtInd>CRDT</CdtDbtInd>
                <Dt><Dt>{closing_date}</Dt></Dt>
              </Bal>
              <Ntry>
                <Amt Ccy="EUR">{credit}</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts>
                <BookgDt><Dt>{closing_date}</Dt></BookgDt>
              </Ntry>
            </Stmt>
            """
        )
    document = (
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt>'
        + "".join(statements)
        + "</BkToCstmrStmt></Document>"
    )
    source.write_text(document)
    saved = store.import_file(source)
    server = create_server(store)
    request = {
        "account_last_four": "1234",
        "start_date": "2026-01-01",
        "end_date": "2026-01-12",
        "file_ids": [saved.file_id],
    }
    first = call(server, "abnamro_audit_statement_chain", {"request": request, "limit": 1})
    assert first["currencies"] == [
        {
            "currency": "EUR",
            "statement_anchors": 7,
            "duplicate_anchors": 1,
            "first_previous_closing_date": "2025-12-31",
            "last_closing_date": "2026-01-12",
            "verified_links": 3,
        }
    ]
    assert first["unusable_currency_rows"] == 1
    assert first["total_issues"] == 3 and first["next_offset"] == 1
    assert first["issues"][0]["reason"] == "missing_previous_close"
    assert first["issues"][0]["balances_match"] is True
    assert first["issues"][0]["current"]["previous_closing_date"] == "2026-01-06"
    assert first["issues"][0]["previous"]["file_id"] == saved.file_id
    assert first["total_connected_segments"] == 2
    assert first["connected_segments_next_offset"] == 1
    (segment,) = first["connected_segments"]
    assert segment["first"]["previous_closing_date"] == "2025-12-31"
    assert segment["last"]["closing_date"] == "2026-01-05"
    assert segment["first"]["file_id"] == segment["last"]["file_id"] == saved.file_id
    assert segment["verified_links"] == 2
    remainder = call(
        server,
        "abnamro_audit_statement_chain",
        {"request": request, "offset": first["next_offset"]},
    )
    assert [issue["reason"] for issue in remainder["issues"]] == [
        "balance_mismatch",
        "conflicting_closing_date",
    ]
    assert remainder["issues"][0]["balances_match"] is False
    assert remainder["next_offset"] is None
    (segment,) = remainder["connected_segments"]
    assert segment["first"]["previous_closing_date"] == "2026-01-10"
    assert segment["last"]["closing_date"] == "2026-01-12"
    assert segment["verified_links"] == 1
    assert remainder["connected_segments_next_offset"] is None


def test_statement_coverage_finds_and_paginates_gaps_in_declared_periods(source, store):
    original = (
        b"<FrToDt><FrDtTm>2026-01-01T00:00:00</FrDtTm><ToDtTm>2026-01-31T23:59:59</ToDtTm></FrToDt>"
    )
    files = []
    for since, through in [(1, 10), (11, 15), (17, 21)]:
        period = (
            f"<FrToDt><FrDtTm>2026-01-{since:02d}T00:00:00</FrDtTm>"
            f"<ToDtTm>2026-01-{through:02d}T23:59:59</ToDtTm></FrToDt>"
        ).encode()
        source.write_bytes(SYNTHETIC_XML.replace(original, period))
        files.append(store.import_file(source).file_id)
    source.write_bytes(SYNTHETIC_XML.replace(original, b""))
    undated = store.import_file(source)
    request = {
        "account_last_four": "1234",
        "start_date": "2025-12-30",
        "end_date": "2026-01-24",
    }
    server = create_server(store)
    first = call(server, "abnamro_statement_coverage", {"request": request, "limit": 1})
    assert first["reported_period_coverage"] == "partial"
    assert first["statement_count"] == 4 and first["statements_without_period"] == 1
    assert first["overlapping_reported_periods"] == first["uncovered_period_count"] == 3
    assert first["uncovered_periods"] == [{"start_date": "2025-12-30", "end_date": "2025-12-31"}]
    assert first["next_offset"] == 1
    remaining = call(
        server, "abnamro_statement_coverage", {"request": request, "offset": first["next_offset"]}
    )
    assert remaining["uncovered_periods"] == [
        {"start_date": "2026-01-16", "end_date": "2026-01-16"},
        {"start_date": "2026-01-22", "end_date": "2026-01-24"},
    ]
    assert remaining["next_offset"] is None

    covered = call(
        server,
        "abnamro_statement_coverage",
        {
            "request": {
                **request,
                "start_date": "2026-01-01",
                "end_date": "2026-01-15",
                "file_ids": files[:2],
            }
        },
    )
    assert covered["reported_period_coverage"] == "full" and not covered["uncovered_periods"]

    only_undated = call(
        server,
        "abnamro_statement_coverage",
        {"request": {**request, "file_ids": [undated.file_id]}},
    )
    assert only_undated["reported_period_coverage"] == "unproven"
    assert only_undated["uncovered_periods"] == [
        {"start_date": request["start_date"], "end_date": request["end_date"]}
    ]
    assert only_undated["export_selections"]["status"] == "unproven"
    for since, through in [
        (request["start_date"], request["end_date"]),
        ("2026-01-05", "2026-01-05"),
    ]:
        record_export_receipt(
            store.directory,
            undated,
            "1234",
            ExportRequest.model_validate(
                {"account_id": "a" * 32, "start_date": since, "end_date": through}
            ),
        )
    with_receipts = call(
        server,
        "abnamro_statement_coverage",
        {"request": {**request, "file_ids": [undated.file_id]}},
    )
    assert with_receipts["reported_period_coverage"] == "unproven"
    assert with_receipts["export_selections"] == {
        "status": "full",
        "overlapping_receipts": 2,
        "unverifiable_receipts": 1,
        "unreadable_receipt_sources": 0,
        "uncovered_period_count": 0,
        "uncovered_periods": [],
        "next_offset": None,
    }


def test_compare_snapshot_to_archive_reports_candidates_and_scope(source, store):
    original = store.import_file(source).file_id
    source.write_bytes(SYNTHETIC_XML.replace(b"SYNTHETIC-2026", b"OVERLAPPING-2026"))
    overlapping = store.import_file(source).file_id
    source.write_bytes(SYNTHETIC_XML.replace(b"0000001234", b"0001001234"))
    store.import_file(source)

    receipt_store = SoftTokenStore(store.directory.parent / "soft-token")
    entry = {
        "transaction_timestamp": "2026-01-05T12:00:00",
        "booking_date": "2026-01-05",
        "amount": "15.00",
        "currency": "EUR",
        "description_lines": [],
        "counterparty": "",
        "payment_status": "DEFAULT",
    }
    snapshot = SoftTokenSnapshot.model_validate(
        {
            "account_last_four": "1234",
            "account_number": "0000001234",
            "fetched_at": "2026-01-10T00:00:00Z",
            "pages_read": 1,
            "has_more": True,
            "clear_cache_requested": False,
            "entries": [
                entry,
                {**entry, "booking_date": "2026-01-06", "amount": "-20.85"},
                {**entry, "amount": "-15.00"},
                {**entry, "booking_date": "2026-02-01", "amount": "23.00"},
                {**entry, "payment_status": "PENDING"},
                {**entry, "booking_date": None},
            ],
        }
    )
    receipt = receipt_store.save(snapshot)
    server = create_server(store)
    tool = "abnamro_compare_snapshot_to_archive"
    arguments = {"snapshot_id": receipt.snapshot_id, "file_ids": [original], "limit": 2}
    first = call(server, tool, arguments)
    assert first["account_identity"] == "verified"
    assert first["source"]["has_more"] is True
    assert first["archive_statement_count"] == 1 and first["excluded_snapshot_rows"] == 2
    assert first["single_candidate_groups"] == 2 and first["no_candidate_groups"] == 2
    assert first["no_candidate_coverage"] == {"covered": 1, "outside_reported_periods": 1}
    assert first["groups"][0]["outcome"] == "no_candidate"
    assert first["groups"][0]["archive_date_coverage"] == "covered"
    assert first["groups"][1]["snapshot_positions"] == [1]
    assert first["groups"][1]["archive_locations"] == [
        {"file_id": original, "statement_index": 1, "sequence": 1}
    ]
    second = call(server, tool, {**arguments, "offset": first["next_offset"]})
    assert second["next_offset"] is None and second["groups"][0]["snapshot_positions"] == [2]
    assert second["groups"][1]["archive_date_coverage"] == "outside_reported_periods"
    assert second["no_candidate_coverage"] == first["no_candidate_coverage"]

    multiple = call(server, tool, {"snapshot_id": receipt.snapshot_id})
    assert multiple["archive_statement_count"] == multiple["ambiguous_groups"] == 2
    assert {location["file_id"] for location in multiple["groups"][1]["archive_locations"]} == {
        original,
        overlapping,
    }
    legacy = receipt_store.save(snapshot.model_copy(update={"account_number": None}))
    with pytest.raises(ToolError, match="Several accounts share that suffix"):
        call(server, tool, {"snapshot_id": legacy.snapshot_id})
    selected_legacy = call(server, tool, {**arguments, "snapshot_id": legacy.snapshot_id})
    assert selected_legacy["account_identity"] == "suffix_only"

    source.write_bytes(
        SYNTHETIC_XML.replace(
            b"<FrToDt><FrDtTm>2026-01-01T00:00:00</FrDtTm><ToDtTm>2026-01-31T23:59:59</ToDtTm></FrToDt>",
            b"",
        )
    )
    undated_export = store.import_file(source)
    without_period = {**arguments, "file_ids": [undated_export.file_id], "limit": 4}
    unproven = call(server, tool, without_period)
    assert unproven["no_candidate_coverage"] == {"unproven": 2}
    assert unproven["groups"][0]["archive_date_coverage"] == "unproven"
    assert unproven["groups"][0]["export_selection_covers_date"] is None
    request = ExportRequest(account_id="a" * 32, start_date="2026-01-01", end_date="2026-01-31")
    record_export_receipt(store.directory, undated_export, "1234", request)
    record_export_receipt(
        store.directory,
        undated_export,
        "1234",
        ExportRequest(account_id="a" * 32, start_date="2026-01-20", end_date="2026-02-02"),
    )
    with_receipt = call(server, tool, without_period)
    assert with_receipt["no_candidate_coverage"] == {"unproven": 2}
    assert with_receipt["no_candidate_groups_in_export_selection"] == 1
    assert with_receipt["groups"][0]["export_selection_covers_date"] is True
    assert with_receipt["groups"][-1]["export_selection_covers_date"] is False


def test_archived_mutations_can_be_selected_by_iso_transaction_family(source, store):
    code = b"<BkTxCd><Domn><Cd>PMNT</Cd><Fmly><Cd>RDDT</Cd><SubFmlyCd>ESDD</SubFmlyCd></Fmly></Domn></BkTxCd>"
    source.write_bytes(
        SYNTHETIC_XML.replace(b"<BookgDt><DtTm>2026-01-06", code + b"<BookgDt><DtTm>2026-01-06")
    )
    file_id = store.import_file(source).file_id
    server = create_server(store)
    filters = {"bank_transaction_families": ["RDDT", "IDDT"], "direction": "outgoing"}
    result = call(server, "abnamro_search_transactions", {"account_last_four": "1234", **filters})
    assert result["total_matches"] == 1
    (row,) = result["entries"]
    assert row["entry"]["bank_transaction_code"] == {
        "domain": "PMNT",
        "family": "RDDT",
        "subfamily": "ESDD",
    }
    assert row["entry"]["status"] == "BOOK"
    totals = call(server, "abnamro_transaction_totals", {"file_id": file_id, **filters})
    assert totals["total_matches"] == 1 and totals["currencies"][0]["outgoing"] == "20.85"
    uncoded = call(server, "abnamro_transactions", {"file_id": file_id, "direction": "incoming"})
    assert "bank_transaction_code" not in uncoded["entries"][0]


def test_archive_family_totals_deduplicate_and_check_for_conflicts_outside_filter(source, store):
    code = b"<BkTxCd><Domn><Cd>PMNT</Cd><Fmly><Cd>RDDT</Cd><SubFmlyCd>ESDD</SubFmlyCd></Fmly></Domn></BkTxCd>"
    with_code = SYNTHETIC_XML.replace(
        b"2026-01-06T14:00:00+01:00</DtTm></BookgDt>",
        b"2026-01-06T14:00:00+01:00</DtTm></BookgDt><AcctSvcrRef>synthetic-debit</AcctSvcrRef>"
        + code,
    )
    source.write_bytes(with_code)
    original = store.import_file(source).file_id
    source.write_bytes(with_code.replace(b"SYNTHETIC-2026", b"OVERLAPPING-2026"))
    duplicate = store.import_file(source).file_id
    source.write_bytes(
        with_code.replace(b"SYNTHETIC-2026", b"CONFLICT-2026").replace(b"RDDT", b"ICDT")
    )
    conflict = store.import_file(source).file_id
    server = create_server(store)
    tool = "abnamro_archive_transaction_totals"
    params = {
        "account_last_four": "1234",
        "start_date": "2026-01-01",
        "end_date": "2026-01-31",
        "bank_transaction_families": ["RDDT"],
    }
    result = call(server, tool, {**params, "file_ids": [original, duplicate]})
    assert result["booked_rows_found"] == 2 and result["duplicate_rows_removed"] == 1
    assert result["booked_rows_without_bank_transaction_code"] == 2
    assert result["currencies"][0]["outgoing"] == "20.85"

    result = call(server, tool, {**params, "file_ids": [original, duplicate, conflict]})
    assert result["conflicting_reference_groups"] == 1
    assert result["conflicting_rows_excluded"] == 2 and not result["currencies"]
    assert {row["file_id"] for row in result["conflict_examples"][0]} == {
        original,
        duplicate,
        conflict,
    }


def test_find_payment_evidence_checks_a_selected_app_code_snapshot_offline(source, store):
    imported = store.import_file(source)
    entry = {
        "transaction_timestamp": "2026-01-04T18:45:00",
        "booking_date": "2026-01-05",
        "amount": "15.00",
        "currency": "EUR",
        "counterparty": "Synthetic sender",
        "description_lines": ["Synthetic credit"],
    }
    rejected = {
        **entry,
        "transaction_timestamp": "2026-01-05T13:00:00",
        "booking_date": None,
        "payment_status": "REJECTED",
    }
    snapshots = SoftTokenStore(store.directory.parent / "soft-token")
    saved = snapshots.save(
        SoftTokenSnapshot.model_validate(
            {
                "account_last_four": "1234",
                "fetched_at": "2026-01-06T09:30:00Z",
                "pages_read": 1,
                "has_more": True,
                "clear_cache_requested": True,
                "entries": [
                    entry,
                    {**entry, "booking_date": None},
                    {**entry, "currency": "USD"},
                    rejected,
                ],
            }
        )
    )
    request = {
        "account_last_four": "1234",
        "app_code_snapshot_id": saved.snapshot_id,
        "start_date": "2026-01-05",
        "end_date": "2026-01-05",
        "direction": "incoming",
        "amount": "15.00",
        "currency": "EUR",
        "query": "Synthetic credit",
    }
    server = create_server(store)
    result = call(server, "abnamro_find_payment_evidence", {"request": request})
    assert result["live"]["status"] == result["recent_mutations"]["status"] == "not_requested"
    assert result["archive"]["booked_candidates"][0]["file_id"] == imported.file_id
    snapshot = result["app_code_snapshot"]
    assert snapshot["status"] == "available"
    assert snapshot["account_identity"] == "suffix_only"
    assert snapshot["snapshot_id"] == saved.snapshot_id
    assert snapshot["observed_at"] == "2026-01-06T09:30:00Z"
    assert snapshot["has_more"] and snapshot["clear_cache_requested"]
    assert snapshot["pages_read"] == snapshot["candidate_count"] == 1
    assert snapshot["filter_coverage"]["matching_rows_without_date"] == 2
    assert snapshot["candidates"][0]["booking_date"] == "2026-01-05"
    assert snapshot["status_candidate_count_without_booking_date"] == 1
    assert snapshot["status_candidates_without_booking_date"][0]["payment_status"] == "REJECTED"

    reference = call(
        server,
        "abnamro_find_payment_evidence",
        {"request": {**request, "payment_reference": "RF-SYNTHETIC"}},
    )["app_code_snapshot"]
    assert reference["status"] == "reference_unavailable" and not reference["candidates"]
    assert not reference["status_candidates_without_booking_date"]
    assert reference["snapshot_id"] == saved.snapshot_id

    _, original = snapshots.read(saved.snapshot_id)
    constrained = snapshots.save(
        original.model_copy(
            update={
                "bank_amount_search": BankAmountSearch.model_validate(
                    {"amount": "15.00", "direction": "incoming"}
                )
            }
        )
    )
    outside = call(
        server,
        "abnamro_find_payment_evidence",
        {
            "request": {
                **request,
                "app_code_snapshot_id": constrained.snapshot_id,
                "amount": "16.00",
            }
        },
    )["app_code_snapshot"]
    assert outside["status"] == "outside_bank_amount_search"
    assert outside["bank_amount_search"] == {"amount": "15.00", "direction": "incoming"}
    assert outside["filter_coverage"] is None and not outside["candidates"]

    with pytest.raises(ToolError, match="different account"):
        call(
            server,
            "abnamro_find_payment_evidence",
            {"request": {**request, "account_last_four": "4321"}},
        )


def test_payment_evidence_distinguishes_accounts_with_the_same_suffix(source, store, monkeypatch):
    intended = "0000001234"
    other = "0001001234"
    imported = store.import_file(source)
    other_source = source.with_name("other.xml")
    other_source.write_bytes(SYNTHETIC_XML.replace(intended.encode(), other.encode()))
    store.import_file(other_source)

    snapshots = SoftTokenStore(store.directory.parent / "soft-token")
    legacy = SoftTokenSnapshot.model_validate(
        {
            "account_last_four": "1234",
            "fetched_at": "2026-01-06T09:30:00Z",
            "pages_read": 1,
            "has_more": False,
            "clear_cache_requested": False,
            "entries": [
                {
                    "transaction_timestamp": "2026-01-05T13:00:00",
                    "booking_date": "2026-01-05",
                    "amount": "15.00",
                    "currency": "EUR",
                    "counterparty": "Synthetic sender",
                    "description_lines": [],
                }
            ],
        }
    )
    saved = snapshots.save(
        SoftTokenSnapshot.model_validate({**legacy.model_dump(), "account_number": intended})
    )
    request = {
        "account_last_four": "1234",
        "app_code_snapshot_id": saved.snapshot_id,
        "start_date": "2026-01-05",
        "end_date": "2026-01-05",
        "direction": "incoming",
        "amount": "15.00",
        "currency": "EUR",
    }
    server = create_server(store)
    result = call(server, "abnamro_find_payment_evidence", {"request": request})
    assert result["app_code_snapshot"]["account_identity"] == "verified"
    assert result["app_code_snapshot"]["candidate_count"] == 1
    assert result["archive"]["statement_count"] == 1
    assert result["archive"]["booked_candidates"][0]["file_id"] == imported.file_id
    assert intended not in json.dumps(result) and other not in json.dumps(result)

    paired = {**request, "account_id": "a" * 32}
    monkeypatch.setattr(LoginSession, "_account_number", lambda _session, _account_id: intended)
    paired_result = call(server, "abnamro_find_payment_evidence", {"request": paired})
    assert paired_result["app_code_snapshot"] == result["app_code_snapshot"]

    monkeypatch.setattr(LoginSession, "_account_number", lambda _session, _account_id: other)
    with pytest.raises(ToolError, match="different account"):
        call(server, "abnamro_find_payment_evidence", {"request": paired})

    saved_legacy = snapshots.save(legacy)
    result = call(
        server,
        "abnamro_find_payment_evidence",
        {"request": {**paired, "app_code_snapshot_id": saved_legacy.snapshot_id}},
    )
    snapshot = result["app_code_snapshot"]
    assert snapshot["status"] == "account_unverified"
    assert snapshot["account_identity"] == "suffix_only" and not snapshot["candidates"]


def test_browser_export_selections_survive_new_server_and_stay_separate_from_reported_periods(
    source, store, monkeypatch
):
    pytest.importorskip("playwright.async_api")
    source.write_bytes(
        SYNTHETIC_XML.replace(
            b"<Stmt><Id>SECOND</Id><Acct><Id><IBAN>NL00ABNA0000004321</IBAN></Id></Acct></Stmt>",
            b"",
        ).replace(
            b"<FrToDt><FrDtTm>2026-01-01T00:00:00</FrDtTm><ToDtTm>2026-01-31T23:59:59</ToDtTm></FrToDt>",
            b"",
        )
    )
    file_id = store.import_file(source).file_id
    assert (
        call(create_server(store), "abnamro_list_export_receipts", {"file_id": file_id})[
            "total_receipts"
        ]
        == 0
    )

    async def no_op(*_args):
        pass

    async def accounts(_page):
        return {"0000001234": object()}

    async def save_download(_page, _account, _request):
        return source

    async def signed_in():
        return SimpleNamespace(bring_to_front=no_op)

    for symbol in ("_continue_session_warning", "open_transactions", "select_camt_format"):
        monkeypatch.setattr(f"abnamro_mcp.login.{symbol}", no_op)
    monkeypatch.setattr("abnamro_mcp.login.bank_accounts", accounts)
    monkeypatch.setattr("abnamro_mcp.login.download_transactions", save_download)
    session = LoginSession(store)
    account_id = "a" * 32
    session._account_ids["0000001234"] = account_id
    monkeypatch.setattr(session, "_signed_in_page", signed_in)
    for start, end, outside in (
        ("2026-01-04", "2026-01-07", False),
        ("2026-01-06", "2026-01-06", True),
    ):
        request = ExportRequest.model_validate(
            {"account_id": account_id, "start_date": start, "end_date": end}
        )
        archived = asyncio.run(session.export(request))
        assert archived.file_id == file_id
        assert archived.archive_observation is not None
        assert archived.archive_observation.dates_outside_selection is outside

    server = create_server(StatementStore(store.directory))
    listing = call(server, "abnamro_list_export_receipts", {"file_id": file_id, "limit": 1})
    assert listing["total_receipts"] == 2 and listing["next_offset"] == 1
    assert listing["receipts"][0]["start_date"] == "2026-01-06"
    assert listing["receipts"][0]["archive_observation"]["first_booking_date"] == "2026-01-05"
    request = {
        "account_last_four": "1234",
        "start_date": "2026-01-06",
        "end_date": "2026-01-06",
        "amount": "20.85",
        "direction": "outgoing",
        "currency": "EUR",
    }
    evidence = call(server, "abnamro_find_payment_evidence", {"request": request})["archive"]
    assert evidence["reported_period_coverage"] == "unproven"
    assert evidence["overlapping_export_receipts"] == 2
    assert evidence["booked_candidate_rows"] == 1

    def unavailable(*_args):
        raise StatementError("Synthetic receipt storage failure.")

    monkeypatch.setattr("abnamro_mcp.export_receipts.write_private_export", unavailable)
    retry = ExportRequest.model_validate(
        {"account_id": account_id, "start_date": "2026-01-05", "end_date": "2026-01-08"}
    )
    assert asyncio.run(session.export(retry)).archive_observation is None
    assert store.statements(file_id)[0].summary.entry_count == 2
    assert call(server, "abnamro_list_export_receipts", {"file_id": file_id})["total_receipts"] == 2

    corrupt = next((store.directory / "export-receipts").glob("*.json"))
    corrupt.write_bytes(b"corrupt receipt")
    with pytest.raises(ToolError, match="receipt failed its SHA-256 integrity check"):
        call(server, "abnamro_list_export_receipts", {"file_id": file_id})
    evidence = call(server, "abnamro_find_payment_evidence", {"request": request})["archive"]
    assert evidence["unreadable_receipt_sources"] == 1
    assert evidence["booked_candidate_rows"] == 1


def test_archived_payment_references_are_typed_and_can_be_matched_exactly(source, store):
    source.write_bytes(
        SYNTHETIC_XML.replace(
            b"<TxDtls><RmtInf><Ustrd>Synthetic credit",
            b"<TxDtls><Refs><EndToEndId>PAY-1234</EndToEndId>"
            b"<AcctSvcrRef>synthetic-credit</AcctSvcrRef></Refs><RmtInf><Ustrd>Synthetic credit",
        ).replace(
            b"<TxDtls><RmtInf><Ustrd>Batch item B</Ustrd></RmtInf></TxDtls>",
            b"<TxDtls><Refs><EndToEndId> NOTPROVIDED </EndToEndId><MndtId>PAY-123</MndtId></Refs>"
            b"<RmtInf><Ustrd>Batch item B</Ustrd><Strd><CdtrRefInf><Ref>RF-DEMO</Ref></CdtrRefInf>"
            b"<RfrdDocInf><Nb>INVOICE-42</Nb></RfrdDocInf></Strd></RmtInf></TxDtls>",
        )
    )
    file_id = store.import_file(source).file_id
    server = create_server(store)
    broad = call(server, "abnamro_search_transactions", {"query": "pay-123"})
    assert broad["total_matches"] == 2
    assert broad["entries"][0]["entry"]["payment_references"] == [
        {"kind": "end_to_end", "value": "PAY-1234", "detail_index": 1}
    ]
    exact = call(server, "abnamro_search_transactions", {"payment_reference": "  pay-123 "})
    assert exact["total_matches"] == 1
    entry = exact["entries"][0]["entry"]
    assert entry["amount"] == "-20.85" and entry["detail_count"] == 2
    assert entry["payment_references"] == [
        {"kind": "mandate", "value": "PAY-123", "detail_index": 2},
        {"kind": "creditor", "value": "RF-DEMO", "detail_index": 2},
        {"kind": "document", "value": "INVOICE-42", "detail_index": 2},
    ]
    for reference, count in [("INVOICE-42", 1), ("RF-DEMO", 1), ("PAY-12", 0), ("NOTPROVIDED", 0)]:
        result = call(
            server, "abnamro_transactions", {"file_id": file_id, "payment_reference": reference}
        )
        assert result["total_matches"] == count

    request = {
        "account_last_four": "1234",
        "start_date": "2026-01-01",
        "end_date": "2026-01-31",
        "direction": "outgoing",
        "amount": "20.85",
        "currency": "EUR",
        "payment_reference": "PAY-123",
    }
    result = call(server, "abnamro_find_payment_evidence", {"request": request})
    assert result["archive"]["booked_candidates"][0]["entry"] == entry
    total = call(
        server, "abnamro_transaction_totals", {"file_id": file_id, "payment_reference": "PAY-123"}
    )
    assert total["currencies"][0]["net"] == "-20.85"


def test_archived_payment_references_include_unstructured_remittance(source, store):
    source.write_bytes(
        SYNTHETIC_XML.replace(
            b"<Ustrd>Synthetic credit</Ustrd>",
            b"<Ustrd>Kenmerk: Invoice-2026-007   Omschrijving: Installation</Ustrd>",
        )
        .replace(b"<Ustrd>Batch item A</Ustrd>", b"<Ustrd>Order 19 A</Ustrd>")
        .replace(b"<Ustrd>Batch item B</Ustrd>", b"<Ustrd>NONREF</Ustrd>")
    )
    file_id = store.import_file(source).file_id
    server = create_server(store)
    expected = call(
        server, "abnamro_search_transactions", {"payment_reference": "  invoice-2026-007  "}
    )
    (matching,) = expected["entries"]
    assert matching["entry"]["payment_references"] == [
        {"kind": "unstructured_payment_reference", "value": "Invoice-2026-007", "detail_index": 1}
    ]
    assert "unstructured_remittance" not in matching["entry"]

    for reference, count in [
        ("order 19 a", 1),
        ("order 19", 0),
        ("Installation", 0),
        ("NONREF", 0),
    ]:
        listing = call(
            server, "abnamro_transactions", {"file_id": file_id, "payment_reference": reference}
        )
        assert listing["total_matches"] == count

    evidence = call(
        server,
        "abnamro_find_payment_evidence",
        {
            "request": {
                "account_last_four": "1234",
                "start_date": "2026-01-05",
                "end_date": "2026-01-05",
                "direction": "incoming",
                "amount": "15.00",
                "currency": "EUR",
                "payment_reference": "Invoice-2026-007",
            }
        },
    )
    assert evidence["archive"]["booked_candidates"] == [matching]


def test_import_bank_zip_uses_stable_indices_and_preserves_original(tmp_path, store):
    source = tmp_path / "download"
    with ZipFile(source, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("first.xml", SYNTHETIC_XML)
        archive.writestr("second.xml", SYNTHETIC_XML.replace(b"4321", b"0009"))
        archive.writestr("repeated.xml", SYNTHETIC_XML)
    exported = store.import_file(source)
    assert store.import_file(source) == exported
    assert store.file_ids() == [exported.file_id]
    assert [(row.index, row.account_last_four) for row in exported.statements] == [
        (1, "1234"),
        (2, "4321"),
        (3, "1234"),
        (4, "0009"),
    ]
    saved = store.directory / f"{exported.file_id}.zip"
    assert saved.read_bytes() == source.read_bytes()
    args = {"file_id": exported.file_id, "statement_index": 4}
    assert call(create_server(store), "abnamro_balances", args)["account_last_four"] == "0009"


def test_invalid_or_oversized_zip_is_never_archived(tmp_path, store, monkeypatch):
    source = tmp_path / "statement.zip"
    with ZipFile(source, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("one.xml", SYNTHETIC_XML)
        archive.writestr("unexpected.pdf", b"invalid")
    with pytest.raises(StatementError, match="only XML"):
        store.import_file(source)
    monkeypatch.setattr("abnamro_mcp.statements.MAX_FILE_BYTES", len(SYNTHETIC_XML) * 2 - 1)
    with ZipFile(source, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("one.xml", SYNTHETIC_XML)
        archive.writestr("two.xml", SYNTHETIC_XML)
    with pytest.raises(StatementError, match="uncompressed"):
        store.import_file(source)
    assert store.file_ids() == []


def test_targeted_download_rejects_a_file_for_another_account(source, store):
    with pytest.raises(StatementError, match="selected account"):
        store.import_file(source, expected_account="0000001234")
    assert store.file_ids() == []


def test_archived_closing_balance_reports_date_sources_and_conflicts(source, store):
    first = store.import_file(source)
    server = create_server(store)
    tool = "abnamro_closing_balance_at_date"
    search = {"account_last_four": "1234", "as_of": "2026-01-31"}

    (exact,) = call(server, tool, search)["balances"]
    assert (exact["status"], exact["amount"], exact["balance_date"]) == (
        "exact",
        "94.15",
        "2026-01-31",
    )
    assert exact["evidence"][0]["file_id"] == first.file_id
    assert exact["evidence"][0]["statement_index"] == 1

    later = {**search, "as_of": "2026-02-01"}
    assert call(server, tool, later)["balances"] == []
    (earlier,) = call(server, tool, {**later, "include_earlier": True})["balances"]
    assert (earlier["status"], earlier["balance_date"]) == ("earlier", "2026-01-31")
    assert call(server, tool, {**search, "as_of": "2026-01-01"})["balances"] == []

    source.write_bytes(SYNTHETIC_XML.replace(b"94.15", b"95.15"))
    second = store.import_file(source)
    (conflict,) = call(server, tool, search)["balances"]
    assert (conflict["status"], conflict["amount"], conflict["evidence_count"]) == (
        "conflict",
        None,
        2,
    )
    assert {row["file_id"] for row in conflict["evidence"]} == {first.file_id, second.file_id}

    source.write_bytes(SYNTHETIC_XML.replace(b"NL00ABNA0000001234", b"NL00ABNA0000011234"))
    store.import_file(source)
    with pytest.raises(ToolError, match="Several archived accounts"):
        call(server, tool, search)
    assert call(server, tool, {**search, "file_id": first.file_id})["balances"] == [exact]


def test_statement_audit_separates_differences_from_missing_evidence(source, store):
    original = store.import_file(source)
    source.write_bytes(SYNTHETIC_XML.replace(b"OPBD", b"PRCD").replace(b"94.15", b"95.15"))
    adjusted = store.import_file(source)
    source.write_bytes(SYNTHETIC_XML.replace(b"<Sts>BOOK</Sts>", b"<Sts>UNKNOWN</Sts>"))
    unknown = store.import_file(source)
    server = create_server(store)

    page = call(server, "abnamro_audit_statements", {"file_id": original.file_id})
    assert page["balanced_statements"] == page["unverifiable_statements"] == 1
    assert page["statements"][0]["currencies"][0]["difference"] == "0.00"
    assert page["statements"][1]["currencies"] == []

    differences = call(
        server,
        "abnamro_audit_statements",
        {
            "outcome": "difference",
            "account_last_four": "1234",
            "limit": 1,
        },
    )
    assert differences["total_statements"] == 3
    assert differences["total_matches"] == 1
    assert differences["next_offset"] is None
    finding = differences["statements"][0]
    assert finding["file_id"] == adjusted.file_id and finding["statement_index"] == 1
    assert finding["currencies"][0]["opening"]["kind"] == "PRCD"
    assert finding["currencies"][0]["difference"] == "1.00"

    incomplete = call(server, "abnamro_audit_statements", {"file_id": unknown.file_id})
    currency = incomplete["statements"][0]["currencies"][0]
    assert currency["reason"] == "unknown_entry_status"
    assert currency["difference"] is None


def test_targeted_download_receipt_identifies_the_saved_source(source, store, monkeypatch):
    pytest.importorskip("playwright.async_api")
    source.write_bytes(
        SYNTHETIC_XML.replace(
            b"<Stmt><Id>SECOND</Id><Acct><Id><IBAN>NL00ABNA0000004321</IBAN></Id></Acct></Stmt>",
            b"",
        )
    )
    session = LoginSession(store)
    account_number = "0000001234"
    account_id = "a" * 32
    session._account_ids[account_number] = account_id

    async def nothing(*_args):
        return None

    async def signed_in():
        return SimpleNamespace(bring_to_front=nothing)

    async def available(_page):
        return {account_number: SimpleNamespace(number=account_number)}

    async def download(_page, account, request):
        assert account.number == account_number and request.account_id == account_id
        return source

    monkeypatch.setattr(session, "_signed_in_page", signed_in)
    for operation in ("_continue_session_warning", "open_transactions", "select_camt_format"):
        monkeypatch.setattr(f"abnamro_mcp.login.{operation}", nothing)
    monkeypatch.setattr("abnamro_mcp.login.bank_accounts", available)
    monkeypatch.setattr("abnamro_mcp.login.download_transactions", download)
    request = ExportRequest.model_validate(
        {
            "account_id": account_id,
            "start_date": "2026-01-01",
            "end_date": "2026-01-31",
        }
    )
    receipt = asyncio.run(session.export(request))
    assert store.file_ids() == [receipt.file_id]
    assert receipt.account_last_four == "1234"
    assert (receipt.start_date, receipt.end_date) == (request.start_date, request.end_date)
    assert (receipt.statements, receipt.transactions) == (1, 2)


def test_live_trace_keeps_only_redacted_first_party_metadata():
    handlers = {}
    context = SimpleNamespace(on=handlers.__setitem__)
    stream = StringIO()
    _attach_trace(context, stream, pytest.fail)
    for url, resource_type in [
        ("https://www.abnamro.nl/accounts/IBAN?access_token=SECRET", "xhr"),
        ("https://login.abnamro.nl/authorize", "document"),
        ("https://example.net/accounts", "fetch"),
        ("https://www.abnamro.nl/assets/bundle.js", "script"),
    ]:
        handlers["response"](
            SimpleNamespace(
                url=url,
                status=200,
                request=SimpleNamespace(resource_type=resource_type, method="GET"),
            )
        )
    assert json.loads(stream.getvalue()) == {
        "host": "www.abnamro.nl",
        "method": "GET",
        "route": "/accounts/{segment}",
        "status": 200,
        "mime_type": "other",
        "observations": 1,
    }
    stream.seek(0)
    stream.truncate()
    handlers["response"](
        SimpleNamespace(
            url="https://www.abnamro.nl/paymentinstructions/single?status=SCHEDULED&accountNumber=PRIVATE",
            status=200,
            request=SimpleNamespace(resource_type="xhr", method="GET"),
        )
    )
    record = json.loads(stream.getvalue())
    assert record["route"] == "/paymentinstructions/single"
    assert record["payment_statuses"] == ["SCHEDULED"]
    assert "PRIVATE" not in stream.getvalue()


def test_open_session_imports_multiple_downloads_and_skips_wrong_format(source, store, monkeypatch):
    pytest.importorskip("playwright.async_api")
    invalid = source.with_suffix(".pdf")
    invalid.write_bytes(b"not a statement")
    second = source.with_name("second.xml")
    second.write_bytes(SYNTHETIC_XML.replace(b"4321", b"4322"))

    async def open_download_page(_context, _on_page, _accept_download, *, start_url):
        def download(path):
            async def get_path():
                return path

            return SimpleNamespace(path=get_path)

        queue = asyncio.Queue()
        for path in (source, invalid, second):
            queue.put_nowait(download(path))
        queue.put_nowait(None)
        return queue

    monkeypatch.setattr("abnamro_mcp.browser._open_download_page", open_download_page)
    results = []
    asyncio.run(_import_downloads(None, store, results.append))
    assert len(store.file_ids()) == 2
    assert results[0].file_id != results[2].file_id
    assert "CAMT.053 XML" in results[1]


@pytest.mark.parametrize(
    "export",
    [
        b"<html>not an export</html>",
        SYNTHETIC_XML.replace(b"ABNA", b"RABO"),
        SYNTHETIC_XML.replace(b"20.85", b"NaN"),
        b'<!DOCTYPE x [<!ENTITY file SYSTEM "file:///unreadable">]><x>&file;</x>',
    ],
)
def test_invalid_exports_are_rejected(export):
    with pytest.raises(StatementError):
        parse_statement(export)


@pytest.mark.parametrize("version", [b"01", b"02", b"08"])
def test_camt_schema_versions(version):
    assert (
        parse_statement(SYNTHETIC_XML.replace(b".001.08", b".001." + version))[0].summary.index == 1
    )


def test_har_summary_drops_secrets_and_nonbank_urls(tmp_path: Path):
    entry = {
        "request": {
            "url": "https://www.abnamro.nl/api/v1/accounts/PRIVATE-ID?token=SECRET",
            "method": "GET",
            "headers": [{"name": "Authorization", "value": "SECRET"}],
            "cookies": [{"name": "session", "value": "SECRET"}],
            "postData": {"text": "SECRET"},
        },
        "response": {
            "status": 200,
            "content": {"mimeType": "application/json; charset=utf-8", "text": "SECRET"},
        },
    }
    unrelated = {
        **entry,
        "request": {**entry["request"], "url": "https://abnamro.nl.example.org/accounts"},
    }
    private_host = {
        **entry,
        "request": {**entry["request"], "url": "https://private-name.abnamro.nl/payment"},
    }
    source = tmp_path / "example.har"
    source.write_text(json.dumps({"log": {"entries": [entry, entry, unrelated, private_host]}}))
    routes = summarize_har(source)
    assert len(routes) == 2 and routes[0].host == "*.abnamro.nl"
    assert routes[1].route == "/api/v1/accounts/{segment}" and routes[1].observations == 2
    output = str(routes)
    assert all(
        value not in output for value in ("SECRET", "PRIVATE-ID", "example.org", "private-name")
    )


def test_har_summary_distinguishes_known_payment_filters_and_masks_other_values(tmp_path):
    path = "/paymentinstructions/single"
    route = "https://www.abnamro.nl" + path
    base = route + "?accountNumber=SYNTHETIC-PRIVATE&access_token=SECRET&status="
    urls = [
        base + "REJECTED%2CINPROGRESS",
        base + "SCHEDULED%2CINPROGRESS%2CREJECTED",
        base + "REJECTED%2CSYNTHETIC-PRIVATE",
        base + "SCHEDULED&status=REJECTED",
        route + "/SYNTHETIC-PRIVATE?status=SCHEDULED",
    ]
    entries = [
        {
            "request": {"url": url, "method": "GET"},
            "response": {"status": 200, "content": {"mimeType": "application/json"}},
        }
        for url in urls
    ]
    source = tmp_path / "payments.har"
    source.write_text(json.dumps({"log": {"entries": entries}}))
    rows = summarize_har(source)
    filters = {row.payment_statuses: row.observations for row in rows if row.route == path}
    assert filters == {
        (): 2,
        ("INPROGRESS", "REJECTED"): 1,
        ("INPROGRESS", "REJECTED", "SCHEDULED"): 1,
    }
    assert any("{segment}" in row.route and not row.payment_statuses for row in rows)
    assert all(value not in str(rows) for value in ("SYNTHETIC-PRIVATE", "SECRET"))


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.abnamro.nl/ex", "www.abnamro.nl"),
        ("blob:https://www.abnamro.nl/export-id", "www.abnamro.nl"),
        ("https://abnamro.nl.evil.example/ex", None),
        ("https://user:secret@abnamro.nl/ex", None),
        ("http://abnamro.nl/ex", None),
        ("https://abnamro.nl:1234/ex", None),
    ],
)
def test_browser_requires_an_official_https_origin(url, expected):
    assert bank_host(url) == expected
