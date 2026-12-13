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
                          '#tt-results', '#view-pill', '#view-tabs']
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

    def zmierz(stan, widok_mapy):
        uklad[stan] = page.evaluate(UKLAD_JS, widok_mapy)

    page.goto(adres)
    page.wait_for_selector("#start")
    telefon = (page.is_visible("#view-tabs") and not page.is_visible(".app-bar-row")
               and not page.is_visible("#rotate-cover"))
    zmierz("start", True)
    page.click("#vehicle-toggle")
    w_pojezdzie = {"aktywny": "active" in page.get_attribute("#vehicle-toggle", "class").split(),
                   "zamien": page.is_visible("#swap")}
    zmierz("jestem w pojeździe", True)
    page.click("#vehicle-toggle")

    page.fill("#time", "12:00")
    _wybierz(page, "#start", TRASA[0])
    _wybierz(page, "#end", TRASA[1])
    # Wybór celu z podpowiedzi sam odpala wyszukiwanie - wtedy „Szukaj" kręci
    # się aż do końca, a formularz zwija się przy pierwszym wyniku.
    if not page.evaluate("document.body.classList.contains('searching')") \
            and page.is_visible("#search"):
        page.click("#search")
    page.wait_for_selector("#time-headline:not([hidden])", timeout=20000)
    page.wait_for_function("!document.body.classList.contains('searching')", timeout=20000)
    zmierz("po wyszukaniu", True)
    zwiniety = {
        "linijka": page.is_visible(".search-summary"),
        "udostepnij": page.is_visible("#summary-share"),
        "pigulka": page.is_visible("#view-pill"),
        "pola": page.is_visible("#start"),
        "wysokosc": page.evaluate("document.querySelector('.search-card').getBoundingClientRect().height"),
    }

    page.evaluate("""() => {
        const cb = document.getElementById('scheme-on');
        cb.checked = true;
        cb.dispatchEvent(new Event('change', {bubbles: true}));
    }""")
    page.click('#view-pill [data-view="scheme"]')
    zmierz("widok Schemat", False)
    schemat_widoczny = page.is_visible("#scheme-canvas svg")

    page.click('#view-pill [data-view="list"]')
    zmierz("widok Trasy", False)

    page.click('#view-pill [data-view="map"]')
    page.click(".search-summary")
    zmierz("rozwinięty formularz", True)

    w_rozkladzie = "document.body.classList.contains('mode-timetable')"
    page.click('#view-tabs [data-tab="tt"]')
    zmierz("zakładka Rozkłady, nic nie wybrano", True)

    _wybierz(page, "#tt-query", PRZYSTANEK)
    page.wait_for_selector("#tt-results .tt-rows, #tt-results .card")
    page.wait_for_timeout(1000)
    zmierz("zakładka Rozkłady, przystanek", False)
    page.click('#view-pill [data-view="map"]')
    z_wybranego = {"wciaz_rozklad": page.evaluate(w_rozkladzie),
                   "zwiniety": page.is_visible(".tt-summary")}
    zmierz("rozkład na mapie", True)

    page.click('#view-tabs [data-tab="more"]')
    zmierz("zakładka Więcej", False)
    wiecej = page.is_visible("#more-page")

    page.click('#view-tabs [data-tab="trip"]')
    pamieta_podroz = (not page.evaluate(w_rozkladzie)
                      and page.is_visible("#view-pill")
                      and page.evaluate("document.body.classList.contains('has-trip-result')"))

    context.close()
    return {"telefon": telefon, "uklad": uklad, "w_pojezdzie": w_pojezdzie,
            "zwiniety": zwiniety, "schemat": schemat_widoczny,
            "z_wybranego": z_wybranego, "wiecej": wiecej,
            "pamieta_podroz": pamieta_podroz, "bledy": bledy}


def test_uklad_telefonu_obowiazuje(przebieg):
    """Kontrola samego scenariusza - telefon w pionie ma układ telefonu
    (zakładki na dole, brak górnego paska) i nie ma na nim zasłony od obrotu."""
    assert przebieg["telefon"]


