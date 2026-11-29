"""Formularz zgłaszania uwag w oknie „O aplikacji” (zgłoszenie #513),
sprawdzany w prawdziwej przeglądarce. Endpoint /api/feedback jest atrapą."""

import json
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import gtfs
from tests.test_uklad_telefonu import PUSTE_ZRODLA, _chromium, _odpowiedz


@pytest.fixture(scope="module")
def adres():
    try:
        gtfs.all_stop_names()
    except FileNotFoundError:
        pytest.skip("brak bazy rozkładów (data/gtfs.sqlite)")
    from werkzeug.serving import make_server
    import app as aplikacja
    serwer = make_server("127.0.0.1", 0, aplikacja.app, threaded=True)
    threading.Thread(target=serwer.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{serwer.server_port}/"
    serwer.shutdown()


@pytest.fixture(scope="module")
def przegladarka():
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        yield browser
        browser.close()


def _strona(przegladarka, handler_feedback):
    context = przegladarka.new_context(service_workers="block")
    page = context.new_page()
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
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
        assert "Zgłoszenie będzie publiczne, ale nie jest powiązane z Twoją osobą." in page.locator("#feedback-form").inner_text()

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
    finally:
        context.close()


def test_odznaczony_checkbox_nie_wysyla_adresu_wyszukiwania(przegladarka, adres):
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

    context, page = _strona(przegladarka, handler)
    try:
        page.goto(f"{adres}?from=Katedra&to=Wojszyce&time=8:00")
        _otworz_formularz(page)
        page.uncheck("#feedback-include-search")
        page.fill("#feedback-text", "Ogólna uwaga do wyglądu")
        page.click("#feedback-submit")
        page.wait_for_selector("#feedback-thanks", state="visible")

        assert len(wyslane) == 1
        assert "url" not in wyslane[0]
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
