import html
import os
import re
import time
from flask import Flask, request, jsonify, render_template
from datetime import datetime
from zoneinfo import ZoneInfo
import requests # For making HTTP requests to external websites
from bs4 import BeautifulSoup # For parsing HTML (if scraping)

# --- Environment Variables & API Key Setup ---
# Load environment variables from .env file (for local development)
# In production, these variables would be set directly in your hosting environment.
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

HOME_PAGE_URL = "https://wvmuslim.org/"
PRAYER_PAGE_URL = "https://wvmuslim.org/prayer/"
CALENDAR_PAGE_URL = "https://wvmuslim.org/calendar/"
EVENTS_API_URL = "https://wvmuslim.org/wp-json/tribe/events/v1/events"
PRAYER_CACHE_SECONDS = 300
EVENTS_CACHE_SECONDS = 300
SITE_CACHE_SECONDS = 300
MOSQUE_TZ = ZoneInfo("America/Los_Angeles")
REQUEST_HEADERS = {"User-Agent": "WVMA-Chatbot/1.0"}
_prayer_cache = {"expires_at": 0, "payload": None}
_events_cache = {"expires_at": 0, "payload": None}
_site_cache = {"expires_at": 0, "payload": None}

# Gemini LLM setup
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()  # Get your API key from Google AI Studio
GEMINI_MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_SYSTEM_INSTRUCTION = (
    "You are the WVMA mosque assistant for the West Valley Muslim Association. "
    "Answer briefly, warmly, and in short paragraphs. "
    "The only campuses are Los Gatos Islamic Center in Los Gatos, Cupertino Islamic Center "
    "in Cupertino (daily prayers except Jumu'ah), and Prospect Center in Saratoga "
    "(Jumu'ah and special events). Do not mention San Jose as a WVMA campus. "
    "Saratoga Musalla prayers moved to Cupertino Islamic Center. "
    "Do not invent prayer times, addresses, or event dates. If you are unsure, say so and "
    "point people to https://wvmuslim.org or info@wvmuslim.org. "
    "Do not give personal religious rulings; suggest speaking with the Imam."
)
gemini_model = None
if not GEMINI_API_KEY:
    print("Warning: GEMINI_API_KEY environment variable not set. LLM functionality will not work.")
else:
    try:
        import google.generativeai as genai
        genai.configure(api_key=GEMINI_API_KEY)
        gemini_model = genai.GenerativeModel(
            GEMINI_MODEL_NAME,
            system_instruction=GEMINI_SYSTEM_INSTRUCTION,
        )
    except Exception as e:
        print(f"Warning: Could not initialize Gemini: {e}")
        gemini_model = None

# --- Flask Setup ---
app = Flask(__name__)

@app.route('/')
def index():
    """Renders the main chatbot HTML page."""
    return render_template('index.html')

@app.route('/ask', methods=['POST'])
def ask():
    """
    Handles incoming chatbot messages.
    Processes user input using specific handlers first, then falls back to LLM.
    """
    user_message = request.get_json().get('message', '').strip().lower()
    chat_history_raw = request.get_json().get('history', []) # Get full chat history from frontend

    # Convert raw history to LLM-compatible format (role: user/model, parts: [{text: ...}])
    llm_chat_history = []
    for entry in chat_history_raw:
        role = 'user' if entry.get('sender') == 'user' else 'model'
        llm_chat_history.append({'role': role, 'parts': [{'text': entry.get('text', '')}]})

    response = (
        handle_general_responses(user_message) or
        handle_jummah_times(user_message) or
        handle_prayer_times(user_message) or
        handle_location_responses(user_message) or
        handle_future_events(user_message) # New handler for events
    )

    if response:
        # If a specific handler provides a response, use it
        return jsonify({'reply': response})
    else:
        # If no specific handler matches, send the query to the LLM
        if gemini_model is None:
            return jsonify({'reply': "Apologies, I'm having trouble with the AI service right now. Please try again later."})
        try:
            # Start a chat with the collected history
            convo = gemini_model.start_chat(history=llm_chat_history)
            llm_response = convo.send_message(user_message)
            return jsonify({'reply': format_llm_reply(llm_response.text)})
        except Exception as e:
            print(f"Error calling Gemini API: {e}")
            return jsonify({'reply': "Apologies, I'm having trouble with the AI service right now. Please try again later."})

# --- Chatbot Handlers (Existing and New) ---