def test_nic_nie_wystaje_ani_nie_nachodzi(przebieg):
    """Sedno #117: w żadnym stanie ekranu nic nie wystaje poza ekran ani poza
    kartę, a nakładki na mapie nie leżą jedna na drugiej."""
    problemy = {stan: p for stan, p in przebieg["uklad"].items() if p}
    assert not problemy, json.dumps(problemy, ensure_ascii=False, indent=2)


def test_w_pojezdzie_chowa_zamiane_kierunku(przebieg):
    """Przycisk 🚋 obok „Skąd" włącza start z pojazdu i chowa ⇅."""
    p = przebieg["w_pojezdzie"]
    assert p["aktywny"] and not p["zamien"], p


def test_wyszukanie_zwija_formularz_i_pokazuje_pigulke(przebieg):
    """Po wyszukaniu formularz zwija się do jednej linijki z ⤴, pojawia się
    pigułka widoków, a widok „Schemat" rysuje schemat blokowy."""
    z = przebieg["zwiniety"]
    assert z["linijka"] and z["udostepnij"] and z["pigulka"] and not z["pola"], z
    assert z["wysokosc"] <= 64, z
    assert przebieg["schemat"]


def test_zakladki_pamietaja_stan_i_maja_wiecej(przebieg):
    """Rozkłady zostają na mapie ze zwiniętą linijką przystanku, zakładka
    Więcej otwiera swoją stronę, a powrót do Podróży zachowuje jej wynik."""
    p = przebieg["z_wybranego"]
    assert p["wciaz_rozklad"] and p["zwiniety"], p
    assert przebieg["wiecej"] and przebieg["pamieta_podroz"]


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


