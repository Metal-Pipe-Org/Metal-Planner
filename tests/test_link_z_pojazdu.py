"""Link „jestem w pojeździe” (zgłoszenie #522): adres niesie KURS z rozkładu,
którym się jedzie, i jego dzień, a nie przystanek, przy którym pojazd zaraz
stanie. Otwarcie linku wybiera ten kurs w miejscu, w którym jest w chwili
otwarcia; kurs, który już nie jedzie, to komunikat.

Reguły serwera na własnym rozkładzie (make_day). Część przeglądarkowa stoi na
tym samym rodzaju rozkładu, ułożonym wokół bieżącej chwili, bo strona liczy
„w pojeździe” zawsze od teraz; prawdziwa baza jest jej potrzebna tylko do
wczytania samej strony, tak jak w tests/test_link.py.
"""

import datetime
import threading
from urllib.parse import parse_qs, urlparse

import pytest

import gtfs
import onboard
import vehicles
from tests import flow
from tests.gtfs_builder import make_day

WHEN = datetime.datetime(2026, 1, 5, 0, 0, 0)


def _dzien(t=0):
    """146 „nasz” jedzie POCZATEK -> WSIADAM -> SRODEK -> CEL, ruszając o `t`;
    146 „dawny” przejechał tę samą trasę godzinę wcześniej."""
    return make_day([
        {"trip_id": "nasz", "label": "Autobus 146", "headsign": "CEL",
         "stops": [("POCZATEK", t, t), ("WSIADAM", t + 600, t + 600),
                   ("SRODEK", t + 1200, t + 1200), ("CEL", t + 2400, t + 2400)]},
        {"trip_id": "dawny", "label": "Autobus 146", "headsign": "CEL",
         "stops": [("POCZATEK", t - 3600, t - 3600), ("WSIADAM", t - 3000, t - 3000),
                   ("SRODEK", t - 2400, t - 2400), ("CEL", t - 1200, t - 1200)]},
    ])


def _w_pojezdzie():
    return {"num": "146", "mode": "bus", "stop": "WSIADAM", "headsign": None}


# ------------------------------------------------------------------ serwer


def test_jazda_z_pokladu_podaje_kurs_do_linku(install_day):
    """Odpowiedź z pokładu niesie rozkładowy kurs, którym się jedzie - także
    w trybie względnym, w którym planer liczy na jego przesuniętej kopii."""
    install_day(_dzien(3600))
    na_czas = flow.plan_flow("", "CEL", WHEN.replace(hour=1, minute=10),
                             in_vehicle=_w_pojezdzie())
    spozniony = flow.plan_flow("", "CEL", WHEN.replace(hour=1, minute=17),
                               in_vehicle=_w_pojezdzie())

    assert na_czas["onboard"]["trip"] == "nasz"
    assert spozniony["onboard"]["late_sec"] and spozniony["onboard"]["trip"] == "nasz"


def test_kurs_z_linku_jest_tam_gdzie_jest_w_chwili_otwarcia():
    """Ten sam kurs otwarty w dwóch chwilach jedzie spod dwóch różnych
    przystanków - tych, do których dojeżdża w danej chwili."""
    day = _dzien(3600)
    assert onboard.ride_now(day, "nasz", 3600 + 300) == {
        "num": "146", "mode": "bus", "headsign": "CEL",
        "stop": "WSIADAM", "stop_name": "WSIADAM"}
    assert onboard.ride_now(day, "nasz", 3600 + 900)["stop"] == "SRODEK"


def test_kurs_na_zywo_stoi_przy_swoim_nastepnym_przystanku():
    """Pojazd na żywo, który potwierdza kurs, mówi, gdzie ten kurs jest -
    tak samo jak w wyszukiwarce pojazdu."""
    day = _dzien(3600)
    lat, lon = day.stop_coords["WSIADAM"]
    live = [{"line": "146", "kind": "bus", "lat": lat, "lon": lon,
             "to": "CEL", "next": "SRODEK", "heading": 0, "stale": False}]
    assert onboard.ride_now(day, "nasz", 3600 + 300, live)["stop"] == "SRODEK"


def test_kurs_ktory_juz_nie_jedzie_nie_ma_miejsca():
    """Kurs skończony albo nieznany w rozkładzie nie zamienia się w inny."""
    day = _dzien(3600)
    assert onboard.ride_now(day, "dawny", 3600 + 300) is None
    assert onboard.ride_now(day, "nasz", 3600 + 2500) is None
    assert onboard.ride_now(day, "nie-ma-takiego", 3600 + 300) is None


