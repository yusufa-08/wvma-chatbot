"""Phase 1 regressions; no network access or Gemini key required.

Run from the project root: python -m pytest tests/test_phase1.py
The data below are synthetic fixtures, not WVMA's actual prayer or event times.
"""
from datetime import datetime

import pytest

import app

REAL_FETCH_EVENTS = app.fetch_upcoming_events
REAL_FETCH_PRAYERS = app.fetch_prayer_page_data


def visible(reply):
    return app.BeautifulSoup(reply, "html.parser").get_text(" ", strip=True)


def event(title, day, venue, *, jummah=False, end=None):
    return {
        "title": title, "start_date": day, "end_date": end or day,
        "venue": venue, "is_jummah": jummah, "when": day,
        "url": app.CALENDAR_PAGE_URL,
    }


@pytest.fixture(autouse=True)
def simulated_services(monkeypatch):
    monkeypatch.setattr(app, "BACKGROUND_REFRESH", False)
    monkeypatch.setattr(app, "mosque_now", lambda: datetime(2026, 12, 25, 10, tzinfo=app.MOSQUE_TZ))
    monkeypatch.setattr(app, "fetch_site_facts", app.default_site_facts)
    daily = {
        "date": "Friday, December 25, 2026", "hijri": "",
        "prayers": [
            {"name": "Fajr", "athan": "6:00 AM", "iqamah": "6:30 AM"},
            {"name": "Dhuhr", "athan": "12:01 PM", "iqamah": "12:30 PM"},
            {"name": "Maghrib", "athan": "5:00 PM", "iqamah": "5:05 PM"},
            {"name": "Isha", "athan": "6:10 PM", "iqamah": "7:00 PM"},
        ],
    }
    jummah = [
        {"location": "Los Gatos Islamic Center (LGIC)", "times": "12:00 PM"},
        {"location": "Cupertino Islamic Center (CIC)", "times": "No Jumu'ah"},
        {"location": "Prospect Center", "times": "1:00 PM"},
    ]
    monkeypatch.setattr(app, "fetch_prayer_page_data", lambda: {"daily": daily, "jummah": jummah})
    events = [
        event("Friday sermon", "2026-12-25", "LGIC", jummah=True),
        event("Today gathering", "2026-12-25", "Los Gatos Islamic Center"),
        event("Saturday gathering", "2026-12-26", "Cupertino Islamic Center"),
        event("Saturday library gathering", "2026-12-26", "Cupertino Public Library"),
        event("Sunday gathering", "2026-12-27", "Prospect Center"),
        event("Future gathering", "2027-01-02", "LGIC"),
    ]
    monkeypatch.setattr(app, "fetch_upcoming_events", lambda limit=6, **kwargs: events[:limit])
    monkeypatch.setattr(app, "answer_with_gemini", lambda question, history: ("MOCK AI: " + question, "llm"))
    monkeypatch.setattr(app, "log_question", lambda *args: None)
    monkeypatch.setattr(app, "allow_request", lambda ip: True)
    return daily, jummah, events


@pytest.mark.parametrize("question,expected", [
    ("What time is Sunday school?", "llm"),
    ("What time is the youth halaqa?", "llm"),
    ("What programs does the mosque offer?", "llm"),
    ("What events are at Cupertino Islamic Center?", "events"),
    ("What events are today?", "events"),
    ("What's happening this weekend?", "events"),
    ("Is there halal food at events?", "llm"),
    ("How do I register for an event?", "llm"),
    ("When are the fiqh classes?", "llm"),
    ("What is the zakat policy?", "llm"),
    ("Can I donate zakat?", "llm"),
    ("Who is the Imam?", "llm"),
    ("What time is Fajr?", "prayer"),
    ("What is the Dhuhr iqamah?", "prayer"),
    ("What time is Maghrib at CIC?", "prayer"),
    ("Where can I pray?", "location"),
    ("Can I pray Maghrib at Cupertino?", "location"),
    ("Where is LGIC?", "location"),
    ("Cupertino?", "location"),
    ("What is the address?", "location"),
    ("What are WVMA's locations?", "location"),
    ("What is the email address?", "general"),
    ("How do I donate?", "general"),
    ("What time is Jumu’ah at CIC?", "jummah"),
    ("Does Prospect have Jumu'ah?", "jummah"),
    ("What time is Friday prayer?", "jummah"),
    ("Who gives the khutbah?", "llm"),
    ("Can I pray Maghrib early?", "fiqh"),
    ("Can I combine prayers?", "fiqh"),
    ("Do I have to recite aloud during Maghrib?", "fiqh"),
    ("I missed my Fajr", "fiqh"),
    ("How many rakats?", "fiqh"),
    ("Is it permissible?", "fiqh"),
    ("Is it halal to eat this?", "fiqh"),
    ("Thank you!", "social"),
    ("Hello", "social"),
    ("What is the mission of WVMA?", "llm"),
])
def test_intent_regressions(question, expected):
    reply, route = app.route_message(question)
    assert route == expected, (question, visible(reply))
    assert reply


