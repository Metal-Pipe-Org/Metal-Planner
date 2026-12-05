import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

import bikes
import gtfs
import nowosci
import pkp
import planner
import traficar
import update_gtfs


@pytest.fixture
def install_day(monkeypatch):
    """install_day(day) podmienia gtfs.load_day tak, żeby plan_flow/plan_route
    dostawały syntetyczny DayData zamiast czytać SQLite."""
    def _install(day):
        monkeypatch.setattr(gtfs, "load_day", lambda d, trains=True: day)
    return _install


@pytest.fixture(scope="session")
def prawdziwa_baza():
    """Testy w przeglądarce stawiają prawdziwą aplikację na data/gtfs.sqlite,
    a bez niej strona pokazałaby sam błąd - więc się pomijają. Fixture serwera
    i przeglądarki zależą od tego, żeby pominięcie przyszło przed
    uruchomieniem Chromium: tam, gdzie Chromium nie wstaje, zamiast
    pominięcia byłby błąd."""
    if not gtfs.DB_PATH.exists():
        pytest.skip("brak bazy rozkładów (data/gtfs.sqlite) - strona pokazałaby sam błąd")


@pytest.fixture(scope="session")
def _pusta_baza_plik(tmp_path_factory):
    path = tmp_path_factory.mktemp("pusta-baza") / "gtfs.sqlite"
    db = sqlite3.connect(path)
    db.executescript(update_gtfs.SCHEMA)
    db.close()
    return path


@pytest.fixture(autouse=True)
def _pusta_baza(request, _pusta_baza_plik, monkeypatch):
    """Test na syntetycznym dniu (install_day) i tak otwiera plik bazy przy
    rysowaniu przejazdów, po kształty linii i przebiegi kursów - a bez pliku
    pada, choć niczego z prawdziwego rozkładu nie potrzebuje. Dostaje więc
    pustą bazę ze schematem: wynik nie zależy od tego, czy na maszynie leży
    data/gtfs.sqlite i z którego jest dnia. Prawdziwą bazę widzą tylko testy
    w przeglądarce (prawdziwa_baza); test z własną bazą sam nadpisuje
    gtfs.DB_PATH."""
    if "prawdziwa_baza" not in request.fixturenames:
        monkeypatch.setattr(gtfs, "DB_PATH", _pusta_baza_plik)


