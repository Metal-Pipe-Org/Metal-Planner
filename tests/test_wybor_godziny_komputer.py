"""Wybór godziny i dnia na komputerze (#501): okienko przy pastylce z polem
godziny do wpisania i dniami do kliknięcia, zamiast kół z telefonu.

Zegar w teście jest podstawiony (page.clock) na dzisiejsze południe.
"""

import datetime

from test_uklad_telefonu import PUSTE_ZRODLA, _odpowiedz, adres, przegladarka  # noqa: F401


def _otworz(przegladarka, adres, ekran=(1280, 720), godzina=datetime.time(12, 0)):
    context = przegladarka.new_context(viewport={"width": ekran[0], "height": ekran[1]},
                                       locale="pl-PL", service_workers="block")
    page = context.new_page()
    page.clock.install(time=datetime.datetime.combine(datetime.date.today(), godzina))
    for wzor, odpowiedz in PUSTE_ZRODLA.items():
        page.route(wzor, _odpowiedz(odpowiedz))
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(adres)
    page.wait_for_selector(".when-pill")
    page.click(".when-pill")
    return context, page


def _pastylka(page):
    return page.inner_text(".when-pill").replace("▾", "").strip()


def test_okienko_bez_kol_z_polem_godziny_i_dniami(przegladarka, adres):
    context, page = _otworz(przegladarka, adres)
    try:
        assert page.query_selector(".when-sheet .when-wheel") is None
        assert page.evaluate("document.activeElement.classList.contains('when-time')")
        pastylka = page.locator(".when-pill").bounding_box()
        okienko = page.locator(".when-sheet").bounding_box()
        assert okienko["y"] >= pastylka["y"] + pastylka["height"]
        assert okienko["y"] + okienko["height"] <= 720
        dzis = datetime.date.today().isoformat()
        assert page.get_attribute(".when-day.on", "data-day") == dzis
        assert page.get_attribute(".when-day.today", "data-day") == dzis
    finally:
        context.close()


def test_wpisana_godzina_i_enter(przegladarka, adres):
    context, page = _otworz(przegladarka, adres)
    try:
        page.keyboard.type("1745")
        assert _pastylka(page) == "Odjazd 17:45, dziś"
        page.keyboard.press("Enter")
        assert page.is_hidden(".when-sheet")
        assert page.input_value("#time") == "17:45"
    finally:
        context.close()


def test_niewpisana_godzina_zostaje_teraz(przegladarka, adres):
    context, page = _otworz(przegladarka, adres)
    try:
        page.keyboard.press("Enter")
        assert _pastylka(page) == "Odjazd teraz"
    finally:
        context.close()


def test_esc_cofa_zmiany(przegladarka, adres):
    context, page = _otworz(przegladarka, adres)
    try:
        page.keyboard.type("0815")
        page.click(f'.when-day[data-day="{(datetime.date.today() + datetime.timedelta(days=1)).isoformat()}"]')
        page.keyboard.press("Escape")
        assert page.is_hidden(".when-sheet")
        assert _pastylka(page) == "Odjazd teraz"
    finally:
        context.close()


def test_strzalki_i_dni(przegladarka, adres):
    context, page = _otworz(przegladarka, adres)
    try:
        page.keyboard.type("2350")
        page.keyboard.press("End")
        page.keyboard.press("ArrowUp")
        assert page.input_value(".when-time") == "23:55"
        page.keyboard.press("ArrowUp")
        # przez północ: następny dzień
        assert _pastylka(page) == "Odjazd 00:00, jutro"
        page.keyboard.press("Home")
        page.keyboard.press("ArrowUp")
        assert page.input_value(".when-time") == "01:00"
        page.click(f'.when-day[data-day="{datetime.date.today().isoformat()}"]')
        assert _pastylka(page) == "Odjazd 01:00, dziś"
        page.keyboard.press("ArrowRight")
        assert _pastylka(page) == "Odjazd 01:00, jutro"
    finally:
        context.close()


def test_tab_nie_ucieka_z_okienka(przegladarka, adres):
    context, page = _otworz(przegladarka, adres)
    try:
        for _ in range(8):
            page.keyboard.press("Tab")
            assert page.evaluate("!!document.activeElement.closest('.when-sheet')")
    finally:
        context.close()


def test_przyjazd_bez_teraz_i_wpisywanie_po_kliknieciu_zakladki(przegladarka, adres):
    context, page = _otworz(przegladarka, adres)
    try:
        page.click('[data-mode="arrive"]')
        assert page.is_hidden("[data-now]")
        assert page.evaluate("!!document.activeElement.closest('.when-sheet')")
        page.fill(".when-time", "930")
        page.press(".when-time", "Enter")
        assert _pastylka(page) == "Przyjazd 09:30, jutro"
    finally:
        context.close()


