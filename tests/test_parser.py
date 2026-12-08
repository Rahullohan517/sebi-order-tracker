from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from sebi_tracker.exceptions import SchemaChangedError
from sebi_tracker.parser import parse_orders_html

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def test_parse_valid_page_without_tbody() -> None:
    html = _load_fixture("valid_page.html")
    records = parse_orders_html(html)

    assert len(records) == 3
    first = records[0]
    assert first.published_date == date(2026, 12, 7)
    assert first.title == "Adjudication Order in the matter of Acme Synthetic Finserve Ltd."
    assert first.order_type == "Orders of AO"
    assert str(first.source_url) == (
        "https://www.sebi.gov.in/enforcement/orders/dec-2026/sample-order-one_90001.html"
    )
    assert len(first.order_id) == 16
    # Deterministic hash across repeated parses
    assert first.order_id == parse_orders_html(html)[0].order_id


def test_nested_corrigendum_anchor_keeps_primary_order_url() -> None:
    records = parse_orders_html(_load_fixture("valid_page.html"))
    second = records[1]

    assert second.published_date == date(2026, 11, 30)
    assert second.title == "Adjudication Order in the matter of Northstar Demo Holdings Pvt. Ltd."
    assert str(second.source_url).endswith("sample-order-two_90002.html")
    assert not str(second.source_url).lower().endswith(".pdf")


def test_bad_date_raises_schema_changed_and_relative_url_resolves() -> None:
    records = parse_orders_html(_load_fixture("valid_page.html"))
    assert str(records[2].source_url) == (
        "https://www.sebi.gov.in/enforcement/orders/nov-2026/sample-order-three_90003.html"
    )

    bad_date_html = """
    <table id='sample_1'>
      <thead><tr><th>Date</th><th>Title</th></tr></thead>
      <tr>
        <td>07-12-2026</td>
        <td><a class='points' href='/enforcement/orders/sample_1.html'>Sample Order</a></td>
      </tr>
    </table>
    """
    with pytest.raises(SchemaChangedError, match="unparseable date"):
        parse_orders_html(bad_date_html)


def test_empty_records_row_returns_empty_list() -> None:
    records = parse_orders_html(_load_fixture("empty_page.html"))
    assert records == []


def test_missing_table_or_changed_headers_raises_schema_changed() -> None:
    with pytest.raises(SchemaChangedError, match="id='sample_1'"):
        parse_orders_html(_load_fixture("malformed_dom.html"))

    renamed_headers_html = """
    <table id='sample_1'>
      <thead><tr><th>Order Date</th><th>Subject</th><th>PDF</th></tr></thead>
      <tr><td>Dec 07, 2026</td><td>Sample</td><td>Link</td></tr>
    </table>
    """
    with pytest.raises(SchemaChangedError, match="Unexpected table headers"):
        parse_orders_html(renamed_headers_html)


def test_missing_column_raises_schema_changed() -> None:
    broken_row_html = """
    <table id='sample_1'>
      <thead><tr><th>Date</th><th>Title</th></tr></thead>
      <tr><td>Dec 07, 2026</td></tr>
    </table>
    """
    with pytest.raises(SchemaChangedError, match="expected 2 <td> columns"):
        parse_orders_html(broken_row_html)


def test_pdf_primary_link_raises_schema_changed() -> None:
    pdf_only_html = """
    <table id='sample_1'>
      <thead><tr><th>Date</th><th>Title</th></tr></thead>
      <tr>
        <td>Dec 07, 2026</td>
        <td><a class='points' href='https://www.sebi.gov.in/sebi_data/order.pdf'>Sample PDF</a></td>
      </tr>
    </table>
    """
    with pytest.raises(SchemaChangedError, match="resolved to a PDF"):
        parse_orders_html(pdf_only_html)
