"""Układ na telefonie (zgłoszenie #117) - sprawdzany w PRAWDZIWEJ przeglądarce.

Telefon ma własny arkusz i własny skrypt (static/phone.css, static/phone.js),
ale zmiany robi się zwykle pod komputer i to one psuły telefon po cichu:
przycisk wystający poza kartę, pasek schowany pod okienkiem, przyciski +/−
pod zakładkami. Ten test zamiast pamiętania: otwiera stronę w rozmiarze
dwóch telefonów, przechodzi przez wyszukanie trasy, zakładki i rozkład przystanku i w każdym
stanie mierzy, czy

  - strony nie da się przewinąć w bok,
  - żaden przycisk ani pole nie wystaje poza ekran ani poza swoją kartę,
  - na ekranie mapy nakładki (panel, warstwy, pasek z czasem, okienko
    z rozkładem, zakładki) nie leżą jedna na drugiej,

a po wyszukaniu - czy formularz zwinął się do jednej linijki. Pasek z nazwą
aplikacji ma w każdym stanie tę samą wysokość, a ⚙ to samo miejsce - osobno
na każdym telefonie i osobno na komputerze (#257). Do tego rozkład:
z pustego zakładka „Mapa" wychodzi sama, a z wybranym zostaje na mapie
z „Zamknij rozkład". Telefon w poziomie nie jest wspierany: zamiast układu
widać zasłonę „Obróć telefon pionowo", a tablet i komputer jej nie widzą.

Osobno rząd przycisków pod nazwą aplikacji (warstwy i moje miejsca) na
komputerze - stoi tam w panelu stałej szerokości i każdy kolejny przycisk
zjada jego zapas. Mierzony przy komplecie (z 🅿). Na telefonie warstwy i moje
miejsca stoją w kolumnach na mapie (sprawdza je test nachodzenia nakładek),
a w zakładkach z listą ich nie ma (#257).

Trasa jest liczona na prawdziwej bazie rozkładów (o 12:00, żeby zawsze coś
jechało); żywe źródła - pojazdy, auta, rowery - dostają puste listy, żeby
wynik nie zależał od internetu. Leaflet i tak idzie z sieci.

Pomija się bez playwright, bez przeglądarki albo bez bazy rozkładów - tak
samo, jak emulator frontu pomija się bez osascript. Przeglądarka: ta od
playwright, a gdy jej wersja się nie zgadza, dowolny Chromium z jego cache'u.
"""

import glob
import json
import threading
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import gtfs

TELEFONY = {"iphone": (390, 844), "maly-android": (360, 640)}

TRASA = ("Sosnowiecka", "Wojszyce")
PRZYSTANEK = "Sosnowiecka"

PUSTE_ZRODLA = {
    "**/api/vehicles*": {"vehicles": []},
    "**/api/cars*": {"cars": []},
    "**/api/bikes*": {"stations": [], "free": []},
}

# Pomiar całego ekranu naraz, po stronie przeglądarki. Zwraca listę opisów
# tego, co jest nie tak - pusta lista to dobry układ.
UKLAD_JS = """async (mapView) => {
    // Jedna klatka na przestawienie się układu po kliknięciu (phone.js liczy
    // miejsce w ResizeObserverze, który odpala tuż przed rysowaniem).
    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
    const problems = [];
    const W = innerWidth, H = innerHeight;
    const visible = el => {
        if (!el || !el.getClientRects().length) return false;
        const s = getComputedStyle(el);
        const b = el.getBoundingClientRect();
        return s.visibility !== 'hidden' && b.width > 0 && b.height > 0;
    };
    const name = el => el.id ? '#' + el.id
        : el.className ? el.tagName.toLowerCase() + '.' + String(el.className).split(' ')[0]
        : el.tagName.toLowerCase();
    const EPS = 0.5;
    const inside = (a, b) => a.left >= b.left - EPS && a.right <= b.right + EPS
                          && a.top >= b.top - EPS && a.bottom <= b.bottom + EPS;

    if (document.documentElement.scrollWidth > W) {
        problems.push('strona przewija się w bok: ' + document.documentElement.scrollWidth
                      + ' px przy ekranie ' + W + ' px');
    }

    // Listy wyników i panel ⚙ przewijają się w sobie - to, co jest pod ich
    // krawędzią, jest po prostu niżej na liście, a nie wystaje. Pola godziny
    // i daty w .when-fields są niewidoczne (pokazuje je pastylka).
    const controls = [...document.querySelectorAll('button, input, select, .tab')]
        .filter(el => visible(el)
                && !el.closest('.results, #tt-results, #dev-panel, .leaflet-container, .when-fields'));
    const screen = {left: 0, top: 0, right: W, bottom: H};
    for (const el of controls) {
        const box = el.getBoundingClientRect();
        if (!inside(box, screen)) problems.push(name(el) + ' wystaje poza ekran');
        const card = el.closest('#sidebar .card');
        if (card && !inside(box, card.getBoundingClientRect())) {
            problems.push(name(el) + ' wystaje poza swoją kartę');
        }
    }

    if (mapView) {
        const overlays = ['#sidebar', '.layer-bar', '.places-bar', '#time-headline', '#flow-panel',
                          '#tt-results', '#view-tabs']
            .map(sel => document.querySelector(sel)).filter(el => visible(el) && !el.hidden);
        for (let i = 0; i < overlays.length; i++) {
            for (let j = i + 1; j < overlays.length; j++) {
                const a = overlays[i].getBoundingClientRect(), b = overlays[j].getBoundingClientRect();
                if (a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom) {
                    problems.push(name(overlays[i]) + ' nachodzi na ' + name(overlays[j]));
                }
            }
        }
    }
    return problems;
}"""