def test_pasek_przyciskow_w_jednym_rzedzie(adres, przegladarka):
    """Komplet: sześć warstw (z 🅿, który dokłada się przy zapalonych autach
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
    assert pasek["count"] == 9, pasek
    assert not pasek["problems"], pasek["problems"]


def test_bez_bledow_javascriptu(przebieg):
    """Błąd w skrypcie potrafi zostawić układ w połowie drogi - i przejść
    niezauważony, bo strona dalej się wyświetla."""
    assert not przebieg["bledy"], przebieg["bledy"]


def _rozne_paski(pasek):
    wzor = next(iter(pasek.values()))
    return {stan: p for stan, p in pasek.items() if p != wzor}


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
    if opcje.get("is_mobile"):
        page.click('#view-tabs [data-tab="more"]')
        page.click('#more-page [data-click="dev-toggle"]')
    else:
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


# ---------------------------------------------------------------------------
# Testy zachowania dla drugiej wersji układu telefonu (punkty 1–8) — na
# własnym syntetycznym rozkładzie (make_day), bez data/gtfs.sqlite.
# ---------------------------------------------------------------------------

def _syntetyczny_dzien():
    """Prosty rozkład z przesiadką i opóźnionym kursem do trybu „w pojeździe":
      - 149: Start -> Przesiadka -> Cel (jedyny kurs o 11:50 — o 12:00 daje żółte ostrzeżenie o opóźnieniu),
      - 146: Start -> Przesiadka -> Cel (o 12:02 -> 12:06 -> 12:20),
      - 3:   Przesiadka -> Cel (o 12:08 -> 12:12, szybsza przesiadka),
      - 810: Start -> Cel (o 12:05 -> 12:16, bez przesiadki).
    """
    from tests.gtfs_builder import make_day
    return make_day([
        {"trip_id": "149-late", "label": "Autobus 149", "headsign": "CEL",
         "stops": [("Start", 11 * 3600 + 50 * 60, 11 * 3600 + 50 * 60),
                   ("Przesiadka", 11 * 3600 + 55 * 60, 11 * 3600 + 55 * 60),
                   ("Cel", 12 * 3600 + 5 * 60, 12 * 3600 + 5 * 60)]},
        {"trip_id": "146-now", "label": "Autobus 146", "headsign": "CEL",
         "stops": [("Start", 12 * 3600 + 2 * 60, 12 * 3600 + 2 * 60),
                   ("Przesiadka", 12 * 3600 + 6 * 60, 12 * 3600 + 6 * 60),
                   ("Cel", 12 * 3600 + 20 * 60, 12 * 3600 + 20 * 60)]},
        {"trip_id": "3-now", "label": "Tramwaj 3", "headsign": "CEL",
         "stops": [("Przesiadka", 12 * 3600 + 8 * 60, 12 * 3600 + 8 * 60),
                   ("Cel", 12 * 3600 + 12 * 60, 12 * 3600 + 12 * 60)]},
        {"trip_id": "810-now", "label": "Autobus 810", "headsign": "CEL",
         "stops": [("Start", 12 * 3600 + 5 * 60, 12 * 3600 + 5 * 60),
                   ("Cel", 12 * 3600 + 16 * 60, 12 * 3600 + 16 * 60)]},
    ])


@pytest.fixture
def adres_syntetyczny(monkeypatch):
    """Serwer na syntetycznym rozkładzie make_day — niezależny od data/gtfs.sqlite."""
    import onboard
    import timetables
    day = _syntetyczny_dzien()
    nazwy = sorted(set(day.stop_names.values()) | {f"Cel {i}" for i in range(1, 6)})
    geo = [
        {"id": sid, "name": day.stop_names[sid],
         "lat": day.stop_coords[sid][0], "lon": day.stop_coords[sid][1]}
        for sid in day.stop_names
    ]
    linie = [
        {"num": "149", "mode": "bus"},
        {"num": "146", "mode": "bus"},
        {"num": "3", "mode": "tram"},
        {"num": "810", "mode": "bus"},
    ]

    def _kierunki(num, d, mode=None):
        return {
            "num": num, "mode": mode or "bus", "label": f"Autobus {num}",
            "date": str(d),
            "directions": [{
                "headsign": "CEL", "from": "Start", "to": "Cel", "trips": 1,
                "stops": [{"id": s, "name": s} for s in ("Start", "Przesiadka", "Cel")],
            }],
        }

    monkeypatch.setattr(gtfs, "load_day", lambda d, trains=True: day)
    monkeypatch.setattr(gtfs, "all_stop_names", lambda extra=(): nazwy)
    monkeypatch.setattr(gtfs, "all_stops_geo", lambda: geo)
    monkeypatch.setattr(timetables, "all_lines", lambda: linie)
    monkeypatch.setattr(onboard, "directions", _kierunki)
    from werkzeug.serving import make_server
    import app as aplikacja
    serwer = make_server("127.0.0.1", 0, aplikacja.app, threaded=True)
    threading.Thread(target=serwer.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{serwer.server_port}/"
    serwer.shutdown()


def _otworz_telefon(przegladarka, url, width=390, height=844, init_js=None):
    context = przegladarka.new_context(
        viewport={"width": width, "height": height}, device_scale_factor=2,
        is_mobile=True, has_touch=True, locale="pl-PL", service_workers="block")
    if init_js:
        context.add_init_script(init_js)
    page = context.new_page()
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(url)
    page.wait_for_selector("#start")
    return context, page


def _otworz_komputer(przegladarka, url, init_js=None):
    context = przegladarka.new_context(
        viewport={"width": 1280, "height": 800},
        locale="pl-PL", service_workers="block")
    if init_js:
        context.add_init_script(init_js)
    page = context.new_page()
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(url)
    page.wait_for_selector("#start")
    return context, page


def _szukaj_syntetycznie(page, godzina="12:00"):
    page.fill("#time", godzina)
    _wybierz(page, "#start", "Start")
    _wybierz(page, "#end", "Cel")
    if not page.evaluate("document.body.classList.contains('searching')") \
            and page.is_visible("#search"):
        page.click("#search")
    page.wait_for_selector("#time-headline:not([hidden])", timeout=15000)
    page.wait_for_function("!document.body.classList.contains('searching')", timeout=15000)


def test_w_pojezdzie_ulubione_nie_zaslaniaja_podpowiedzi_celu(adres_syntetyczny, przegladarka):
    """Pkt 1: w trybie „w pojeździe" rząd ulubionych nie przykrywa listy podpowiedzi „Dokąd jadę"."""
    context, page = _otworz_telefon(przegladarka, adres_syntetyczny)
    page.click("#vehicle-toggle")
    page.fill("#end", "Cel")
    page.wait_for_selector("#end-list:not([hidden]) .ac-item")
    wynik = page.evaluate("""() => {
        const list = document.getElementById('end-list');
        const places = document.querySelector('.places-bar').getBoundingClientRect();
        const lb = list.getBoundingClientRect();
        const nachodzi_obszar = lb.bottom > places.top && lb.top < places.bottom
                                && lb.right > places.left && lb.left < places.right;
        const items = [...list.querySelectorAll('.ac-item')];
        const pozycje = items.map(item => {
            const r = item.getBoundingClientRect();
            const hits = [r.left + 12, (r.left + r.right) / 2, r.right - 12].map(x => {
                const el = document.elementFromPoint(x, (r.top + r.bottom) / 2);
                return !!(el && list.contains(el));
            });
            return {text: item.textContent.trim(), ok: hits.every(Boolean)};
        });
        return {nachodzi_obszar, pozycje};
    }""")
    context.close()
    assert wynik["nachodzi_obszar"], wynik
    assert wynik["pozycje"] and all(w["ok"] for w in wynik["pozycje"]), wynik


def test_zolte_ostrzezenie_widoczne_po_zwinieciu_karty(adres_syntetyczny, przegladarka):
    """Pkt 2: żółte ostrzeżenie w trybie „w pojeździe" zostaje widoczne pod zwiniętą linijką i zamyka się ×."""
    context, page = _otworz_telefon(przegladarka, adres_syntetyczny)
    page.click("#vehicle-toggle")
    page.fill("#time", "12:00")
    page.fill("#ob-line", "149")
    page.wait_for_selector("#ob-line-list:not([hidden])")
    page.keyboard.press("Enter")
    _wybierz(page, "#end", "Cel")
    page.wait_for_function("document.getElementById('ob-stop').options.length > 1")
    page.select_option("#ob-stop", value="Start")
    page.wait_for_selector("#time-headline:not([hidden])", timeout=15000)
    page.wait_for_function("document.body.classList.contains('search-collapsed')")
    page.wait_for_selector("#ob-warn:not([hidden])", timeout=10000)
    widac = page.evaluate("""() => {
        const sum = document.querySelector('.search-summary').getBoundingClientRect();
        const warn = document.getElementById('ob-warn').getBoundingClientRect();
        const close = document.getElementById('ob-warn-close').getBoundingClientRect();
        return {
            linijka: sum.height > 0,
            ostrzezenie: warn.height > 0 && warn.top >= sum.bottom - 1,
            przycisk_x: close.width > 0 && close.height > 0,
            tresc: document.getElementById('ob-warn-text').textContent.includes('149'),
            pola_schowane: !document.getElementById('ob-line').getClientRects().length,
        };
    }""")
    page.click("#ob-warn-close")
    po_zamknieciu = page.is_visible("#ob-warn")
    context.close()
    assert all(widac.values()), widac
    assert not po_zamknieciu


