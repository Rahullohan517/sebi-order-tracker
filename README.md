# sebi-order-tracker

Serverless Python monitor for tracking newly published public SEBI/SAT enforcement order metadata via SEBI's AJAX pagination endpoint, scheduled on AWS Lambda.

> **Status:** Initial repository scaffold and architecture setup. Client, parser, mocked test suite, and AWS SAM deployment are in active development.

## Planned Architecture
1. **EventBridge Schedule** invokes an AWS Lambda function (`python3.12`) daily.
2. **HTTP Client (`httpx`)** warms up session cookies, sends bounded paginated requests (max 2 pages/run, 2s delay) with explicit timeouts and retries on 429/5xx.
3. **Parser (`BeautifulSoup4` + `Pydantic v2`)** validates public order metadata (date, title, category, official URL) and raises `SchemaChangedError` on DOM changes.
4. **State & Alerts** diffs seen hashes in S3, reads webhook URL from AWS SSM Parameter Store (`SecureString`), and writes structured JSON logs to CloudWatch.

## Compliance & Scope
- Public order metadata only; no PDF mirroring or redistribution.
- Low request rate; no login or CAPTCHA bypass.
- Synthetic HTML fixtures only in `tests/`; zero real litigant PII or credentials in Git.
