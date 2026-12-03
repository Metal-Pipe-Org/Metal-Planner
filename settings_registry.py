"""Rejestr ustawień z `settings.json` (zgłoszenie #478).

Nazwy, opisy i tagi ustawień żyją w jednym pliku, a szablon tylko ustawia
kontrolki. Tu plik jest czytany i przerabiany na to, czego potrzebuje strona:
tagi trafiają do `data-labels`, pole `dev` zamienia się w klasę `dev-only`,
a ustawienie `obsolete` traci zwykłe tagi (ale nie `dev`), dostaje odnośnik
do zgłoszenia i znika z menu po miesiącu od dnia, w którym serwer pierwszy raz
wystartował z tym oznaczeniem (dzień zapisuje sam w folderze danych, bo ten
przeżywa wdrożenia; w kontenerze to podmontowany ./data).
"""

import calendar
import fcntl
import json
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

import config

REGISTRY_FILE = Path(__file__).resolve().parent / "settings.json"
SCHEMA_FILE = REGISTRY_FILE.with_name("settings.schema.json")
OBSOLETE_SINCE_PATH = config.ENV_PATH.parent / "obsolete-od.json"
ISSUE_URL = "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/new"


def load():
    """Wpisy rejestru w kolejności z pliku (pole `$schema` służy tylko edytorowi)."""
    return json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))["settings"]


def one_month_later(day):
    month = day.month % 12 + 1
    year = day.year + (day.month == 12)
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def obsolete_since(ids, today):
    """id -> dzień, od którego ustawienie jest przestarzałe; brakujące zapisuje na dziś.

    Wpisy ustawień, które przestały być przestarzałe, znikają, żeby ponowne
    oznaczenie liczyło miesiąc od nowa. Blokada pliku sprawia, że przy kilku
    procesach gunicorna pierwszy zapis wygrywa.
    """
    OBSOLETE_SINCE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(OBSOLETE_SINCE_PATH, "a+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        text = f.read()
        saved = json.loads(text) if text.strip() else {}
        since = {entry_id: saved.get(entry_id, today.isoformat()) for entry_id in ids}
        if since != saved:
            f.seek(0)
            f.truncate()
            json.dump(since, f)
    return {entry_id: date.fromisoformat(day) for entry_id, day in since.items()}


def issue_link(entry, since):
    title = f"\"{entry['name']}\" nie powinno być obsolete"
    body = f"<Wpisz dlaczego ważne>\n\nId ustawienia: {entry['id']}\nObsolete od: {since.isoformat()}"
    return f"{ISSUE_URL}?{urlencode({'title': title, 'body': body, 'labels': 'to discuss'})}"


def obsolete_since_start(today=None):
    obsolete_since([entry["id"] for entry in load() if "obsolete" in entry], today or date.today())


def view(today=None):
    """id -> to, co szablon wstawia do wiersza ustawienia."""
    today = today or date.today()
    entries = load()
    since = obsolete_since([entry["id"] for entry in entries if "obsolete" in entry], today)
    result = {}
    for entry in entries:
        obsolete = "obsolete" in entry
        expires = one_month_later(since[entry["id"]]) if obsolete else None
        expired = obsolete and today >= expires
        tags = ["obsolete"] if obsolete else entry.get("tags", [])
        result[entry["id"]] = {
            "name": entry["name"],
            "description": entry.get("description"),
            "labels": ", ".join(tags),
            "dev": entry.get("dev", False),
            "obsolete": obsolete,
            "expires": expires.strftime("%d.%m") if obsolete else None,
            "expired": expired,
            "issue_url": issue_link(entry, since[entry["id"]]) if obsolete else None,
        }
    return result
