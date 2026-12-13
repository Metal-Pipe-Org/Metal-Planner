"""Ustawienia „Ukryj pociągi”, „Ukryj przycisk zamiany ⇅” i tag „Wygląd”.

Testy zachowania w przeglądarce na własnym, małym rozkładzie (make_day),
bez data/gtfs.sqlite i bez sieci (zasada 3 z .claude/rules/porzadek.md).
"""

import json
import threading
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import config
import gtfs
import pkp
import timetables
from tests.gtfs_builder import make_day
from tests.test_uklad_telefonu import PUSTE_ZRODLA, _chromium, _odpowiedz

ROOT = Path(__file__).resolve().parent.parent

WYGLAD_USER = {
    "bikes-merged",
    "hide-swap",
    "no-pull-refresh",
    "via-open",
    "line-colors",
    "map-after-search",
}
WYGLAD_DEV = {"names-zoom", "zone-button", "walk-time"}


class _BrakBazyGeo:
    def execute(self, *args, **kwargs):
        return []

    def close(self):
        pass


def _rozklad():
    """Dwa przystanki z tramwajem i szybszym pociągiem obok, plus osobna stacja PKP."""
    names = {
        "A": "Przystanek A",
        "B": "Przystanek B",
        "PKP:A": "Przystanek A",
        "PKP:B": "Przystanek B",
        "PKP:C": "Stacja Kolejowa C",
    }
    tram = {
        "trip_id": "TRAM17",
        "label": "Tramwaj 17",
        "stops": [("A", 12 * 3600 + 300, 12 * 3600 + 300),
                  ("B", 12 * 3600 + 1500, 12 * 3600 + 1500)],
    }
    train = {
        "trip_id": "PKP99",
        "label": "KD 99",
        "stops": [("PKP:A", 12 * 3600 + 120, 12 * 3600 + 120),
                  ("PKP:B", 12 * 3600 + 600, 12 * 3600 + 600),
                  ("PKP:C", 12 * 3600 + 1200, 12 * 3600 + 1200)],
    }
    z_pociagami = make_day([tram, train], names=names)
    z_pociagami.pkp_stations = [(names[s], s) for s in ("PKP:A", "PKP:B", "PKP:C")]
    bez_pociagow = make_day(
        [tram],
        names={"A": "Przystanek A", "B": "Przystanek B"},
    )
    return z_pociagami, bez_pociagow, z_pociagami.stop_coords


