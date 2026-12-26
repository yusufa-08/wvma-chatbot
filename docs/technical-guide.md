# Technical and optional deployment guide

[← Back to the project overview](../README.md)

This guide documents the architecture, local configuration, safeguards, and optional staging checklist for the independent WVMA Chatbot project. It is not an official West Valley Muslim Association service and is not installed on the association’s website. Any future deployment or integration would require WVMA’s authorization.

## Setup

Use Python 3.11+ (required by the pinned Google GenAI SDK) and the dependencies in the project root:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and add a Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey):

```dotenv
GEMINI_API_KEY=your_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
WVMA_BACKGROUND_REFRESH=1
```

The app uses the supported `google-genai` SDK rather than the legacy `google-generativeai` package. Keep the API key on the server, never in the WordPress embed. The configured model can be changed in the environment. Without a working key or model, visitors can still use deterministic answers and relevant official source links.

Start the app:

```bash
python app.py
```

Open [http://127.0.0.1:5001](http://127.0.0.1:5001). The first request starts background refresh workers; the knowledge index may need a short warm-up. To check source health, visit [http://127.0.0.1:5001/health](http://127.0.0.1:5001/health). The stricter [readiness endpoint](http://127.0.0.1:5001/ready) returns HTTP 503 until the sources are fresh, the rate-limit store is available, and Gemini is configured. A state of `partial`, `stale`, or `unavailable` means at least some source information is not fully current. `ai_configured` only indicates local SDK configuration, not verified remote Gemini availability.

For local auto-reload, set `FLASK_DEBUG=1` in `.env`. Leave it off in production and run:

```bash
gunicorn -c gunicorn.conf.py app:app
```

## Architecture and live data

- `app.py`: Flask routes, deterministic intent routing, date/campus filters, live source refresh, Gemini integration, and answer formatting.
- `knowledge.py`: content cleaning, bounded overlapping chunks, BM25 ranking with title/phrase boosts, source IDs, and structured model-response validation.
- `tests/test_phase1.py`: routing, conversation, prayer and events regressions.
- `tests/test_phase2.py`: knowledge retrieval, source validation, SDK contract, cache safety, outages, and health regressions.
- `security.py`: production settings, shared rate limits, origin validation, safe reply formatting, and security headers.
- `templates/index.html` and `static/`: responsive standalone chat and an isolated floating WordPress iframe.
- `tests/test_phase3.py`: security, input validation, quotas, privacy, readiness, and widget integration.
- `tests/browser_smoke.py`: optional offline desktop, mobile, and embedded browser smoke test.
- `gunicorn.conf.py`, `Procfile`, `.env.example`, and `.github/workflows/ci.yml`: deployment configuration and CI tests.

The chatbot refreshes these sources from `wvmuslim.org` in the background:

| Source | Refresh interval | Maximum retained age |
| --- | --- | --- |
| Daily prayer times and Jumu'ah | 5 minutes | 30 minutes; same Pacific date only |
| Upcoming calendar events | 5 minutes | 30 minutes; same Pacific date only |
| Campus/contact/donation facts | 5 minutes | 24 hours, with stale or fallback notices |
| Program knowledge pages | 30 minutes | 24 hours, with per-source cached labels |

On failure, the worker retains the last usable snapshot and retries after approximately one minute. Partial knowledge refreshes keep successful pages and retry failed/expired pages. Once an entry is too old, the app will not present it as verified. Prayer timetable dates must match the actual Pacific date; past or future daily prayer times are not invented. Event results are limited to the retrieved calendar entries (currently up to 50), so the full calendar remains the authoritative list.

Background refresh is enabled by default. Cold requests use clearly marked fallback information, or point to the official source while the caches warm; they do not wait for website scraping. Snapshots are in memory per Gunicorn worker, so a full restart requires a new warm-up. Starting with one worker avoids duplicate scraping. `WVMA_BACKGROUND_REFRESH=0` is available for local debugging and tests, but should remain enabled in production.

The AI receives bounded, ranked excerpts only from official WVMA sources. It returns structured JSON with answer status and the IDs of supporting evidence. The server checks the IDs and builds clickable source cards itself; it rejects unknown IDs, unsourced purported answers, and model-authored URLs. If the model or the evidence is unavailable, the response points to relevant official pages instead. This validates citations' provenance, not the truth of every generated claim; human acceptance testing remains necessary.

Keep `.env` local and outside version control.

## WordPress embed

Host this Flask app on HTTPS, then add this to WordPress:

```html
<script src="https://YOUR-CHATBOT-HOST/embed.js" data-api="https://YOUR-CHATBOT-HOST" defer></script>
```

Set `ALLOWED_ORIGINS` to `https://wvmuslim.org,https://www.wvmuslim.org` (include any authorized HTTPS staging domain when testing). The script is served by the chatbot host, creates an isolated iframe on demand, and sends chat requests to the chatbot host. Existing WordPress styles are isolated from the chat UI. If WordPress sets Content Security Policy, permit the chatbot origin in its script-src, style-src and frame-src directives. No Gemini credential belongs in WordPress. Install through an authorized theme/plugin or approved custom HTML mechanism; test in staging first.

## Production configuration

Set the following in the hosting provider's secret/environment manager, not in source code. Use a separate Redis database/instance, secret and Gemini key for staging and production.

| Variable | Production value |
| --- | --- |
| `WVMA_ENV` | `production` |
| `PUBLIC_BASE_URL` | Exact HTTPS origin of the deployed chatbot (no path) |
| `ALLOWED_ORIGINS` | Comma-separated exact HTTPS origins of authorized WordPress sites |
| `RATE_LIMIT_STORAGE_URI` | Secured, private Redis connection URI; use TLS (`rediss://`) where supported |
| `RATE_LIMIT_SECRET` | Unique random secret, at least 32 characters, shared by all workers in one environment |
| `GEMINI_API_KEY` | Server-only authorized Gemini key |
| `GEMINI_MODEL` | Configured model, validated in staging |
| `TRUSTED_PROXY_HOPS` | Verified number of trusted forwarding proxies; default 0 |
| `TRUSTED_HOSTS` | Additional exact hostnames only if the hosting platform requires them |
| `WVMA_BACKGROUND_REFRESH` | `1` |
| `FLASK_DEBUG` | `0` |
| `WEB_CONCURRENCY` | Start with 1; scale after measuring source refresh and traffic |

Generate a fresh rate-limit secret with `python -c "import secrets; print(secrets.token_hex(32))"`. Production startup rejects insecure origins, in-memory quotas, weak/missing secrets, debug mode, and disabled background refresh. Configure TLS at the ingress and prevent direct access to application workers. Only trust forwarded IP/protocol headers when the hosting provider's exact proxy chain is verified and cannot be bypassed. If this is configured incorrectly, visitors may share a proxy's quota or spoof client identity. Redis is required in production so quotas are shared across workers. If it is unavailable, chat requests fail closed rather than calling Gemini without a limit.

### Safeguards and cost controls

- Exact origin allowlist for browser calls, trusted host validation, frame restrictions, CSP and safe reply markup. CORS does not authenticate callers: direct clients can still use the public endpoint subject to rate limits.
- Maximum JSON request size 64 KiB, question length 1,200 characters, history limited to 12 entries of at most 1,000 characters each. Gemini receives at most six recent entries of 500 characters, plus bounded evidence and question.
- Moving-window request quota: default 30/minute per client and 300/minute globally. AI quota: 6/minute and 40/day per client, 25/minute and 300/day globally. Configure `ASK_LIMIT_PER_MINUTE`, `ASK_GLOBAL_PER_MINUTE`, `AI_CLIENT_PER_MINUTE`, `AI_CLIENT_PER_DAY`, `AI_GLOBAL_PER_MINUTE`, and `AI_GLOBAL_PER_DAY` to suit measured demand.
- HMAC-derived rate-limit identities rather than raw IPs in Redis keys. IPv6 is grouped by /64; users on shared networks may share quotas. The AI request quota is a call-count limit, not a dollar-denominated billing limit. Set provider-side budget alerts/project quotas independently.
- Known prompt override patterns are rejected; source-grounding validation and safe fallback remain active. These controls are not a guarantee against all prompt injection or inaccurate claims.
- Gunicorn access logs exclude IPs, URLs, query strings, request bodies and headers. The app emits only coarse anonymous per-request operational events to stdout.

### Monitoring and staged release

Use `/health` as a liveness check (HTTP 200 even when source data is degraded). Use `/ready` to verify source freshness, rate-limit storage availability and local AI configuration (HTTP 503 if not ready). Readiness does not make a billable model request. For an ongoing availability probe, use liveness; for deployment acceptance, use readiness plus a real authorized model query. An upstream source outage should not force a restart loop. Confirm outbound connectivity to the WVMA website, Redis and Gemini on the selected host.

Configure platform alerts for sustained readiness failures, elevated 5xx/429 and unanswered-route counts, and Gemini usage/billing. Recheck the official prayer and event data after a cold start. Verify the Redis service is private, access-controlled, and configured to preserve quota keys for their window durations; avoid eviction/reset-based bypasses. No monitoring vendor or credentials are bundled.

Recommended release sequence:
1. Deploy a private/staging instance with HTTPS, separate Redis and a limited Gemini key; confirm the host's proxy behavior.
2. Run the automated tests and browser smoke test. Confirm /health and /ready; verify a real source-grounded answer and deterministic answers.
3. Install the widget on an authorized staging WordPress page and check mobile, accessibility, styling, source links, rate limits and error behavior.
4. Have WVMA staff approve the content, privacy notice, exclusions, quotas, and hosting retention. Review actual prayer/event responses including Ramadan/Eid changes.
5. Configure monitoring, provider-side spending controls and a rollback plan. Enable the public embed only after sign-off; disable the embed to roll back the public widget and redeploy the prior known-good version if needed.

## Optional deployment acceptance checklist

Use this after site changes, Ramadan, Eid, or a campus update:

1. Ask the chatbot for today's prayer times and confirm they match `/prayer/`.
2. Ask for Jumu'ah times and confirm LGIC, Prospect, and Cupertino.
3. Ask for locations and confirm the three campus addresses and roles.
4. Ask for upcoming events and confirm the calendar.
5. Ask a program question, such as Sunday school or zakat. Verify the answer against its clickable source links.
6. Check an intentionally unanswerable question; the chatbot should acknowledge missing evidence, not invent an answer.
7. Confirm the health endpoint's relevant sources are fresh before embedding or launching.
8. If a campus moves or the prayer table layout changes, retest those questions the same day.

## Privacy

The frontend keeps chat history only in the current page's memory; clearing or reloading clears the local displayed conversation. There are no visitor accounts, tracking cookies, browser-persistent chat records, or app-written raw-question logs. When AI is needed, the server sends the question, bounded recent conversation, and relevant official source excerpts to Gemini. Do not enter sensitive or personally identifying information. Gemini's data handling and hosting/CDN/platform access-log retention depend on the services and account settings used; WVMA must review those before launch and publish the appropriate privacy notice.

Operational records include only event type, timestamp, routing category, HTTP status, latency and unanswered flag. Configure the hosting log retention to an approved period (e.g. 14 days, subject to staff approval); no retention enforcement is implied by the app. Previous Phase 1/2 installations may still have raw `logs/questions.jsonl` files. They are no longer written, are excluded from the package, and should be reviewed and securely retired according to WVMA's approved retention policy. This update does not automatically delete existing files.

## Tests

```bash
python -m pytest -q
```

The tests use simulated mosque data and mocked Gemini responses. They do not require a real API key or access to the live mosque website. The [GitHub Actions workflow](https://github.com/yusufa-08/wvma-chatbot/actions/workflows/ci.yml) runs the tests and Gunicorn configuration check on two Python versions, plus Redis and browser integration smoke tests. The [initial CI run](https://github.com/yusufa-08/wvma-chatbot/actions/runs/51896386509) passed all three jobs.

Optional browser smoke test:

```bash
pip install playwright
playwright install chromium
python tests/browser_smoke.py
```

Set `CHROME_EXECUTABLE` to a local Chrome binary instead of installing Chromium if desired. The smoke test uses two local web servers and simulated answers. Local automated tests cover the shared-quota algorithm with test storage. The optional `tests/redis_smoke.py` integration check runs against an isolated disposable instance specified by `WVMA_TEST_REDIS_URI`; never point it at live data. The bundled CI workflow supplies a disposable Redis service. Live source, live Gemini, Redis connectivity/multi-worker configuration, WordPress installation, and provider dashboards must still be verified in staging. This personal project is not a deployed service.