def test_pasek_najszybszej_trasy_u_gory_na_srodku_ekranu(adres_syntetyczny, przegladarka):
    """Pasek najszybszej trasy stoi u góry pod zwiniętą kartą, wyśrodkowany
    względem całej szerokości ekranu, a pigułka widoków zostaje na dole nad zakładkami."""
    context, page = _otworz_telefon(przegladarka, adres_syntetyczny)
    _szukaj_syntetycznie(page)
    if page.is_visible("#flow-panel-close"):
        page.click("#flow-panel-close")
    pomiar = page.evaluate("""async () => {
        await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
        const card = document.querySelector('.search-card').getBoundingClientRect();
        const head = document.getElementById('time-headline').getBoundingClientRect();
        const layers = document.querySelector('.layer-bar').getBoundingClientRect();
        const pill = document.getElementById('view-pill').getBoundingClientRect();
        const tabs = document.getElementById('view-tabs').getBoundingClientRect();
        const srodek = (head.left + head.right) / 2;
        return {
            pod_karta: head.top >= card.bottom + 4 && head.top <= card.bottom + 16,
            wycentrowany: Math.abs(srodek - innerWidth / 2) <= 1.5,
            nie_nachodzi_na_warstwy: head.right <= layers.left + 0.5,
            odstep_pigulki_od_zakladek: Math.round(tabs.top - pill.bottom),
            srodek, polowa: innerWidth / 2,
            head: {l: head.left, r: head.right, t: head.top, b: head.bottom},
            layers: {l: layers.left, t: layers.top},
        };
    }""")
    context.close()
    assert pomiar["pod_karta"], pomiar
    assert pomiar["wycentrowany"], pomiar
    assert pomiar["nie_nachodzi_na_warstwy"], pomiar
    assert 8 <= pomiar["odstep_pigulki_od_zakladek"] <= 16, pomiar


