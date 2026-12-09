# AI Code Review Log

Audit log of genuine defects identified in AI-assisted drafts of `parser.py` and `notifier.py`, verified against live SEBI AJAX responses and automated tests, fixed in production code, and locked down with `pytest` regression tests.

---

## Defect 1: Crash on Missing `<tbody>` Tag (`parser.py`)

**Initial Prompt:** *"Write a BeautifulSoup parser for SEBI's `<table id='sample_1'>` AJAX response."*

**Buggy Snippet:**
```python
for row in table.find("tbody").find_all("tr"):
Production Failure Mode:
Browser DevTools auto-inserts a synthetic <tbody> in the Elements tab, so AI-generated parsers assume one exists. SEBI's raw getnewslistinfo.jsp HTML places <tr> rows directly after </thead> with no opening <tbody> (and malformed </ tbody>), raising AttributeError on every invocation.

Fix (src/sebi_tracker/parser.py):

Diff
- for row in table.find("tbody").find_all("tr"):
+ data_rows = [row for row in table.find_all("tr") if row.find_parent("thead") is None]
Regression Test: tests/test_parser.py::test_parse_valid_page_without_tbody

Defect 2: Silent Empty Return on DOM Changes or Maintenance Pages (parser.py)
Buggy Snippet:

Python
table = soup.find("table", id="sample_1")
if not table:
    return []
Production Failure Mode:
If SEBI renames #sample_1, changes columns, or returns an HTTP 200 maintenance page, returning [] looks identical to a normal day with no new orders. The monitor silently breaks without alerting.

Fix (src/sebi_tracker/parser.py):

Diff
- if not table:
-     return []
+ if table is None:
+     raise SchemaChangedError("Could not locate orders table with id='sample_1'.")
+ _validate_table_headers(table)
Regression Test: tests/test_parser.py::test_missing_table_or_changed_headers_raises_schema_changed

Defect 3: Nested Corrigendum <a> Tag Leaks PDF URL (parser.py)
Buggy Snippet:

Python
link = cells[1].find_all("a")[-1]
title = cells[1].get_text(strip=True)
Production Failure Mode:
SEBI occasionally nests an invalid <a href="...pdf">[Corrigendum]</a> inside the primary order <a> tag. lxml auto-closes the outer tag early into two sibling links. Picking [-1] stores the .pdf URL instead of the official HTML order page (violating our metadata-only rule) and pollutes the title.

Fix (src/sebi_tracker/parser.py):

Diff
- link = cells[1].find_all("a")[-1]
- title = cells[1].get_text(strip=True)
+ primary_link = cells[1].select_one("a.points") or cells[1].find("a", href=True)
+ full_url = urljoin(SEBI_BASE_URL, raw_href.strip())
+ if full_url.lower().endswith(".pdf"):
+     raise SchemaChangedError(...)
+ raw_title = " ".join(primary_link.get_text(" ", strip=True).split())
Regression Test: tests/test_parser.py::test_nested_corrigendum_anchor_keeps_primary_order_url

Defect 4: Blanket except Exception Hides Date Drift & Relative URLs (parser.py)
Buggy Snippet:

Python
except Exception:
    continue
Production Failure Mode:
Swallowing all row-level exceptions silently drops records if SEBI changes its date format (e.g., "Dec 07, 2026" to "07-12-2026") or emits relative href paths that fail Pydantic HttpUrl validation.

Fix (src/sebi_tracker/parser.py):

Diff
- except Exception:
-     continue
+ try:
+     published_date = datetime.strptime(raw_date, DATE_FORMAT).date()
+ except ValueError as exc:
+     raise SchemaChangedError(...) from exc
+ full_url = urljoin(SEBI_BASE_URL, raw_href.strip())
Regression Test: tests/test_parser.py::test_bad_date_raises_schema_changed_and_relative_url_resolves

Defect 5: Third-Party httpx INFO Logging Leaked Webhook Secret URLs (notifier.py, handler.py)
Buggy Behavior:
Even though WebhookNotifier avoided logging the webhook URL in custom log calls, httpx logs every outbound request URL at INFO level by default (HTTP Request: POST https://hooks.example.test/services/<SECRET>). On AWS Lambda, this would leak the SSM SecureString webhook token straight into CloudWatch Logs.

Fix (src/sebi_tracker/notifier.py & src/sebi_tracker/handler.py):

Diff
+ logging.getLogger("httpx").setLevel(logging.WARNING)
+ logging.getLogger("httpcore").setLevel(logging.WARNING)
Regression Test: tests/test_handler.py::test_webhook_notifier_reads_ssm_once_and_never_logs_secret