def test_klik_w_puste_miejsce_nie_gasi_klawiszy(przegladarka, adres):
    context, page = _otworz(przegladarka, adres)
    try:
        page.keyboard.type("0815")
        gotowe = page.locator("[data-done]").bounding_box()
        page.mouse.click(gotowe["x"] - 30, gotowe["y"] + 10)
        page.keyboard.press("Escape")
        assert page.is_hidden(".when-sheet")
        assert _pastylka(page) == "Odjazd teraz"
        page.click(".when-pill")
        page.keyboard.type("0815")
        page.mouse.click(gotowe["x"] - 30, gotowe["y"] + 10)
        page.keyboard.press("Enter")
        assert _pastylka(page) == "Odjazd 08:15, jutro"
    finally:
        context.close()


def test_powrot_do_odjazdu_bez_zmian_oddaje_teraz(przegladarka, adres):
    context, page = _otworz(przegladarka, adres)
    try:
        page.click('[data-mode="arrive"]')
        assert _pastylka(page) == "Przyjazd 13:00, dziś"
        page.click('[data-mode="depart"]')
        page.click("[data-done]")
        assert _pastylka(page) == "Odjazd teraz"
    finally:
        context.close()


def test_pastylka_nie_lapie_godziny_w_trakcie_pisania(przegladarka, adres):
    context, page = _otworz(przegladarka, adres)
    try:
        page.keyboard.type("250")
        assert _pastylka(page) == "Odjazd teraz"
        page.keyboard.type("0")
        assert _pastylka(page) == "Odjazd teraz"
        assert "bad" in page.get_attribute(".when-time", "class")
    finally:
        context.close()


def test_waskie_okno_ma_kola_jak_reszta_ukladu_telefonu_i_dzialaja_mysza(przegladarka, adres):
    for szerokosc in (700, 500):
        context, page = _otworz(przegladarka, adres, (szerokosc, 800))
        try:
            assert page.query_selector(".when-sheet .when-time") is None
            kolumna = page.locator('[data-wheel="hour"]').bounding_box()
            x, y = kolumna["x"] + kolumna["width"] / 2, kolumna["y"] + kolumna["height"] / 2
            page.mouse.move(x, y)
            page.mouse.wheel(0, 100)        # jeden ząbek kółka = jedna pozycja
            page.wait_for_function("document.getElementById('time').value === '13:00'")
            for _ in range(20):             # krótki ruch gładzikiem = jedna pozycja
                page.mouse.wheel(0, 4)
            page.wait_for_function("document.getElementById('time').value === '14:00'")
            page.mouse.down()               # przeciągnięcie o dwie pozycje
            page.mouse.move(x, y - 80, steps=8)
            page.mouse.up()
            page.wait_for_function("document.getElementById('time').value === '16:00'")
            minuty = page.locator('[data-wheel="min"]').bounding_box()
            page.mouse.click(minuty["x"] + minuty["width"] / 2, minuty["y"] + minuty["height"] / 2 + 40)
            page.wait_for_function("document.getElementById('time').value === '16:05'")
        finally:
            context.close()


def test_niskie_okno_nie_zaslania_pastylki(przegladarka, adres):
    for wysokosc in (600, 500):
        context, page = _otworz(przegladarka, adres, (1280, wysokosc))
        try:
            a = page.locator(".when-sheet").bounding_box()
            b = page.locator(".when-pill").bounding_box()
            zachodzi = (a["x"] < b["x"] + b["width"] and b["x"] < a["x"] + a["width"]
                        and a["y"] < b["y"] + b["height"] and b["y"] < a["y"] + a["height"])
            assert not zachodzi, (wysokosc, a, b)
            assert a["y"] >= 0 and a["y"] + a["height"] <= wysokosc
        finally:
            context.close()


def test_przyjazd_z_teraz_to_pelna_godzina_co_najmniej_pol_godziny_naprzod(przegladarka, adres):
    for godzina, przyjazd in ((datetime.time(3, 58), "05:00"), (datetime.time(3, 20), "04:00")):
        context, page = _otworz(przegladarka, adres, godzina=godzina)
        try:
            page.click('[data-mode="arrive"]')
            assert _pastylka(page) == f"Przyjazd {przyjazd}, dziś"
        finally:
            context.close()


def test_gotowe_i_teraz_widac_zawsze_w_niskim_oknie(przegladarka, adres):
    for ekran in ((700, 400), (1280, 300)):
        context, page = _otworz(przegladarka, adres, ekran)
        try:
            for przycisk in ("[data-done]", "[data-now]"):
                b = page.locator(przycisk).bounding_box()
                assert b["y"] >= 0 and b["y"] + b["height"] <= ekran[1], (ekran, przycisk, b)
            page.click("[data-done]")
            assert page.is_hidden(".when-sheet")
        finally:
            context.close()