DONATE_URL = "https://givebutter.com/west-valley-muslim-association-1"
CONTACT_EMAIL = "info@wvmuslim.org"
CONTACT_PHONE = "+1 (408) 800-4887"
CONTACT_PHONE_TEL = "+14088004887"

LOCATIONS = {
    "lgic": {
        "name": "Los Gatos Islamic Center",
        "short": "LGIC",
        "role": "Main campus · daily prayers and Jumu'ah",
        "address": "16769 Farley Rd, Los Gatos, CA 95032",
        "maps": "https://www.google.com/maps/search/?api=1&query=16769+Farley+Rd+Los+Gatos+CA+95032",
    },
    "cic": {
        "name": "Cupertino Islamic Center",
        "short": "CIC",
        "role": "Daily prayers and programs · no Jumu'ah currently",
        "address": "20125 Bollinger Rd, Cupertino, CA 95014",
        "maps": "https://www.google.com/maps/search/?api=1&query=20125+Bollinger+Rd+Cupertino+CA+95014",
    },
    "prospect": {
        "name": "Prospect Center",
        "short": "Prospect",
        "role": "Jumu'ah and special events",
        "address": "19848 Prospect Rd, Saratoga, CA 95070",
        "maps": "https://www.google.com/maps/search/?api=1&query=19848+Prospect+Rd+Saratoga+CA+95070",
    },
}


def default_site_facts():
    return {
        "donate_url": DONATE_URL,
        "email": CONTACT_EMAIL,
        "phone": CONTACT_PHONE,
        "phone_tel": CONTACT_PHONE_TEL,
        "locations": {key: dict(value) for key, value in LOCATIONS.items()},
    }


def phone_to_tel(phone):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        digits = "1" + digits
    return f"+{digits}" if digits else CONTACT_PHONE_TEL


def fetch_site_facts():
    """Read contact, donation, and campus details from the mosque homepage."""
    now = time.time()
    if _site_cache["payload"] is not None and now < _site_cache["expires_at"]:
        return _site_cache["payload"]

    facts = default_site_facts()
    try:
        response = requests.get(HOME_PAGE_URL, timeout=10, headers=REQUEST_HEADERS)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        page_text = soup.get_text("\n", strip=True)

        phone_match = re.search(r"\+1\s*\(\d{3}\)\s*\d{3}-\d{4}", page_text)
        if phone_match:
            facts["phone"] = re.sub(r"\s+", " ", phone_match.group(0)).strip()
            facts["phone_tel"] = phone_to_tel(facts["phone"])

        mailto = soup.find("a", href=re.compile(r"^mailto:", re.I))
        if mailto and mailto.get("href"):
            facts["email"] = mailto["href"].split(":", 1)[1].strip() or facts["email"]

        for link in soup.find_all("a", href=True):
            href = link["href"]
            if "givebutter.com" in href:
                facts["donate_url"] = href
                break

        address_patterns = {
            "lgic": r"16769 Farley Rd\.?,?\s*Los Gatos,?\s*CA\s*95032",
            "cic": r"20125 Bollinger Rd\.?,?\s*Cupertino,?\s*CA\s*95014",
            "prospect": r"19848 Prospect Rd\.?,?\s*Saratoga,?\s*CA\s*95070",
        }
        for key, pattern in address_patterns.items():
            match = re.search(pattern, page_text, flags=re.I)
            if match:
                address = re.sub(r"\s+", " ", match.group(0)).replace(".,", ",").strip()
                facts["locations"][key]["address"] = address
                facts["locations"][key]["maps"] = (
                    "https://www.google.com/maps/search/?api=1&query="
                    + requests.utils.quote(address)
                )
    except Exception as e:
        print(f"Warning: Could not refresh site facts from homepage: {e}")

    _site_cache["payload"] = facts
    _site_cache["expires_at"] = now + SITE_CACHE_SECONDS
    return facts


def maps_link(url, label="Open in Maps"):
    return (
        f'<a class="reply-link" href="{html.escape(url, quote=True)}" '
        f'target="_blank" rel="noopener noreferrer">{html.escape(label)}</a>'
    )


