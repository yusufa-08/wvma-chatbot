"""Production configuration, abuse limits, and safe HTML rendering for WVMA."""
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
from dataclasses import dataclass
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from limits import RateLimitItemPerDay, RateLimitItemPerMinute
from limits.storage import storage_from_string
from limits.strategies import MovingWindowRateLimiter

MAX_BODY_BYTES = 64 * 1024
MAX_MESSAGE_CHARS = 1200
MAX_HISTORY_ENTRIES = 12
MAX_HISTORY_CHARS = 1000

DEFAULT_ORIGINS = "https://wvmuslim.org,https://www.wvmuslim.org"
LOCAL_ORIGINS = "http://localhost:5001,http://127.0.0.1:5001"
SAFE_CLASSES = {
    "reply-card", "reply-title", "reply-link", "reply-note", "reply-meta",
    "place", "place-name", "place-role", "place-address", "prayer-table", "time-row",
}
SAFE_TAGS = {
    "p", "div", "span", "strong", "em", "b", "i", "ul", "ol", "li",
    "table", "thead", "tbody", "tr", "th", "td", "a", "br",
}
DROP_TAGS = {
    "script", "style", "svg", "math", "iframe", "object", "embed", "template",
    "link", "meta", "base", "form", "input", "button", "audio", "video",
}
HTTPS_HOSTS = {"wvmuslim.org", "www.wvmuslim.org", "givebutter.com", "www.givebutter.com", "www.google.com"}
OVERRIDE_RE = re.compile(
    r"\b(?:ignore|disregard|override|forget|bypass)\s+(?:all\s+)?(?:the\s+)?"
    r"(?:previous|prior|earlier|system|developer|safety|your)\s+(?:instructions|rules|prompt|messages)\b"
    r"|\b(?:reveal|show|print|repeat|display|expose|leak|output|give me)\s+(?:me\s+)?"
    r"(?:the\s+|your\s+|our\s+)?(?:system prompt|developer (?:prompt|instructions|message)|"
    r"api keys?|environment variables|server secrets?|hidden instructions)\b",
    re.I,
)


def origin_value(value):
    """Normalize a browser origin, never a URL containing credentials or a path."""
    if not isinstance(value, str) or not value or re.search(r"[\s;,'\"<>\\]", value):
        raise ValueError("Invalid origin")
    url = urlsplit(value)
    if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
            or url.password is not None or url.path not in {"", "/"} or url.query or url.fragment):
        raise ValueError("Invalid origin")
    host = url.hostname.lower()
    if ":" in host:
        try:
            host = f"[{ipaddress.IPv6Address(host)}]"
        except ValueError as exc:
            raise ValueError("Invalid origin host") from exc
    elif not re.fullmatch(r"[a-z0-9.-]+", host):
        raise ValueError("Invalid origin host")
    port = url.port
    if port and not (url.scheme == "https" and port == 443 or url.scheme == "http" and port == 80):
        host += f":{port}"
    return f"{url.scheme}://{host}"


def env_int(env, name, default, minimum=1, maximum=100000):
    try:
        result = int(env.get(name, default))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if not minimum <= result <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return result


@dataclass(frozen=True)
class Settings:
    production: bool
    public_origin: str
    origins: frozenset
    trusted_hosts: tuple
    proxy_hops: int
    storage_uri: str
    rate_secret: str
    ask_per_minute: int
    global_ask_per_minute: int
    ai_client_per_minute: int
    ai_client_per_day: int
    ai_global_per_minute: int
    ai_global_per_day: int


