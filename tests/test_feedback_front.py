"""Formularz zgłaszania uwag w oknie „O aplikacji” (zgłoszenia #513, #581),
sprawdzany w prawdziwej przeglądarce. Endpoint /api/feedback jest atrapą,
a testy działają bez sieci i bez data/gtfs.sqlite."""

import json
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import gtfs
import pkp
import timetables
from tests.test_uklad_telefonu import PUSTE_ZRODLA, _chromium, _odpowiedz


PRZYSTANKI = ["Katedra", "pl. Grunwaldzki", "Wojszyce"]
LINIE = [
    {"num": "17", "mode": "tram"},
    {"num": "145", "mode": "bus"},
]

ODPOWIEDZ_FLOW = {
    "stage": "map",
    "start": "Katedra",
    "end": "Wojszyce",
    "starts": "08:05",
    "fastest": "08:28",
    "segments": [],
    "nodes": [],
    "journeys": [
        {
            "departure": "08:05",
            "arrival": "08:28",
            "duration_min": 23,
            "transfers": 1,
            "wait_min": 5,
            "legs": [
                {
                    "kind": "ride",
                    "mode": "tram",
                    "num": "17",
                    "line": "17",
                    "headsign": "SĘPOLNO",
                    "from": "Katedra",
                    "to": "pl. Grunwaldzki",
                    "from_time": "08:05",
                    "to_time": "08:11",
                    "minutes": 6,
                    "stops_count": 3,
                    "path": [[51.114, 17.046], [51.111, 17.062]],
                },
                {
                    "kind": "ride",
                    "mode": "bus",
                    "num": "145",
                    "line": "145",
                    "headsign": "GAJ",
                    "from": "pl. Grunwaldzki",
                    "to": "Wojszyce",
                    "from_time": "08:15",
                    "to_time": "08:28",
                    "minutes": 13,
                    "stops_count": 5,
                    "path": [[51.111, 17.062], [51.069, 17.051]],
                },
            ],
        },
    ],
}


