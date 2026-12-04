import hashlib
import http.client
import json
import math
import re
from datetime import datetime
from functools import partial
from pathlib import Path

from flask import Response, abort, jsonify, render_template, request, send_file
from werkzeug.exceptions import RequestEntityTooLarge

import bikes
import config
import devcode
import feedback
import gtfs
import naming
import onboard
import pkp
import pkp_live
import polinka
import pushward
import serverlog
import settings_registry
import siechnice
import timetables
import traficar
import update_gtfs
import vehicles
import warmup
from planner import (DEFAULT_CAR_HORIZON_H, TIMETABLE_LIMIT, TIMETABLE_MAX, plan_flow_stages,
                     plan_route, stop_timetable)

# Ile najwyżej ostatni etap wyszukiwania czeka na świeże rowery i auta - wynik
# jest już na ekranie, więc to czekanie nikogo nie blokuje, ale wątek serwera
# trzyma. Ponad timeouty feedów (10 s, patrz traficar._fetch).
LIVE_REFRESH_WAIT_SEC = 20

# Tydzień rozkładu Siechnic to ~3 MB; sufit tylko po to, żeby przypadkowo
# wybrany duży plik nie lądował cały w pamięci workera.
SIECHNICE_MAX_BYTES = 30 * 1024 * 1024


_LINK_POINT = re.compile(r"^-?\d{1,3}\.\d+,-?\d{1,3}\.\d+$")
_LINK_TIME = re.compile(r"^\d{1,2}:\d{2}$")
_LINK_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def link_preview(args):
    """Tytuł i opis podglądu linku w komunikatorach (og:title, og:description)
    z samych parametrów adresu - bez liczenia trasy, bo podgląd pobiera bot
    przy każdym wklejeniu. Data jest bezwzględna ("22.10"), nigdy "jutro":
    komunikatory trzymają podgląd w pamięci. Brak godziny to "teraz" i nie
    ma o czym pisać, więc opis bywa pusty. Bez from i to None."""
    def place(name):
        return "punkt na mapie" if _LINK_POINT.match(name) else name

    start = args.get("from", "").strip()
    end = args.get("to", "").strip()
    if end == "gps":     # cel z lokalizacji nie istnieje - pole zostaje puste
        end = ""
    if not start and not end:
        return None
    start_text = "Z Twojej lokalizacji" if start == "gps" else place(start)
    if start and end:
        title = f"{start_text} → {place(end)}"
    elif end:
        title = f"Trasa do: {place(end)}"
    else:
        title = f"Trasa z: {place(start)}" if start != "gps" else start_text
    when = []
    date = _LINK_DATE.match(args.get("date", ""))
    if date:
        when.append(f"{int(date.group(3))}.{date.group(2)}")
    if _LINK_TIME.match(args.get("time", "")):
        when.append(args["time"])
    return {
        "title": title,
        "description": " · ".join(when),
    }