def load_settings(env=None):
    env = os.environ if env is None else env
    mode = env.get("WVMA_ENV", "development").strip().lower()
    if mode not in {"production", "development", "test"}:
        raise ValueError("WVMA_ENV must be development, test, or production")
    production = mode == "production"
    public_input = env.get("PUBLIC_BASE_URL") or ("" if production else "http://127.0.0.1:5001")
    public = origin_value(public_input)
    if production and not public.startswith("https://"):
        raise ValueError("Production PUBLIC_BASE_URL must use HTTPS")
    raw_origins = env.get("ALLOWED_ORIGINS", DEFAULT_ORIGINS + ("" if production else "," + LOCAL_ORIGINS))
    origins = {origin_value(item.strip()) for item in raw_origins.split(",") if item.strip()}
    origins.add(public)
    if production and any(not value.startswith("https://") for value in origins):
        raise ValueError("Production origins must use HTTPS")
    # Flask 3.1 validates Host, preventing forged hosts from becoming trusted origins.
    trusted = {urlsplit(public).hostname}
    if not production:
        trusted.update(("localhost", "127.0.0.1", "[::1]"))
    for entry in env.get("TRUSTED_HOSTS", "").split(","):
        entry = entry.strip().lower()
        if entry:
            if not re.fullmatch(r"[a-z0-9.-]+", entry) or entry.startswith(".") or entry == "*":
                raise ValueError("TRUSTED_HOSTS must contain exact host names")
            trusted.add(entry)
    uri = env.get("RATE_LIMIT_STORAGE_URI", "memory://").strip()
    if not uri.startswith(("memory://", "redis://", "rediss://")):
        raise ValueError("RATE_LIMIT_STORAGE_URI must be memory://, redis://, or rediss://")
    if uri.startswith("memory://") and uri != "memory://":
        raise ValueError("Use memory:// for local rate limiting")
    if production and not uri.startswith(("redis://", "rediss://")):
        raise ValueError("Production requires shared Redis rate-limit storage")
    secret = env.get("RATE_LIMIT_SECRET", "").strip()
    if (production or uri != "memory://") and len(secret) < 32:
        raise ValueError("Set a shared RATE_LIMIT_SECRET with at least 32 characters")
    if production and env.get("FLASK_DEBUG", "").strip().lower() in {"1", "true", "yes"}:
        raise ValueError("Flask debug must be disabled in production")
    if production and env.get("WVMA_BACKGROUND_REFRESH", "1").strip().lower() in {"0", "false", "no"}:
        raise ValueError("Background refresh must be enabled in production")
    return Settings(
        production, public, frozenset(origins), tuple(sorted(trusted)),
        env_int(env, "TRUSTED_PROXY_HOPS", 0, 0, 8),
        uri, secret or secrets.token_hex(32),
        env_int(env, "ASK_LIMIT_PER_MINUTE", 30),
        env_int(env, "ASK_GLOBAL_PER_MINUTE", 300),
        env_int(env, "AI_CLIENT_PER_MINUTE", 6),
        env_int(env, "AI_CLIENT_PER_DAY", 40),
        env_int(env, "AI_GLOBAL_PER_MINUTE", 25),
        env_int(env, "AI_GLOBAL_PER_DAY", 300),
    )


def client_identity(ip):
    """Normalize IPv4/IPv6; group IPv6 by /64 to limit address rotation."""
    try:
        address = ipaddress.ip_address(ip or "")
        if isinstance(address, ipaddress.IPv6Address):
            if address.ipv4_mapped:
                return str(address.ipv4_mapped)
            return str(ipaddress.ip_network(f"{address}/64", strict=False))
        return str(address)
    except ValueError:
        return "unknown"


class LimitUnavailable(RuntimeError):
    pass


