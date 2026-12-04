"""Rejestr ustawień z `settings.json` (zgłoszenie #478).

Nazwy, opisy i tagi ustawień żyją w jednym pliku, a szablon tylko ustawia
kontrolki. Tu plik jest czytany i przerabiany na to, czego potrzebuje strona:
tagi trafiają do `data-labels`, pole `dev` zamienia się w klasę `dev-only`,
a ustawienie `obsolete` traci zwykłe tagi (ale nie `dev`) i dostaje odnośnik
do zgłoszenia. Przestarzałe ustawienie samo nie znika: usuwa je później
osobny PR.
"""

import json
from pathlib import Path
from urllib.parse import urlencode

REGISTRY_FILE = Path(__file__).resolve().parent / "settings.json"
SCHEMA_FILE = REGISTRY_FILE.with_name("settings.schema.json")
ISSUE_URL = "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/new"


def load():
    """Wpisy rejestru w kolejności z pliku (pole `$schema` służy tylko edytorowi)."""
    return json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))["settings"]


def issue_link(entry):
    title = f"\"{entry['name']}\" nie powinno być obsolete"
    body = f"<Wpisz dlaczego ważne>\n\nId ustawienia: {entry['id']}"
    return f"{ISSUE_URL}?{urlencode({'title': title, 'body': body, 'labels': 'to discuss'})}"


def view():
    """id -> to, co szablon wstawia do wiersza ustawienia."""
    result = {}
    for entry in load():
        obsolete = "obsolete" in entry
        tags = ["obsolete"] if obsolete else entry.get("tags", [])
        result[entry["id"]] = {
            "name": entry["name"],
            "description": entry.get("description"),
            "labels": ", ".join(tags),
            "dev": entry.get("dev", False),
            "obsolete": obsolete,
            "issue_url": issue_link(entry) if obsolete else None,
        }
    return result
