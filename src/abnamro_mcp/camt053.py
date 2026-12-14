"""Parse ABN AMRO CAMT.053 XML into typed statements."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext
from hashlib import sha256
from xml.etree.ElementTree import Element, ParseError, canonicalize, tostring

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring

from .models.statements import (
    BANK_TRANSACTION_CODE_PART,
    Balance,
    BankTransactionCode,
    DetailAmountCoverage,
    Entry,
    PaymentReference,
    PaymentReferenceKind,
    StatementSummary,
    TransactionDetail,
    usable_payment_reference,
)

CAMT_ROOT = re.compile(r"\{(urn:iso:std:iso:20022:tech:xsd:camt\.053\.001\.\d{2})\}Document")
ABN_IBAN = re.compile(r"NL\d{2}ABNA\d{10}")
UNSIGNED_AMOUNT = re.compile(r"[0-9]{1,18}(?:\.[0-9]{1,9})?")
NON_BOOKED_ENTRY_STATUSES = frozenset({"INFO", "PDNG", "FUTR"})
_LABELLED_REMITTANCE_REFERENCE = re.compile(
    r"^(?:betalingskenmerk|kenmerk|payment reference)\s*:\s*(.*?)"
    r"(?:\s+(?:omschrijving|description)\s*:|$)",
    re.IGNORECASE | re.DOTALL,
)
_DETAIL_REFERENCES: tuple[tuple[PaymentReferenceKind, str], ...] = (
    ("account_servicer", "Refs/AcctSvcrRef"),
    ("end_to_end", "Refs/EndToEndId"),
    ("mandate", "Refs/MndtId"),
    ("payment_information", "Refs/PmtInfId"),
    ("creditor", "RmtInf/Strd/CdtrRefInf/Ref"),
    ("document", "RmtInf/Strd/RfrdDocInf/Nb"),
)


class StatementError(ValueError):
    pass


@dataclass(frozen=True)
class EntrySource:
    account_servicer_reference: str | None
    digest: str


@dataclass(frozen=True)
class StatementSource:
    digest: str | None
    entries: tuple[EntrySource, ...]


@dataclass(frozen=True)
class Statement:
    summary: StatementSummary
    entries: list[Entry]
    account_number: str
    source: StatementSource | None = None


def _date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return (
            date.fromisoformat(value) if len(value) == 10 else datetime.fromisoformat(value).date()
        )
    except ValueError:
        raise StatementError("The statement contains an invalid date.") from None


def _signed_amount(element: Element, ns: dict[str, str]) -> tuple[Decimal, str]:
    node = element.find("Amt", ns)
    if node is None or not UNSIGNED_AMOUNT.fullmatch((node.text or "").strip()):
        raise StatementError("The statement contains an invalid amount.")
    currency = node.get("Ccy", "")
    direction = element.findtext("CdtDbtInd", namespaces=ns)
    if not re.fullmatch(r"[A-Z]{3}", currency) or direction not in {"CRDT", "DBIT"}:
        raise StatementError(
            "The statement contains an invalid currency or debit/credit direction."
        )
    amount = Decimal((node.text or "").strip())
    return (-amount if direction == "DBIT" else amount), currency


def _transaction_detail(
    detail: Element, index: int, parent_direction: str, ns: dict[str, str]
) -> tuple[TransactionDetail, list[str | None]]:
    remittance = [item.text for item in detail.findall("RmtInf/Ustrd", ns)]
    unstructured_remittance = []
    references = []
    for text in dict.fromkeys(remittance):
        value = usable_payment_reference(text)
        if value is None:
            continue
        label = _LABELLED_REMITTANCE_REFERENCE.match(value)
        if label is None:
            unstructured_remittance.append(value)
        elif (reference_value := usable_payment_reference(label[1])) is not None:
            references.append(
                PaymentReference(
                    kind="unstructured_payment_reference", value=reference_value, detail_index=index
                )
            )
    for kind, path in _DETAIL_REFERENCES:
        values = dict.fromkeys(
            usable_payment_reference(node.text) for node in detail.findall(path, ns)
        )
        references.extend(
            PaymentReference(kind=kind, value=value, detail_index=index)
            for value in values
            if value is not None
        )
    fragments = [
        *remittance,
        *(item.text for item in detail.findall("RmtInf/Strd/CdtrRefInf/Ref", ns)),
        detail.findtext("AddtlTxInf", namespaces=ns),
    ]
    result = TransactionDetail(
        detail_index=index,
        description=_description(fragments),
        payment_references=references,
        unstructured_remittance=unstructured_remittance,
        has_return_information=detail.find("RtrInf", ns) is not None,
    )
    node = detail.find("Amt", ns)
    source = "detail_amount"
    if node is None:
        node = detail.find("AmtDtls/TxAmt/Amt", ns)
        source = "transaction_amount"
    if node is not None:
        raw_amount = (node.text or "").strip()
        currency = node.get("Ccy", "")
        direction = detail.findtext("CdtDbtInd", default=parent_direction, namespaces=ns)
        if (
            UNSIGNED_AMOUNT.fullmatch(raw_amount)
            and re.fullmatch(r"[A-Z]{3}", currency)
            and direction in {"CRDT", "DBIT"}
        ):
            amount = Decimal(raw_amount)
            result.amount = amount.copy_negate() if direction == "DBIT" else amount
            result.currency = currency
            result.amount_source = source
    return result, fragments


def _detail_coverage(
    groups: list[Element],
    details: list[TransactionDetail],
    amount: Decimal,
    currency: str,
    ns: dict[str, str],
) -> DetailAmountCoverage:
    batches = [group for group in groups if group.find("Btch", ns) is not None]
    if not batches and len(details) <= 1:
        return "not_a_batch"
    for batch in batches:
        reported_count = batch.findtext("Btch/NbOfTxs", namespaces=ns)
        if reported_count is None:
            continue
        count = reported_count.strip()
        parsed_count = len(batch.findall("TxDtls", ns))
        if not re.fullmatch(r"[0-9]{1,15}", count) or int(count) != parsed_count:
            return "incomplete"
    amounts = [detail.amount for detail in details if detail.amount is not None]
    if not details or len(amounts) != len(details):
        return "incomplete"
    with localcontext(prec=40):
        if any(detail.currency != currency for detail in details) or sum(amounts) != amount:
            return "does_not_reconcile"
    return "reconciled"


def _description(fragments: list[str | None]) -> str:
    return " | ".join(dict.fromkeys(item.strip() for item in fragments if item and item.strip()))


def _transaction_code(element: Element, ns: dict[str, str]) -> BankTransactionCode | None:
    domain = element.findtext("BkTxCd/Domn/Cd", default="", namespaces=ns).strip()
    family = element.findtext("BkTxCd/Domn/Fmly/Cd", default="", namespaces=ns).strip()
    subfamily = element.findtext("BkTxCd/Domn/Fmly/SubFmlyCd", default="", namespaces=ns).strip()
    if not all(re.fullmatch(BANK_TRANSACTION_CODE_PART, value) for value in (domain, family)):
        return None
    return BankTransactionCode(
        domain=domain,
        family=family,
        subfamily=subfamily if re.fullmatch(BANK_TRANSACTION_CODE_PART, subfamily) else None,
    )


def _entry(element: Element, index: int, ns: dict[str, str]) -> Entry:
    amount, currency = _signed_amount(element, ns)
    groups = element.findall("NtryDtls", ns)
    details = element.findall("NtryDtls/TxDtls", ns)
    direction = element.findtext("CdtDbtInd", default="", namespaces=ns)
    reference = element.findtext("AcctSvcrRef", namespaces=ns) or element.findtext(
        "NtryRef", namespaces=ns
    )
    fragments = [element.findtext("AddtlNtryInf", namespaces=ns)]
    transaction_details = []
    for detail_index, detail in enumerate(details, 1):
        parsed, detail_fragments = _transaction_detail(detail, detail_index, direction, ns)
        transaction_details.append(parsed)
        fragments.extend(detail_fragments)
    payment_references = [
        item
        for detail in transaction_details
        for item in detail.payment_references
        if item.kind != "account_servicer" or item.value != (reference or "").strip()
    ]
    reversal = element.findtext("RvslInd", default="", namespaces=ns).strip()
    return Entry(
        sequence=index,
        booking_date=_date(
            element.findtext("BookgDt/Dt", namespaces=ns)
            or element.findtext("BookgDt/DtTm", namespaces=ns)
        ),
        value_date=_date(
            element.findtext("ValDt/Dt", namespaces=ns)
            or element.findtext("ValDt/DtTm", namespaces=ns)
        ),
        amount=amount,
        currency=currency,
        status=element.findtext("Sts/Cd", namespaces=ns)
        or element.findtext("Sts", namespaces=ns)
        or None,
        reference=reference or None,
        description=_description(fragments),
        detail_count=len(details),
        bank_transaction_code=_transaction_code(element, ns),
        payment_references=payment_references,
        transaction_details=transaction_details,
        detail_amount_coverage=_detail_coverage(groups, transaction_details, amount, currency, ns),
        reversal_indicator={"true": True, "1": True, "false": False, "0": False}.get(reversal),
        has_return_information=len(transaction_details) == 1
        and transaction_details[0].has_return_information,
    )


def _digest(element: Element) -> str:
    normalized = canonicalize(tostring(element), strip_text=True)
    return sha256(normalized.encode()).hexdigest()


def _statement(
    element: Element, index: int, ns: dict[str, str], *, include_source: bool
) -> Statement:
    iban = element.findtext("Acct/Id/IBAN", default="", namespaces=ns)
    iban = "".join(iban.split()).upper()
    if not ABN_IBAN.fullmatch(iban):
        raise StatementError("Expected a Dutch ABN AMRO IBAN in each statement.")
    rows = element.findall("Ntry", ns)
    entries = [_entry(row, i, ns) for i, row in enumerate(rows, 1)]
    dates = [entry.booking_date for entry in entries if entry.booking_date is not None]
    balances = []
    for row in element.findall("Bal", ns):
        balance_date = _date(
            row.findtext("Dt/Dt", namespaces=ns) or row.findtext("Dt/DtTm", namespaces=ns)
        )
        kind = row.findtext("Tp/CdOrPrtry/Cd", namespaces=ns) or row.findtext(
            "Tp/CdOrPrtry/Prtry", namespaces=ns
        )
        if not kind or balance_date is None:
            raise StatementError("The statement contains a balance without a type or date.")
        amount, currency = _signed_amount(row, ns)
        balances.append(Balance(kind=kind, date=balance_date, amount=amount, currency=currency))
    period_start = _date(element.findtext("FrToDt/FrDtTm", namespaces=ns))
    period_end = _date(element.findtext("FrToDt/ToDtTm", namespaces=ns))
    if period_start and period_end and period_start > period_end:
        raise StatementError("The statement has a reversed period.")
    source = None
    if include_source:
        source = StatementSource(
            digest=_digest(element) if element.findtext("Id", namespaces=ns) else None,
            entries=tuple(
                EntrySource(row.findtext("AcctSvcrRef", namespaces=ns), _digest(row))
                for row in rows
            ),
        )
    return Statement(
        summary=StatementSummary(
            index=index,
            account_last_four=iban[-4:],
            period_start=period_start,
            period_end=period_end,
            first_booking_date=min(dates, default=None),
            last_booking_date=max(dates, default=None),
            entry_count=len(entries),
            undated_entries=len(entries) - len(dates),
            balances=balances,
        ),
        entries=entries,
        account_number=iban[-10:],
        source=source,
    )


def parse_statement(data: bytes, *, include_source: bool = False) -> list[Statement]:
    try:
        document = fromstring(data, forbid_dtd=True)
    except (ParseError, DefusedXmlException):
        raise StatementError("Choose a valid ABN AMRO CAMT.053 XML export.") from None
    namespace = CAMT_ROOT.fullmatch(document.tag)
    if namespace is None:
        raise StatementError("Choose an ABN AMRO CAMT.053 XML export.")
    ns = {"": namespace[1]}
    rows = document.findall("BkToCstmrStmt/Stmt", ns)
    if not rows:
        raise StatementError("The CAMT.053 file contains no statements.")
    return [_statement(row, i, ns, include_source=include_source) for i, row in enumerate(rows, 1)]
