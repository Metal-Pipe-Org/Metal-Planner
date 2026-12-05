"""Pasek z najszybszym dojazdem zawsze stoi na samej górze (zgłoszenie #291).

Okienko z tablicą odjazdów stoi w tym samym górnym rzędzie co pasek. Gdy pasek
nie mieścił się obok niego, schodził pod okienko i po każdym otwarciu tablicy
skakał w dół. Test szuka, na komputerze w kilku szerokościach okna, paska
przy otwartej i zamkniętej tablicy: pasek ma stać w tym samym miejscu, a
tablica w rogu, gdy pasek jej nie zasłania, albo pod nim, gdy by na siebie
weszły (zgłoszenie #403).

Ta sama przeglądarka i ten sam serwer co test układu telefonu - i tak samo
pomija się bez playwright albo bez bazy rozkładów.
"""

import pytest

from test_uklad_telefonu import (PUSTE_ZRODLA, TRASA, _odpowiedz, _wybierz,  # noqa: F401
                                 adres, przegladarka)

OKNA = {"szerokie": (1600, 900), "komputer": (1280, 800), "waskie": (900, 700)}

PASEK_I_TABLICA_JS = """() => {
    const box = id => {
        const el = document.getElementById(id);
        const r = el.getBoundingClientRect();
        return {top: r.top, bottom: r.bottom, left: r.left, right: r.right,
                shown: !el.hidden};
    };
    return {bar: box('time-headline'), board: box('flow-panel')};
}"""


@pytest.fixture(params=list(OKNA), ids=list(OKNA))
def strona(request, przegladarka, adres):
    szerokosc, wysokosc = OKNA[request.param]
    context = przegladarka.new_context(locale="pl-PL", service_workers="block",
                                       viewport={"width": szerokosc, "height": wysokosc})
    page = context.new_page()
    bledy = []
    page.on("pageerror", lambda e: bledy.append(str(e)))
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(adres)
    page.wait_for_selector("#start")
    page.fill("#time", "12:00")
    _wybierz(page, "#start", TRASA[0])
    _wybierz(page, "#end", TRASA[1])
    page.wait_for_selector("#time-headline:not([hidden])", timeout=20000)
    page.wait_for_timeout(1500)       # tablica przystanku startowego dochodzi osobno
    yield page
    context.close()
    assert not bledy


def test_tablica_nie_spycha_paska(strona):
    page = strona
    page.evaluate("hideSidePanel()")
    bez = page.evaluate(PASEK_I_TABLICA_JS)
    assert not bez["board"]["shown"]

    page.evaluate("showSidePanel('<b>Katedra</b>' + '<p>odjazd</p>'.repeat(6))")
    z = page.evaluate(PASEK_I_TABLICA_JS)
    assert z["board"]["shown"]

    assert z["bar"]["top"] == bez["bar"]["top"] == 16
    margines = 16     # ten sam odstęp co HEADLINE_GAP w app.js
    na_siebie = (z["bar"]["left"] < z["board"]["right"] + margines
                 and z["board"]["left"] < z["bar"]["right"] + margines)
    if na_siebie:
        assert z["board"]["top"] >= z["bar"]["bottom"]
    else:
        assert z["board"]["top"] == 16


def test_zakres_mapy_na_pasku_tylko_z_ustawieniem(strona):
    page = strona
    page.wait_for_selector("#time-headline .headline-map", state="attached", timeout=20000)
    assert page.query_selector("#time-headline .headline-limit") is None
    assert page.query_selector("#time-headline .headline-sep") is None
    page.evaluate("""() => { const c = document.getElementById('headline-map-range');
                             c.checked = true; c.dispatchEvent(new Event('change')); }""")
    assert page.is_visible("#time-headline .headline-limit")
    assert page.is_visible("#time-headline .headline-sep")
    page.evaluate("""() => { const c = document.getElementById('headline-map-range');
                             c.checked = false; c.dispatchEvent(new Event('change')); }""")
    assert page.query_selector("#time-headline .headline-limit") is None