def test_kalendarz_tygodniami_od_poniedzialku(przegladarka, adres):
    context, page = _otworz(przegladarka, adres)
    try:
        assert page.eval_on_selector_all(".when-cal-head", "els => els.map(e => e.textContent)") \
            == ["pn", "wt", "śr", "cz", "pt", "sb", "nd"]
        komorki = page.eval_on_selector_all(
            ".when-cal > :not(.when-cal-head)", "els => els.map(e => e.dataset.day || null)")
        assert len(komorki) % 7 == 0
        pierwszy = next(d for d in komorki if d)
        assert datetime.date.fromisoformat(pierwszy).weekday() == komorki.index(pierwszy)
        # strzałki: w bok o dzień, w dół o tydzień
        page.focus(".when-day.on")
        page.keyboard.press("ArrowDown")
        za_tydzien = datetime.date.today() + datetime.timedelta(days=7)
        if za_tydzien.isoformat() in komorki:
            assert page.input_value("#date") == za_tydzien.isoformat()
    finally:
        context.close()


def test_kalendarz_zaczyna_sie_w_srodku_tygodnia(przegladarka, adres):
    context, page = _otworz(przegladarka, adres)
    try:
        page.keyboard.press("Escape")
        page.evaluate("document.getElementById('when-fields').dataset.first"
                      " = new Date(Date.now()).toISOString().slice(0, 10)")
        page.click(".when-pill")
        komorki = page.eval_on_selector_all(
            ".when-cal > :not(.when-cal-head)", "els => els.map(e => e.dataset.day || null)")
        dzis = datetime.date.today()
        assert komorki[:dzis.weekday()] == [None] * dzis.weekday()
        assert komorki[dzis.weekday()] == dzis.isoformat()
    finally:
        context.close()


def test_wczesniejsza_godzina_przeskakuje_na_jutro_w_okienku(przegladarka, adres):
    """#538: w Odjeździe i Przyjeździe, o 23:30 i w dzień, godzina wcześniejsza
    niż teraz przy dniu zostawionym na „dziś" przeskakuje w kalendarzu i w
    pastylce na jutro; inny dzień wybrany ręcznie zostaje bez zmian."""
    jutro = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
    pojutrze = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()

    # 23:30 Odjazd -> 00:20 przeskakuje na jutro od razu po wpisaniu
    context, page = _otworz(przegladarka, adres, godzina=datetime.time(23, 30))
    try:
        page.keyboard.type("0020")
        assert page.get_attribute(".when-day.on", "data-day") == jutro
        assert _pastylka(page) == "Odjazd 00:20, jutro"
        assert page.input_value("#date") == jutro
    finally:
        context.close()

    # 22:20 Przyjazd (domyślnie 23:00 dziś) -> 00:20 przeskakuje na jutro
    context, page = _otworz(przegladarka, adres, godzina=datetime.time(22, 20))
    try:
        page.click('[data-mode="arrive"]')
        assert _pastylka(page) == "Przyjazd 23:00, dziś"
        page.keyboard.type("0020")
        assert page.get_attribute(".when-day.on", "data-day") == jutro
        assert _pastylka(page) == "Przyjazd 00:20, jutro"
        assert page.input_value("#date") == jutro
    finally:
        context.close()

    # Inny dzień wybrany ręcznie zostaje bez zmian po wpisaniu wcześniejszej godziny
    context, page = _otworz(przegladarka, adres, godzina=datetime.time(12, 0))
    try:
        page.click(f'.when-day[data-day="{pojutrze}"]')
        page.fill(".when-time", "08:15")
        assert page.get_attribute(".when-day.on", "data-day") == pojutrze
        assert page.input_value("#date") == pojutrze
    finally:
        context.close()