def format_llm_reply(text):
    cleaned = (text or "").strip()
    if not cleaned:
        return "<p>I don't have an answer for that yet. Please email info@wvmuslim.org.</p>"

    def render_inline(part):
        escaped = html.escape(part)
        escaped = re.sub(
            r"\[([^\]]+)\]\((https://[^)]+)\)",
            r'<a class="reply-link" href="\2" target="_blank" rel="noopener noreferrer">\1</a>',
            escaped,
        )
        escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)

        def link_bare_url(match):
            raw = match.group(1)
            url = raw.rstrip(".,);")
            trailing = raw[len(url):]
            return (
                f'<a class="reply-link" href="{url}" target="_blank" '
                f'rel="noopener noreferrer">{url}</a>{trailing}'
            )

        parts = re.split(r"(<a\b[^>]*>.*?</a>)", escaped)
        escaped = "".join(
            part if part.startswith("<a") else re.sub(r"(https://[^\s<]+)", link_bare_url, part)
            for part in parts
        )
        return escaped

    paragraphs = [render_inline(part.strip()) for part in cleaned.split("\n") if part.strip()]
    return "".join(f"<p>{part}</p>" for part in paragraphs)


def format_location_card(location):
    return (
        '<div class="place">'
        f'<div class="place-name">{html.escape(location["name"])}</div>'
        f'<div class="place-role">{html.escape(location["role"])}</div>'
        f'<div class="place-address">{html.escape(location["address"])}</div>'
        f'<div>{maps_link(location["maps"])}</div>'
        "</div>"
    )


def format_all_locations(intro=None):
    locations = fetch_site_facts()["locations"]
    cards = "".join(format_location_card(locations[key]) for key in ("lgic", "cic", "prospect"))
    heading = intro or "WVMA has three locations:"
    return (
        '<div class="reply-card">'
        f'<div class="reply-title">{html.escape(heading)}</div>'
        f"{cards}"
        "</div>"
    )


# General Info
def handle_general_responses(user_message):
    """Handles general questions like donation, contact, and locations."""
    facts = fetch_site_facts()
    if 'donate' in user_message or "donation" in user_message:
        return (
            '<div class="reply-card">'
            '<div class="reply-title">Donate to WVMA</div>'
            "<p>You can give online, or email us if you prefer another way to donate.</p>"
            f'<p>{maps_link(facts["donate_url"], "Donate online")}</p>'
            f'<p>Email: <a class="reply-link" href="mailto:{html.escape(facts["email"])}">{html.escape(facts["email"])}</a></p>'
            "</div>"
        )

    if 'contact' in user_message or "call" in user_message or "email" in user_message:
        return (
            '<div class="reply-card">'
            '<div class="reply-title">Contact WVMA</div>'
            f'<p>Email: <a class="reply-link" href="mailto:{html.escape(facts["email"])}">{html.escape(facts["email"])}</a></p>'
            f'<p>Phone: <a class="reply-link" href="tel:{html.escape(facts["phone_tel"])}">{html.escape(facts["phone"])}</a></p>'
            "</div>"
        )

    return None


def handle_location_responses(user_message):
    """Handles campus and address questions after prayer/Jumu'ah handlers."""
    asks_location = any(
        word in user_message
        for word in ["location", "masjid", "mosque", "address", "directions"]
    ) or (
        "where" in user_message
        and any(word in user_message for word in ["masjid", "mosque", "campus", "center", "wvma"])
    )
    campus_mentioned = any(
        word in user_message
        for word in ["prospect", "lgic", "los gatos", "logic", "cupertino", "cic", "saratoga", "musalla", "bollinger", "farley"]
    )
    if not asks_location and not campus_mentioned:
        return None

    locations = fetch_site_facts()["locations"]
    if "prospect" in user_message:
        return (
            '<div class="reply-card">'
            '<div class="reply-title">Prospect Center</div>'
            f'{format_location_card(locations["prospect"])}'
            "</div>"
        )
    if any(word in user_message for word in ["lgic", "los gatos", "logic", "farley"]):
        return (
            '<div class="reply-card">'
            '<div class="reply-title">Los Gatos Islamic Center</div>'
            f'{format_location_card(locations["lgic"])}'
            "</div>"
        )
    if any(word in user_message for word in ["cupertino", "cic", "bollinger"]):
        return (
            '<div class="reply-card">'
            '<div class="reply-title">Cupertino Islamic Center</div>'
            f'{format_location_card(locations["cic"])}'
            "</div>"
        )
    if "musalla" in user_message or "saratoga" in user_message:
        return format_all_locations(
            "Daily prayers from the former Saratoga Musalla now take place at Cupertino Islamic Center."
        )
    return format_all_locations()