@pytest.fixture
def serwer(monkeypatch):
    z_pociagami, bez_pociagow, coords = _rozklad()
    monkeypatch.setattr(
        gtfs, "load_day", lambda d, trains=True: z_pociagami if trains else bez_pociagow
    )
    monkeypatch.setattr(gtfs, "open_db", lambda: _BrakBazyGeo())
    monkeypatch.setattr(
        gtfs, "all_stop_names", lambda stations=None: ["Przystanek A", "Przystanek B"]
    )
    monkeypatch.setattr(
        gtfs,
        "all_stops_geo",
        lambda: [
            {"id": "A", "name": "Przystanek A", "lat": coords["A"][0], "lon": coords["A"][1]},
            {"id": "B", "name": "Przystanek B", "lat": coords["B"][0], "lon": coords["B"][1]},
        ],
    )
    monkeypatch.setattr(gtfs, "first_service_date", lambda: date(2026, 1, 1))
    monkeypatch.setattr(gtfs, "last_service_date", lambda: date(2026, 12, 31))
    monkeypatch.setattr(pkp, "all_station_names", lambda: ["Stacja Kolejowa C"])
    monkeypatch.setattr(
        pkp,
        "all_stations_geo",
        lambda: [
            {"id": "PKP:C", "name": "Stacja Kolejowa C",
             "lat": coords["PKP:C"][0], "lon": coords["PKP:C"][1]},
        ],
    )
    monkeypatch.setattr(timetables, "all_lines", lambda: [])
    monkeypatch.setattr(config, "dev_mode", lambda: True)

    from werkzeug.serving import make_server
    import app as aplikacja

    srv = make_server("127.0.0.1", 0, aplikacja.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/"
    srv.shutdown()


@pytest.fixture(scope="module")
def przegladarka():
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        yield browser
        browser.close()


def _otworz(przegladarka, url, viewport=(1280, 800)):
    w, h = viewport
    is_mobile = w <= 760
    context = przegladarka.new_context(
        viewport={"width": w, "height": h},
        is_mobile=is_mobile,
        has_touch=is_mobile,
        locale="pl-PL",
        service_workers="block",
    )
    page = context.new_page()
    page.bledy = []
    page.zapytania = []
    page.on("pageerror", lambda e: page.bledy.append(str(e)))
    page.on("request", lambda r: page.zapytania.append(r.url) if "/api/flow" in r.url else None)
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    page.route("**/api/nowosci", _odpowiedz([]))
    page.goto(url)
    page.wait_for_selector("#start")
    return context, page


def _ustaw_checkbox(page, setting_id, value):
    page.evaluate(
        """([id, value]) => {
            const el = document.getElementById(id);
            el.checked = value;
            el.dispatchEvent(new Event('change', {bubbles: true}));
        }""",
        [setting_id, value],
    )


def _parametry_flow(url):
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


def test_tagi_wyglad_w_rejestrze_i_schemie():
    rejestr = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
    z_wygladem = {w["id"] for w in rejestr["settings"] if "Wygląd" in w["tags"]}
    assert z_wygladem == WYGLAD_USER | WYGLAD_DEV

    schema = json.loads((ROOT / "settings.schema.json").read_text(encoding="utf-8"))
    przyklady = schema["properties"]["settings"]["items"]["properties"]["tags"]["items"]["examples"]
    assert "Wygląd" in przyklady
    assert przyklady.index("Traficar") < przyklady.index("Wygląd") < przyklady.index("Wygląd mapy")


@pytest.mark.parametrize("viewport", [(1280, 800), (390, 844)], ids=["komputer", "telefon"])
def test_ukryj_pociagi_chowa_przycisk_wylacza_pociagi_i_przywraca_stan(
    serwer, przegladarka, viewport
):
    telefon = viewport[0] <= 760
    context, page = _otworz(przegladarka, serwer, viewport=viewport)
    try:
        # Domyślnie przycisk 🚆 jest widoczny i włączony, a wyszukiwanie używa pociągu.
        assert page.locator("#trains-toggle").is_visible()
        assert page.locator("#trains-toggle").get_attribute("aria-pressed") == "true"

        def propozycje():
            return page.evaluate(
                "() => [...document.querySelectorAll('#results .journey')].map(el => el.getAttribute('aria-label') || '')"
            )

        page.fill("#time", "12:00")
        page.fill("#start", "Przystanek A")
        page.keyboard.press("Escape")
        page.fill("#end", "Przystanek B")
        page.keyboard.press("Escape")
        page.click("#search")
        page.wait_for_selector("#results .journey", state="attached")
        assert any("KD 99" in p for p in propozycje())
        assert "trains" not in _parametry_flow(page.zapytania[-1])

        # Na telefonie pasek warstw stoi w widoku mapy.
        if telefon:
            page.click('#view-tabs [data-view="map"]')

        # Włączenie „Ukryj pociągi” chowa 🚆 i przelicza trasę bez pociągów (trains=0).
        ile_przed = len(page.zapytania)
        _ustaw_checkbox(page, "hide-trains", True)
        assert page.locator("#trains-toggle").is_hidden()
        page.wait_for_timeout(400)
        assert len(page.zapytania) > ile_przed
        assert _parametry_flow(page.zapytania[-1]).get("trains") == "0"
        lista = propozycje()
        assert not any("KD 99" in p for p in lista)
        assert any("Tramwaj 17" in p for p in lista)

        # Wyłączenie „Ukryj pociągi” przywraca 🚆 w stanie włączonym i pociągi wracają.
        ile_przed = len(page.zapytania)
        _ustaw_checkbox(page, "hide-trains", False)
        assert page.locator("#trains-toggle").is_visible()
        assert page.locator("#trains-toggle").get_attribute("aria-pressed") == "true"
        page.wait_for_timeout(400)
        assert len(page.zapytania) > ile_przed
        assert "trains" not in _parametry_flow(page.zapytania[-1])
        assert any("KD 99" in p for p in propozycje())

        # Gdy pasażer sam zgasi 🚆, włączenie i wyłączenie „Ukryj pociągi” oddaje 🚆 zgaszone.
        page.click("#trains-toggle")
        assert page.locator("#trains-toggle").get_attribute("aria-pressed") == "false"
        page.wait_for_timeout(300)

        _ustaw_checkbox(page, "hide-trains", True)
        assert page.locator("#trains-toggle").is_hidden()

        # Po przeładowaniu strony „Ukryj pociągi” nadal działa, a poprzedni stan 🚆 pamięta.
        page.reload()
        page.wait_for_selector("#dev-toggle")
        if telefon:
            page.click('#view-tabs [data-view="map"]')
        assert page.locator("#trains-toggle").is_hidden()

        _ustaw_checkbox(page, "hide-trains", False)
        assert page.locator("#trains-toggle").is_visible()
        assert page.locator("#trains-toggle").get_attribute("aria-pressed") == "false"

        assert page.bledy == []
    finally:
        context.close()


@pytest.mark.parametrize("viewport", [(1280, 800), (390, 844)], ids=["komputer", "telefon"])
def test_ukryj_przycisk_zamiany_chowa_przycisk_bez_dziury(serwer, przegladarka, viewport):
    context, page = _otworz(przegladarka, serwer, viewport=viewport)
    try:
        assert page.locator("#swap").is_visible()

        _ustaw_checkbox(page, "hide-swap", True)
        assert page.locator("#swap").is_hidden()

        # Pola rozciągają się do prawej krawędzi .endpoints — bez dziury po ⇅.
        roznica, przelew = page.evaluate("""() => {
            const box = document.querySelector('.endpoints').getBoundingClientRect();
            const fields = document.querySelector('.endpoint-fields').getBoundingClientRect();
            return [Math.abs(box.right - fields.right),
                    document.documentElement.scrollWidth - innerWidth];
        }""")
        assert roznica < 1.0, f"została dziura po ⇅: {roznica}px"
        assert przelew <= 0, f"strona przewija się w bok o {przelew}px"

        _ustaw_checkbox(page, "hide-swap", False)
        assert page.locator("#swap").is_visible()
        assert page.bledy == []
    finally:
        context.close()


@pytest.mark.parametrize("dev_mode", [False, True], ids=["uzytkownik", "dev"])
def test_grupa_wyglad_i_wyszukiwarka_w_panelu_ustawien(serwer, przegladarka, monkeypatch, dev_mode):
    monkeypatch.setattr(config, "dev_mode", lambda: dev_mode)
    context, page = _otworz(przegladarka, serwer)
    try:
        page.click("#dev-toggle")
        page.wait_for_selector("#dev-panel:not([hidden])")

        # Nagłówek grupy „Wygląd” zawiera dokładnie oczekiwane ustawienia.
        ids_w_grupie = page.evaluate("""() => {
            const groups = [...document.querySelectorAll('#dev-panel details.set-group')];
            const g = groups.find(el => el.querySelector('summary')?.textContent.trim() === 'Wygląd');
            if (!g) return null;
            return [...g.querySelectorAll('.set-row, .set-copy')]
                .map(el => el.dataset.setting || el.dataset.copyOf);
        }""")
        assert ids_w_grupie is not None, "brak grupy „Wygląd” w panelu ⚙"
        oczekiwane = WYGLAD_USER | (WYGLAD_DEV if dev_mode else set())
        assert set(ids_w_grupie) == oczekiwane

        # Wyszukiwarka po wpisaniu „wygląd” znajduje ustawienia z tym tagiem.
        page.fill("#settings-search", "wygląd")
        widoczne_wyglad = set(page.evaluate("""() =>
            [...document.querySelectorAll('#dev-panel .set-row')]
                .filter(el => el.offsetParent !== null)
                .map(el => el.dataset.setting)
        """))
        assert oczekiwane.issubset(widoczne_wyglad)

        # Wyszukiwarka po wpisaniu „pociągi” znajduje „Ukryj pociągi”.
        page.fill("#settings-search", "pociągi")
        widoczne_pociagi = set(page.evaluate("""() =>
            [...document.querySelectorAll('#dev-panel .set-row')]
                .filter(el => el.offsetParent !== null)
                .map(el => el.dataset.setting)
        """))
        assert "hide-trains" in widoczne_pociagi

        assert page.bledy == []
    finally:
        context.close()