def test_wczesniejsza_godzina_przeskakuje_na_jutro_w_kolach_i_zwinietej_linijce(przegladarka, adres):
    """#538 na telefonie (390×844, koła): o 23:30 wybór 00:20 (Odjazd i Przyjazd)
    przesuwa koło dnia na „Jutro", pastylka i zwinięta linijka pokazują „jutro",
    a ręczne cofnięcie koła dnia na „Dziś" zostaje."""
    import json

    dzis = datetime.date.today().isoformat()
    jutro = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
    pojutrze = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
    wynik_ndjson = "\n".join(json.dumps(etap) for etap in (
        {"stage": "fastest", "best_arrival": "00:20", "best_sec": 1200,
         "departure": "00:00", "starts": "00:00", "ride_sec": 1200,
         "fastest": {"legs": []}},
        {"stage": "map", "segments": [], "nodes": [], "journeys": [],
         "map_from": "00:00", "deadline_sec": 1200, "day_offset": 0, "waits_sec": 0},
        {"stage": "extras", "journeys": [], "cars": [], "bike_places": [],
         "bike_spots": [], "bike_places_live": False, "cars_beyond": False},
    )) + "\n"

    # 23:30 Odjazd -> 00:20 w kołach + zwinięta linijka
    context, page = _otworz(przegladarka, adres, ekran=(390, 844), godzina=datetime.time(23, 30))
    try:
        zapytania = []
        def _flow(route):
            zapytania.append(route.request.url)
            route.fulfill(status=200, content_type="application/x-ndjson", body=wynik_ndjson)
        page.route("**/api/flow*", _flow)

        page.evaluate("""() => {
            const sheet = document.querySelector('.when-sheet');
            sheet.querySelector('.when-wheels').dispatchEvent(new Event('pointerdown', {bubbles: true}));
            sheet.querySelector('[data-wheel="hour"]').scrollTop = 0;
            sheet.querySelector('[data-wheel="min"]').scrollTop = 4 * 40;
        }""")
        page.wait_for_function("document.getElementById('time').value === '00:20'")
        assert page.input_value("#date") == jutro
        assert page.inner_text('[data-wheel="day"] .when-item.on').strip() == "Jutro"
        assert _pastylka(page) == "Odjazd 00:20, jutro"
        page.click("[data-done]")

        page.fill("#start", "Katedra")
        page.fill("#end", "Krzyki")
        page.press("#end", "Enter")
        page.wait_for_selector(".search-summary", state="visible")
        assert page.inner_text(".search-summary-time").strip() == "00:20, jutro"
        assert any(f"date={jutro}" in u and "time=00%3A20" in u for u in zapytania)
    finally:
        context.close()

    # 22:20 Przyjazd (domyślnie 23:00 dziś) -> 00:20 w kołach + zwinięta linijka
    context, page = _otworz(przegladarka, adres, ekran=(390, 844), godzina=datetime.time(22, 20))
    try:
        page.route("**/api/flow*", lambda route: route.fulfill(
            status=200, content_type="application/x-ndjson", body=wynik_ndjson))
        page.click('[data-mode="arrive"]')
        page.wait_for_function("document.getElementById('time').value === '23:00'")
        page.evaluate("""() => {
            const sheet = document.querySelector('.when-sheet');
            sheet.querySelector('.when-wheels').dispatchEvent(new Event('pointerdown', {bubbles: true}));
            sheet.querySelector('[data-wheel="hour"]').scrollTop = 0;
            sheet.querySelector('[data-wheel="min"]').scrollTop = 4 * 40;
        }""")
        page.wait_for_function("document.getElementById('time').value === '00:20'")
        assert page.input_value("#date") == jutro
        assert page.inner_text('[data-wheel="day"] .when-item.on').strip() == "Jutro"
        assert _pastylka(page) == "Przyjazd 00:20, jutro"
        page.click("[data-done]")

        page.fill("#start", "Katedra")
        page.fill("#end", "Krzyki")
        page.press("#end", "Enter")
        page.wait_for_selector(".search-summary", state="visible")
        assert page.inner_text(".search-summary-time").strip() == "na 00:20, jutro"
    finally:
        context.close()

    # Ręcznie wybrany inny dzień (pojutrze) zostaje, a cofnięcie dnia na „Dziś" też zostaje
    context, page = _otworz(przegladarka, adres, ekran=(390, 844), godzina=datetime.time(12, 0))
    try:
        page.evaluate("""(pojutrze) => {
            const sheet = document.querySelector('.when-sheet');
            sheet.querySelector('.when-wheels').dispatchEvent(new Event('pointerdown', {bubbles: true}));
            const dni = [...sheet.querySelectorAll('[data-wheel="day"] .when-item')];
            sheet.querySelector('[data-wheel="day"]').scrollTop
                = dni.findIndex(d => d.dataset.v === pojutrze) * 40;
            sheet.querySelector('[data-wheel="hour"]').scrollTop = 8 * 40;
        }""", pojutrze)
        page.wait_for_function("document.getElementById('time').value === '08:00'")
        assert page.input_value("#date") == pojutrze

        page.evaluate("""(dzis) => {
            const sheet = document.querySelector('.when-sheet');
            sheet.querySelector('.when-wheels').dispatchEvent(new Event('pointerdown', {bubbles: true}));
            const dni = [...sheet.querySelectorAll('[data-wheel="day"] .when-item')];
            sheet.querySelector('[data-wheel="day"]').scrollTop
                = dni.findIndex(d => d.dataset.v === dzis) * 40;
        }""", dzis)
        page.wait_for_function(f"document.getElementById('date').value === '{dzis}'")
        assert _pastylka(page) == "Odjazd 08:00, dziś"
    finally:
        context.close()

