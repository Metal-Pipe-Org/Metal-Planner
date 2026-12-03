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

    gps_flow = {
        **ODPOWIEDZ_FLOW,
        "start": "Wybrany punkt (51.1079, 17.0385)",
        "cars": [
            {
                "model": "Renault Clio",
                "plate": "DW12345",
                "from": "Wybrany punkt (51.1079, 17.0385)",
                "at": 29100,
                "arrival": 29700,
                "drive_sec": 600,
                "to_dest_m": 2500,
                "lat": 51.1081,
                "lon": 17.0389,
            },
        ],
        "scheme": {
            "nodes": [
                {"id": 0, "role": "start", "place": "Wybrany punkt (51.1079, 17.0385)"},
                {"id": 1, "role": "stop", "place": "Katedra"},
                {"id": 2, "role": "end", "place": "Wojszyce"},
            ],
            "edges": [],
            "walks": [{"from": 0, "to": 1}],
            "pairs": [{"from": 0, "to": 1, "min": 3, "m": 220}],
        },
        "journeys": [
            {
                **ODPOWIEDZ_FLOW["journeys"][0],
                "legs": [
                    {
                        "kind": "walk",
                        "from": "Wybrany punkt (51.1079, 17.0385)",
                        "to": "Katedra",
                        "minutes": 3,
                    },
                    *ODPOWIEDZ_FLOW["journeys"][0]["legs"],
                ],
            },
        ],
    }

    context, page = _strona(
        przegladarka,
        handler,
        flow_response=gps_flow,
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
        assert dane["map"]["walks"][0]["from"] == "start (◎)"
        assert dane["map"]["cars"][0]["from"] == "start (◎)"
        assert dane["journeys"][0]["legs"][0]["from"] == "start (◎)"
        caly_json = json.dumps(dane)
        for zakazane in ("51.1079", "17.0385", "51.1078852", "17.0385376", "Wybrany punkt"):
            assert zakazane not in caly_json
    finally:
        context.close()


def test_start_z_lokalizacji_maskuje_tylko_start_a_klikniety_cel_zostaje(przegladarka, adres):
    wyslane = []

    def handler(route):
        wyslane.append(json.loads(route.request.post_data))
        route.fulfill(
            status=201,
            content_type="application/json",
            body=json.dumps({
                "number": 127,
                "url": "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/127",
            }),
        )

    start = "Wybrany punkt (51.1079, 17.0385)"
    cel = "Wybrany punkt (51.0500, 17.0100)"
    gps_flow = {
        **ODPOWIEDZ_FLOW,
        "start": start,
        "end": cel,
        "journeys": [
            {
                **ODPOWIEDZ_FLOW["journeys"][0],
                "legs": [
                    {"kind": "walk", "from": start, "to": "Katedra", "minutes": 3},
                    {"kind": "walk", "from": "Katedra", "to": cel, "minutes": 5},
                ],
            },
        ],
    }

    context, page = _strona(
        przegladarka,
        handler,
        flow_response=gps_flow,
        geolocation={"latitude": 51.1078852, "longitude": 17.0385376},
    )
    try:
        page.goto(f"{adres}?from=gps&to=Wojszyce")
        page.wait_for_selector(".journey", state="visible")
        _otworz_formularz(page)
        page.fill("#feedback-text", "Start z GPS, cel z mapy")
        page.click("#feedback-submit")
        page.wait_for_selector("#feedback-thanks", state="visible")

        legs = wyslane[0]["journeys"][0]["legs"]
        assert legs[0]["from"] == "start (◎)"
        assert legs[1]["to"] == cel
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
        assert "map" not in wyslane[0]
        assert "journeys" not in wyslane[0]
    finally:
        context.close()


ODPOWIEDZ_MAPA_BEZ_PROPOZYCJI = {
    "stage": "map",
    "start": "Katedra",
    "end": "Wojszyce",
    "departure": "08:00",
    "starts": "08:05",
    "best_arrival": "08:28",
    "best_sec": 1680,
    "ride_sec": 1380,
    "map_from": "08:00",
    "deadline": "08:40",
    "limit_sec": 2400,
    "deadline_sec": 31200,
    "day_offset": 0,
    "fastest": {
        "legs": [
            {"kind": "tram", "num": "17", "minutes": 6},
            {"kind": "bus", "num": "145", "minutes": 13},
        ],
    },
    "segments": [
        {
            "path": [[51.11412, 17.04623], [51.11145, 17.06234]],
            "num": "17",
            "kind": "tram",
            "headsign": "SĘPOLNO",
            "w": 1.0,
            "stops_n": ["Katedra", "pl. Grunwaldzki"],
            "stops_t": [[51.11412, 17.04623, 29100], [51.11145, 17.06234, 29460]],
            "arrive": 30480,
        },
        {
            "path": [[51.11145, 17.06234], [51.06912, 17.05123]],
            "num": "145",
            "kind": "bus",
            "headsign": "GAJ",
            "w": 1.0,
            "stops_n": ["pl. Grunwaldzki", "Wojszyce"],
            "stops_t": [[51.11145, 17.06234, 29700], [51.06912, 17.05123, 30480]],
            "arrive": 30480,
        },
    ],
    "nodes": [
        {
            "name": "pl. Grunwaldzki",
            "place": "pl. Grunwaldzki",
            "lat": 51.11145,
            "lon": 17.06234,
            "clat": 51.1115,
            "clon": 17.0624,
            "sec": 29460,
            "w": 1.0,
            "lines": [
                # Celowo inny kierunek tej samej linii w węźle: kawałek ma brać swój własny.
                {"num": "17", "kind": "tram", "headsign": "KLECINA", "flow": "start", "depart_by": 29900},
                {"num": "17", "kind": "tram", "headsign": "SĘPOLNO", "flow": "end", "arrive": 29460},
                {"num": "145", "kind": "bus", "headsign": "GAJ", "flow": "start", "depart_by": 30000},
            ],
        },
    ],
    "scheme": {
        "nodes": [
            {"id": 0, "role": "start", "place": "Katedra"},
            {"id": 1, "role": "stop", "place": "pl. Grunwaldzki"},
            {"id": 2, "role": "end", "place": "Wojszyce"},
        ],
        "edges": [{"from": 0, "to": 2, "lines": [{"num": "17", "kind": "tram"}]}],
        "walks": [{"from": 0, "to": 1}],
        "pairs": [{"from": 0, "to": 1, "min": 6, "m": 420}],
    },
    "journeys": [],
}


def test_wylaczone_propozycje_tras_wysylaja_pasek_i_mape_bez_wspolrzednych(przegladarka, adres):
    wyslane = []

    def handler(route):
        wyslane.append(json.loads(route.request.post_data))
        route.fulfill(
            status=201,
            content_type="application/json",
            body=json.dumps({
                "number": 127,
                "url": "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/127",
            }),
        )

    context, page = _strona(przegladarka, handler, flow_response=ODPOWIEDZ_MAPA_BEZ_PROPOZYCJI)
    try:
        # Wyłączamy „Propozycje tras” i włączamy schemat: schemat nie ma dokładać osobnej sekcji.
        page.add_init_script(
            "localStorage.setItem('metal-planner:settings', JSON.stringify({'routes-on': false, 'scheme-on': true}));"
        )
        page.goto(f"{adres}?from=Katedra&to=Wojszyce")
        page.wait_for_selector("#time-headline", state="visible")

        _otworz_formularz(page)
        page.fill("#feedback-text", "Zgłoszenie przy wyłączonych propozycjach tras")
        page.click("#feedback-submit")
        page.wait_for_selector("#feedback-thanks", state="visible")

        assert len(wyslane) == 1
        dane = wyslane[0]
        assert dane["search"]["filters"]["routes"] is False
        assert "journeys" not in dane
        # Pasek „Najszybciej…” obecny mimo wyłączonej listy propozycji.
        headline = dane["search"]["headline"]
        assert headline["starts"] == "08:05"
        assert headline["best_arrival"] == "08:28"
        assert headline["map_from"] == "08:00"
        assert headline["deadline"] == "08:40"
        assert [l["num"] for l in headline["legs"]] == ["17", "145"]
        # Mapa zawiera linie (z własnym kierunkiem, nie zgadywanym z węzła), węzły i przejścia piesze, bez geometrii, współrzędnych i scheme_extra.
        mapa = dane["map"]
        assert "scheme_extra" not in mapa
        assert len(mapa["segments"]) == 2
        assert mapa["segments"][0]["headsign"] == "SĘPOLNO"
        assert mapa["segments"][0]["from"] == "Katedra"
        assert mapa["segments"][0]["to"] == "pl. Grunwaldzki"
        assert mapa["segments"][0]["from_time"] == "8:05"
        assert mapa["nodes"][0]["name"] == "pl. Grunwaldzki"
        assert mapa["walks"][0] == {"from": "Katedra", "to": "pl. Grunwaldzki", "minutes": 6, "metres": 420}
        mapa_json = json.dumps(mapa)
        for zakazane in ("path", "51.114", "17.046", "51.111", "17.062"):
            assert zakazane not in mapa_json
    finally:
        context.close()


def test_brak_wyniku_wysyla_komunikat_ktory_zobaczyl_pasazer(przegladarka, adres):
    wyslane = []

    def handler(route):
        wyslane.append(json.loads(route.request.post_data))
        route.fulfill(
            status=201,
            content_type="application/json",
            body=json.dumps({
                "number": 128,
                "url": "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/128",
            }),
        )

    context, page = _strona(
        przegladarka,
        handler,
        flow_response={"error": "Nie znaleziono żadnego połączenia."},
    )
    try:
        page.goto(f"{adres}?from=Katedra&to=Wojszyce")
        page.wait_for_selector(".notice.error", state="visible")

        _otworz_formularz(page)
        page.fill("#feedback-text", "Czemu nic nie znalazło?")
        page.click("#feedback-submit")
        page.wait_for_selector("#feedback-thanks", state="visible")

        assert len(wyslane) == 1
        dane = wyslane[0]
        assert dane["search"]["no_result"] == "Nie znaleziono żadnego połączenia."
        assert "headline" not in dane["search"]
        assert "map" not in dane
        assert "journeys" not in dane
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
