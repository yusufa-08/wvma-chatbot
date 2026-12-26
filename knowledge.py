"""Small, local knowledge index and source validation for the WVMA chatbot.

No external search or embedding service is needed. Only allowlisted WVMA
website content and verified calendar/prayer records are offered to Gemini.
"""
import html
import json
import math
import re
from collections import Counter
from urllib.parse import urlsplit


STOPWORDS = set("""
a an the and or to of in on for is are was were be been what when where who
how can could would should i me my you your do does did at with about please
wvma mosque muslim association west valley tell find information have has it
this that there their they we our from by as if not want need get follow up
""".split())
SYNONYMS = {
    "register": ("registration", "enrollment", "enroll", "sign up"),
    "registration": ("register", "enroll", "enrollment", "sign up"),
    "enroll": ("registration", "register", "enrollment"),
    "signup": ("registration", "register", "enrollment"),
    "volunteer": ("volunteering", "volunteers", "volunteer opportunities"),
    "donate": ("donation", "giving", "contribute"),
    "donation": ("donate", "giving", "contribute"),
    "zakat": ("charity", "financial assistance", "zakaat"),
    "zakaat": ("zakat",),
    "convert": ("new muslim", "shahada", "conversion"),
    "shahada": ("new muslim", "conversion", "convert"),
    "imam": ("imam", "religious leader"),
    "halaqa": ("halaqah", "study circle"),
    "nikah": ("nikkah", "marriage"),
    "nikkah": ("nikah", "marriage"),
    "tuition": ("fee", "cost", "price"),
    "fee": ("tuition", "cost", "price"),
    "financially": ("financial", "assistance", "zakat"),
    "assistance": ("financial", "zakat", "support"),
}
CLEAN_SELECTORS = (
    "script, style, noscript, svg, iframe, nav, footer, header, aside, "
    "[role='navigation'], [role='banner'], [role='contentinfo'], "
    "[hidden], [aria-hidden='true'], .wp-block-navigation, .elementor-nav-menu, "
    ".elementor-location-header, .elementor-location-footer, .site-header, "
    ".site-footer, .cookie-banner, .cookie-notice, .skip-link, .screen-reader-text, "
    ".dptTimetable, .tribe-events, .tribe-events-widget, .tribe-common"
)
WVMA_HOSTS = {"wvmuslim.org", "www.wvmuslim.org"}
REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["answered", "unknown", "refer_imam"]},
        "answer": {"type": "string"},
        "source_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["status", "answer", "source_ids"],
}


def official_url(url):
    """Allow only HTTPS WVMA pages; model-provided URLs are never rendered."""
    if not isinstance(url, str):
        return False
    try:
        part = urlsplit(url)
        return (
            part.scheme == "https" and part.hostname in WVMA_HOSTS
            and part.username is None and part.password is None
            and part.port in (None, 443)
        )
    except ValueError:
        return False


def clean_page_text(soup):
    """Prefer actual page content rather than navigation/footers."""
    for tag in soup.select(CLEAN_SELECTORS):
        tag.decompose()

    root = (
        soup.select_one("main, [role='main'], #main, #content")
        or soup.select_one(".entry-content")
        or soup.select_one("article")
        or soup.body
        or soup
    )
    # Inline tags often split important names or sentences when using a newline
    # separator. Extract semantic blocks (including complete table rows) instead.
    blocks = root.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "tr", "blockquote", "dt", "dd"])
    lines = []
    seen = set()
    for block in blocks:
        if block.find_parent(["li", "tr", "blockquote"]) in blocks:
            continue
        line = re.sub(r"\s+", " ", block.get_text(" ", strip=True)).strip()
        if line and line.casefold() not in seen:
            seen.add(line.casefold())
            lines.append(line)
    # Some WordPress builders use plain divs for their copy; retain meaningful
    # text nodes not represented by one of the structured blocks.
    for text in root.stripped_strings:
        line = re.sub(r"\s+", " ", text).strip()
        if not line or len(line) < 20:
            continue
        if line.casefold() in seen or any(line.casefold() in existing.casefold() for existing in lines):
            continue
        seen.add(line.casefold())
        lines.append(line)
    if not lines:
        return re.sub(r"\s+", " ", root.get_text(" ", strip=True)).strip()
    return "\n".join(lines)