def test_naglowek_propozycji_bez_zwijania_na_telefonie_ale_z_zwijaniem_na_komputerze(
    adres_syntetyczny, przegladarka
):
    """Pkt 4: na telefonie nagłówek „Propozycje tras" nie ma przycisku zwijania; na komputerze zwijanie zostaje."""
    # Telefon
    ctx_t, page_t = _otworz_telefon(przegladarka, adres_syntetyczny)
    _szukaj_syntetycznie(page_t)
    page_t.click('#view-pill [data-view="list"]')
    page_t.wait_for_selector(".results-head")
    tel_przycisk = page_t.is_visible("#results-toggle")
    ctx_t.close()
    assert not tel_przycisk

    # Komputer
    ctx_k, page_k = _otworz_komputer(przegladarka, adres_syntetyczny)
    _szukaj_syntetycznie(page_k)
    page_k.wait_for_selector("#results-toggle")
    komp_przycisk = page_k.is_visible("#results-toggle")
    page_k.click("#results-toggle")
    zwiniete = not page_k.is_visible(".results-body")
    page_k.click("#results-toggle")
    rozwiniete = page_k.is_visible(".results-body")
    ctx_k.close()
    assert komp_przycisk and zwiniete and rozwiniete


def test_rozklady_pigulka_ma_napis_rozklad_i_mapa(adres_syntetyczny, przegladarka):
    """Pkt 5: w Rozkładach pigułka widoków ma napisy „Rozkład" i „Mapa"."""
    context, page = _otworz_telefon(przegladarka, adres_syntetyczny)
    page.click('#view-tabs [data-tab="tt"]')
    _wybierz(page, "#tt-query", "Start")
    page.wait_for_selector("#tt-results .tt-rows, #tt-results .card", timeout=15000)
    napisy = page.evaluate("""() => [...document.querySelectorAll('#view-pill button')]
        .filter(b => b.getClientRects().length)
        .sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top)
        .map(b => b.textContent.trim())""")
    context.close()
    assert napisy == ["Rozkład", "Mapa"], napisy


def test_zakladka_wiecej_ma_logo_aplikacji(adres_syntetyczny, przegladarka):
    """Pkt 6: zakładka „Więcej" na dolnym pasku ma logo aplikacji zamiast trzech kropek."""
    context, page = _otworz_telefon(przegladarka, adres_syntetyczny)
    ikona = page.evaluate("""() => {
        const tab = document.querySelector('#view-tabs [data-tab="more"]');
        const img = tab.querySelector('img');
        return {
            ma_svg: !!tab.querySelector('svg'),
            src: img ? img.getAttribute('src') : null,
            zaladowane: img ? img.complete && img.naturalWidth > 0 : false,
        };
    }""")
    context.close()
    assert not ikona["ma_svg"] and "logo-64.png" in (ikona["src"] or "") and ikona["zaladowane"], ikona


