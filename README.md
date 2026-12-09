# sebi-order-tracker

Serverless Python monitor that reverse-engineers SEBI's undocumented AJAX pagination endpoint to track newly published public enforcement order metadata (Adjudicating Officer orders) and deliver webhook alerts via AWS Lambda.

## Architecture

1. **EventBridge Schedule (`cron(30 12 * * ? *)`)** triggers the Python 3.12 AWS Lambda function daily at 18:00 IST.
2. **Resilient HTTP Client (`src/sebi_tracker/client.py`)** warms up session state on `HomeAction.do`, then sends polite paginated `POST` requests (max 2 pages/run, minimum 2.0s delay) to `getnewslistinfo.jsp` with explicit connect/read timeouts, fail-fast on `401`/`403`, and exponential backoff + jitter on `429`/`5xx`/timeouts.
3. **Hardened Parser (`src/sebi_tracker/parser.py`)** parses SEBI's raw HTML fragment with `BeautifulSoup(lxml)` + `Pydantic v2`, normalizes whitespace, generates deterministic SHA-256 `order_id` hashes from canonical URLs, and raises `SchemaChangedError` on DOM or column drift.
4. **Idempotent State & Alerts (`storage.py`, `notifier.py`, `handler.py`)** diffs seen hashes in S3 (`seen_ids.json`), fetches the webhook URL from AWS SSM Parameter Store (`SecureString`), sends alerts *before* persisting state (at-least-once delivery), and emits single-line JSON logs to CloudWatch with `httpx` URL logging silenced.

## DevTools Discovery Walkthrough

Inspecting `https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=2&ssid=9&smid=6` in a clean browser Private Window revealed:

* **`robots.txt` (`HTTP 200`):** Disallows only `/js`, `/hindi/js`, `/css`, and `/hindi/css`; `/sebiweb/` is permitted.
* **Hidden AJAX endpoint:** Clicking pagination keeps the browser URL static and issues an `application/x-www-form-urlencoded` `POST` to `/sebiweb/ajax/home/getnewslistinfo.jsp` with 0-based `doDirect` (`0` = Page 1, `1` = Page 2).
* **Minimal wire contract:** Stripping browser telemetry headers and `JSESSIONID` proved only `Content-Type`, `Origin`, `Referer`, and `User-Agent` are required (`Vary: User-Agent` is set by Apache). A warmup `GET` is still retained so `httpx.Client` automatically carries cookies if SEBI enables sticky sessions.
* **Observed HTML quirks:** Missing `<tbody>` tag, malformed `</ tbody></ table>` closing tags, illegal nested Corrigendum PDF `<a>` tags, heavy trailing whitespace in titles, and a `#@#` separator before the breadcrumb tail.

## Synthetic Output Example

All sample data and test fixtures are 100% synthetic (no real litigant names or PII).

```json
{
  "order_id": "153df4fe0cd404bb",
  "published_date": "2026-12-07",
  "order_type": "Orders of AO",
  "title": "Adjudication Order in the matter of Acme Synthetic Finserve Ltd.",
  "source_url": "[https://www.sebi.gov.in/enforcement/orders/dec-2026/sample-order-one_90001.html](https://www.sebi.gov.in/enforcement/orders/dec-2026/sample-order-one_90001.html)"
}
Structured CloudWatch JSON log emitted per invocation:

JSON
{
  "timestamp": "2026-12-09T12:30:05.610Z",
  "level": "INFO",
  "logger": "sebi_tracker.handler",
  "message": "SEBI tracker run completed",
  "status": "ok",
  "request_id": "11111111-2222-3333-4444-555555555555",
  "pages_fetched": 2,
  "orders_parsed": 50,
  "new_orders_count": 3,
  "state_updated": true,
  "duration_ms": 5425.2
}
Local Setup & Offline Tests
Bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run 100% offline pytest + respx suite (no live portal calls)
pytest
ruff check src/ tests/

# Optional local dry-run (uses local seen_ids.json, skips webhook POST)
SEBI_DRY_RUN=true python -c "from sebi_tracker.handler import lambda_handler; print(lambda_handler({'source': 'local'}, None))"
AWS SAM Deployment
Store the webhook secret in SSM Parameter Store (SecureString):

Bash
aws ssm put-parameter \
  --name "/sebi-tracker/webhook-url" \
  --type "SecureString" \
  --value "https://your-webhook-endpoint" \
  --overwrite
Validate, build, and deploy:

Bash
sam validate --lint
sam build --use-container
sam deploy --guided
Invoke manually and inspect sanitized CloudWatch logs:

Bash
aws lambda invoke \
  --function-name <FunctionName-from-stack-output> \
  --payload '{"source": "manual-verify"}' \
  --cli-binary-format raw-in-base64-out \
  /tmp/sebi-invoke-out.json && cat /tmp/sebi-invoke-out.json

sam logs -n SebiOrderTrackerFunction --stack-name sebi-order-tracker --tail
Compliance & Ethics
Metadata only: Indexes only public date, title, order category, and official SEBI URL with source attribution (https://www.sebi.gov.in). Never downloads, mirrors, or redistributes SEBI PDFs.

Polite rate limits: Hard-capped in code at maximum 2 pages per daily run with a minimum 2.0-second inter-request delay. No login, CAPTCHA, or rate-limit bypass.

Zero secrets or PII in Git: Synthetic HTML fixtures only in tests/fixtures/; webhook credentials live strictly in AWS SSM Parameter Store (SecureString).

AI audit trail: See AI_REVIEW.md for bugs caught in AI-assisted code and their regression tests.