# Pasek z nazwą: jego wysokość i miejsce ⚙. Zaokrąglone do piksela - liczy
# się przeskok widoczny dla oka, a nie ułamek z zaokrąglania czcionki.
PASEK_JS = """() => {
    const bar = document.querySelector('.app-bar').getBoundingClientRect();
    const gear = document.getElementById('dev-toggle').getBoundingClientRect();
    return {pasek: Math.round(bar.height), pasek_gora: Math.round(bar.top),
            zebatka_gora: Math.round(gear.top), zebatka_lewo: Math.round(gear.left),
            zebatka_prawo: Math.round(gear.right)};
}"""


def _chromium(playwright):
    try:
        return playwright.chromium.launch()
    except sync_api.Error:
        pass
    for path in sorted(glob.glob(str(Path.home() / "Library/Caches/ms-playwright/chromium-*"
                                     "/chrome-mac*/Google Chrome for Testing.app/Contents"
                                     "/MacOS/Google Chrome for Testing")), reverse=True):
        return playwright.chromium.launch(executable_path=path)
    pytest.skip("brak przeglądarki dla playwright (playwright install chromium)")


@pytest.fixture(scope="module")
def adres():
    try:
        gtfs.all_stop_names()
    except FileNotFoundError:
        pytest.skip("brak bazy rozkładów (data/gtfs.sqlite) - strona pokazałaby sam błąd")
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


def _odpowiedz(tresc):
    return lambda route: route.fulfill(status=200, content_type="application/json",
                                       body=json.dumps(tresc))


def _wybierz(page, pole, nazwa):
    page.fill(pole, nazwa)
    page.wait_for_selector(pole + "-list:not([hidden])")
    page.keyboard.press("Enter")