def test_kurs_z_innego_dnia_juz_nie_jedzie(install_day, monkeypatch):
    """Link z kursem sprzed dnia mówi, że kurs już nie jedzie, choćby dziś
    jechał kurs o tym samym identyfikatorze."""
    from app import app

    install_day(_dzien(0))
    monkeypatch.setattr(vehicles, "get_vehicles", lambda: [])
    odpowiedz = app.test_client().get(
        "/api/onboard/trip", query_string={"trip": "nasz", "date": "2000-01-01"}).get_json()
    assert odpowiedz == {"error": "Ten kurs już nie jedzie."}


# ------------------------------------------------------------- przeglądarka


@pytest.fixture(scope="module")
def adres():
    try:
        gtfs.all_stop_names()
    except FileNotFoundError:
        pytest.skip("brak bazy rozkładów (data/gtfs.sqlite)")
    pytest.importorskip("playwright.sync_api")
    from werkzeug.serving import make_server
    import app as aplikacja
    serwer = make_server("127.0.0.1", 0, aplikacja.app, threaded=True)
    threading.Thread(target=serwer.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{serwer.server_port}/"
    serwer.shutdown()


@pytest.fixture(scope="module")
def przegladarka(adres):
    from playwright import sync_api
    from tests.test_uklad_telefonu import _chromium
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        yield browser
        browser.close()


@pytest.fixture
def teraz(install_day, monkeypatch):
    """Rozkład, w którym „nasz” ruszył 5 min temu i jest w drodze do WSIADAM,
    a „dawny” skończył bieg pół godziny temu. Zwraca dzisiejszą datę."""
    now = datetime.datetime.now(vehicles.WARSAW)
    now_sec = now.hour * 3600 + now.minute * 60 + now.second
    if not 3 * 3600 < now_sec < 23 * 3600:
        pytest.skip("rozkład wokół bieżącej chwili nie mieści się w dobie")
    install_day(_dzien(now_sec - 300))
    monkeypatch.setattr(vehicles, "get_vehicles", lambda: [])
    return now.date().isoformat()


@pytest.fixture
def otworz(przegladarka, adres):
    from tests.test_uklad_telefonu import PUSTE_ZRODLA, _odpowiedz
    konteksty = []

    def _otworz(zapytanie=""):
        context = przegladarka.new_context(
            viewport={"width": 390, "height": 844}, locale="pl-PL",
            timezone_id="Europe/Warsaw", service_workers="block")
        konteksty.append(context)
        page = context.new_page()
        page.bledy = []
        page.zapytania = []
        page.on("pageerror", lambda e: page.bledy.append(str(e)))
        page.on("request", lambda r: page.zapytania.append(r.url)
                if "/api/flow" in r.url else None)
        for wzor, odpowiedz in PUSTE_ZRODLA.items():
            page.route(wzor, _odpowiedz(odpowiedz))
        page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
        page.goto(adres + zapytanie)
        page.wait_for_selector("#end", state="attached")
        return page

    yield _otworz
    for context in konteksty:
        context.close()


def _parametry(url):
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


def test_jadac_wybranym_kursem_link_niesie_kurs_i_cel(teraz, otworz):
    """Po wyborze pojazdu z wyszukiwarki i celu adres niesie kurs, jego dzień
    i cel - bez przystanku i bez godziny."""
    page = otworz()
    page.click("#mode-vehicle")
    page.fill("#ob-query", "146")
    page.click("#ob-results .ob-result")
    page.fill("#end", "CEL")
    page.click("#search")
    page.wait_for_url("**trip=*")

    assert _parametry(page.url) == {"trip": "nasz", "date": teraz, "to": "CEL"}
    assert page.bledy == []


def test_link_z_trwajacym_kursem_jedzie_z_miejsca_kursu_w_chwili_otwarcia(teraz, otworz):
    """Otwarty link to „Jestem w pojeździe” z tym kursem, spod przystanku,
    do którego kurs dojeżdża teraz, i od razu wyszukanie do celu."""
    page = otworz(f"?trip=nasz&date={teraz}&to=CEL")
    page.wait_for_url("**trip=nasz*")
    page.wait_for_function("() => document.querySelector('#ob-summary:not([hidden])')")

    zapytanie = _parametry(page.zapytania[-1])
    assert (zapytanie["onboard_num"], zapytanie["onboard_stop"]) == ("146", "WSIADAM")
    assert "WSIADAM" in page.text_content("#ob-summary")
    assert page.input_value("#end") == "CEL"
    assert page.bledy == []


def test_link_ze_skonczonym_kursem_pokazuje_komunikat(teraz, otworz):
    """Kurs, który już nie jedzie, zostawia „Jestem w pojeździe” z krótkim
    komunikatem i niczego nie szuka."""
    page = otworz(f"?trip=dawny&date={teraz}&to=CEL")
    page.wait_for_selector("#ob-warn:not([hidden])")

    assert "Ten kurs już nie jedzie" in page.inner_text("#ob-warn")
    assert page.get_attribute("#mode-vehicle", "aria-pressed") == "true"
    assert page.zapytania == []
    assert page.bledy == []