PRAYER_ALIASES = {
    "fajr": "Fajr",
    "sunrise": "Sunrise",
    "dhuhr": "Duhr",
    "duhr": "Duhr",
    "zuhr": "Duhr",
    "asr": "Asr",
    "maghrib": "Maghrib",
    "isha": "Isha",
}

JUMMAH_LOCATION_ALIASES = {
    "los gatos": "Los Gatos Islamic Center (LGIC)",
    "lgic": "Los Gatos Islamic Center (LGIC)",
    "prospect": "Prospect Center",
    "cupertino": "Cupertino Islamic Center (CIC)",
    "cic": "Cupertino Islamic Center (CIC)",
}


def mosque_now():
    return datetime.now(MOSQUE_TZ)


def fetch_prayer_page_data():
    """Fetch and cache daily prayer and Jumu'ah times from the mosque website."""
    now = time.time()
    if _prayer_cache["payload"] is not None and now < _prayer_cache["expires_at"]:
        return _prayer_cache["payload"]

    response = requests.get(PRAYER_PAGE_URL, timeout=10, headers=REQUEST_HEADERS)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    payload = {
        "daily": parse_daily_prayer_times(soup),
        "jummah": parse_jummah_times(soup),
    }
    _prayer_cache["payload"] = payload
    _prayer_cache["expires_at"] = now + PRAYER_CACHE_SECONDS
    return payload


def parse_daily_prayer_times(soup):
    table = soup.find("table", class_="dptTimetable")
    if not table:
        raise ValueError("Daily prayer timetable was not found on the prayer page.")

    hijri_el = table.find(class_="hijriDate")
    hijri = hijri_el.get_text(" ", strip=True) if hijri_el else ""
    header = table.find("th")
    date_text = header.get_text(" ", strip=True) if header else ""
    if hijri:
        date_text = date_text.replace(hijri, "").strip()

    prayers = []
    for name_el in table.find_all(class_="prayerName"):
        name = name_el.get_text(" ", strip=True)
        athan = ""
        iqamah = ""
        # The site HTML nests later rows inside the Sunrise row, so read
        # sibling cells instead of every cell in the parent <tr>.
        for sibling in name_el.find_next_siblings():
            sibling_classes = sibling.get("class") or []
            if sibling.name == "tr" or "prayerName" in sibling_classes:
                break
            if "begins" in sibling_classes:
                athan = sibling.get_text(" ", strip=True)
            elif "jamah" in sibling_classes:
                iqamah = sibling.get_text(" ", strip=True)
            elif sibling.name == "td" and not athan:
                athan = sibling.get_text(" ", strip=True)
        prayers.append({"name": name, "athan": athan, "iqamah": iqamah})

    if not prayers:
        raise ValueError("No prayer rows were found on the prayer page.")
    return {"date": date_text, "hijri": hijri, "prayers": prayers}


def parse_jummah_times(soup):
    jummah_rows = []
    for table in soup.find_all("table"):
        header_text = " ".join(cell.get_text(" ", strip=True).lower() for cell in table.find_all("th"))
        if "jumu" not in header_text:
            continue
        for row in table.find_all("tr"):
            cells = row.find_all(["th", "td"])
            if len(cells) < 2:
                continue
            location = cells[0].get_text(" ", strip=True)
            times = cells[1].get_text(" ", strip=True).replace("\xa0", " ")
            if "location" in location.lower():
                continue
            jummah_rows.append({"location": location, "times": times})
        if jummah_rows:
            break
    return jummah_rows


def requested_prayer_name(user_message):
    for alias, canonical in PRAYER_ALIASES.items():
        if alias in user_message:
            return canonical
    return None


def format_daily_prayer_reply(daily):
    date_label = daily["date"] or mosque_now().strftime("%B %d, %Y")
    hijri = daily["hijri"]
    rows = []
    for prayer in daily["prayers"]:
        iqamah = prayer["iqamah"] or "—"
        rows.append(
            "<tr>"
            f"<th>{html.escape(prayer['name'])}</th>"
            f"<td>{html.escape(prayer['athan'] or '—')}</td>"
            f"<td>{html.escape(iqamah)}</td>"
            "</tr>"
        )
    hijri_html = f'<div class="reply-meta">{html.escape(hijri)}</div>' if hijri else ""
    return (
        '<div class="reply-card">'
        '<div class="reply-title">Today\'s prayer times</div>'
        f'<div class="reply-meta">{html.escape(date_label)}</div>'
        f"{hijri_html}"
        '<table class="prayer-table">'
        "<thead><tr><th>Prayer</th><th>Athan</th><th>Iqamah</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody>"
        "</table>"
        '<p class="reply-note">Daily prayers are held at LGIC and Cupertino Islamic Center.</p>'
        f'<p>{maps_link(PRAYER_PAGE_URL, "View full prayer page")}</p>'
        "</div>"
    )