@pytest.mark.parametrize("question", [
    "What time is Fajr tomorrow?",
    "What time is Fajr yesterday?",
    "What time is Fajr next weekend?",
    "When is Fajr on January 3?",
    "When is Fajr on 2027-01-03?",
    "What time is Fajr in 3 days?",
    "When is Fajr on the 15th?",
    "When is Fajr today and tomorrow?",
    "What time is Fajr on February 30?",
])
def test_other_dates_never_get_todays_prayer_time(question):
    reply, route = app.route_message(question)
    assert route == "prayer"
    assert "6:00 AM" not in visible(reply)
    assert app.PRAYER_PAGE_URL in reply


def test_todays_timetable_has_published_date():
    reply, route = app.route_message("What time is Fajr today?")
    assert route == "prayer"
    assert "6:00 AM" in visible(reply)
    assert "December 25, 2026" in visible(reply)


def test_timetable_date_mismatch_rejected(simulated_services):
    daily, _, _ = simulated_services
    daily["date"] = "December 24, 2026"
    reply, _ = app.route_message("Fajr")
    assert "6:00 AM" not in visible(reply)
    assert "couldn't verify" in visible(reply)


def test_missing_timetable_date_rejected(simulated_services):
    daily, _, _ = simulated_services
    daily["date"] = ""
    reply, _ = app.route_message("Fajr")
    assert "6:00 AM" not in visible(reply)


def test_duhr_spelling_and_multiple_prayers():
    reply, route = app.route_message("What time is Dhuhr?")
    assert route == "prayer"
    assert "12:01 PM" in visible(reply)
    reply, _ = app.route_message("What time are Fajr and Isha?")
    assert "6:00 AM" in visible(reply)
    assert "6:10 PM" in visible(reply)
    assert "12:01 PM" not in visible(reply)


def test_campus_specific_prayer_and_jummah():
    reply, _ = app.route_message("What time is Fajr at Prospect?")
    assert "separate daily prayer timetable" in visible(reply)
    reply, _ = app.route_message("What time is Jumu'ah at CIC?")
    assert "No Jumu'ah" in visible(reply)
    assert "12:00 PM" not in visible(reply)
    reply, _ = app.route_message("What time is Jumu'ah tomorrow?")
    assert "held on Fridays" in visible(reply)


def test_jummah_missing_campus_is_not_all_campuses(simulated_services):
    _, jummah, _ = simulated_services
    jummah[:] = jummah[:1]
    reply, _ = app.route_message("What time is Jummah at CIC?")
    assert "couldn't confirm" in visible(reply)
    assert "12:00 PM" not in visible(reply)


def test_today_events_only():
    reply, _ = app.route_message("What events are today?")
    assert "Today gathering" in visible(reply)
    assert "Saturday gathering" not in visible(reply)
    assert "Future gathering" not in visible(reply)


def test_weekend_and_exclusion_filter():
    reply, _ = app.route_message("Events this weekend excluding Jumu'ah")
    text = visible(reply)
    assert all(name in text for name in ("Today gathering", "Saturday gathering", "Sunday gathering"))
    assert "Friday sermon" not in text
    assert "Future gathering" not in text


def test_campus_filter_does_not_match_city_alone():
    reply, _ = app.route_message("Events tomorrow at CIC")
    text = visible(reply)
    assert "Saturday gathering" in text
    assert "Today gathering" not in text
    assert "Saturday library gathering" not in text


def test_future_date_filter_crosses_year():
    reply, _ = app.route_message("Events next weekend")
    assert "Future gathering" in visible(reply)
    assert "Saturday gathering" not in visible(reply)
    reply, _ = app.route_message("Events on Jan 2")
    assert "Future gathering" in visible(reply)


def test_event_range_overlap():
    events = [event("Multi-day gathering", "2026-12-25", "LGIC", end="2026-12-27")]
    result = app.filter_events_for_question(events, "events on sunday")
    assert result == events


def test_past_event_request_is_explicit():
    reply, _ = app.route_message("What events were yesterday?")
    assert "past schedules" in visible(reply)
    assert app.CALENDAR_PAGE_URL in reply


def test_conversation_does_not_repeat_thanks():
    history = [{"sender":"user","text":"What time is Fajr?"}]
    reply, route = app.route_message("Thanks!", history)
    assert route == "social"
    assert "6:00 AM" not in visible(reply)


def test_conversation_does_not_reuse_unrelated_prayer():
    history = [{"sender":"user","text":"What time is Fajr?"}]
    reply, route = app.route_message("Who is the Imam?", history)
    assert route == "llm"
    assert "fajr" not in visible(reply)


def test_conversation_replaces_prayer_and_date():
    history = [{"sender":"user","text":"What time is Fajr today?"}]
    reply, route = app.route_message("What about Maghrib tomorrow?", history)
    assert route == "prayer"
    assert "timetable" in visible(reply)
    assert "6:00 AM" not in visible(reply)
    assert "5:00 PM" not in visible(reply)