def _frontend_digest(app):
    """Odcisk zawartości frontu - wersja cache'ów service workera.

    Podstawiany w `sw.js` zamiast ręcznie podbijanego numeru: zmiana
    czegokolwiek w `static/` albo w szablonie zmienia treść workera, więc
    przeglądarka widzi nową wersję, a ta przy aktywacji kasuje stare cache'e.
    To odpowiednik hashowanych nazw plików z bundlerów - tylko liczony
    w locie, bez build stepu.

    Liczone z zawartości, nie z dat - w kontenerze po każdym buildzie daty
    są nowe, a pliki te same. Koszt: ~0,3 ms na kilkanaście plików, raz
    na nawigację.
    """
    files = sorted(Path(app.static_folder).rglob("*"))
    files.append(Path(app.root_path) / "templates" / "index.html")
    files.append(settings_registry.REGISTRY_FILE)

    digest = hashlib.sha256()
    for path in files:
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def _finite(text):
    """float() bez "nan" i "inf" - Python przyjmuje je jako liczby, a dalej
    każde int() albo porównanie z nimi kończy się błędem 500."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(text)
    return value


def _float_arg(name):
    """Liczba z query stringa albo None (planner podstawi wtedy domyślną)."""
    try:
        return _finite(request.args.get(name, ""))
    except ValueError:
        return None


def _car_horizon_arg():
    """Zasięg aut Traficara w godzinach: liczba, None dla "none" (bez limitu)
    albo domyślny, gdy parametru nie ma lub jest zepsuty."""
    raw = request.args.get("car_horizon_h", "")
    if raw == "none":
        return None
    try:
        return _finite(raw)
    except ValueError:
        return DEFAULT_CAR_HORIZON_H


def _point_arg(prefix):
    """Para (lat, lon) z `<prefix>_lat`/`<prefix>_lon` - klik w dowolny punkt mapy."""
    try:
        return (
            _finite(request.args[f"{prefix}_lat"]),
            _finite(request.args[f"{prefix}_lon"]),
        )
    except (KeyError, ValueError):
        return None


def _latlon_arg():
    """Para (lat, lon) z `lat`/`lon` - punkt wskazany wprost, bez prefiksu."""
    try:
        return _finite(request.args["lat"]), _finite(request.args["lon"])
    except (KeyError, ValueError):
        return None


def _parse_when(time_str,data_str):
    """Godzina 'HH:MM' z formularza -> datetime dzisiaj o tej porze (domyślnie teraz)."""
    when = datetime.now()
    time_str = (time_str or "").strip()
    data_str = (data_str or "").strip()
    if time_str:
        try:
            hours, minutes = time_str.split(":")
            when = when.replace(hour=int(hours), minute=int(minutes), second=0)
        except ValueError:
            pass
    if data_str:
        try:
            year,month,day = data_str.split("-")
            when = when.replace(day=int(day), month=int(month),year=int(year))
        except ValueError:
            pass
    return when


def _day_arg():
    """Data z query stringa (YYYY-MM-DD) jako `date`; brak/śmieci = dzisiaj.

    Tryb rozkładów pyta o całą dobę, a nie o moment, więc w przeciwieństwie
    do wyszukiwarki nie potrzebuje godziny (patrz _parse_when).
    """
    return _parse_when(None, request.args.get("date")).date()


def _int_arg(name):
    try:
        return int(request.args[name])
    except (KeyError, ValueError):
        return None


def _onboard_arg():
    """Start z pokładu pojazdu z `onboard_num`/`onboard_mode`/`onboard_headsign`/
    `onboard_stop` albo None (patrz onboard.py).

    Wystarczy numer linii i słupek, przy którym pojazd zaraz stanie - reszta
    tylko zawęża wybór kursu. `onboard_stop` to identyfikator słupka z
    /api/onboard, a nie nazwa: pasażer jedzie jedną krawędzią przystanku,
    a nie całym placem, i tylko na niej otworzą się drzwi.

    `onboard_slack_sec` to próg trybu względnego z ⚙ (zgłoszenie #231, patrz
    onboard.find_ride); bez niego obowiązuje domyślny.
    """
    num = (request.args.get("onboard_num") or "").strip()
    stop = (request.args.get("onboard_stop") or "").strip()
    if not num or not stop:
        return None
    return {
        "num": num,
        "mode": request.args.get("onboard_mode") or None,
        "headsign": request.args.get("onboard_headsign") or None,
        "stop": stop,
        "slack_sec": _float_arg("onboard_slack_sec"),
    }


def _onboard_now():
    """Teraz we Wrocławiu (też w sekundach doby) i pozycje na żywo - od tego
    liczy wyszukiwarka pojazdu. Pozycji nie czekamy (warmup.no_waiting), żeby
    pisanie po literze nie stało na kanale MPK; bez nich działa sam rozkład."""
    now = datetime.now(vehicles.WARSAW)
    with warmup.no_waiting():
        try:
            live = vehicles.get_vehicles()
        except (OSError, ValueError, FileNotFoundError):
            live = None
    return now, now.hour * 3600 + now.minute * 60 + now.second, live


def init_routes(app):

    @app.route("/")
    def index():
        try:
            stops = gtfs.all_stop_names(pkp.all_stations_geo())
            lines = timetables.all_lines()
            data_error = None
        except FileNotFoundError as e:
            stops = []
            lines = []
            data_error = str(e)

        # Stacje PKP (patrz pkp.py) w tej samej liście podpowiedzi co
        # przystanki MPK - to jedyne miejsce, gdzie formularz w ogóle
        # dowiaduje się, że taka nazwa istnieje (samo wyszukiwanie już zna
        # obie sieci jednakowo - patrz gtfs.load_day/pkp.augment_day - to
        # tu tylko podpowiedzi, zanim ktokolwiek cokolwiek wpisze).
        # `pkp.all_station_names()` nigdy nie rzuca (pusta lista bez
        # bazy/klucza), więc bez try/except.
        #
        # `kind` jedzie osobno od samej nazwy (nie doklejone do stringa) -
        # front dokłada z niego plakietkę "PKP" w podpowiedziach (patrz
        # static/app.js), ale do pola wyszukiwania i tak wstawia samą nazwę:
        # doklejenie "PKP" wprost do nazwy zepsułoby dopasowanie po stronie
        # wyszukiwarki, która zna stację tylko pod jej prawdziwą nazwą.
        # Nazwa, która trafia do OBU list (MPK i PKP - np. Ramiszów), zostaje
        # bez plakietki: to nie tylko stacja kolejowa, więc oznaczenie
        # "PKP" byłoby mylące.
        # Porównujemy po casefold, jak wyszukiwarka (gtfs.match_stop): ta sama
        # nazwa z MPK i z PKP to jeden wybór, trafiający w oba słupki -
        # zostaje pisownia MPK, jak w gtfs.load_day. Stacja, która tylko nosi
        # nazwę wrocławskiego przystanku, a stoi daleko (gtfs.far_namesakes -
        # stacja "Karłowice" 54 km od KARŁOWICE MPK), przychodzi z
        # all_stop_names jako osobny wybór "Karłowice (PKP)" - dopisek jest
        # już w nazwie, więc plakietki nie dostaje.
        by_key = {name.casefold(): {"name": name, "kind": "stop"} for name in stops}
        for name in pkp.all_station_names():
            by_key.setdefault(name.casefold(), {"name": name, "kind": "train"})
        stops = sorted(by_key.values(), key=lambda s: s["name"])
        # Stacje Polinki (zgłoszenie #165) - do podpowiedzi jak każdy słupek.
        stops += [{"name": s["name"], "kind": "cable"} for s in polinka.stations_geo()]
        stops.sort(key=lambda s: s["name"])

        return render_template(
            "index.html",
            stops=stops,
            abbreviations=naming.ABBREVIATIONS,
            lines=lines,
            data_error=data_error,
            form_time=datetime.now().strftime("%H:%M"),
            # ISO, bo tego i tylko tego wymaga <input type="date"> - przy
            # formacie dziennym pole zostawało puste i data nie docierała
            # do serwera wcale.
            form_date=datetime.now().strftime("%Y-%m-%d"),
            # Pierwszy i ostatni dzień z rozkładem - poza nimi wybór daty nie ma sensu.
            form_first_date=first.isoformat() if (first := gtfs.first_service_date()) else None,
            form_last_date=last.isoformat() if (last := gtfs.last_service_date()) else None,
            settings=settings_registry.view(),
            dev_mode=config.dev_mode(),
            deployed=config.deployed_at() if config.dev_mode() else None,
            preview=link_preview(request.args),
        )

    @app.route("/statystyki")
    def settings_stats():
        """Zliczenia zmian ustawień - czyta je front z localStorage tej
        przeglądarki, serwer tylko oddaje stronę. Poza trybem deweloperskim
        strony po prostu nie ma."""
        if not config.dev_mode():
            abort(404)
        return render_template("statystyki.html")

    @app.route("/sw.js")
    def service_worker():
        """Service worker musi jechać z korzenia - z /static/ obejmowałby
        zasięgiem tylko statyki, a nie całą aplikację. Przy okazji wstrzykujemy
        wersję cache'ów, żeby nie trzeba było jej pamiętać ręcznie."""
        source = Path(app.static_folder, "sw.js").read_text(encoding="utf-8")
        response = app.response_class(
            source.replace("__VERSION__", _frontend_digest(app)),
            mimetype="text/javascript",
        )
        # Bez tego nowa wersja workera potrafi wisieć w cache przeglądarki.
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.route("/healthz")
    def healthz():
        """Sonda dla dockerowego HEALTHCHECK - żyje też bez bazy rozkładów."""
        return jsonify({"status": "ok"})

    @app.route("/api/stops")
    def api_stops():
        try:
            stops = [{**s, "kind": "stop"} for s in gtfs.all_stops_geo()]
        except FileNotFoundError as e:
            return jsonify({"error": str(e)}), 503
        # Stacje PKP z ustalonymi współrzędnymi (patrz pkp.all_stations_geo -
        # dogadane osobno przez geokodowanie, update_pkp.py) dostają marker
        # na mapie tak jak słupki MPK, tylko oznaczone `kind: "train"`, żeby
        # front mógł je odróżnić stylem (patrz static/app.js). To jedyne
        # miejsce, gdzie PKP i MPK są traktowane inaczej - bo tylko to
        # naprawdę je różni (markery), nie samo wyszukiwanie tras.
        stops += [{**s, "kind": "train", "network": "PKP"} for s in pkp.all_stations_geo()]
        # Stacje Polinki (zgłoszenie #165) - własny rodzaj, własny kolor.
        stops += [{**s, "kind": "cable"} for s in polinka.stations_geo()]
        # Nazwa miejsca dopiero na całej liście: DWORZEC GŁÓWNY i stacja
        # Wrocław Główny to jedno miejsce, więc i jeden podpis na mapie.
        return jsonify(gtfs.with_place_names(stops))

    @app.route("/api/vehicles")
    def api_vehicles():
        """Żywe pozycje autobusów/tramwajów (mpk.wroc.pl/bus_position, patrz
        vehicles.py) - warstwa włączana przyciskiem ◉ w pasku warstw.

        Odpowiedź niesie pozycje, a przy pojeździe o rozpoznanym kierunku też
        strzałkę (heading), cel (to), następny przystanek (next) i dalszą trasę
        kursu (rest). Kierunek bierze się z kursu dopasowanego po kluczu albo
        z ruchu pojazdu; ruch przeczący rozkładowi kasuje całe dopasowanie.
        Każdy pojazd niesie też, od ilu sekund kanał podaje go w tym samym
        miejscu (still_sec), i czy to już nieaktualna pozycja w trasie (stale) -
        taki nie ma strzałki. Front zawęża pojazdy do linii narysowanych na mapie.
        """
        try:
            found = vehicles.get_vehicles()
            return jsonify({"vehicles": found, "stale_sec": vehicles.stale_sec()})
        except FileNotFoundError as e:
            return jsonify({"error": str(e)}), 503
        except (OSError, ValueError) as e:
            return jsonify({"error": f"Nie udało się pobrać pozycji pojazdów: {e}"}), 503

    @app.route("/api/cars")
    def api_cars():
        """Wszystkie wolne auta Traficara we Wrocławiu - warstwa 🚗 włączana
        w pasku warstw, gdy na mapie nie ma jeszcze wyszukiwania. Z narysowaną
        mapą auta przychodzą razem z nią (patrz plan_flow_stages), bo tam niosą też
        godzinę dojścia; tutaj jest tylko to, co feed wie sam z siebie."""
        try:
            return jsonify({"cars": traficar.car_list()})
        except traficar.TraficarDataError as e:
            return jsonify({"error": f"Nie udało się pobrać aut: {e}"}), 503

    @app.route("/api/traficar-zone")
    def api_traficar_zone():
        """Strefa, w której da się oddać auto Traficara - warstwa włączana
        w pasku warstw (zgłoszenie #157, patrz traficar.zone)."""
        shapes = traficar.zone()
        if shapes is None:
            return jsonify({"error": "Nie udało się pobrać strefy Traficara"}), 503
        return jsonify(shapes)

    @app.route("/api/bikes")
    def api_bikes():
        """Wszystkie stacje WRM i rowery stojące luzem - warstwa 🚲 w pasku
        warstw, bez związku z wyszukiwaniem (patrz api_cars)."""
        try:
            return jsonify({"stations": bikes.stations(), "free": bikes.free_bikes()})
        except (OSError, ValueError, http.client.HTTPException) as e:
            return jsonify({"error": f"Nie udało się pobrać rowerów: {e}"}), 503

    @app.route("/api/plan")
    def api_plan():
        return jsonify(plan_route(
            request.args.get("start", ""),
            request.args.get("end", ""),
            _parse_when(request.args.get("time"),request.args.get("date")),
            transfer_gain_sec=_float_arg("transfer_gain_sec"),
        ))

    @app.route("/api/line")
    def api_line():
        """Rozkład jednej linii: warianty trasy, przystanki, kursy, geometria."""
        return jsonify(timetables.line_timetable(
            request.args.get("num", ""),
            _day_arg(),
            request.args.get("mode") or None,
            trip=request.args.get("trip") or None,
        ))

    @app.route("/api/onboard")
    def api_onboard():
        """Kierunki linii i ich przystanki - pod wybór „jestem w pojeździe"
        (patrz onboard.py). To samo źródło co /api/line, tylko pogrupowane po
        napisie z czoła pojazdu i bez geometrii: ten wybór niczego nie rysuje,
        a przebieg trasy jest najcięższą częścią tamtej odpowiedzi."""
        return jsonify(onboard.directions(
            request.args.get("num", ""),
            _day_arg(),
            request.args.get("mode") or None,
        ))

    @app.route("/api/onboard/trains")
    def api_onboard_trains():
        """Podpowiedzi numeru pociągu w polu „linia" (zgłoszenie #167) -
        pociągi wybranego dnia, których numer zaczyna się od wpisanych cyfr."""
        try:
            day = gtfs.load_day(_day_arg())
        except FileNotFoundError:
            return jsonify({"error": "Nie udało się wczytać danych rozkładu."}), 503
        return jsonify({"trains": onboard.trains(day, request.args.get("q", ""))})

    @app.route("/api/onboard/search")
    def api_onboard_search():
        """Wyszukiwanie pojazdu w trybie „Jestem w pojeździe” jednym polem (#477).

        Zawsze bierze TERAZ (patrz _onboard_now), niezależnie od godziny
        i trybu w formularzu.
        Pociągów na razie nie wspieramy: wyszukiwarka zna tylko tramwaje
        i autobusy, niezależnie od przełącznika pociągów (wybór ręczny je ma).
        """
        now, now_sec, live = _onboard_now()
        try:
            day = gtfs.load_day(now.date())
        except FileNotFoundError:
            return jsonify({"error": "Nie udało się wczytać danych rozkładu."}), 503
        point = _latlon_arg()
        lat, lon = point if point else (None, None)
        return jsonify(onboard.search_vehicles(
            day,
            query=request.args.get("q", ""),
            now_sec=now_sec,
            lat=lat,
            lon=lon,
            live_vehicles=live,
            trains=False,
        ))

    @app.route("/api/onboard/trip")
    def api_onboard_trip():
        """Kurs z linku „jestem w pojeździe” (#522): gdzie jest TERAZ, liczone
        tak samo jak w wyszukiwarce pojazdu, a front wybiera go tak, jakby
        pasażer kliknął go na liście. `date` to dzień, z którego jest kurs:
        kurs z innego dnia albo już skończony to komunikat, nie inny kurs."""
        now, now_sec, live = _onboard_now()
        try:
            day = gtfs.load_day(now.date())
        except FileNotFoundError:
            return jsonify({"error": "Nie udało się wczytać danych rozkładu."}), 503
        ride = (onboard.ride_now(day, request.args.get("trip", ""), now_sec, live)
                if request.args.get("date") == now.date().isoformat() else None)
        return jsonify(ride or {"error": "Ten kurs już nie jedzie."})

    @app.route("/api/train_delays")
    def api_train_delays():
        """Opóźnienia pociągów z pokazanych tras (zgłoszenie #71, patrz
        pkp_live.py) - front pyta o nie osobno, PO narysowaniu wyniku, więc
        lista tras nigdy na nie nie czeka."""
        trips = [t for t in request.args.get("trips", "").split(",") if t]
        when = _day_arg()
        try:
            day = gtfs.load_day(when)
        except FileNotFoundError:
            return jsonify({"error": "Nie udało się wczytać danych rozkładu."}), 503
        return jsonify({"delays": pkp_live.delays(day, trips, when)})

    @app.route("/api/stop_board")
    def api_stop_board():
        """Tablica odjazdów z jednego przystanku - wszystkie linie naraz."""
        return jsonify(timetables.stop_board(
            request.args.get("stop", ""),
            _day_arg(),
            trains=request.args.get("trains", "1") == "1",
        ))

    @app.route("/api/trip")
    def api_trip():
        """Jeden kurs: przystanki z godzinami i przebieg na mapie."""
        return jsonify(timetables.trip_detail(
            request.args.get("trip", ""),
            _day_arg(),
            request.args.get("stop") or None,
            _int_arg("dep"),
        ))

    @app.route("/api/timetable")
    def api_timetable():
        """Tablica odjazdów przystanku - dymek pod kropką przesiadki na mapie.

        `from_sec` to godzina na osi doby rozkładowej (patrz gtfs.load_day):
        front podaje ją wprost z etapu trasy, żeby przesiadka po północy
        pytała o właściwą dobę. Dobę wskazuje `date` z formularza razem
        z `day_offset` z odpowiedzi mapy - tak samo jak mapa ją wyznaczyła.
        """
        # `limit` z zapytania: mapa przepływów odsiewa potem linie, których
        # z tego miejsca i tak nie proponuje, więc musi dostać z zapasem.
        limit = _float_arg("limit")
        return jsonify(stop_timetable(
            request.args.get("stop", ""),
            _parse_when(request.args.get("time"), request.args.get("date")),
            _float_arg("from_sec"),
            limit=min(int(limit), TIMETABLE_MAX) if limit else TIMETABLE_LIMIT,
            point=_latlon_arg(),
            until_sec=_float_arg("until_sec"),
            trains=request.args.get("trains", "1") == "1",
            day_offset=_int_arg("day_offset") or 0,
        ))

    @app.route("/api/flow")
    def api_flow():
        # Ani jedna wzmianka o PKP tutaj - patrz pkp.py: kursy kolejowe są
        # doklejone wprost do tablicy połączeń, którą wczytuje gtfs.load_day
        # (wołane z wnętrza plan_flow_stages), więc dla tego endpointu to zwykłe
        # wyszukiwanie MPK, tylko z szerszą siecią pod spodem.
        #
        # Odpowiedź idzie ETAPAMI, po jednej linijce JSON na etap (NDJSON,
        # zgłoszenie #229, patrz planner.plan_flow_stages): pasek z najszybszą
        # trasą jest na ekranie po ułamku sekundy, mapa z listą po nim,
        # a rowery i auta na końcu. Parametry czytamy od razu - generator biegnie już po wyjściu
        # z tej funkcji, gdzie `request` nie ma.
        #
        # Na rowery i auta wyszukiwanie nie czeka (patrz warmup.py): liczy na
        # tym, co jest w pamięci, a gdy to było stare, po wysłaniu wyniku
        # czeka na świeże i - jeśli coś zmieniły - dosyła je ostatnim etapem.
        # Strona przerywa odczyt, gdy pyta już o co innego; serwer kończy
        # wtedy przy najbliższej granicy etapów, na nieudanym zapisie.
        stages = _flow_stages()

        def stream():
            with warmup.no_waiting() as search:
                def refreshed():
                    if not search.stale:
                        return False
                    warmup.wait_for_refreshes(LIVE_REFRESH_WAIT_SEC)
                    return True
                for stage, delta in stages(live_refreshed=refreshed):
                    yield json.dumps({"stage": stage, **delta},
                                     ensure_ascii=False, separators=(",", ":")) + "\n"

        # X-Accel-Buffering: nginx przed serwerem trzymałby inaczej wszystkie
        # etapy do końca odpowiedzi i całe stopniowanie by znikło.
        return Response(stream(), mimetype="application/x-ndjson",
                        headers={"X-Accel-Buffering": "no",
                                 "Cache-Control": "no-store"})

    def _flow_stages():
        return partial(
            plan_flow_stages,
            request.args.get("start", ""),
            request.args.get("end", ""),
            _parse_when(request.args.get("time"),request.args.get("date")),
            _point_arg("start"),
            _point_arg("end"),
            # Ile aut Traficara przy mapie (suwak pod zębatką).
            car_count=_float_arg("cars"),
            # Dostawczaki dopiero na życzenie - przełącznik pod zębatką.
            car_vans=request.args.get("car_vans") == "1",
            # Do ilu godzin naprzód od teraz pokazywać auta ("none" = bez
            # limitu); bez parametru obowiązuje domyślny zasięg.
            car_horizon_h=_car_horizon_arg(),
            # Chodzenie pieszo można wyłączyć (⚙ → Eksperymenty); bez
            # parametru zostaje włączone.
            walking=request.args.get("walking", "1") == "1",
            # To samo dla przejazdów rowerem - osobny suwak (punkt 16).
            bike_count=_float_arg("bike_count"),
            # Na jaki rodzaj roweru pasażer chce wsiąść - dwa przyciski w pasku
            # warstw. Brak parametru znaczy "oba" (inaczej niż przy
            # dostawczakach, których domyślnie nie ma).
            bike_electric=request.args.get("bike_electric", "1") == "1",
            bike_regular=request.args.get("bike_regular", "1") == "1",
            transfer_gain_sec=_float_arg("transfer_gain_sec"),
            # Rower miejski jest wyborem pasażera, nie ustawieniem serwera:
            # bez konta w WRM propozycja z rowerem jest bezużyteczna, więc
            # wchodzi do odpowiedzi tylko wtedy, gdy front o nią poprosi
            # (przełącznik 🚲 w karcie wyszukiwania).
            use_bikes=request.args.get("bikes") == "1",
            # Propozycje kończące się Traficarem - zgaszony przycisk 🚗 w pasku
            # warstw wysyła "0" i znikają z listy (zgłoszenie #163). Brak
            # parametru znaczy, że są, tak jak dotąd.
            use_cars=request.args.get("traficar", "1") == "1",
            # Start z pokładu pojazdu (patrz onboard.py): zamiast "skąd" jedzie
            # linia, kierunek i NASTĘPNY przystanek. Bez numeru linii nie ma
            # o czym mówić, więc reszta parametrów jest wtedy ignorowana -
            # to zwykłe wyszukiwanie.
            in_vehicle=_onboard_arg(),
            # Założenia czasowe pytającego - sekcja pod zębatką (zgłoszenie
            # #151). Brak to dzisiejsze wartości; sufity pilnuje planner.
            walk_pace=request.args.get("walk_pace") or None,
            bike_kmh=_float_arg("bike_kmh"),
            bike_overhead_sec=_float_arg("bike_overhead_sec"),
            # To samo dla jazdy Traficarem (zgłoszenie #150): z tego mapa
            # szacuje, o której auto dowiezie do celu.
            car_kmh=_float_arg("car_kmh"),
            car_overhead_sec=_float_arg("car_overhead_sec"),
            # Propozycje tras wyłączone pod zębatką - "0" i serwer ich nie
            # składa wcale. Brak parametru znaczy, że są.
            with_journeys=request.args.get("routes", "1") == "1",
            # Filtr 🚆 w pasku warstw: zgaszony wysyła "0" i serwer liczy dzień
            # bez kolei. Brak parametru znaczy, że pociągi są, jak dotąd.
            trains=request.args.get("trains", "1") == "1",
            # Przełącznik przy godzinie: „1" to „być na" - godzina jest
            # przyjazdem do celu (zgłoszenie #265). Brak to wyjście o godzinie.
            arrive_by=request.args.get("arrive") == "1",
        )

    @app.route("/api/feedback", methods=["POST"])
    def api_feedback():
        """Zgłoszenie uwag z formularza w „O aplikacji” (patrz feedback.py).

        Zakłada issue na GitHubie przez API. Adres IP służy wyłącznie do limitu
        zgłoszeń w pamięci procesu i nie trafia do zgłoszenia.
        """
        if not feedback.available():
            return jsonify({"error": "Zgłaszanie uwag jest chwilowo niedostępne (brak konfiguracji na serwerze)."}), 503

        request.max_content_length = feedback.MAX_REQUEST_BYTES
        try:
            data = request.get_json(silent=True)
        except RequestEntityTooLarge:
            return jsonify({"error": "Zgłoszenie jest za duże."}), 413
        if not isinstance(data, dict):
            return jsonify({"error": "Nieprawidłowe dane zgłoszenia."}), 400

        try:
            created = feedback.submit(
                data.get("text"),
                {
                    "version": data.get("version"),
                    "device": data.get("device"),
                    "user_agent": data.get("user_agent"),
                    "screen": data.get("screen"),
                    "url": data.get("url"),
                    "changed_settings": data.get("changed_settings"),
                },
                request.remote_addr,
            )
        except feedback.InvalidFeedback as e:
            return jsonify({"error": str(e)}), 400
        except feedback.RateLimitExceeded:
            return jsonify({"error": "Wysłano zbyt wiele zgłoszeń. Spróbuj ponownie za godzinę."}), 429
        except OSError:
            return jsonify({"error": "Nie udało się zapisać zgłoszenia na GitHubie. Spróbuj ponownie za chwilę."}), 502
        return jsonify(created), 201

    @app.route("/api/dev/kod", methods=["GET", "POST"])
    def api_dev_kod():
        """Kod odblokowujący wgrywanie Siechnic: GET mówi, czy da się go
        wysłać i komu; POST {"login"} wysyła go na Discorda z pingiem tej osoby."""
        if not config.dev_mode():
            abort(404)

        if request.method == "GET":
            return jsonify({"available": devcode.available(), "people": devcode.people()})

        if not devcode.available():
            return jsonify({"error": "Brak konfiguracji Discorda na serwerze (DISCORD, data/discord.json)."}), 503
        login = (request.get_json(silent=True) or {}).get("login")
        if login not in devcode.people():
            return jsonify({"error": "Nie ma takiej osoby na liście."}), 400
        try:
            devcode.send_code(login)
        except OSError:
            return jsonify({"error": "Discord nie przyjął wiadomości z kodem."}), 502
        return jsonify({"sent": True})

    @app.route("/api/dev/odblokuj", methods=["POST"])
    def api_dev_odblokuj():
        """Kod z Discorda za token sesji, którym karta wgrywa Siechnice."""
        if not config.dev_mode():
            abort(404)
        code = (request.get_json(silent=True) or {}).get("code")
        token = devcode.redeem(code) if isinstance(code, str) else None
        if token is None:
            return jsonify({"error": "Zły, zużyty albo przeterminowany kod."}), 403
        return jsonify({"token": token})

    @app.route("/api/dev/pushward", methods=["POST"])
    def api_dev_pushward():
        """Odliczanie do odjazdu w Dynamic Island (patrz pushward.py).

        Klucz integracji przychodzi w nagłówku i idzie dalej do PushWard;
        nigdzie go nie zapisujemy ani nie logujemy.
        """
        if not config.dev_mode():
            abort(404)
        key = request.headers.get("X-PushWard-Key", "").strip()
        departure = request.get_json(silent=True) or {}
        try:
            pushward.send_departure(key, {
                "num": str(departure["num"]),
                "headsign": str(departure["headsign"]),
                "mode": str(departure.get("mode", "")),
                "stop": str(departure["stop"]),
                "date": str(departure["date"]),
                "sec": int(departure["sec"]),
                "link": departure.get("link"),
            })
        except (KeyError, ValueError):
            return jsonify({"error": "Niepełny opis odjazdu."}), 400
        except pushward.OutOfWindow:
            return jsonify({"error": "Odliczenie działa tylko dla odjazdów w ciągu najbliższych 8 godzin."}), 400
        except pushward.PushWardError as e:
            return jsonify({"status": e.status, "code": e.code, "detail": e.detail}), 502
        return jsonify({"sent": True})

    @app.route("/api/dev/pushward/check", methods=["GET"])
    def api_dev_pushward_check():
        """Sprawdza klucz integracji i oddaje zużycie miesięcznego limitu.

        Klucz tylko przechodzi do PushWard w nagłówku; nie wraca w odpowiedzi.
        """
        if not config.dev_mode():
            abort(404)
        key = request.headers.get("X-PushWard-Key", "").strip()
        try:
            me = pushward.account(key)
        except pushward.PushWardError as e:
            return jsonify({"status": e.status}), 502
        return jsonify({
            "used": me.get("live_activity_updates_used"),
            "limit": me.get("live_activity_updates_limit"),
        })

    @app.route("/api/dev/logi")
    def api_dev_logi():
        """Plik logu serwera (patrz serverlog.py) - za tym samym kodem z Discorda
        co wgrywanie Siechnic."""
        if not config.dev_mode():
            abort(404)
        if not devcode.valid_token(request.headers.get("X-Dev-Token", "")):
            return jsonify({"error": "Logi są chronione - odblokuj je kodem z Discorda."}), 403
        serverlog.get_logger()
        return send_file(serverlog.LOG_PATH, mimetype="text/plain", as_attachment=True,
                         download_name="metal-planner-server.log")

    @app.route("/api/dev/siechnice", methods=["GET", "POST"])
    def api_dev_siechnice():
        """Wgranie kopii rozkładu Siechnic (⚙ → „Wgraj rozkład Siechnic”).

        Tylko w trybie deweloperskim - poza nim endpointu po prostu nie ma.
        POST zapisuje plik do folderu ./siechnice i od razu odpala przebudowę bazy w tle;
        GET mówi, czy przebudowa trwa i czy obecna baza ma już wgrany plik.
        """
        if not config.dev_mode():
            abort(404)

        token = request.headers.get("X-Dev-Token", "")
        unlocked = devcode.valid_token(token)

        if request.method == "POST":
            if not unlocked:
                return jsonify({"error": "Wgrywanie jest zablokowane - odblokuj je kodem z Discorda."}), 403
            # Limit tylko na tej trasie, nie na całej aplikacji. Werkzeug pilnuje go
            # przy czytaniu strumienia, więc nie obejdzie go ani zaniżony
            # Content-Length, ani kodowanie chunked.
            request.max_content_length = SIECHNICE_MAX_BYTES
            try:
                upload = request.files.get("file")
            except RequestEntityTooLarge:
                return jsonify({"error": "Plik jest za duży jak na tydzień rozkładu."}), 413
            if upload is None:
                return jsonify({"error": "Nie wybrano pliku."}), 400
            reason = siechnice.save_snapshot(upload.read(), siechnice.SNAPSHOT_PATH)
            if reason:
                return jsonify({"error": reason}), 400
            update_gtfs.start_update_in_background()

        path = siechnice.SNAPSHOT_PATH
        uploaded = path.stat().st_mtime if path.exists() else None
        built = update_gtfs.DB_PATH.stat().st_mtime if update_gtfs.DB_PATH.exists() else None
        return jsonify({
            "uploaded_at": uploaded and datetime.fromtimestamp(uploaded).isoformat(timespec="seconds"),
            "rebuilding": update_gtfs.update_running(),
            "in_database": bool(uploaded and built and built >= uploaded),
            "unlocked": unlocked,
        })