@pytest.fixture(scope="module", params=list(TELEFONY), ids=list(TELEFONY))
def przebieg(request, adres, przegladarka):
    """Jedno przejście przez aplikację na danym telefonie; zwraca pomiary
    z każdego stanu ekranu i błędy JS, które po drodze wypadły."""
    width, height = TELEFONY[request.param]
    context = przegladarka.new_context(
        viewport={"width": width, "height": height}, device_scale_factor=2,
        is_mobile=True, has_touch=True, locale="pl-PL", service_workers="block")
    page = context.new_page()
    bledy = []
    page.on("pageerror", lambda e: bledy.append(str(e)))
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())

    uklad = {}
    pasek = {}

    def zmierz(stan, widok_mapy):
        uklad[stan] = page.evaluate(UKLAD_JS, widok_mapy)
        pasek[stan] = page.evaluate(PASEK_JS)

    page.goto(adres)
    page.wait_for_selector("#start")
    telefon = page.is_visible("#view-tabs") and not page.is_visible("#rotate-cover")
    zmierz("start", True)
    page.click("#mode-vehicle")
    zmierz("jestem w pojeździe", True)
    page.click("#mode-place")

    page.fill("#time", "12:00")
    _wybierz(page, "#start", TRASA[0])
    _wybierz(page, "#end", TRASA[1])
    # Wybór celu z podpowiedzi sam odpala wyszukiwanie - wtedy „Szukaj" kręci
    # się aż do końca, a formularz zwija się przy pierwszym wyniku.
    if not page.evaluate("document.body.classList.contains('searching')") \
            and page.is_visible("#search"):
        page.click("#search")
    page.wait_for_selector("#time-headline:not([hidden])", timeout=20000)
    page.wait_for_timeout(1500)       # tablica przystanku startowego dochodzi osobno
    zmierz("po wyszukaniu", True)
    zwiniety = {
        "linijka": page.is_visible(".search-summary"),
        "pola": page.is_visible("#start"),
        "wysokosc": page.evaluate("document.querySelector('.search-card').getBoundingClientRect().height"),
    }

    page.click(".search-summary")
    zmierz("rozwinięty formularz", True)

    page.click('#view-tabs [data-view="list"]')
    zmierz("zakładka Trasy", False)

    w_rozkladzie = "document.body.classList.contains('mode-timetable')"
    page.click('#view-tabs [data-view="timetable"]')
    zmierz("zakładka Rozkład, nic nie wybrano", False)
    page.click('#view-tabs [data-view="map"]')
    z_pustego = {"wciaz_rozklad": page.evaluate(w_rozkladzie),
                 "wyszukiwarka": page.is_visible(".search-card")}

    page.click('#view-tabs [data-view="timetable"]')
    _wybierz(page, "#tt-query", PRZYSTANEK)
    page.wait_for_selector("#tt-results .tt-rows, #tt-results .card")
    page.wait_for_timeout(1000)
    zmierz("zakładka Rozkład, przystanek", False)
    page.click('#view-tabs [data-view="map"]')
    z_wybranego = {"wciaz_rozklad": page.evaluate(w_rozkladzie),
                   "zamknij": page.is_visible("#tt-close")}
    zmierz("rozkład na mapie", True)

    page.click("#dev-toggle")
    pasek["ustawienia"] = page.evaluate(PASEK_JS)

    context.close()
    return {"telefon": telefon, "uklad": uklad, "pasek": pasek, "zwiniety": zwiniety,
            "z_pustego": z_pustego, "z_wybranego": z_wybranego, "bledy": bledy}


def test_uklad_telefonu_obowiazuje(przebieg):
    """Kontrola samego scenariusza - telefon w pionie ma układ telefonu
    (zakładki na dole) i nie ma na nim zasłony od obrotu."""
    assert przebieg["telefon"]


# Znany błąd: na wąskim telefonie pasek warstw nachodzi na „moje miejsca".
# Czeka na decyzję, jak go zmieścić; po naprawie oba testy zzielenieją
# i oznaczenia trzeba zdjąć (strict).
ZNANY_BLAD_536 = pytest.mark.xfail(
    reason="#536: od przycisku „Pociągi” pasek warstw ma 9 przycisków i na telefonie "
           "360 px nachodzi na pasek „moje miejsca”",
    raises=AssertionError, strict=True)


def test_nic_nie_wystaje_ani_nie_nachodzi(przebieg, request):
    """Sedno #117: w żadnym stanie ekranu nic nie wystaje poza ekran ani poza
    kartę, a nakładki na mapie nie leżą jedna na drugiej."""
    if request.node.callspec.params["przebieg"] == "maly-android":
        request.applymarker(ZNANY_BLAD_536)
    problemy = {stan: p for stan, p in przebieg["uklad"].items() if p}
    assert not problemy, json.dumps(problemy, ensure_ascii=False, indent=2)


def test_wyszukanie_zwija_formularz_do_jednej_linijki(przebieg):
    """Po wyszukaniu formularz ustępuje mapie: zostaje jedna linijka
    „skąd → dokąd, godzina", pól nie widać."""
    z = przebieg["zwiniety"]
    assert z["linijka"] and not z["pola"], z
    assert z["wysokosc"] <= 64, z


def test_mapa_zamyka_pusty_rozklad(przebieg):
    """W rozkładzie nic nie wybrano - „Mapa" wraca od razu do wyszukiwania
    tras, bez zamykania czegoś, w czym nic nie ma."""
    p = przebieg["z_pustego"]
    assert not p["wciaz_rozklad"] and p["wyszukiwarka"], p


def test_wybrany_rozklad_zostaje_na_mapie(przebieg):
    """Z wybranym rozkładem „Mapa" pokazuje go na mapie, a wyjście to
    „Zamknij rozkład"."""
    p = przebieg["z_wybranego"]
    assert p["wciaz_rozklad"] and p["zamknij"], p