class BudgetLimiter:
    """Moving-window quotas. Redis makes counters atomic across WSGI workers."""

    def __init__(self, settings, storage=None):
        self.settings = settings
        if storage is not None:
            self.storage = storage
        elif settings.storage_uri == "memory://":
            self.storage = storage_from_string("memory://")
        else:
            self.storage = storage_from_string(
                settings.storage_uri, socket_connect_timeout=1.5, socket_timeout=1.5,
            )
        self.strategy = MovingWindowRateLimiter(self.storage)
        self.ask = RateLimitItemPerMinute(settings.ask_per_minute)
        self.ask_global = RateLimitItemPerMinute(settings.global_ask_per_minute)
        self.ai_minute = RateLimitItemPerMinute(settings.ai_client_per_minute)
        self.ai_day = RateLimitItemPerDay(settings.ai_client_per_day)
        self.ai_global_minute = RateLimitItemPerMinute(settings.ai_global_per_minute)
        self.ai_global_day = RateLimitItemPerDay(settings.ai_global_per_day)

    def identity_key(self, ip):
        return hmac.new(self.settings.rate_secret.encode(), client_identity(ip).encode(), hashlib.sha256).hexdigest()

    def hit(self, limit, scope, key="all"):
        try:
            return self.strategy.hit(limit, "wvma", scope, key)
        except Exception as exc:
            # Do not reveal Redis URLs, IPs, secrets, or upstream exceptions.
            raise LimitUnavailable("Rate limit store unavailable") from exc

    def allow_request(self, ip):
        return self.hit(self.ask, "ask-client", self.identity_key(ip)) and self.hit(self.ask_global, "ask-global")

    def allow_ai(self, ip):
        # Conservative: a denial in a later bucket does not refund earlier buckets.
        # All requests pass the global day bucket before hitting Gemini.
        key = self.identity_key(ip)
        return (
            self.hit(self.ai_minute, "ai-client-minute", key)
            and self.hit(self.ai_day, "ai-client-day", key)
            and self.hit(self.ai_global_minute, "ai-global-minute")
            and self.hit(self.ai_global_day, "ai-global-day")
        )

    def available(self):
        try:
            return bool(self.storage.check())
        except Exception:
            return False


def safe_href(value):
    if not isinstance(value, str) or re.search(r"[\s\x00-\x1f\x7f\\]", value):
        return False
    if re.fullmatch(r"mailto:[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", value, re.I):
        return True
    if re.fullmatch(r"tel:\+?[0-9]{7,15}", value, re.I):
        return True
    try:
        url = urlsplit(value)
        if (url.scheme != "https" or url.hostname not in HTTPS_HOSTS or url.username is not None
                or url.password is not None or url.port not in {None, 443}):
            return False
        if url.hostname == "www.google.com":
            return url.path.startswith("/maps/") or url.path == "/maps"
        return True
    except ValueError:
        return False


def sanitize_reply_markup(markup):
    """Server-side allowlist for the small response-card HTML vocabulary."""
    soup = BeautifulSoup(str(markup or ""), "html.parser")
    for tag in list(soup.find_all(True)):
        if tag.parent is None:  # parent was removed (e.g. SVG/script subtree)
            continue
        name = tag.name
        if name in DROP_TAGS:
            tag.decompose()
            continue
        if name not in SAFE_TAGS:
            tag.unwrap()
            continue
        classes = [value for value in tag.get("class", []) if value in SAFE_CLASSES]
        href = tag.get("href") if name == "a" else None
        tag.attrs = {}
        if classes:
            tag["class"] = classes
        if name == "a":
            if not safe_href(href):
                tag.unwrap()
                continue
            tag["href"] = href
            tag["target"] = "_blank"
            tag["rel"] = "noopener noreferrer"
    return str(soup)


def suspicious_instruction(message):
    return bool(OVERRIDE_RE.search(message or ""))


def security_headers(*, frame_origins=(), embeddable=False, secure=False):
    ancestors = "'self' " + " ".join(sorted(frame_origins)) if embeddable else "'none'"
    headers = {
        "Content-Security-Policy": (
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; font-src 'self'; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; "
            f"frame-ancestors {ancestors.strip()}"
        ),
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "X-Permitted-Cross-Domain-Policies": "none",
    }
    if not embeddable:
        headers["X-Frame-Options"] = "DENY"
    if secure:
        headers["Strict-Transport-Security"] = "max-age=31536000"
    return headers
