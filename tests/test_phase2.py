"""Offline Phase 2 tests; all mosque content and model responses are synthetic."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup
from google.genai import types

import app
import knowledge


NOW = datetime(2026, 12, 25, 10, 0, tzinfo=app.MOSQUE_TZ)
STAMP = NOW.timestamp()
SCHOOL = "https://wvmuslim.org/sunday-school/"
ZAKAT = "https://wvmuslim.org/zakat-2/"


def doc(url, title, text, *, fetched_at=STAMP, stale=False):
    return {"url":url, "title":title, "text":text,
            "fetched_at":fetched_at, "stale":stale}


SCHOOL_DOC = doc(SCHOOL, "Sunday school registration", "Sunday school registration opens in August. Enroll by submitting the registration form.")
ZAKAT_DOC = doc(ZAKAT, "Zakat assistance", "Zakat assistance is available through the published financial assistance application.")
OTHER_DOC = doc(app.ABOUT_PAGE_URL, "About WVMA", "WVMA serves the community and organizes volunteer activities.")


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(app, "BACKGROUND_REFRESH", False)
    monkeypatch.setattr(app, "mosque_now", lambda: NOW)
    monkeypatch.setattr(app.time, "time", lambda: STAMP)
    monkeypatch.setattr(app, "gemini_client", None)
    monkeypatch.setattr(app, "gemini_types", types)
    for name in ("_prayer_cache", "_events_cache", "_site_cache", "_knowledge_cache"):
        monkeypatch.setattr(app, name, {"payload":None, "expires_at":0})
    monkeypatch.setattr(app, "log_question", lambda *args: None)
    monkeypatch.setattr(app, "allow_request", lambda ip: True)

    def forbidden(*args, **kwargs):
        raise AssertionError("Unexpected real network access")

    monkeypatch.setattr(app.requests, "get", forbidden)


def bind_fake_model(monkeypatch, result=None, error=None):
    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        if error:
            raise error
        return SimpleNamespace(text=json.dumps(result) if not isinstance(result, str) else result)

    monkeypatch.setattr(app, "gemini_client", SimpleNamespace(models=SimpleNamespace(generate_content=generate)))
    return calls


def visible(text):
    return BeautifulSoup(text, "html.parser").get_text(" ", strip=True)


def test_page_cleanup_preserves_inline_copy_and_removes_chrome():
    soup = BeautifulSoup("""
      <html><head><title>Sunday school</title></head><body>
      <header>Site Header</header><nav>Unrelated menu</nav>
      <main><h1>Sunday school</h1><p>Register <strong>online</strong> for classes.</p>
      <table><tr><td>Class hours</td><td>10 AM</td></tr></table>
      <table class="dptTimetable"><tr><td>Temporary prayer times</td></tr></table>
      <div>Long plain WordPress text that should remain indexed.</div></main>
      <footer>Repeated footer</footer><script>bad content</script>
      </body></html>""", "html.parser")
    text = knowledge.clean_page_text(soup)
    assert "Register online for classes." in text
    assert "Class hours 10 AM" in text
    assert "Long plain WordPress text" in text
    for removed in ("Site Header", "Unrelated menu", "Repeated footer", "bad content", "Temporary prayer"):
        assert removed not in text


def test_chunking_preserves_long_paragraph_and_overlap():
    words = ["word" + str(i).zfill(3) for i in range(400)]
    chunks = knowledge.chunk_text(" ".join(words), size=160, overlap=24)
    assert all(len(chunk) <= 160 for chunk in chunks)
    for word in words:
        assert any(word in chunk for chunk in chunks), word
    assert len(chunks) > 5


def test_chunking_handles_unbroken_strings():
    text = "a" * 500 + "LAST"
    chunks = knowledge.chunk_text(text, size=100)
    assert all(len(chunk) <= 100 for chunk in chunks)
    assert chunks[-1].endswith("LAST")


@pytest.mark.parametrize("question,expected", [
    ("How do I sign up for Sunday school?", SCHOOL),
    ("Is there financial assistance for zakat?", ZAKAT),
    ("Can I enroll in Sunday school?", SCHOOL),
])
def test_retrieval_ranks_relevant_source(question, expected):
    results = knowledge.rank_knowledge(question, [OTHER_DOC, ZAKAT_DOC, SCHOOL_DOC])
    assert results and results[0]["url"] == expected


def test_retrieval_does_not_return_unrelated_or_duplicate_sources():
    assert knowledge.rank_knowledge("How do I repair a submarine engine?", [OTHER_DOC, SCHOOL_DOC]) == []
    results = knowledge.rank_knowledge("Sunday school registration", [SCHOOL_DOC] * 10)
    assert len(results) == 1


def test_retrieval_caps_chunks_per_page():
    docs = [dict(SCHOOL_DOC, text=f"Sunday school registration detail {i}") for i in range(10)]
    assert len(knowledge.rank_knowledge("Sunday school registration", docs, limit=7)) == 2


@pytest.mark.parametrize("url", [
    "http://wvmuslim.org/sunday-school/", "https://wvmuslim.org.evil.test/",
    "https://evil.test/@wvmuslim.org", "https://wvmuslim.org@evil.test/",
    "javascript:alert(1)", "https://wvmuslim.org:444/",
])
def test_untrusted_url_rejected(url):
    assert not knowledge.official_url(url)
    assert knowledge.build_evidence([dict(SCHOOL_DOC, url=url)]) == []


def test_evidence_has_bounded_server_owned_ids():
    docs = [dict(SCHOOL_DOC, text="registration " * 1000) for _ in range(20)]
    evidence = knowledge.build_evidence(docs, max_chars=2000)
    assert sum(len(x["text"]) for x in evidence) <= 2000
    assert [x["id"] for x in evidence] == ["S1", "S2"]


@pytest.mark.parametrize("raw", [
    "not json", "[]", '{"status":"answered","answer":"yes","source_ids":[]}',
    '{"status":"answered","answer":"yes","source_ids":["S99"]}',
    '{"status":"answered","answer":"go to https://malicious.test","source_ids":["S1"]}',
    '{"status":"answered","answer":null,"source_ids":["S1"]}',
    '{"status":"answered","answer":"yes","source_ids":[{}]}',
    '{"status":"invented","answer":"yes","source_ids":["S1"]}',
])
def test_invalid_model_replies_rejected(raw):
    assert knowledge.validate_model_reply(raw, knowledge.build_evidence([SCHOOL_DOC])) is None


def test_answer_html_is_escaped():
    result = knowledge.render_answer('<script>alert("bad")</script>', [SCHOOL_DOC])
    soup = BeautifulSoup(result, "html.parser")
    assert soup.find("script") is None
    assert soup.find("a")["href"] == SCHOOL
    assert "&lt;script&gt;" in result


def test_model_uses_real_sdk_config_and_verified_citations(monkeypatch):
    monkeypatch.setattr(app, "retrieve_knowledge", lambda *args, **kwargs: [SCHOOL_DOC, ZAKAT_DOC])
    calls = bind_fake_model(monkeypatch, {"status":"answered","answer":"Registration opens in August.","source_ids":["S1"]})
    reply, route = app.answer_with_gemini("When does Sunday school registration open?", [])
    assert route == "llm"
    assert "Registration opens in August" in visible(reply)
    assert SCHOOL in reply and ZAKAT not in reply
    assert len(calls) == 1
    assert calls[0]["model"] == app.GEMINI_MODEL_NAME
    assert calls[0]["config"].response_json_schema == knowledge.REPLY_SCHEMA
    assert calls[0]["config"].response_mime_type == "application/json"
    prompt = json.loads(calls[0]["contents"])
    assert prompt["evidence"][0]["id"] == "S1"
    assert prompt["current_pacific_date"] == "2026-12-25"


def test_model_missing_evidence_skips_api_call(monkeypatch):
    monkeypatch.setattr(app, "retrieve_knowledge", lambda *args, **kwargs: [])
    calls = bind_fake_model(monkeypatch, {"status":"answered","answer":"fake","source_ids":["S1"]})
    reply, route = app.answer_with_gemini("unsupported question", [])
    assert route == "llm-unknown" and not calls
    assert app.HOME_PAGE_URL in reply


@pytest.mark.parametrize("response,route", [
    ({"status":"answered","answer":"made up","source_ids":["S999"]}, "llm-invalid"),
    ({"status":"unknown","answer":"","source_ids":[]}, "llm-unknown"),
    ({"status":"refer_imam","answer":"","source_ids":[]}, "fiqh"),
])
def test_model_fails_closed_or_refers_imam(monkeypatch, response, route):
    monkeypatch.setattr(app, "retrieve_knowledge", lambda *args, **kwargs: [SCHOOL_DOC])
    bind_fake_model(monkeypatch, response)
    reply, observed = app.answer_with_gemini("Question", [])
    assert observed == route
    assert "made up" not in reply
    if route == "fiqh":
        assert "connect-with-imam-basil" in reply
    else:
        assert SCHOOL in reply


@pytest.mark.parametrize("with_model", [False, True])
def test_sdk_outage_provides_official_source_fallback(monkeypatch, with_model):
    monkeypatch.setattr(app, "retrieve_knowledge", lambda *args, **kwargs: [SCHOOL_DOC])
    if with_model:
        bind_fake_model(monkeypatch, error=TimeoutError("synthetic timeout"))
    reply, route = app.answer_with_gemini("Sunday school?", [])
    assert route in {"llm-unavailable", "llm-error"}
    assert SCHOOL in reply and "unavailable" in visible(reply)


def test_stale_ai_source_is_labeled(monkeypatch):
    monkeypatch.setattr(app, "retrieve_knowledge", lambda *args, **kwargs: [dict(SCHOOL_DOC, stale=True)])
    bind_fake_model(monkeypatch, {"status":"answered","answer":"Registration opens in August.","source_ids":["S1"]})
    reply, route = app.answer_with_gemini("Sunday school?", [])
    assert route == "llm"
    assert "cached" in visible(reply) and "confirm current details" in visible(reply)


def test_partial_knowledge_refresh_retains_failed_page(monkeypatch):
    monkeypatch.setattr(app, "KNOWLEDGE_PAGES", (SCHOOL, ZAKAT))
    app._knowledge_cache["payload"] = [dict(ZAKAT_DOC, fetched_at=STAMP - 1900)]

    def fetch(url):
        if url == ZAKAT:
            raise TimeoutError("offline")
        return SimpleNamespace(text="<title>Sunday school</title><main><p>New registration details appear on this page for families.</p></main>")

    monkeypatch.setattr(app, "fetch_url", fetch)
    docs = app.refresh_knowledge_cache()
    assert app._knowledge_cache["partial"]
    assert any(item["url"] == ZAKAT and item["fetched_at"] == STAMP - 1900 and item["stale"] for item in docs)
    assert any(item["url"] == SCHOOL and "New registration" in item["text"] for item in docs)
    assert app._knowledge_cache["expires_at"] == STAMP + app.REFRESH_RETRY_SECONDS


def test_total_knowledge_failure_preserves_snapshot(monkeypatch):
    monkeypatch.setattr(app, "KNOWLEDGE_PAGES", (SCHOOL,))
    app._knowledge_cache.update(payload=[SCHOOL_DOC], expires_at=STAMP - 1, updated_at=STAMP - 1900)
    monkeypatch.setattr(app, "fetch_url", lambda url: (_ for _ in ()).throw(TimeoutError("offline")))
    docs = app.fetch_knowledge_base()
    assert docs[0]["url"] == SCHOOL and docs[0]["stale"]
    assert app._knowledge_cache["updated_at"] == STAMP - 1900
    assert app._knowledge_cache["retry_at"] == STAMP + app.REFRESH_RETRY_SECONDS


def test_old_knowledge_beyond_max_age_not_served(monkeypatch):
    app._knowledge_cache.update(payload=[dict(SCHOOL_DOC, fetched_at=STAMP-90000)], expires_at=STAMP+30, updated_at=STAMP)
    assert app.fetch_knowledge_base() == []


def prayer_payload():
    return {"daily":{"date":"December 25, 2026","hijri":"",
                     "prayers":[{"name":"Fajr","athan":"6:00 AM","iqamah":"6:30 AM"}]},
            "jummah":[]}


def test_request_does_not_fetch_cold_prayer_cache(monkeypatch):
    monkeypatch.setattr(app, "BACKGROUND_REFRESH", True)
    monkeypatch.setattr(app, "start_background_refresh", lambda: None)
    monkeypatch.setattr(app, "refresh_prayer_cache", lambda: pytest.fail("Request fetched source"))
    response = app.app.test_client().post("/ask", json={"message":"Fajr today?"})
    assert response.status_code == 200
    assert "prayer page" in response.json["reply"]
    assert "6:00 AM" not in response.json["reply"]


def test_stale_prayer_same_day_labeled_without_network(monkeypatch):
    monkeypatch.setattr(app, "BACKGROUND_REFRESH", True)
    monkeypatch.setattr(app, "start_background_refresh", lambda: None)
    monkeypatch.setattr(app, "refresh_prayer_cache", lambda: pytest.fail("Request refreshed in foreground"))
    app._prayer_cache.update(payload=prayer_payload(), date=NOW.date(), expires_at=STAMP-1, updated_at=STAMP-600)
    response = app.app.test_client().post("/ask", json={"message":"Fajr today?"})
    assert "6:00 AM" in response.json["reply"]
    assert "last refreshed" in visible(response.json["reply"])


@pytest.mark.parametrize("date,age", [(NOW.date()-timedelta(days=1),300), (NOW.date(),1900)])
def test_unusable_dynamic_snapshot_not_served(monkeypatch, date, age):
    monkeypatch.setattr(app, "BACKGROUND_REFRESH", True)
    monkeypatch.setattr(app, "start_background_refresh", lambda: None)
    app._prayer_cache.update(payload=prayer_payload(), date=date, expires_at=STAMP-1, updated_at=STAMP-age)
    response = app.app.test_client().post("/ask", json={"message":"Fajr today?"})
    assert "6:00 AM" not in response.json["reply"]


def test_cold_general_contact_has_explicit_fallback_notice(monkeypatch):
    monkeypatch.setattr(app, "BACKGROUND_REFRESH", True)
    monkeypatch.setattr(app, "start_background_refresh", lambda: None)
    response = app.app.test_client().post("/ask", json={"message":"What is the phone number?"})
    assert app.CONTACT_PHONE in visible(response.json["reply"])
    assert "saved fallback information" in visible(response.json["reply"])


def test_health_is_lightweight_and_reports_warming(monkeypatch):
    monkeypatch.setattr(app, "BACKGROUND_REFRESH", True)
    monkeypatch.setattr(app, "start_background_refresh", lambda: None)
    response = app.app.test_client().get("/health")
    assert response.status_code == 200
    assert response.json["status"] == "warming-or-degraded"
    assert response.json["sources"]["prayer"]["state"] == "unavailable"


def test_background_start_idempotent_per_process(monkeypatch):
    monkeypatch.setattr(app, "BACKGROUND_REFRESH", True)
    monkeypatch.setattr(app, "_worker_pid", None)
    started = []

    class Thread:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
        def start(self):
            started.append(self.kwargs)

    monkeypatch.setattr(app.threading, "Thread", Thread)
    app.start_background_refresh()
    app.start_background_refresh()
    assert len(started) == 4 and all(item["daemon"] for item in started)


def test_dataset_refresh_due_respects_retry_cooldown():
    cache = {"payload":None, "expires_at":0, "retry_at":STAMP+60}
    assert not app.refresh_due(cache)
    cache["retry_at"] = STAMP-1
    assert app.refresh_due(cache)


def test_event_cache_rejects_invalid_payload_and_retains_prior(monkeypatch):
    prior = [{"title":"Last good event","end_date":"2026-12-25","end_datetime":"2026-12-25T17:00:00-08:00"}]
    app._events_cache.update(payload=prior, updated_at=STAMP-600, expires_at=STAMP-1, date=NOW.date())
    response = SimpleNamespace(raise_for_status=lambda:None, json=lambda:{"error":"unavailable"})
    monkeypatch.setattr(app.requests, "get", lambda *args, **kwargs:response)
    assert app.fetch_upcoming_events() == prior
    assert app._events_cache["updated_at"] == STAMP-600


def test_dynamic_timetable_not_in_long_lived_knowledge_index():
    assert app.PRAYER_PAGE_URL not in app.KNOWLEDGE_PAGES
    assert app.CALENDAR_PAGE_URL not in app.KNOWLEDGE_PAGES


def test_partial_retry_does_not_refetch_recent_good_pages(monkeypatch):
    monkeypatch.setattr(app, "KNOWLEDGE_PAGES", (SCHOOL, ZAKAT))
    app._knowledge_cache.update(payload=[SCHOOL_DOC], partial=True)
    calls = []
    def fetch(url):
        calls.append(url)
        return SimpleNamespace(text="<title>Zakat</title><main><p>Financial assistance is available through the official application.</p></main>")
    monkeypatch.setattr(app, "fetch_url", fetch)
    docs = app.refresh_knowledge_cache()
    assert calls == [ZAKAT]
    assert {x["url"] for x in docs} == {SCHOOL, ZAKAT}
    assert not app._knowledge_cache["partial"]


def test_site_refresh_failure_retains_prior_verified_details(monkeypatch):
    prior = app.default_site_facts()
    prior["email"] = "verified@example.test"
    app._site_cache.update(payload=prior, expires_at=STAMP-1, updated_at=STAMP-500)
    monkeypatch.setattr(app, "fetch_url", lambda url: SimpleNamespace(text="<title>Access denied</title><p>Sorry.</p>"))
    assert app.fetch_site_facts()["email"] == "verified@example.test"
    assert app._site_cache["updated_at"] == STAMP-500


def test_health_reports_partial_data(monkeypatch):
    app._knowledge_cache.update(payload=[SCHOOL_DOC], expires_at=STAMP+60, updated_at=STAMP, partial=True)
    response = app.app.test_client().get("/health")
    assert response.json["sources"]["knowledge"]["state"] == "partial"


def test_live_dynamic_documents_use_verified_date_and_official_links():
    app._prayer_cache.update(payload=prayer_payload(), date=NOW.date(), expires_at=STAMP+10, updated_at=STAMP)
    app._events_cache.update(payload=[{
        "title":"Example class","url":"https://evil.test","start_date":"2026-12-25",
        "end_datetime":"2026-12-25T12:00:00-08:00","venue":"LGIC","when":"Today"
    }], date=NOW.date(), expires_at=STAMP+10, updated_at=STAMP)
    docs = app.live_source_documents()
    assert any(x["url"] == app.PRAYER_PAGE_URL and "December 25, 2026" in x["text"] for x in docs)
    assert any(x["url"] == app.CALENDAR_PAGE_URL and "Example class" in x["text"] for x in docs)
    assert all(knowledge.official_url(x["url"]) for x in docs)
    app._prayer_cache["date"] = NOW.date() - timedelta(days=1)
    assert not any(x["url"] == app.PRAYER_PAGE_URL for x in app.live_source_documents())


def test_ask_returns_verified_ai_sources_without_foreground_fetch(monkeypatch):
    monkeypatch.setattr(app, "BACKGROUND_REFRESH", True)
    monkeypatch.setattr(app, "start_background_refresh", lambda: None)
    app._knowledge_cache.update(payload=[SCHOOL_DOC, ZAKAT_DOC], expires_at=STAMP+30, updated_at=STAMP)
    bind_fake_model(monkeypatch, {"status":"answered","answer":"Registration opens in August.","source_ids":["S1"]})
    response = app.app.test_client().post("/ask", json={"message":"When does Sunday school registration open?"})
    assert response.status_code == 200
    reply = response.json["reply"]
    assert "Registration opens in August" in visible(reply)
    assert SCHOOL in reply and ZAKAT not in reply


def test_ai_unknown_without_warm_index_does_not_fetch_during_request(monkeypatch):
    monkeypatch.setattr(app, "BACKGROUND_REFRESH", True)
    monkeypatch.setattr(app, "start_background_refresh", lambda: None)
    monkeypatch.setattr(app, "refresh_knowledge_cache", lambda: pytest.fail("Request scraped the site"))
    response = app.app.test_client().post("/ask", json={"message":"When does Sunday school registration open?"})
    assert response.status_code == 200
    assert "couldn't verify" in visible(response.json["reply"])
    assert app.CONTACT_PAGE_URL in response.json["reply"]