@pytest.fixture(scope="module")
def adres():
    mp = pytest.MonkeyPatch()
    if not gtfs.DB_PATH.exists():
        mp.setattr(gtfs, "all_stop_names", lambda *_a, **_kw: list(PRZYSTANKI))
        mp.setattr(timetables, "all_lines", lambda: list(LINIE))
        mp.setattr(pkp, "all_station_names", lambda: [])
        mp.setattr(pkp, "all_stations_geo", lambda: [])
    from werkzeug.serving import make_server
    import app as aplikacja
    serwer = make_server("127.0.0.1", 0, aplikacja.app, threaded=True)
    threading.Thread(target=serwer.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{serwer.server_port}/"
    serwer.shutdown()
    mp.undo()


@pytest.fixture(scope="module")
def przegladarka():
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        yield browser
        browser.close()


def _strona(przegladarka, handler_feedback, flow_response=None, geolocation=None):
    kwargs = {"service_workers": "block"}
    if geolocation is not None:
        kwargs["geolocation"] = geolocation
        kwargs["permissions"] = ["geolocation"]
    context = przegladarka.new_context(**kwargs)
    page = context.new_page()
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/api/stops*", _odpowiedz([]))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    if flow_response is not None:
        page.route("**/api/flow*", _odpowiedz(flow_response))
    else:
        page.route("**/api/flow*", lambda route: route.abort())
    page.route("**/api/timetable*", lambda route: route.abort())
    page.route("**/api/nowosci", _odpowiedz([]))
    page.route("**/api/feedback", handler_feedback)
    return context, page


def _otworz_formularz(page):
    page.click("#about-toggle")
    page.wait_for_selector("#about", state="visible")
    page.click("#about-report")
    page.wait_for_selector("#feedback-form", state="visible")


def test_formularz_otwiera_sie_i_wysyla_zgloszenie_z_podziekowaniem(przegladarka, adres):
    wyslane = []

    def handler(route):
        wyslane.append(json.loads(route.request.post_data))
        route.fulfill(
            status=201,
            content_type="application/json",
            body=json.dumps({
                "number": 123,
                "url": "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/123",
            }),
        )

    context, page = _strona(przegladarka, handler)
    try:
        page.goto(f"{adres}?from=Katedra&to=Wojszyce&time=8:00")
        _otworz_formularz(page)

        assert page.locator("#feedback-include-search").is_checked()
        assert page.locator("#feedback-submit").is_disabled()
        form_text = page.locator("#feedback-form").inner_text()
        assert "Zgłoszenie będzie publiczne, ale nie jest powiązane z Twoją osobą." in form_text
        assert "przybliżone miejsce" in form_text

        # Samych spacji nie da się wysłać.
        page.fill("#feedback-text", "   ")
        assert page.locator("#feedback-submit").is_disabled()

        page.fill("#feedback-text", "Nie widać przesiadki na Katedrze")
        assert not page.locator("#feedback-submit").is_disabled()
        page.click("#feedback-submit")

        page.wait_for_selector("#feedback-thanks", state="visible")
        assert page.locator("#feedback-form").is_hidden()
        assert page.locator("#feedback-thanks").inner_text() == "Dziękujemy! Zgłoszenie #123"
        link = page.locator("#feedback-thanks a")
        assert link.get_attribute("href") == "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/123"

        assert len(wyslane) == 1
        dane = wyslane[0]
        assert dane["text"] == "Nie widać przesiadki na Katedrze"
        assert "from=Katedra" in dane["url"]
        assert dane["device"] in ("telefon", "komputer")
        assert "×" in dane["screen"]
        assert isinstance(dane["changed_settings"], dict)
        assert dane["search"]["from"] == "Katedra"
        assert dane["search"]["to"] == "Wojszyce"
        assert dane["search"]["time"] == "08:00"
        assert dane["search"]["time_mode"] == "manual"
        assert isinstance(dane["search"]["filters"], dict)
    finally:
        context.close()


def test_wyszukiwanie_na_teraz_wysyla_godzine_date_i_propozycje_bez_zmiany_linku(przegladarka, adres):
    wyslane = []

    def handler(route):
        wyslane.append(json.loads(route.request.post_data))
        route.fulfill(
            status=201,
            content_type="application/json",
            body=json.dumps({
                "number": 125,
                "url": "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/125",
            }),
        )

    context, page = _strona(przegladarka, handler, flow_response=ODPOWIEDZ_FLOW)
    try:
        page.goto(f"{adres}?from=Katedra&to=Wojszyce")
        page.wait_for_selector(".journey", state="visible")
        # Rozwijamy pierwszą propozycję, żeby sprawdzić raportowanie widoku szczegółów.
        page.click(".journey")

        _otworz_formularz(page)
        page.fill("#feedback-text", "Sprawdzam trasę na teraz")
        page.click("#feedback-submit")
        page.wait_for_selector("#feedback-thanks", state="visible")

        assert len(wyslane) == 1
        dane = wyslane[0]
        # Link nie dostaje godziny ani daty przy „teraz”.
        assert "time=" not in dane["url"]
        assert "date=" not in dane["url"]
        # Dane wyszukiwania mają jednak i godzinę, i datę, i tryb „now”.
        assert dane["search"]["time"]
        assert dane["search"]["date"]
        assert dane["search"]["time_mode"] == "now"
        assert dane["search"]["view"]["screen"] == "journey_detail"
        assert dane["search"]["view"]["journey_index"] == 1
        assert len(dane["journeys"]) == 1
        assert dane["journeys"][0]["departure"] == "08:05"
        assert dane["journeys"][0]["selected"] is True
        assert [leg["line"] for leg in dane["journeys"][0]["legs"]] == ["17", "145"]
    finally:
        context.close()


def test_start_z_lokalizacji_wysyla_wspolrzedne_zaokraglone_do_trzech_miejsc(przegladarka, adres):
    wyslane = []

    def handler(route):
        wyslane.append(json.loads(route.request.post_data))
        route.fulfill(
            status=201,
            content_type="application/json",
            body=json.dumps({
                "number": 126,
                "url": "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/126",
            }),
        )

    context, page = _strona(
        przegladarka,
        handler,
        flow_response=ODPOWIEDZ_FLOW,
        geolocation={"latitude": 51.1078852, "longitude": 17.0385376},
    )
    try:
        page.goto(f"{adres}?from=gps&to=Wojszyce")
        page.wait_for_selector(".journey", state="visible")
        _otworz_formularz(page)
        page.fill("#feedback-text", "Start z GPS")
        page.click("#feedback-submit")
        page.wait_for_selector("#feedback-thanks", state="visible")

        assert len(wyslane) == 1
        dane = wyslane[0]
        assert "from=gps" in dane["url"]
        assert dane["search"]["from"] == {"gps": True, "lat": 51.108, "lon": 17.039}
    finally:
        context.close()


def test_odznaczony_checkbox_nie_wysyla_danych_wyszukiwania(przegladarka, adres):
    wyslane = []

    def handler(route):
        wyslane.append(json.loads(route.request.post_data))
        route.fulfill(
            status=201,
            content_type="application/json",
            body=json.dumps({
                "number": 124,
                "url": "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/124",
            }),
        )

    context, page = _strona(przegladarka, handler, flow_response=ODPOWIEDZ_FLOW)
    try:
        page.goto(f"{adres}?from=Katedra&to=Wojszyce&time=8:00")
        page.wait_for_selector(".journey", state="visible")
        _otworz_formularz(page)
        page.uncheck("#feedback-include-search")
        page.fill("#feedback-text", "Ogólna uwaga do wyglądu")
        page.click("#feedback-submit")
        page.wait_for_selector("#feedback-thanks", state="visible")

        assert len(wyslane) == 1
        assert "url" not in wyslane[0]
        assert "search" not in wyslane[0]
        assert "journeys" not in wyslane[0]
    finally:
        context.close()


def test_blad_wysylki_pokazuje_komunikat_i_zostawia_wpisany_tekst(przegladarka, adres):
    def handler(route):
        route.fulfill(
            status=503,
            content_type="application/json",
            body=json.dumps({"error": "Zgłaszanie uwag jest chwilowo niedostępne."}),
        )

    context, page = _strona(przegladarka, handler)
    try:
        page.goto(adres)
        _otworz_formularz(page)
        tekst = "Ważna uwaga, której nie chcę pisać drugi raz"
        page.fill("#feedback-text", tekst)
        page.click("#feedback-submit")

        page.wait_for_selector("#feedback-error", state="visible")
        assert "niedostępne" in page.locator("#feedback-error").inner_text()
        assert page.locator("#feedback-form").is_visible()
        assert page.input_value("#feedback-text") == tekst
        assert not page.locator("#feedback-submit").is_disabled()
    finally:
        context.close()
