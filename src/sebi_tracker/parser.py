from __future__ import annotations

from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from sebi_tracker.exceptions import SchemaChangedError
from sebi_tracker.models import OrderRecord

SEBI_BASE_URL = "https://www.sebi.gov.in"
PAYLOAD_SEPARATOR = "#@#"
EXPECTED_HEADERS = ("date", "title")
DATE_FORMAT = "%b %d, %Y"


def _extract_order_type(breadcrumb_html: str, default: str) -> str:
    """Read active listing category from SEBI's breadcrumb tail after `#@#`."""
    if not breadcrumb_html.strip():
        return default
    soup = BeautifulSoup(breadcrumb_html, "lxml")
    active = soup.select_one("li.active_page")
    if active is None:
        return default
    text = " ".join(active.get_text(" ", strip=True).split())
    return text or default


def _validate_table_headers(table: Tag) -> None:
    """Fail loudly if SEBI renames or reorders table columns."""
    thead = table.find("thead")
    if thead is None:
        raise SchemaChangedError("SEBI orders table is missing <thead> header block.")

    headers = tuple(
        " ".join(th.get_text(" ", strip=True).lower().split())
        for th in thead.find_all("th")
    )
    if headers != EXPECTED_HEADERS:
        raise SchemaChangedError(
            f"Unexpected table headers: expected {EXPECTED_HEADERS}, got {headers}."
        )


def _extract_data_rows(table: Tag) -> list[Tag]:
    """Return data rows while ignoring <thead> and tolerating missing <tbody>."""
    return [row for row in table.find_all("tr") if row.find_parent("thead") is None]


def _is_empty_result_row(row: Tag) -> bool:
    """Detect SEBI's explicit empty-state table row (e.g., 'No Records Found')."""
    cells = row.find_all("td")
    if len(cells) != 1:
        return False
    text = " ".join(cells[0].get_text(" ", strip=True).lower().split())
    return "no record" in text or "no data" in text


def parse_orders_html(
    html: str,
    *,
    default_order_type: str = "Orders of AO",
) -> list[OrderRecord]:
    """Parse a SEBI `getnewslistinfo.jsp` HTML fragment into OrderRecord items.

    Raises:
        SchemaChangedError: If the expected `#sample_1` table, column headers,
            row shape, primary link, or date format deviates from the contract.
    """
    if not html or not html.strip():
        raise SchemaChangedError("Received empty HTML response from SEBI endpoint.")

    body_html, _, breadcrumb_html = html.partition(PAYLOAD_SEPARATOR)
    order_type = _extract_order_type(breadcrumb_html, default=default_order_type)

    soup = BeautifulSoup(body_html, "lxml")
    table = soup.find("table", id="sample_1")
    if table is None:
        raise SchemaChangedError("Could not locate orders table with id='sample_1'.")

    _validate_table_headers(table)
    data_rows = _extract_data_rows(table)
    if not data_rows:
        return []

    if len(data_rows) == 1 and _is_empty_result_row(data_rows[0]):
        return []

    records: list[OrderRecord] = []
    for row_index, row in enumerate(data_rows, start=1):
        cells = row.find_all("td")
        if len(cells) != 2:
            raise SchemaChangedError(
                f"Row {row_index}: expected 2 <td> columns, found {len(cells)}."
            )

        raw_date = " ".join(cells[0].get_text(" ", strip=True).split())
        try:
            published_date = datetime.strptime(raw_date, DATE_FORMAT).date()
        except ValueError as exc:
            raise SchemaChangedError(
                f"Row {row_index}: unparseable date '{raw_date}' (expected '{DATE_FORMAT}')."
            ) from exc

        primary_link = cells[1].select_one("a.points") or cells[1].find("a", href=True)
        if primary_link is None:
            raise SchemaChangedError(f"Row {row_index}: missing order anchor link.")

        raw_href = primary_link.get("href")
        if not isinstance(raw_href, str) or not raw_href.strip():
            raise SchemaChangedError(f"Row {row_index}: anchor tag has empty href.")

        full_url = urljoin(SEBI_BASE_URL, raw_href.strip())
        if full_url.lower().endswith(".pdf"):
            raise SchemaChangedError(
                f"Row {row_index}: primary link resolved to a PDF instead of an order page."
            )

        raw_title = " ".join(primary_link.get_text(" ", strip=True).split())
        if not raw_title:
            title_attr = primary_link.get("title")
            raw_title = " ".join(title_attr.split()) if isinstance(title_attr, str) else ""
        if not raw_title:
            raise SchemaChangedError(f"Row {row_index}: order title is blank.")

        records.append(
            OrderRecord(
                published_date=published_date,
                title=raw_title,
                order_type=order_type,
                source_url=full_url,
            )
        )

    return records