# Rząd przycisków pod nazwą aplikacji na komputerze: wszystkie w jednym rzędzie
# i w środku paska (bez wjeżdżania w jego wewnętrzny margines). Na telefonie
# rzędu nie ma - warstwy i miejsca stoją na mapie albo znikają (#257).
RZAD_JS = """async () => {
    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
    const EPS = 0.5;
    const bar = document.querySelector('.app-bar');
    const box = bar.getBoundingClientRect();
    const s = getComputedStyle(bar);
    const left = box.left + parseFloat(s.paddingLeft);
    const right = box.right - parseFloat(s.paddingRight);
    const buttons = [...document.querySelectorAll('.app-tools button')]
        .filter(b => b.getClientRects().length);
    const problems = [];
    const tops = new Set(buttons.map(b => Math.round(b.getBoundingClientRect().top)));
    if (tops.size !== 1) problems.push('przyciski w ' + tops.size + ' rzędach');
    for (const b of buttons) {
        const r = b.getBoundingClientRect();
        const name = b.id || b.getAttribute('aria-label');
        if (r.left < left - EPS || r.right > right + EPS) {
            problems.push(name + ' wychodzi poza pasek o '
                          + Math.round(Math.max(left - r.left, r.right - right)) + ' px');
        }
        if (r.width < 30 - EPS) problems.push(name + ' ma tylko ' + Math.round(r.width) + ' px');
    }
    return {count: buttons.length, problems};
}"""


@ZNANY_BLAD_536
def test_pasek_przyciskow_w_jednym_rzedzie(adres, przegladarka):
    """Komplet: pięć warstw (z 🅿, który dokłada się przy zapalonych autach
    i włączonym przycisku strefy) i trzy moje miejsca - w panelu stałej
    szerokości, więc każdy kolejny przycisk zjada zapas rzędu."""
    context = przegladarka.new_context(viewport={"width": 1280, "height": 800},
                                       locale="pl-PL", service_workers="block")
    page = context.new_page()
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(adres)
    page.wait_for_selector(".place-button")
    page.evaluate("""() => {
        const zone = document.getElementById('zone-button');
        zone.checked = true;
        zone.dispatchEvent(new Event('change'));
        const cars = document.getElementById('cars-toggle');
        if (!cars.classList.contains('active')) cars.click();
    }""")
    pasek = page.evaluate(RZAD_JS)
    context.close()
    assert pasek["count"] == 8, pasek
    assert not pasek["problems"], pasek["problems"]


def test_bez_bledow_javascriptu(przebieg):
    """Błąd w skrypcie potrafi zostawić układ w połowie drogi - i przejść
    niezauważony, bo strona dalej się wyświetla."""
    assert not przebieg["bledy"], przebieg["bledy"]


def _rozne_paski(pasek):
    wzor = next(iter(pasek.values()))
    return {stan: p for stan, p in pasek.items() if p != wzor}


def test_pasek_z_nazwa_taki_sam_na_kazdej_zakladce(przebieg):
    """#257: pasek z nazwą nie zmienia wysokości ani miejsca ⚙ między
    zakładkami i widokami - przedtem na „Rozkładzie" rósł o 8 px."""
    pasek = przebieg["pasek"]
    assert not _rozne_paski(pasek), json.dumps(pasek, ensure_ascii=False, indent=2)


def test_pasek_z_nazwa_taki_sam_na_komputerze(adres, przegladarka):
    """To samo na komputerze: wyszukiwarka, start z pojazdu, rozkłady
    i otwarte ustawienia mają ten sam pasek. Komputer ma własne wymiary
    paska, więc porównuje się go tylko ze sobą."""
    context = przegladarka.new_context(viewport={"width": 1280, "height": 800},
                                       locale="pl-PL", service_workers="block")
    page = context.new_page()
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(adres)
    page.wait_for_selector("#start")
    assert not page.is_visible("#view-tabs")
    assert not page.is_visible("#rotate-cover")
    pasek = {"wyszukiwarka": page.evaluate(PASEK_JS)}
    page.click("#mode-vehicle")
    pasek["jestem w pojeździe"] = page.evaluate(PASEK_JS)
    page.click("#mode-place")
    page.click("#mode-toggle")
    page.wait_for_function("document.body.classList.contains('mode-timetable')")
    pasek["rozkłady"] = page.evaluate(PASEK_JS)
    page.click("#mode-toggle")
    page.click("#dev-toggle")
    pasek["ustawienia"] = page.evaluate(PASEK_JS)
    context.close()
    assert not _rozne_paski(pasek), json.dumps(pasek, ensure_ascii=False, indent=2)