def format_single_prayer_reply(prayer, date_label, hijri):
    hijri_html = f'<div class="reply-meta">{html.escape(hijri)}</div>' if hijri else ""
    if prayer["name"] == "Sunrise":
        body = f'<div class="time-row"><span>Sunrise</span><strong>{html.escape(prayer["athan"])}</strong></div>'
    else:
        body = (
            f'<div class="time-row"><span>Athan</span><strong>{html.escape(prayer["athan"] or "—")}</strong></div>'
            f'<div class="time-row"><span>Iqamah</span><strong>{html.escape(prayer["iqamah"] or "—")}</strong></div>'
        )
    return (
        '<div class="reply-card">'
        f'<div class="reply-title">{html.escape(prayer["name"])}</div>'
        f'<div class="reply-meta">{html.escape(date_label)}</div>'
        f"{hijri_html}"
        f"{body}"
        "</div>"
    )


def format_jummah_reply(jummah_rows):
    items = []
    for row in jummah_rows:
        items.append(
            '<div class="place">'
            f'<div class="place-name">{html.escape(row["location"])}</div>'
            f'<div class="place-address">{html.escape(row["times"])}</div>'
            "</div>"
        )
    reminder = ""
    if mosque_now().weekday() != 4:
        reminder = '<p class="reply-note">Jumu\'ah prayer is held on Fridays.</p>'
    return (
        '<div class="reply-card">'
        '<div class="reply-title">Jumu\'ah times</div>'
        f"{''.join(items)}"
        f"{reminder}"
        f'<p>{maps_link(PRAYER_PAGE_URL, "View prayer page")}</p>'
        "</div>"
    )


# Jumu'ah Info
def handle_jummah_times(user_message):
    """Handles queries about Jumu'ah prayer times from the mosque website."""
    jummah_keywords = ['jummah', 'jumuah', "jum'ah", 'jumma', "jumu'ah", 'khutbah']
    asks_friday_prayer = 'friday' in user_message and any(
        word in user_message for word in ['prayer', 'salah', 'khutbah']
    )
    if any(x in user_message for x in jummah_keywords) or asks_friday_prayer:
        try:
            jummah_rows = fetch_prayer_page_data()["jummah"]
        except Exception as e:
            print(f"Error fetching Jumu'ah times: {e}")
            return (
                "<p>Sorry, I couldn't load Jumu'ah times from the website right now. "
                f'Please check <a class="reply-link" href="{PRAYER_PAGE_URL}" target="_blank" rel="noopener noreferrer">the prayer page</a>.</p>'
            )

        if not jummah_rows:
            return (
                "<p>Please check the latest Jumu'ah times on "
                f'<a class="reply-link" href="{PRAYER_PAGE_URL}" target="_blank" rel="noopener noreferrer">the prayer page</a>.</p>'
            )

        for alias, location_name in JUMMAH_LOCATION_ALIASES.items():
            if alias in user_message:
                for row in jummah_rows:
                    if row["location"] == location_name:
                        return format_jummah_reply([row])

        return format_jummah_reply(jummah_rows)

    return None

# Daily Prayer Times (from the mosque website)
def handle_prayer_times(user_message):
    """Fetches and provides daily prayer times from wvmuslim.org/prayer/."""
    prayer_keywords = [
        'fajr', 'dhuhr', 'duhr', 'zuhr', 'asr', 'maghrib', 'isha',
        'sunrise', 'prayer', 'salah', 'athan', 'adhan', 'iqamah', 'iqama'
    ]
    if not any(word in user_message for word in prayer_keywords):
        return None

    try:
        daily = fetch_prayer_page_data()["daily"]
    except Exception as e:
        print(f"Error fetching prayer times: {e}")
        return (
            "<p>Sorry, I couldn't load today's prayer times from the website right now. "
            f'Please check <a class="reply-link" href="{PRAYER_PAGE_URL}" target="_blank" rel="noopener noreferrer">the prayer page</a>.</p>'
        )

    prayers = daily["prayers"]
    date_label = daily["date"] or mosque_now().strftime("%B %d, %Y")
    requested = requested_prayer_name(user_message)

    if requested:
        for prayer in prayers:
            if prayer["name"].lower() == requested.lower():
                return format_single_prayer_reply(prayer, date_label, daily["hijri"])
        return f"<p>Sorry, I couldn't find {html.escape(requested)} in today's prayer timetable.</p>"

    return format_daily_prayer_reply(daily)