def test_ustawienie_schemat_wlacza_i_wylacza_od_razu_na_telefonie_i_komputerze(
    adres_syntetyczny, przegladarka
):
    """Ustawienie „Schemat obok mapy" działa od razu na telefonie i komputerze,
    chowa całą pigułkę gdy obie opcje są wyłączone i przenosi zapisany wybór."""
    # Telefon: domyślnie wyłączone, zmiana bez przeładowania, brak pigułki przy obu wyłączonych
    ctx_t, page_t = _otworz_telefon(przegladarka, adres_syntetyczny)
    _szukaj_syntetycznie(page_t)
    nazwa_ustawienia = page_t.evaluate(
        "document.querySelector('[data-setting=\"scheme-on\"]').textContent.trim()")
    domyslnie_w_pigulce = page_t.is_visible('#view-pill [data-view="scheme"]')
    # Włącz „Schemat obok mapy" bez przeładowania
    page_t.evaluate("""() => {
        const cb = document.getElementById('scheme-on');
        cb.checked = true;
        cb.dispatchEvent(new Event('change', {bubbles: true}));
    }""")
    po_wlaczeniu = page_t.is_visible('#view-pill [data-view="scheme"]')
    page_t.click('#view-pill [data-view="scheme"]')
    widac_svg = page_t.is_visible("#scheme-canvas svg")
    # Wyłącz „Schemat obok mapy" — od razu wraca do Mapy i znika z pigułki
    page_t.evaluate("""() => {
        const cb = document.getElementById('scheme-on');
        cb.checked = false;
        cb.dispatchEvent(new Event('change', {bubbles: true}));
    }""")
    po_wylaczeniu = page_t.is_visible('#view-pill [data-view="scheme"]')
    wrocilo_na_mape = page_t.evaluate("document.body.classList.contains('view-map')")
    # Wyłącz też propozycje tras -> pigułka znika w całości
    page_t.evaluate("""() => {
        const cb = document.getElementById('routes-on');
        cb.checked = false;
        showRoutes(false);
    }""")
    pigulka_przy_obu_off = page_t.is_visible("#view-pill")
    ctx_t.close()
    assert nazwa_ustawienia == "Schemat obok mapy", nazwa_ustawienia
    assert not domyslnie_w_pigulce and po_wlaczeniu and widac_svg
    assert not po_wylaczeniu and wrocilo_na_mape
    assert not pigulka_przy_obu_off

    # Zapisany wcześniej wybór w metal-planner:settings przechodzi bez utraty
    ctx_s, page_s = _otworz_telefon(
        przegladarka, adres_syntetyczny,
        init_js="localStorage.setItem('metal-planner:settings', JSON.stringify({'scheme-on': true}));")
    _szukaj_syntetycznie(page_s)
    zapisany_dziala = page_s.is_visible('#view-pill [data-view="scheme"]')
    ctx_s.close()
    assert zapisany_dziala

    # Komputer: domyślnie wyłączone, zmiana bez przeładowania od razu pokazuje/chowa panel
    ctx_k, page_k = _otworz_komputer(przegladarka, adres_syntetyczny)
    _szukaj_syntetycznie(page_k)
    komp_domyslnie = page_k.is_visible("#scheme-panel")
    page_k.evaluate("""() => {
        const cb = document.getElementById('scheme-on');
        cb.checked = true;
        cb.dispatchEvent(new Event('change', {bubbles: true}));
    }""")
    komp_wlaczone = page_k.is_visible("#scheme-panel svg")
    page_k.evaluate("""() => {
        const cb = document.getElementById('scheme-on');
        cb.checked = false;
        cb.dispatchEvent(new Event('change', {bubbles: true}));
    }""")
    komp_wylaczone = page_k.is_visible("#scheme-panel")
    ctx_k.close()
    assert not komp_domyslnie and komp_wlaczone and not komp_wylaczone


