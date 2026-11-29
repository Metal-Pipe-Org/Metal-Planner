"""Zgłaszanie uwag z aplikacji bez konta na GitHubie (zgłoszenie #513).

Formularz w „O aplikacji” wysyła tekst i podstawowe dane techniczne na serwer,
który zakłada zgłoszenie w repozytorium przez API GitHuba (etykietę `external`
nadaje automat z .github/workflows/issue-triage.yml, bo konto bota jest spoza zespołu).

Limit zgłoszeń z jednego adresu IP żyje wyłącznie w pamięci procesu (tak jak
stan kodów w devcode.py; gunicorn.conf.py trzyma jednego workera). Adres IP
służy wyłącznie do ochrony przed zalewem i nigdy nie trafia do zgłoszenia.
"""

import json
import threading
import time
import urllib.request

import config

GITHUB_ISSUES_URL = "https://api.github.com/repos/Metal-Pipe-Org/Metal-Planner/issues"
HTTP_TIMEOUT_SEC = 10
USER_AGENT = "Metal-Planner/0.1 (+https://metal.sze.one)"

MAX_TEXT_LEN = 5000
TITLE_TEXT_MAX = 60
MAX_META_VALUE_LEN = 500
MAX_SETTINGS_ITEMS = 50
# Treść do 5000 znaków (w UTF-8 do 4 bajtów na znak) plus dane techniczne.
MAX_REQUEST_BYTES = 64 * 1024

RATE_LIMIT_MAX = 5
RATE_LIMIT_WINDOW_SEC = 60 * 60

_lock = threading.Lock()
_hits = {}  # ip -> [monotonic timestamps]


class InvalidFeedback(Exception):
    """Treść zgłoszenia odrzucona; komunikat jest dla pasażera."""


class RateLimitExceeded(Exception):
    """Przekroczony limit zgłoszeń z jednego adresu IP."""


def available():
    return bool(config.feedback_github_token())


def _clean_line(value, limit=MAX_META_VALUE_LEN):
    if not isinstance(value, str):
        return ""
    cleaned = " ".join(value.split())
    if len(cleaned) > limit:
        return cleaned[:limit].rstrip() + "…"
    return cleaned


def build_title(text):
    """Tytuł zgłoszenia: `User Feedback: ` + początek pierwszej niepustej linii."""
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    first_line = " ".join(first_line.split())
    if len(first_line) > TITLE_TEXT_MAX:
        first_line = first_line[:TITLE_TEXT_MAX].rstrip() + "…"
    return f"User Feedback: {first_line}"


def _format_changed_settings(changed):
    if not isinstance(changed, dict) or not changed:
        return "brak"
    items = []
    for key, val in list(changed.items())[:MAX_SETTINGS_ITEMS]:
        k = _clean_line(str(key), 80)
        if not k:
            continue
        if isinstance(val, bool):
            v = "tak" if val else "nie"
        else:
            v = _clean_line(str(val), 80)
        items.append(f"`{k}={v}`")
    return ", ".join(items) if items else "brak"


def build_body(text, meta):
    """Treść zgłoszenia: uwagi pasażera i zwinięta sekcja z danymi zgłoszenia."""
    meta = meta if isinstance(meta, dict) else {}
    version = _clean_line(meta.get("version"), 80) or "nieznana"
    device = _clean_line(meta.get("device"), 40) or "nieznane"
    user_agent = _clean_line(meta.get("user_agent"), MAX_META_VALUE_LEN) or "nieznana"
    screen = _clean_line(meta.get("screen"), 60) or "nieznany"
    url = _clean_line(meta.get("url"), MAX_META_VALUE_LEN)
    settings_str = _format_changed_settings(meta.get("changed_settings"))

    details = [
        f"- **Wersja:** {version}",
        f"- **Urządzenie:** {device}",
        f"- **Przeglądarka:** {user_agent}",
        f"- **Ekran:** {screen}",
    ]
    if url:
        details.append(f"- **Adres:** {url}")
    details.append(f"- **Zmienione ustawienia:** {settings_str}")

    return (
        f"{text.strip()}\n\n"
        "<details>\n"
        "<summary>Dane zgłoszenia</summary>\n\n"
        + "\n".join(details)
        + "\n\n</details>"
    )


def _check_limit(client_ip):
    cutoff = time.monotonic() - RATE_LIMIT_WINDOW_SEC
    with _lock:
        recent = [t for t in _hits.get(client_ip, ()) if t > cutoff]
        _hits[client_ip] = recent
        if len(recent) >= RATE_LIMIT_MAX:
            raise RateLimitExceeded()


def _record_hit(client_ip):
    with _lock:
        _hits.setdefault(client_ip, []).append(time.monotonic())


def _post_issue(title, body):
    token = config.feedback_github_token()
    payload = json.dumps({
        "title": title,
        "body": body,
    }).encode("utf-8")
    request = urllib.request.Request(
        GITHUB_ISSUES_URL,
        data=payload,
        method="POST",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SEC) as response:
        data = json.loads(response.read().decode("utf-8"))
    return {"number": data["number"], "url": data["html_url"]}


def submit(text, meta, client_ip):
    """Waliduje treść, pilnuje limitu z IP i zakłada zgłoszenie na GitHubie.

    InvalidFeedback przy pustej albo za długiej treści; RateLimitExceeded po
    przekroczeniu limitu z jednego IP; OSError przy błędzie połączenia z GitHubem.
    Do limitu liczą się tylko założone zgłoszenia, żeby awaria GitHuba nie
    blokowała pasażerowi kolejnych prób.
    """
    if not isinstance(text, str) or not text.strip():
        raise InvalidFeedback("Wpisz treść zgłoszenia.")
    cleaned = text.strip()
    if len(cleaned) > MAX_TEXT_LEN:
        raise InvalidFeedback(f"Zgłoszenie jest za długie (maksymalnie {MAX_TEXT_LEN} znaków).")

    _check_limit(client_ip)
    created = _post_issue(build_title(cleaned), build_body(cleaned, meta))
    _record_hit(client_ip)
    return created