def chunk_text(text, size=900, overlap=None):
    """Preserve all content, splitting long paragraphs with bounded overlap."""
    if overlap is None:
        overlap = min(120, size // 6)
    if size < 20 or not 0 <= overlap < size // 2:
        raise ValueError("Invalid chunk size or overlap")
    text = re.sub(r"[^\S\n]+", " ", (text or "")).strip()
    if not text:
        return []
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            # Prefer a paragraph boundary, then a word boundary near the end.
            floor = start + size * 2 // 3
            boundary = text.rfind("\n", floor, end)
            if boundary < floor:
                boundary = text.rfind(" ", floor, end)
            if boundary >= floor:
                end = boundary + 1
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end == len(text):
            break
        next_start = max(start + 1, end - overlap)
        if overlap:
            # Starting at a word boundary improves readability. Never skip
            # any part of the original chunk when an unusually long word occurs.
            boundary = text.find(" ", next_start, end)
            if boundary != -1:
                next_start = boundary + 1
        start = next_start
    return chunks


def tokenize(text):
    words = re.findall(r"[a-z0-9]+", (text or "").casefold().replace("’", "'"))
    normalized = []
    for word in words:
        if word in STOPWORDS or len(word) < 2:
            continue
        if len(word) > 4 and word.endswith("ies"):
            word = word[:-3] + "y"
        elif len(word) > 4 and word.endswith(("sses", "ches", "shes", "xes", "zes")):
            word = word[:-2]
        elif len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
            word = word[:-1]
        normalized.append(word)
    return normalized


def query_terms(question):
    base = list(dict.fromkeys(tokenize(question)))
    expanded = set()
    normalized = " ".join(tokenize(question))
    if "sign up" in question.casefold():
        expanded.update(tokenize("register registration enroll"))
    for term in base:
        for synonym in SYNONYMS.get(term, ()):
            expanded.update(tokenize(synonym))
    return base, expanded.difference(base), normalized


def rank_knowledge(question, documents, limit=5):
    """Rank small corpora using BM25 + title/phrase relevance and source diversity.

    No match means no evidence: do not send an unrelated top result to an LLM.
    """
    base, expanded, phrase = query_terms(question)
    if not base or not documents or limit <= 0:
        return []
    corpus = []
    seen = set()
    for doc in documents:
        text = doc.get("text", "")
        url = doc.get("url", "")
        if not text or not official_url(url):
            continue
        key = (url, re.sub(r"\s+", " ", text).casefold())
        if key in seen:
            continue
        seen.add(key)
        title_terms = tokenize(doc.get("title", ""))
        body_terms = tokenize(text)
        if not body_terms:
            continue
        # Titles matter, but their repetition must not drown out actual content.
        counts = Counter(body_terms)
        counts.update(title_terms)
        corpus.append((doc, counts, set(title_terms), set(body_terms)))
    if not corpus:
        return []
    average = sum(sum(counts.values()) for _, counts, _, _ in corpus) / len(corpus)
    df = Counter(term for _, counts, _, _ in corpus for term in counts)
    query = {term: 1.0 for term in base}
    query.update({term: 0.50 for term in expanded})
    scored = []
    for doc, counts, title, body in corpus:
        matching = set(query).intersection(counts)
        if not matching:
            continue
        score = 0.0
        for term in matching:
            idf = math.log(1 + (len(corpus) - df[term] + 0.5) / (df[term] + 0.5))
            tf = counts[term]
            score += query[term] * idf * (tf * 2.2) / (tf + 1.2 * (0.25 + 0.75 * sum(counts.values()) / average))
            if term in title:
                score += query[term] * idf * 0.75
        # Prefer chunks that actually discuss a multi-word subject.
        if len(base) > 1:
            score *= 0.5 + 0.5 * len(set(base) & (body | title)) / len(base)
        if len(base) >= 2 and phrase in " ".join(tokenize(doc.get("title", "") + " " + doc["text"])):
            score += 1.5
        # Don't turn a common single-term match (e.g. "program") into evidence
        # for an unrelated multi-term question.
        original_matches = set(base) & (body | title)
        if (len(base) >= 2 and len(original_matches) < 2
                and not set(base).intersection(title)
                and not expanded.intersection(body | title)):
            continue
        scored.append((score, doc))
    scored.sort(key=lambda item: item[0], reverse=True)
    selected = []
    per_url = Counter()
    for score, doc in scored:
        if score <= 0 or per_url[doc["url"]] >= 2:
            continue
        selected.append(doc)
        per_url[doc["url"]] += 1
        if len(selected) == limit:
            break
    return selected


def build_evidence(documents, max_chars=7200, max_sources=7):
    """Bound prompt size and issue opaque server-owned IDs for sources."""
    evidence = []
    budget = max_chars
    for doc in documents:
        if not official_url(doc.get("url")) or not doc.get("text"):
            continue
        text = str(doc["text"]).strip()
        if not text or budget < 120:
            continue
        text = text[:min(1200, budget)]
        if len(text) < len(doc["text"]):
            cut = text.rfind(" ")
            if cut > len(text) // 2:
                text = text[:cut]
        item = {
            "id": f"S{len(evidence) + 1}",
            "url": doc["url"],
            "title": str(doc.get("title") or "WVMA website")[:120],
            "text": text,
            "fetched_at": doc.get("fetched_at"),
            "stale": bool(doc.get("stale")),
        }
        evidence.append(item)
        budget -= len(text)
        if len(evidence) >= max_sources:
            break
    return evidence


def validate_model_reply(raw, evidence):
    """Fail closed for malformed results or citations not issued this request.

    This validates provenance, not semantic entailment. Staff should still test
    that real model answers accurately reflect their cited excerpts.
    """
    if not isinstance(raw, str):
        return None
    try:
        result = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(result, dict):
        return None
    status = result.get("status")
    if status not in ("answered", "unknown", "refer_imam"):
        return None
    answer = result.get("answer")
    ids = result.get("source_ids")
    if not isinstance(answer, str) or not isinstance(ids, list):
        return None
    if any(not isinstance(value, str) for value in ids):
        return None
    allowed = {doc["id"]: doc for doc in evidence}
    if any(value not in allowed for value in ids):
        return None
    if status == "answered" and (not answer.strip() or not ids):
        return None
    # No model-generated URLs or markup. Source cards are built from server
    # records only; visitor-visible content is always HTML escaped.
    if status == "answered" and re.search(r"(?:https?://|www\.)", answer, re.I):
        return None
    cited = [allowed[value] for value in dict.fromkeys(ids)]
    return status, answer.strip()[:2400], cited


def render_answer(answer, sources, stale_note=None):
    paragraphs = "".join(
        f"<p>{html.escape(line.strip())}</p>"
        for line in answer.splitlines() if line.strip()
    )
    links = []
    seen = set()
    for source in sources:
        url = source["url"]
        if not official_url(url) or url in seen:
            continue
        seen.add(url)
        title = html.escape(source["title"])
        suffix = " (cached)" if source.get("stale") else ""
        links.append(
            f'<li><a class="reply-link" href="{html.escape(url, quote=True)}" '
            f'target="_blank" rel="noopener noreferrer">{title}</a>{suffix}</li>'
        )
    if links:
        paragraphs += '<div class="reply-card"><div class="reply-title">Sources</div><ul>' + "".join(links) + "</ul></div>"
    if stale_note:
        paragraphs += f'<p class="reply-note">{html.escape(stale_note)}</p>'
    return paragraphs