@pytest.fixture(scope="session", autouse=True)
def _nowosci_widziane_poza_folderem(tmp_path_factory):
    """Serwer zapamiętuje w folderze danych, kiedy pierwszy raz zobaczył
    nowość (nowosci.py). Testy w przeglądarce nie mają tam pisać - inaczej
    wynik zależałby od folderu, w którym się je puszcza, a test mógłby jako
    pierwszy „zobaczyć" nową nowość za serwer, który stoi obok."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nowosci, "SEEN_PATH",
                   tmp_path_factory.mktemp("nowosci") / "nowosci-widziane.json")
        yield


@pytest.fixture
def zegar_plannera(monkeypatch):
    """zegar_plannera(chwila) zatrzymuje „teraz" plannera na `chwila`.

    Auta Traficara stoją tam, gdzie stoją teraz, więc mapa pokazuje je tylko
    do kilku godzin od teraz (ustawienie „Pokazuj auta Traficara do",
    zgłoszenie #490). Test, który szuka o stałej godzinie i liczy na auta,
    bez tego przechodziłby tylko o niektórych porach dnia."""
    def _ustaw(chwila):
        class _Zatrzymany(datetime):
            @classmethod
            def now(cls, tz=None):
                return chwila
        monkeypatch.setattr(planner, "datetime", _Zatrzymany)
    return _ustaw


@pytest.fixture(autouse=True)
def _pkp_disabled_by_default(monkeypatch):
    """gtfs.load_day() dokleja rozkład kolejowy przez pkp.augment_day (patrz
    pkp.py) - bez tej blokady KAŻDY test wołający load_day (nie tylko
    test_pkp.py) sięgałby po prawdziwy data/pkp.sqlite i prawdziwy
    PKP_API_KEY ze środowiska, w którym akurat działa pytest. To łamie
    hermetyczność testów (wynik zależy od tego, czy ktoś ma skonfigurowany
    klucz akurat na tej maszynie) i wolno robi się w każdym teście
    dotykającym gtfs.load_day, nie tylko tych o PKP.

    Testy, którym PKP faktycznie jest potrzebne (patrz tests/test_pkp.py),
    same nadpisują `pkp.enabled` w swoim fixturze - ten sam `monkeypatch`
    ma zasięg całego testu, więc kolejne setattr po prostu wygrywa."""
    monkeypatch.setattr(pkp, "enabled", lambda: False)


@pytest.fixture(autouse=True)
def _traficar_disabled_by_default(monkeypatch):
    """plan_flow dokłada do listy propozycje kończące się Traficarem (patrz
    traficar.py) - a te biorą się z ŻYWEGO feedu fioletowe.live. Bez tej
    blokady każdy test wołający plan_flow strzelałby w internet: wynik
    zależałby od tego, ile aut akurat stoi we Wrocławiu i czy serwis żyje,
    a testy chodziłyby tyle, ile trwa timeout HTTP.

    Test, który Traficara faktycznie dotyczy, sam podstawia dane (ten sam
    `monkeypatch` ma zasięg całego testu, więc kolejne setattr wygrywa) -
    patrz tests/test_traficar.py.
    """
    monkeypatch.setattr(traficar, "enabled", lambda: False)
    # Strefa oddawania też przychodzi z feedu, a pytają o nią także testy,
    # które auta już podstawiły - nieznana strefa to brak ostrzeżenia.
    monkeypatch.setattr(traficar, "zone", lambda: None)


@pytest.fixture(autouse=True)
def _bikes_disabled_by_default(monkeypatch):
    """Ten sam powód, co przy Traficarze, tylko źródłem jest kanał GBFS
    operatora WRM. Odkąd rowery stoją NA MAPIE (patrz bikes.map_places),
    sięga po nie każde wyszukanie, nie tylko to z odhaczonym rowerem - więc
    bez tej blokady w internet strzelałby każdy test wołający plan_flow.

    Zatkana jest sama granica sieci, a nie wyłącznik `bikes.enabled` - inaczej
    nie dałoby się przetestować tego wyłącznika (patrz tests/test_rower.py).
    Test o rowerach sam podstawia dane (patrz tests/test_rowery_na_mapie.py).
    """
    def _bez_sieci(url):
        raise OSError(f"test nie wychodzi do sieci: {url}")

    bikes._cache.clear()
    monkeypatch.setattr(bikes, "_fetch", _bez_sieci)


LEAFLET_URLS = {
    "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js": "application/javascript",
    "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css": "text/css",
}


# Nowości oznaczone jako widziane, tak jak po kliknięciu „Zamknij" (klucz
# z static/nowosci/nowosci.js). Ramka bez własnego adresu nie ma localStorage.
NOWOSCI_WIDZIANE_JS = """try {
    localStorage.setItem('metal-planner:news-seen', %s);
} catch (e) {}"""


@pytest.fixture(scope="session", autouse=True)
def _wspolny_kontekst_przegladarki():
    """Każdy kontekst przeglądarki w testach przechodzi tędy.

    Strona ładuje Leaflet z CDN (templates/index.html), a każdy z setek
    testów w przeglądarce otwiera ją od nowa. Przy tylu zapytaniach CDN
    co jakiś czas odpowiada błędem i strona zostaje bez `L` i `map` - test
    pada na czymś, co nie jest jego przedmiotem. Biblioteka jest więc pobrana
    raz na przebieg i podawana z pamięci każdemu kontekstowi przeglądarki.

    Okienko nowości (static/nowosci/) leży na przyciskach, w które testy
    stukają, a widzi je każdy, kto ma już coś w pamięci przeglądarki - testy
    wpisują tam ustawienia przed wejściem na stronę. Każda nowość z rejestru
    jest więc z góry widziana; inaczej każda kolejna nowość czerwieniłaby
    testy, które jej nie dotyczą."""
    try:
        from playwright import sync_api
    except ImportError:
        yield
        return
    import json
    import time
    import urllib.request

    import nowosci

    pobrane = {}

    def pobierz(url):
        if url not in pobrane:
            for proba in range(5):
                try:
                    with urllib.request.urlopen(url, timeout=20) as odpowiedz:
                        pobrane[url] = odpowiedz.read()
                    break
                except OSError:
                    time.sleep(1 + proba)
        return pobrane.get(url)

    def podaj(route):
        url = route.request.url
        tresc = pobierz(url)
        if tresc is None:
            route.continue_()
        else:
            route.fulfill(status=200, body=tresc, content_type=LEAFLET_URLS[url])

    oryginal = sync_api.Browser.new_context

    widziane = NOWOSCI_WIDZIANE_JS % json.dumps(json.dumps(
        [entry["id"] for entry in nowosci.load()]))

    def new_context(self, *args, **kwargs):
        context = oryginal(self, *args, **kwargs)
        for url in LEAFLET_URLS:
            context.route(url, podaj)
        context.add_init_script(widziane)
        return context

    sync_api.Browser.new_context = new_context
    yield
    sync_api.Browser.new_context = oryginal