# Ekrany dotykowe w poziomie: telefon ma dostać zasłonę, tablet nie.
POZIOMO = {"iphone-poziomo": ((844, 390), True), "maly-android-poziomo": ((640, 360), True),
           "ipad-mini-poziomo": ((1133, 744), False)}


@pytest.mark.parametrize("ekran", list(POZIOMO), ids=list(POZIOMO))
def test_telefon_w_poziomie_dostaje_zaslone(ekran, adres, przegladarka):
    """Telefon w poziomie nie jest wspierany - cały ekran zasłania prośba
    o obrót i nic spod niej nie da się stuknąć. Tablet w poziomie to nie
    telefon: dostaje zwykły układ, bez zasłony."""
    (width, height), zaslona = POZIOMO[ekran]
    context = przegladarka.new_context(
        viewport={"width": width, "height": height}, device_scale_factor=2,
        is_mobile=True, has_touch=True, locale="pl-PL", service_workers="block")
    page = context.new_page()
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(adres)
    page.wait_for_selector("#start", state="attached")
    widac = page.is_visible("#rotate-cover")
    pokrycie = page.evaluate("""() => {
        const cover = document.getElementById('rotate-cover');
        const b = cover.getBoundingClientRect();
        const W = innerWidth, H = innerHeight;
        const punkty = [[W / 2, H / 2], [10, 10], [W - 10, H - 10], [W - 10, 10], [10, H - 10]];
        return {caly: b.left <= 0 && b.top <= 0 && b.right >= W && b.bottom >= H,
                na_wierzchu: punkty.every(([x, y]) => cover.contains(document.elementFromPoint(x, y)))};
    }""")
    context.close()
    assert widac == zaslona, (ekran, widac)
    if zaslona:
        assert pokrycie["caly"] and pokrycie["na_wierzchu"], pokrycie


def test_zaslone_mozna_odrzucic_na_stale(adres, przegladarka):
    """„Pokaż mimo to" zdejmuje zasłonę i zostaje zapamiętane: po odświeżeniu
    telefon w poziomie dostaje już zwykły układ."""
    context = przegladarka.new_context(
        viewport={"width": 844, "height": 390}, device_scale_factor=2,
        is_mobile=True, has_touch=True, locale="pl-PL", service_workers="block")
    page = context.new_page()
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(adres)
    page.wait_for_selector("#start", state="attached")
    przed = page.is_visible("#rotate-cover")
    page.click("#rotate-cover-dismiss")
    po_kliknieciu = page.is_visible("#rotate-cover")
    page.add_init_script("""
        document.addEventListener('DOMContentLoaded', () => {
            const cover = document.getElementById('rotate-cover');
            window.__zaslonaPrzyStarcie = cover ? getComputedStyle(cover).display : 'brak';
        });
    """)
    page.reload()
    page.wait_for_selector("#start", state="attached")
    przy_starcie = page.evaluate("window.__zaslonaPrzyStarcie")
    po_odswiezeniu = page.is_visible("#rotate-cover")
    context.close()
    assert (przed, po_kliknieciu, po_odswiezeniu) == (True, False, False)
    assert przy_starcie == "none", przy_starcie


# Tablica odjazdów w doku na telefonie (#327): wiersze oddzielone kreską, a trzy
# godziny mieszczą się w jednej linijce - kierunek ustępuje wielokropkiem. Wiersze
# wstawiamy ręcznie, żeby wynik nie zależał od tego, co akurat jedzie.
TABLICA_HTML = """<ul class="tt-rows tt-lines">
<li><span class="badge bus">810+81</span><span class="tip-dir">Siechnice - Zacisze</span>
<span class="tt-times"><span>18:53</span><span>19:23</span><span>19:53</span></span>
<button type="button" class="tt-route" title="Cała trasa: Autobus 810">trasa</button></li>
<li><span class="badge bus">112</span><span class="tip-dir">Zajezdnia TYSKA</span>
<span class="tt-times"><span>19:23</span><span>19:50</span><span>20:10</span></span>
<button type="button" class="tt-route" title="Cała trasa: Autobus 810">trasa</button></li></ul>"""