def test_conversation_campus_and_date_slots():
    history = [
        {"sender":"user","text":"Events this weekend"},
        {"sender":"user","text":"What about at CIC?"},
    ]
    reply, route = app.route_message("Tomorrow?", history)
    assert route == "events"
    assert "Saturday gathering" in visible(reply)
    assert "Today gathering" not in visible(reply)
    assert "Sunday gathering" not in visible(reply)
    assert "Saturday library gathering" not in visible(reply)


def test_conversation_campus_replaces_previous_campus():
    history = [{"sender":"user","text":"When is Jummah at LGIC?"}]
    reply, route = app.route_message("What about CIC?", history)
    assert route == "jummah"
    assert "No Jumu'ah" in visible(reply)
    assert "12:00 PM" not in visible(reply)


def test_conversation_current_message_in_history():
    history = [
        {"sender":"user","text":"What time is Fajr?"},
        {"sender":"bot","text":"<p>Fajr</p>"},
        {"sender":"user","text":"What about Maghrib?"},
    ]
    reply, route = app.route_message("What about Maghrib?", history)
    assert route == "prayer"
    assert "5:00 PM" in visible(reply)
    assert "6:00 AM" not in visible(reply)


@pytest.mark.parametrize("history", [
    ["invalid"], [{"sender": [], "text": "oops"}],
    {"sender":"user","text":"wrong"}, [None, {"sender":"user","text":42}],
])
def test_malformed_history_does_not_crash(history):
    response = app.app.test_client().post("/ask", json={"message":"Hello", "history":history})
    assert response.status_code == 200
    assert "reply" in response.json


@pytest.mark.parametrize("payload", [["invalid"], "invalid", {"message": ["invalid"]}, {"message": 123}])
def test_malformed_body_returns_400(payload):
    response = app.app.test_client().post("/ask", json=payload)
    assert response.status_code == 400
    assert "reply" in response.json


@pytest.mark.parametrize("label", ["2026-12-25", "12/25/2026", "Dec 25, 2026", "25 December 2026"])
def test_timetable_date_formats(label):
    assert app.timetable_date(label).isoformat() == "2026-12-25"


def test_api_response_contract():
    response = app.app.test_client().post("/ask", json={"message":"What events are today?", "history":[]})
    assert response.status_code == 200
    assert list(response.json) == ["reply"]
    assert "Today gathering" in visible(response.json["reply"])


def test_general_program_campus_followup_stays_ai():
    history = [{"sender":"user","text":"What time is Sunday school?"}]
    reply, route = app.route_message("CIC?", history)
    assert route == "llm"
    assert "sunday school" in visible(reply)
    assert "cic" in visible(reply)


def test_calendar_fetch_preserves_today_and_sort_order(monkeypatch):
    records = [
        {"title":"Tomorrow", "start_date":"2026-12-26 10:00:00",
         "end_date":"2026-12-26 11:00:00", "venue":{"venue":"CIC"}},
        {"title":"Earlier today", "start_date":"2026-12-25 08:00:00",
         "end_date":"2026-12-25 09:00:00", "venue":{"venue":"LGIC"}},
        {"title":"Later today", "start_date":"2026-12-25 12:00:00",
         "end_date":"2026-12-25 13:00:00", "venue":{"venue":"LGIC"}},
    ]

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"events": records}

    calls = []

    def get(url, **kwargs):
        calls.append(kwargs["params"])
        return Response()

    monkeypatch.setattr(app.requests, "get", get)
    monkeypatch.setattr(app, "_events_cache", {"expires_at":0, "payload":None})
    result = REAL_FETCH_EVENTS(limit=50, include_earlier_today=True)
    assert [event["title"] for event in result] == ["Earlier today", "Later today", "Tomorrow"]
    assert calls[0]["start_date"] == "2026-12-25 00:00:00"
    result = REAL_FETCH_EVENTS(limit=50)
    assert [event["title"] for event in result] == ["Later today", "Tomorrow"]
    assert len(calls) == 1


def test_prayer_cache_reloads_across_midnight(monkeypatch):
    from datetime import date
    monkeypatch.setattr(app, "_prayer_cache", {
        "expires_at": app.time.time() + 300, "payload": {"daily": "old"}, "date": date(2026,12,24)
    })

    class Response:
        text = """
        <table class="dptTimetable">
            <tr><th colspan="3">Friday, December 25, 2026</th></tr>
            <tr><td class="prayerName">Fajr</td><td class="begins">6:00 AM</td><td class="jamah">6:30 AM</td></tr>
        </table>
        <table><tr><th>Location</th><th>Jumu'ah</th></tr>
        <tr><td>LGIC</td><td>12:00 PM</td></tr></table>
        """

    monkeypatch.setattr(app, "fetch_url", lambda url: Response())
    result = REAL_FETCH_PRAYERS()
    assert result["daily"]["date"] == "Friday, December 25, 2026"
    assert result["daily"]["prayers"][0]["athan"] == "6:00 AM"
    assert result["jummah"] == [{"location":"LGIC", "times":"12:00 PM"}]
    assert app._prayer_cache["date"] == date(2026,12,25)