def test_schemat_na_telefonie_pelny_obszar_bez_naglowka_i_mapy_w_tle(adres_syntetyczny, przegladarka):
    """Pkt 8: schemat na telefonie zajmuje cały obszar między zwiniętą kartą a zakładkami,
    bez ramki, nagłówka i mapy w tle, a pigułka widoków zostaje na wierzchu."""
    context, page = _otworz_telefon(
        przegladarka, adres_syntetyczny,
        init_js="localStorage.setItem('metal-planner:settings', JSON.stringify({'scheme-on': true}));")
    _szukaj_syntetycznie(page)
    page.click('#view-pill [data-view="scheme"]')
    page.wait_for_selector("#scheme-canvas svg")
    pomiar = page.evaluate("""async () => {
        await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
        const panel = document.getElementById('scheme-panel');
        const vp = document.getElementById('scheme-viewport');
        const head = panel.querySelector('.scheme-head');
        const pill = document.getElementById('view-pill');
        const tabs = document.getElementById('view-tabs').getBoundingClientRect();
        const pb = panel.getBoundingClientRect();
        const vb = vp.getBoundingClientRect();
        const cs = getComputedStyle(panel);
        const pillBox = pill.getBoundingClientRect();
        const underCorner = document.elementFromPoint(4, 4);
        const underMid = document.elementFromPoint(innerWidth / 2, (vb.top + vb.bottom) / 2);
        const onPill = document.elementFromPoint(
            (pillBox.left + pillBox.right) / 2, (pillBox.top + pillBox.bottom) / 2);
        return {
            pelna_szerokosc: pb.left === 0 && Math.abs(pb.right - innerWidth) < 1,
            do_zakladek: pb.top === 0 && Math.abs(pb.bottom - tabs.top) < 1,
            bez_ramki: cs.borderRadius === '0px' && cs.boxShadow === 'none',
            bez_naglowka: getComputedStyle(head).display === 'none',
            bez_mapy_w_tle: !!(underCorner && panel.contains(underCorner))
                            && !!(underMid && panel.contains(underMid)),
            pigulka_na_wierzchu: !!(onPill && pill.contains(onPill)),
        };
    }""")
    page.click('#view-pill [data-view="map"]')
    wrocil_na_mape = page.evaluate("document.body.classList.contains('view-map')")
    context.close()
    assert all(pomiar.values()), pomiar
    assert wrocil_na_mape