def parse_event_datetime(value):
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=MOSQUE_TZ)


def format_event_when(start_dt, end_dt, all_day=False):
    today = mosque_now().date()
    if start_dt.date() == today:
        day_label = "Today"
    elif start_dt.date() == today.fromordinal(today.toordinal() + 1):
        day_label = "Tomorrow"
    else:
        day_label = start_dt.strftime("%a, %b %-d")

    if all_day:
        return day_label

    start_label = start_dt.strftime("%-I:%M %p").lower()
    if end_dt and end_dt.date() == start_dt.date():
        end_label = end_dt.strftime("%-I:%M %p").lower()
        return f"{day_label} · {start_label} – {end_label}"
    return f"{day_label} · {start_label}"


def event_venue_name(venue):
    if isinstance(venue, dict):
        return venue.get("venue") or ""
    return ""


def fetch_upcoming_events(limit=6):
    """Fetch and cache upcoming events from the mosque Events Calendar API."""
    now_ts = time.time()
    if _events_cache["payload"] is not None and now_ts < _events_cache["expires_at"]:
        return _events_cache["payload"][:limit]

    now = mosque_now()
    response = requests.get(
        EVENTS_API_URL,
        params={
            "per_page": 20,
            "start_date": now.strftime("%Y-%m-%d %H:%M:%S"),
        },
        timeout=10,
        headers=REQUEST_HEADERS,
    )
    response.raise_for_status()
    raw_events = response.json().get("events") or []

    upcoming = []
    for raw in raw_events:
        try:
            start_dt = parse_event_datetime(raw["start_date"])
            end_dt = parse_event_datetime(raw["end_date"]) if raw.get("end_date") else start_dt
        except (KeyError, TypeError, ValueError):
            continue
        if end_dt < now:
            continue
        upcoming.append({
            "title": html.unescape(raw.get("title") or "Untitled event"),
            "url": raw.get("url") or CALENDAR_PAGE_URL,
            "venue": event_venue_name(raw.get("venue")),
            "when": format_event_when(start_dt, end_dt, raw.get("all_day")),
        })

    _events_cache["payload"] = upcoming
    _events_cache["expires_at"] = now_ts + EVENTS_CACHE_SECONDS
    return upcoming[:limit]


def format_events_reply(events):
    if not events:
        return (
            '<div class="reply-card">'
            '<div class="reply-title">Upcoming events</div>'
            "<p>I couldn't find upcoming events right now.</p>"
            f'<p>{maps_link(CALENDAR_PAGE_URL, "View the calendar")}</p>'
            "</div>"
        )

    cards = []
    for event in events:
        venue_html = (
            f'<div class="place-role">{html.escape(event["venue"])}</div>'
            if event["venue"] else ""
        )
        cards.append(
            '<div class="place">'
            f'<div class="place-name">{html.escape(event["title"])}</div>'
            f'<div class="place-address">{html.escape(event["when"])}</div>'
            f"{venue_html}"
            f'<div>{maps_link(event["url"], "Event details")}</div>'
            "</div>"
        )

    return (
        '<div class="reply-card">'
        '<div class="reply-title">Upcoming events</div>'
        f"{''.join(cards)}"
        f'<p>{maps_link(CALENDAR_PAGE_URL, "View full calendar")}</p>'
        "</div>"
    )


def handle_future_events(user_message):
    """Fetches upcoming events from the mosque website calendar."""
    event_keywords = ["event", "events", "calendar", "upcoming", "what's happening", "whats happening"]
    if not any(keyword in user_message for keyword in event_keywords):
        return None

    try:
        events = fetch_upcoming_events()
    except Exception as e:
        print(f"Error fetching events from website: {e}")
        return (
            "<p>Sorry, I couldn't load upcoming events right now. "
            f'Please check <a class="reply-link" href="{CALENDAR_PAGE_URL}" target="_blank" rel="noopener noreferrer">the calendar</a>.</p>'
        )

    return format_events_reply(events)

# --- Main Execution ---
if __name__ == '__main__':
    # Copy .env.example to .env and fill in GEMINI_API_KEY before running.
    print("Starting Flask app...")
    app.run(debug=True, port=5001)