TABLICA_JS = """() => [...document.querySelectorAll('#flow-panel .tt-rows li')].map(li => {
    const top = sel => Math.round(li.querySelector(sel).getBoundingClientRect().top);
    return {
        kreska: getComputedStyle(li).borderBottomWidth,
        godziny: new Set([...li.querySelectorAll('.tt-times > span')]
            .map(s => Math.round(s.getBoundingClientRect().top))).size,
        godziny_top: top('.tt-times > span'), kierunek_top: top('.tip-dir'),
        trasa_top: top('.tt-route'),
        trasa_szer: Math.round(li.querySelector('.tt-route').getBoundingClientRect().width),
        trasa_dymek: li.querySelector('.tt-route').title,
        trasa_nazwa: li.querySelector('.tt-route').textContent.trim(),
        kierunek_szer: Math.round(li.querySelector('.tip-dir').getBoundingClientRect().width),
    };
})"""


@pytest.mark.parametrize("szerokosc", [390])
def test_tablica_na_telefonie_ma_kreski_i_trzy_godziny_w_rzedzie(adres, przegladarka, szerokosc):
    context = przegladarka.new_context(
        viewport={"width": szerokosc, "height": 844}, is_mobile=True, has_touch=True,
        locale="pl-PL", service_workers="block")
    page = context.new_page()
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(adres)
    page.wait_for_selector("#start")
    page.evaluate("""html => {
        document.body.classList.add('search-collapsed');
        document.getElementById('flow-panel-body').innerHTML = html;
        document.getElementById('flow-panel').hidden = false;
    }""", TABLICA_HTML)
    wiersze = page.evaluate(TABLICA_JS)
    context.close()
    assert wiersze[0]["kreska"] == "1px" and wiersze[-1]["kreska"] == "0px", wiersze
    for w in wiersze:
        assert w["godziny"] == 1, w
        assert w["godziny_top"] == w["kierunek_top"] == w["trasa_top"], w
        assert w["trasa_szer"] < 30 and w["trasa_nazwa"] == "trasa", w
        assert "trasa" in w["trasa_dymek"], w


def test_tablica_na_komputerze_tez_ma_kreski_miedzy_wierszami(adres, przegladarka):
    context = przegladarka.new_context(viewport={"width": 1280, "height": 800},
                                       locale="pl-PL", service_workers="block")
    page = context.new_page()
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(adres)
    page.wait_for_selector("#start")
    page.evaluate("""html => {
        document.getElementById('flow-panel-body').innerHTML = html;
        document.getElementById('flow-panel').hidden = false;
    }""", TABLICA_HTML)
    wiersze = page.evaluate(TABLICA_JS)
    context.close()
    assert wiersze[0]["kreska"] == "1px" and wiersze[-1]["kreska"] == "0px", wiersze


# Panel ustawień miał 290 px i wiersze z polem i przyciskami się ściskały;
# na szerokim ekranie jest szerszy (w lewo, prawa krawędź stoi), na telefonie
# rozciąga się na ekran jak dotąd.
STARA_SZEROKOSC_PANELU = 290


def _panel_ustawien(przegladarka, adres, viewport, **opcje):
    context = przegladarka.new_context(viewport=viewport, locale="pl-PL",
                                       service_workers="block", **opcje)
    page = context.new_page()
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(adres)
    page.wait_for_selector("#start")
    page.click("#dev-toggle")
    # Panel się wysuwa (transform + opacity) - mierzy się dopiero po animacji.
    page.wait_for_function("""() => {
        const panel = document.getElementById('dev-panel');
        const css = getComputedStyle(panel);
        return !panel.classList.contains('hidden') && css.opacity === '1'
            && (css.transform === 'none' || css.transform === 'matrix(1, 0, 0, 1, 0, 0)');
    }""")
    box = page.evaluate("""() => {
        const b = document.getElementById('dev-panel').getBoundingClientRect();
        return {left: b.left, right: b.right, width: b.width, W: innerWidth};
    }""")
    context.close()
    return box


def test_panel_ustawien_na_komputerze_jest_szerszy(adres, przegladarka):
    box = _panel_ustawien(przegladarka, adres, {"width": 1280, "height": 800})
    assert box["width"] >= STARA_SZEROKOSC_PANELU * 1.25, box
    assert box["width"] <= box["W"] * 0.4, box
    assert box["right"] == box["W"] - 16, box


def test_panel_ustawien_na_telefonie_bez_zmian(adres, przegladarka):
    box = _panel_ustawien(przegladarka, adres, {"width": 390, "height": 844},
                          device_scale_factor=2, is_mobile=True, has_touch=True)
    assert box["left"] == 8 and box["right"] == box["W"] - 8, box