def test_widok_schemat_zostaje_podczas_ponownego_wyszukiwania(adres_syntetyczny, przegladarka, monkeypatch):
    """Pkt 3: ponowne wyszukiwanie z widoku „Schemat" nie chowa go ani nie odsłania mapy."""
    import routes
    oryginal = routes.plan_flow_stages
    wstrzymaj = False
    po_fastest = threading.Event()
    pusc_dalej = threading.Event()

    def _etapy(*args, **kwargs):
        for etap in oryginal(*args, **kwargs):
            yield etap
            if wstrzymaj and etap[0] == "fastest":
                po_fastest.set()
                pusc_dalej.wait(timeout=10)

    monkeypatch.setattr(routes, "plan_flow_stages", _etapy)

    context, page = _otworz_telefon(
        przegladarka, adres_syntetyczny,
        init_js="localStorage.setItem('metal-planner:settings', JSON.stringify({'scheme-on': true}));")
    _szukaj_syntetycznie(page, "12:00")
    page.click('#view-pill [data-view="scheme"]')
    page.wait_for_selector("#scheme-canvas svg")

    wstrzymaj = True
    page.click(".search-summary")
    page.fill("#time", "12:01")
    page.click("#search")
    assert po_fastest.wait(timeout=10)
    # Etap `fastest` wywołał renderScheme(null) (panel.hidden = true) - schemat
    # mimo to zostaje widoczny i zakrywa mapę pod spodem.
    page.wait_for_function("document.getElementById('scheme-panel').hidden === true", timeout=10000)
    w_trakcie = page.evaluate("""async () => {
        await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
        const panel = document.getElementById('scheme-panel');
        const cs = getComputedStyle(panel);
        const mid = document.elementFromPoint(innerWidth / 2, innerHeight / 2);
        return {
            klasa_view_scheme: document.body.classList.contains('view-scheme'),
            panel_widoczny: cs.display !== 'none',
            zakrywa_srodek: !!(mid && panel.contains(mid)),
        };
    }""")
    pusc_dalej.set()
    page.wait_for_function("!document.body.classList.contains('searching')", timeout=15000)
    page.wait_for_selector("#scheme-canvas svg", timeout=15000)

    po = page.evaluate("""() => ({
        klasa_view_scheme: document.body.classList.contains('view-scheme'),
        aktywny_przycisk: document.querySelector('#view-pill [data-view="scheme"]').classList.contains('active'),
        svg_widoczny: !!document.querySelector('#scheme-canvas svg'),
    })""")
    context.close()
    assert all(w_trakcie.values()), w_trakcie
    assert all(po.values()), po


def test_zwinieta_linijka_ma_zielona_i_czerwona_kropke(adres_syntetyczny, przegladarka):
    """Pkt 4: zwinięta linijka podsumowania ma zieloną kropkę przy starcie i czerwoną przy celu."""
    context, page = _otworz_telefon(przegladarka, adres_syntetyczny)
    _szukaj_syntetycznie(page)
    kropki = page.evaluate("""() => {
        const from = document.querySelector('.search-summary-from');
        const to = document.querySelector('.search-summary-to');
        const arrow = document.querySelector('.search-summary-arrow');
        const fb = from ? getComputedStyle(from, '::before') : null;
        const tb = to ? getComputedStyle(to, '::before') : null;
        return {
            start: from ? from.textContent.trim() : null,
            cel: to ? to.textContent.trim() : null,
            strzalka: arrow ? arrow.textContent.trim() : null,
            zielona: fb ? fb.backgroundColor : null,
            zielona_rozmiar: fb ? [fb.width, fb.height] : null,
            czerwona: tb ? tb.backgroundColor : null,
            czerwona_rozmiar: tb ? [tb.width, tb.height] : null,
        };
    }""")
    context.close()
    assert kropki["start"] == "Start" and kropki["cel"] == "Cel", kropki
    assert kropki["strzalka"] == "→", kropki
    assert kropki["zielona"] == "rgb(67, 160, 71)" and kropki["zielona_rozmiar"] == ["8px", "8px"], kropki
    assert kropki["czerwona"] == "rgb(229, 57, 53)" and kropki["czerwona_rozmiar"] == ["8px", "8px"], kropki


def test_powrot_z_tras_na_mape_z_otwarta_tablica_nie_naklada_pigulki(adres_syntetyczny, przegladarka):
    """Pkt 8: przełączenie Mapa -> Trasy -> Mapa przy otwartej tablicy odjazdów
    nie zostawia pigułki widoków na tablicy."""
    context, page = _otworz_telefon(przegladarka, adres_syntetyczny)
    _szukaj_syntetycznie(page)
    page.evaluate("""html => {
        document.getElementById('flow-panel-body').innerHTML = html;
        document.getElementById('flow-panel').hidden = false;
    }""", TABLICA_HTML)
    page.wait_for_selector("#flow-panel:not([hidden])")
    page.click('#view-pill [data-view="list"]')
    page.wait_for_function("document.body.classList.contains('view-list')")
    page.click('#view-pill [data-view="map"]')
    page.wait_for_function("document.body.classList.contains('view-map')")
    problemy = page.evaluate(UKLAD_JS, True)
    context.close()
    assert not problemy, problemy


