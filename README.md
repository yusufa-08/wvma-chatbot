# WVMA Chatbot

[![Tests](https://github.com/yusufa-08/wvma-chatbot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/yusufa-08/wvma-chatbot/actions/workflows/ci.yml)

A community-focused AI assistant for navigating the public information of the [West Valley Muslim Association (WVMA)](https://wvmuslim.org), built with Python, Flask, Gemini, and retrieval-augmented generation (RAG).

I built this project because I'm passionate about the WVMA community. Finding prayer schedules, upcoming events, campus details, and program information can involve navigating several pages. This assistant brings those questions into one conversational interface while directing users back to authoritative sources.

> **Independent personal project:** This is not an official WVMA service and is not integrated into WVMA's website. The official website remains the authoritative source for current mosque information and religious guidance.

## Demo

<p>
  <a href="docs/images/welcome.jpg"><img src="docs/images/welcome.jpg" alt="The chatbot welcome screen with suggested questions about prayers, events, and campuses" width="48%"></a>
  <a href="docs/images/chat-demo.jpg"><img src="docs/images/chat-demo.jpg" alt="A conversation asking for the Cupertino campus location, with a map link and a transparent cached-fallback notice" width="48%"></a>
</p>

*Screenshots from the running local application. The campus example demonstrates the built-in fallback when the official site cannot be refreshed; it is not a claim about live schedules.*

## What it does

- **Live information:** reads published prayer and Jumu'ah schedules, events, campus facts, and program pages; caches and refreshes them with freshness checks.
- **Context-aware conversation:** resolves follow-up questions about dates, campuses, and prayer times using recent conversation history.
- **Grounded AI answers:** ranks relevant official-site excerpts with BM25, passes bounded evidence to Gemini, and validates the returned source IDs before rendering source links.
- **Reliable fallbacks:** handles unavailable or stale sources without making up schedules, points users to relevant official pages, and refers personal religious rulings to the Imam.
- **Full-stack interface:** includes a responsive standalone chat, suggested questions, clear and retry controls, and an optional isolated WordPress widget.

## Architecture

```mermaid
flowchart TB
    UI["Standalone chat / WordPress widget"] --> API["Flask API — validation and request quotas"]
    API --> ROUTE{"Context-aware intent routing"}
    ROUTE -->|"Known intent"| RULE["Deterministic handlers"]
    ROUTE -->|"Other questions"| RETRIEVE["BM25 retrieval + bounded evidence"]

    SITE["Official WVMA website"] --> REFRESH["Background refresh + freshness checks"]
    REFRESH --> CACHE[("In-memory source snapshots")]
    CACHE --> RULE
    CACHE --> RETRIEVE

    RETRIEVE -->|"Evidence + AI quota available"| GEMINI["Gemini — structured answer + source IDs"]
    RETRIEVE -->|"No evidence / AI unavailable"| FALLBACK["Relevant official source links"]
    GEMINI --> CHECK["Validate response schema and source IDs"]
    GEMINI -->|"Service error"| FALLBACK
    CHECK -->|"Invalid / unknown"| FALLBACK

    RULE --> RESPONSE["Sanitized response + source links"]
    CHECK -->|"Valid answer"| RESPONSE
    FALLBACK --> RESPONSE
```

### Engineering decisions

| Decision | Rationale |
| --- | --- |
| Deterministic + LLM routing | Structured questions use rules and parsed data instead of unnecessary model calls. Broader questions use retrieval-grounded generation. |
| BM25 and bounded evidence | Lightweight lexical ranking avoids a separate vector database; excerpts and conversation history are limited before an AI request. |
| Source-ID validation | Source links are created server-side from retrieved evidence, rather than trusting model-generated URLs. Citation provenance is checked, but this does not guarantee every claim is accurate. |
| Background refresh + freshness limits | Reduces cold-request latency during normal operation and marks stale data; outdated prayer schedules are not silently reused. |
| Quotas and safe rendering | Moving-window request and AI budgets, Redis for shared production quotas, origin allowlists, CSP, and sanitized markup reduce abuse and unsafe output. |
| Minimal chat retention | The app does not write raw conversation logs or persist chat history in the browser; AI requests can still transmit limited recent context to Gemini. |

**Stack:** Python · Flask · Google GenAI SDK · Beautiful Soup · BM25 · Redis · HTML/CSS/JavaScript · Gunicorn · Pytest · Playwright · GitHub Actions

## Run locally

Requires Python 3.11+.

```bash
git clone https://github.com/yusufa-08/wvma-chatbot.git
cd wvma-chatbot

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
python app.py
```

Visit [http://127.0.0.1:5001](http://127.0.0.1:5001). The first requests may use clearly labeled fallback information while source caches warm up.

Deterministic answers and source links work without a Gemini credential. To enable generated answers, set `GEMINI_API_KEY` in your local `.env` using a key from [Google AI Studio](https://aistudio.google.com/apikey). Set `GEMINI_MODEL` to a model available to your account. Never commit credentials or enter personal information in the chatbot.

## Testing and reliability

```bash
WVMA_ENV=test WVMA_BACKGROUND_REFRESH=0 GEMINI_API_KEY='' python -m pytest -q
```

The Phase 3 release passed **176 automated Python tests**. The [first GitHub Actions run](https://github.com/yusufa-08/wvma-chatbot/actions/runs/51896386509) also passed the following jobs:

- Python 3.11 and 3.13 regression tests and Gunicorn configuration checks.
- Redis integration smoke test for shared quotas.
- Playwright desktop, mobile, and embedded-widget smoke tests.

The tests use simulated source data and mocked model responses; they do not require a live Gemini key. They are not evidence of production traffic, availability, or real-world usage.

## Project structure

| Path | Responsibility |
| --- | --- |
| [`app.py`](app.py) | Intent routing, context resolution, official source ingestion, caches, Flask API, and Gemini integration |
| [`knowledge.py`](knowledge.py) | Content cleaning, chunking, BM25 retrieval, evidence packaging, and model-response validation |
| [`security.py`](security.py) | Input and origin validation, quotas, security headers, and reply sanitization |
| [`templates/`](templates/) · [`static/`](static/) | Responsive chat UI and embeddable widget |
| [`tests/`](tests/) · [`.github/workflows/`](.github/workflows/) | Automated regression, integration, and browser tests |
| [`docs/technical-guide.md`](docs/technical-guide.md) | Technical notes, configuration, data freshness, privacy, and optional deployment checklist |

## Project status

Working personal portfolio project, verified locally and through CI. It is not a deployed or WVMA-adopted service. If future deployment is authorized, live data accuracy, model configuration, hosting privacy, Redis/ingress configuration, and WordPress integration still need staging acceptance testing.

Built by [Yusuf Aldimassi](https://github.com/yusufa-08).
