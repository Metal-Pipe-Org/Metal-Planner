"""Pozycje pojazdów MPK z https://mpk.wroc.pl/bus_position - zasila warstwę
„autobusy i tramwaje" na mapie (patrz routes.api_vehicles i static/app.js).

Ten endpoint nie ma trybu "zwróć wszystkie pozycje" - trzeba mu POST-em
podać listę numerów linii, które go interesują (tak robi też oficjalna
mapa na mpk.wroc.pl, patrz jej static/js/buspositions.js), więc dociągamy
z GTFS-u komplet route_short_name i pytamy o wszystkie naraz (na dziś to
~135 linii -> ~325 pojazdów, odpowiedź przychodzi w ułamku sekundy).
W przeciwieństwie do poprzedniego źródła (open-data) odpowiedź od razu
niesie rodzaj pojazdu ("tram"/"bus"), więc nie trzeba tego dopasowywać
osobno przez gtfs.line_kind_map() - używamy go tu tylko po to, by wiedzieć,
o jakie numery linii pytać.

W przeciwieństwie do update_gtfs.py to źródło NIE trafia do bazy: pozycje
zmieniają się co kilkanaście sekund, więc trzyma się je wyłącznie w pamięci
procesu, z krótkim cache (CACHE_SEC) - inaczej każde odświeżenie warstwy w
przeglądarce (front odpytuje się cyklicznie, patrz VEHICLES_REFRESH_MS w
app.js) biłoby wprost w cudzy serwer.
"""

import bisect
import json
import math
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import gtfs
import serverlog
import warmup

VEHICLES_URL = "https://mpk.wroc.pl/bus_position"

CACHE_SEC = 10

# Wrocław i najbliższa aglomeracja, z zapasem - dalej MPK nie jeździ. Poza
# tym zakresem w danych API trafiają się wyłącznie błędne/sentinelowe
# współrzędne (np. (0, 0) albo losowy szum rzędu dziesiątek/tysięcy stopni -
# zmierzone na żywych danych).
LAT_RANGE = (50.6, 51.6)
LON_RANGE = (16.4, 17.8)

_lock = threading.Lock()
_cache = {"at": 0.0, "vehicles": None, "same_since": None, "snapshot": None}


def _query_fields():
    """Pary (busList[tram][]/busList[bus][], numer_linii) do POST-a - patrz
    docstring modułu. Rodzaj z GTFS trafia tylko do koszyka zapytania;
    faktyczny rodzaj pojazdu i tak bierzemy z odpowiedzi w _parse."""
    fields = []
    for name, kind in gtfs.line_kind_map().items():
        if kind not in ("tram", "bus"):
            continue
        fields.append((f"busList[{kind}][]", name))
    return fields


def _fetch_raw(fields):
    body = urllib.parse.urlencode(fields).encode()
    request = urllib.request.Request(
        VEHICLES_URL, data=body, headers={"User-Agent": "Metal-Planner/0.1"}
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def _clean(value):
    if isinstance(value, str):
        value = value.strip()
    return value if value not in (None, "") else None


def _parse(raw_results):
    parsed = []
    for item in raw_results:
        kind = item.get("type")
        if kind not in ("tram", "bus"):
            continue
        line = _clean(item.get("name"))
        if not line:
            continue
        # Kanał oddaje linie literowe małymi literami ("d", "k"), a rozkład
        # ma je wielkimi - bez tego nie zgadzają się z kursem ani z mapą.
        line = line.upper()
        # API zwraca lat jako "x", lon jako "y" (zmierzone na żywych danych -
        # potwierdza to też static/js/buspositions.js na mpk.wroc.pl, które
        # tak samo buduje z nich google.maps.LatLng(x, y)).
        lat, lon = item.get("x"), item.get("y")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            continue
        if not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]):
            continue
        parsed.append({"line": line, "kind": kind, "lat": lat, "lon": lon,
                       "key": item.get("k")})
    return parsed


def _failure_reason(error):
    """Krótka przyczyna do logu serwera - bez treści zapytania i odpowiedzi."""
    cause = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(error, urllib.error.HTTPError):
        return f"błąd HTTP {error.code}"
    if isinstance(cause, ssl.SSLError):
        return f"błąd certyfikatu/TLS ({type(cause).__name__})"
    if isinstance(cause, (socket.timeout, TimeoutError)):
        return "timeout"
    if isinstance(error, ValueError):
        return "odpowiedź nie jest poprawnym JSON-em"
    return f"{type(cause).__name__}"


def get_vehicles():
    """Aktualne pozycje pojazdów, z krótkim cache (CACHE_SEC) - patrz docstring
    modułu. Rzuca wyjątkiem sieciowym (OSError, w tym urllib.error.URLError
    i timeout) albo gtfs.FileNotFoundError (brak bazy rozkładów) - kto woła,
    łapie i zamienia na odpowiedź błędu (patrz routes.api_vehicles).

    Z wyszukiwania (warmup.no_waiting) nie czeka: zwraca ostatnią znaną listę
    bez blokowania na zamku i uruchamia odświeżenie w tle (tak jak bikes.py
    i traficar.py)."""
    if not warmup.waiting_allowed():
        cached = _cache["vehicles"]
        if cached is None or time.monotonic() - _cache["at"] >= CACHE_SEC:
            warmup.refresh_in_background("vehicles", get_vehicles)
        if cached is None:
            raise OSError("pozycje pojazdów jeszcze się pobierają")
        return cached
    with _lock:
        if _cache["vehicles"] is not None and time.monotonic() - _cache["at"] < CACHE_SEC:
            return _cache["vehicles"]
        # Poza try: brak bazy rozkładów to nie błąd MPK i ma polecieć z własnym komunikatem.
        fields = _query_fields()
        try:
            raw = _fetch_raw(fields)
        except (OSError, ValueError) as e:
            reason = _failure_reason(e)
            serverlog.log_repeating_error(reason, f"Pozycje pojazdów z MPK: pobranie nie powiodło się - {reason}")
            raise
        vehicles = _parse(raw)
        if not vehicles:
            serverlog.log_repeating_error("pusta odpowiedź", "Pozycje pojazdów z MPK: pobranie nie powiodło się - pusta odpowiedź")
        else:
            serverlog.close_error_streak()
        # MPK potrafi zamilknąć i oddawać w kółko te same pozycje - bez śladu
        # po tym wyglądałoby to jak żywe dane, więc pamiętamy, od kiedy
        # odpowiedź jest identyczna.
        snapshot = frozenset((v["line"], v["lat"], v["lon"]) for v in vehicles)
        if snapshot != _cache["snapshot"]:
            _cache["snapshot"] = snapshot
            _cache["same_since"] = time.time()
        _track_motion(vehicles)
        _add_courses(vehicles)
        _add_headings(vehicles)
        for v in vehicles:
            del v["key"]
        _cache["vehicles"] = vehicles
        _cache["at"] = time.monotonic()
        return vehicles


def stale_sec():
    """Od ilu sekund pozycje z MPK się nie zmieniły (po ostatnim udanym
    get_vehicles)."""
    return int(time.time() - _cache["same_since"])


# ------------------------------------------------- w którą stronę jedzie pojazd ---
#
# Szybki kanał nie mówi, dokąd jedzie pojazd. Kierunek składamy z dwóch
# źródeł. (1) Kurs: ośmiocyfrowy klucz "k" przy pojeździe to numer kursu, a
# numer kursu w rozkładzie GTFS (trip_id "3_17599100") różni się od niego o
# stałą, wspólną dla ciągłego bloku kluczy (zmierzone na żywych danych
# 2026-11-25: autobusy 101-130 jedną stałą na ok. 3000 kluczy, tramwaje kilkoma
# blokami po kilkaset kluczy; stałe zmieniają się z kolejnymi wydaniami
# rozkładu). Stałe uczymy się w locie z pojazdów, których kurs jest ponad
# wszelką wątpliwość (kropka stoi tam, gdzie kurs ma być wg rozkładu, a żaden
# inny kurs tej linii nie jest blisko). Raz to jeszcze przypadek (spóźniony
# poprzedni kurs, postój na pętli), więc stała liczy się dopiero potwierdzona:
# kropka po raz drugi, w innym miejscu trasy, stoi tam, gdzie ten kurs ma być
# - niepotwierdzone stałe w tym samym pomiarze w 140 przypadkach na 163
# przeczyły blokowi, w którym leżą. Klucz dostaje potwierdzoną stałą własną
# albo swoich najbliższych kluczy, gdy wszystkie się co do niej zgadzają - na
# granicy bloków nie zgadzają się i wtedy nic. Potem pojazd wiążemy z kursem
# po samym kluczu i pokazujemy cel tylko wtedy, gdy kurs istnieje, jest tej
# samej linii, trwa teraz i kropka leży na jego trasie, a obie drogi nie
# wskazują różnych kursów. Strzałka celuje w następny przystanek kursu, także
# gdy pojazd stoi.
# (2) Ruch: bez kursu strzałka pokazuje się tylko, gdy pojazd dwa razy z rzędu
# przesunął się w tę samą stronę, a przebieg trasy linii w tym miejscu (po
# geometrii kursu, nie po prostej między przystankami) prowadzi w jedno
# miejsce. Ruch jest też wetem dla kursu: jeśli przesunięcie przeczy
# rozkładowi, wolimy nie pokazywać nic niż pokazać źle.

LEARN_NEAR_M = 150            # kropka tak blisko pozycji rozkładowej kursu ...
LEARN_RIVAL_M = 600           # ... a każdy inny kurs tej linii tak daleko: uczymy się stałej
OFFSET_KEYS = 3               # tylu najbliższych kluczy ze stałą musi się co do niej zgadzać
KEY_WINDOW = 3000             # dalszy klucz nie jest już sąsiadem
OWN_MOVED_M = 150             # drugi raz na pozycji rozkładowej kursu, tyle dalej: stała potwierdzona
OFFSET_TTL_SEC = 6 * 3600
WINDOW_SEC = 5 * 60           # o tyle kurs może się spóźnić z końcem rozkładu
ON_ROUTE_M = 200              # dalej od trasy kursu - nie ufamy takiemu wiązaniu
STEP_M = 30                   # krótsze przesunięcie to szum GPS
VETO_DEG = 90
STRAIGHT_DEG = 30
AT_STOP_M = 25
ROUTE_NEAR_M = 100            # kropka tak blisko przebiegu wariantu trasy ...
ROUTE_DEG = 45                # ... a przebieg biegnie tam tak zgodnie z ruchem: pasuje
PATH_FAR_M = 1000             # dalej od prostej między przystankami przebiegu nie liczymy
TRACK_TTL_SEC = 300
STALE_SEC = 90                # kanał tyle nie ruszył pojazdu: pozycja nieaktualna

_TRIP_ID = re.compile(r"\d+_\d+")
WARSAW = ZoneInfo("Europe/Warsaw")
_ROUTE_TYPE = {"tram": 0, "bus": 3}

_tracks = {}                  # klucz kursu z szybkiego kanału -> {"pts": [...], "seen": t}
_anchors = {}                 # klucz kursu -> (stała, kiedy widziana, gdzie pierwszy raz, potwierdzona?)
_anchors_db = [None]          # mtime bazy, z której pochodzą stałe
_window_cache = {}            # (dzień, mtime bazy) -> kursy z oknem czasu
_stops_cache = {}             # trip_id -> przystanki; czyszczony razem z oknami
_path_cache = {}              # (shape_id, przystanek, następny) -> przebieg; jak wyżej


def _metres(a, b):
    lat = math.radians((a[0] + b[0]) / 2)
    return math.hypot((b[0] - a[0]) * 111320, (b[1] - a[1]) * 111320 * math.cos(lat))


def _bearing(a, b):
    dy = b[0] - a[0]
    dx = (b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.degrees(math.atan2(dx, dy)) % 360


def _angle_diff(a, b):
    return abs((a - b + 180) % 360 - 180)


def _track_motion(vehicles):
    """Dopisuje przy pojeździe kierunki dwóch ostatnich przesunięć o co najmniej
    STEP_M (najstarsze pierwsze): v["steps"], i od ilu sekund kanał podaje go
    w tym samym miejscu: v["still_sec"]."""
    now = time.monotonic()
    for k in [k for k, t in _tracks.items() if now - t["seen"] > TRACK_TTL_SEC]:
        del _tracks[k]
    for v in vehicles:
        point = (v["lat"], v["lon"])
        track = _tracks.setdefault(v["key"], {"pts": [point], "seen": now, "at": point, "moved": now})
        track["seen"] = now
        if track["at"] != point:
            track["at"], track["moved"] = point, now
        if _metres(track["pts"][-1], point) >= STEP_M:
            track["pts"] = (track["pts"] + [point])[-3:]
        pts = track["pts"]
        v["steps"] = [_bearing(a, b) for a, b in zip(pts, pts[1:])]
        v["still_sec"] = round(now - track["moved"])


def _day_trips(day, db):
    """Kursy dnia z oknem czasu: liczone raz na dzień."""
    key = (day, gtfs.DB_PATH.stat().st_mtime)
    cached = _window_cache.get(key)
    if cached is not None:
        return cached
    services = gtfs.active_service_ids(db, day)
    holes = ",".join("?" * len(services))
    rows = db.execute(
        f"""SELECT t.trip_id, TRIM(r.route_short_name), r.route_type,
                   t.trip_headsign, t.shape_id, MIN(st.departure_sec), MAX(st.arrival_sec)
            FROM trips t
            JOIN routes r ON r.route_id = t.route_id
            JOIN stop_times st ON st.trip_id = t.trip_id
            WHERE t.service_id IN ({holes})
            GROUP BY t.trip_id""",
        tuple(services),
    ).fetchall()
    # Doklejone kursy z innych źródeł (np. "SIE:friday:35169589") nie mają
    # numeru, który dałoby się porównać z kluczem - po kluczu ich nie wiążemy.
    trips = [{"id": i, "num": int(i.split("_")[1]), "route": n, "type": ty,
              "headsign": h, "shape": sh, "first": f, "last": la}
             for i, n, ty, h, sh, f, la in rows if _TRIP_ID.fullmatch(i)]
    for old in [k for k in _window_cache if k[1] != key[1] or abs((k[0] - day).days) > 1]:
        del _window_cache[old]
    if not _window_cache:
        _stops_cache.clear()
        _path_cache.clear()
    _window_cache[key] = trips
    return trips


def _running_trips(now, db):
    """Kursy trwające teraz - także sprzed północy, liczone w sekundach
    rozkładu dnia poprzedniego (> 24:00)."""
    out = []
    for back in (0, 1):
        day = (now - timedelta(days=back)).date()
        sec = now.hour * 3600 + now.minute * 60 + now.second + back * 86400
        for t in _day_trips(day, db):
            if t["first"] - WINDOW_SEC <= sec <= t["last"] + WINDOW_SEC:
                out.append({**t, "sec": sec})
    return out


def _trip_stops(trip, db):
    stops = _stops_cache.get(trip["id"])
    if stops is None:
        stops = _stops_cache[trip["id"]] = db.execute(
            """SELECT s.stop_lat, s.stop_lon, st.departure_sec, s.stop_name
               FROM stop_times st JOIN stops s ON s.stop_id = st.stop_id
               WHERE st.trip_id = ? ORDER BY st.stop_sequence""", (trip["id"],)
        ).fetchall()
    return stops


def _seg_distance(p, a, b):
    """Odległość punktu od odcinka a-b w metrach (płaskie przybliżenie)."""
    k = math.cos(math.radians(p[0]))
    ax, ay = (a[1] - p[1]) * 111320 * k, (a[0] - p[0]) * 111320
    bx, by = (b[1] - p[1]) * 111320 * k, (b[0] - p[0]) * 111320
    dx, dy = bx - ax, by - ay
    span = dx * dx + dy * dy
    t = 0 if span == 0 else max(0, min(1, -(ax * dx + ay * dy) / span))
    return math.hypot(ax + t * dx, ay + t * dy)


def _segment_path(trip, j, db):
    """Przebieg trasy kursu od przystanku j do następnego - z geometrii kursu,
    a bez niej prosta między przystankami."""
    stops = _trip_stops(trip, db)
    a, b = stops[j][:2], stops[j + 1][:2]
    key = (trip["shape"], a, b)
    path = _path_cache.get(key)
    if path is None:
        # Wprost, nie przez gtfs.shape_slice: odcinków są tysiące i wypychałyby
        # z jego ograniczonego cache to, co liczy się dla wyszukiwania.
        points = gtfs._shape_points(trip["shape"], db) if trip["shape"] else []
        path = _path_cache[key] = gtfs._compute_slice(points, [a, b]) if len(points) >= 2 else [a, b]
    return path


def _path_match(point, trip, j, db):
    """(odległość kropki od przebiegu odcinka j, kierunek przebiegu w miejscu
    najbliższym kropce) albo None, gdy odcinek jest daleko. Prosta między
    przystankami ucina zakręty o setki metrów i w łuku pokazuje zły kierunek."""
    stops = _trip_stops(trip, db)
    if _seg_distance(point, stops[j][:2], stops[j + 1][:2]) > PATH_FAR_M:
        return None
    path = _segment_path(trip, j, db)
    return min(((_seg_distance(point, a, b), _bearing(a, b)) for a, b in zip(path, path[1:]) if a != b),
               default=None)


def _locate(trip, point, db):
    """(odległość od trasy kursu, indeks następnego przystanku). Trasa to cały
    kurs; przy kilku równie bliskich odcinkach (pętla, wspólny odcinek tam i z
    powrotem) wygrywa ten bliższy temu, gdzie kurs ma być wg rozkładu."""
    stops = _trip_stops(trip, db)
    ahead = sum(1 for s in stops if s[2] <= trip["sec"])
    near = [(m[0], j + 1) for j in range(len(stops) - 1)
            for m in [_path_match(point, trip, j, db)] if m]
    if not near:
        return None
    best = min(d for d, _ in near)
    d, nxt = min(((d, j) for d, j in near if d <= best + 30), key=lambda c: abs(c[1] - ahead))
    if nxt + 1 < len(stops) and _metres(point, stops[nxt][:2]) < AT_STOP_M:
        nxt += 1
    return best, nxt


def _scheduled_position(trip, db):
    """Gdzie kurs powinien być teraz wg rozkładu (prosta między przystankami)."""
    stops = _trip_stops(trip, db)
    sec = trip["sec"]
    for before, after in zip(stops, stops[1:]):
        if before[2] <= sec <= after[2]:
            span = after[2] - before[2]
            f = (sec - before[2]) / span if span else 0
            return (before[0] + (after[0] - before[0]) * f,
                    before[1] + (after[1] - before[1]) * f)
    return None


def _learn_offsets(vehicles, trips, db, now):
    """Dopisuje do _anchors stałe pojazdów, których kurs jest oczywisty."""
    stamp = gtfs.DB_PATH.stat().st_mtime
    if _anchors_db[0] != stamp:
        _anchors.clear()
        _anchors_db[0] = stamp
    spots = {}
    by_line = {}
    for t in trips:
        spots[t["id"]] = _scheduled_position(t, db)
        by_line.setdefault((t["route"], t["type"]), []).append(t)
    for v in vehicles:
        ranked = sorted(
            (_metres((v["lat"], v["lon"]), spots[t["id"]]), t["num"])
            for t in by_line.get((v["line"], _ROUTE_TYPE[v["kind"]]), []) if spots[t["id"]]
        )
        if ranked and ranked[0][0] < LEARN_NEAR_M and (len(ranked) == 1 or ranked[1][0] > LEARN_RIVAL_M):
            offset, here = v["key"] - ranked[0][1], (v["lat"], v["lon"])
            old = _anchors.get(v["key"])
            if old and old[0] == offset:
                confirmed = old[3] or _metres(old[2], here) >= OWN_MOVED_M
                _anchors[v["key"]] = (offset, now, old[2], confirmed)
            else:
                _anchors[v["key"]] = (offset, now, here, False)
    for key in [k for k, (_, t, *_) in _anchors.items() if now - t > OFFSET_TTL_SEC]:
        del _anchors[key]


def _offsets_for(key, keys):
    """Stałe, które mogą obowiązywać ten klucz (`keys` - posortowane klucze
    z potwierdzoną stałą): wspólna stała OFFSET_KEYS najbliższych innych
    kluczy, o ile wszystkie się zgadzają, i własna stała klucza."""
    at = bisect.bisect_left(keys, key)
    side = keys[max(0, at - OFFSET_KEYS):at] + [k for k in keys[at:at + OFFSET_KEYS + 1] if k != key]
    near = sorted((abs(k - key), k) for k in side if abs(k - key) <= KEY_WINDOW)[:OFFSET_KEYS]
    found = set()
    if len(near) == OFFSET_KEYS and len({_anchors[k][0] for _, k in near}) == 1:
        found.add(_anchors[near[0][1]][0])
    own = _anchors.get(key)
    if own and own[3]:
        found.add(own[0])
    return found


def _add_courses(vehicles):
    """Przy pojazdach z rozpoznanym kursem: v["course"] = (kurs, następny przystanek).

    Pojazd wiąże się z kursem po kluczu (patrz komentarz nad sekcją). Gdy dwa
    pojazdy dostają ten sam kurs, nie wiążemy żadnego."""
    now = datetime.now(WARSAW)
    db = gtfs.open_db()
    gtfs.geo_generation()
    try:
        trips = _running_trips(now, db)
        _learn_offsets(vehicles, trips, db, time.time())
        by_num = {t["num"]: t for t in trips}
        keys = sorted(k for k, a in _anchors.items() if a[3])
        found = {}
        for i, v in enumerate(vehicles):
            fits = {t["id"]: t for t in (by_num.get(v["key"] - o) for o in _offsets_for(v["key"], keys))
                    if t and t["route"] == v["line"] and t["type"] == _ROUTE_TYPE[v["kind"]]
                    and _scheduled_position(t, db)}
            if len(fits) == 1:
                found[i] = next(iter(fits.values()))
        claims = {}
        for trip in found.values():
            claims[trip["id"]] = claims.get(trip["id"], 0) + 1
        for i, trip in found.items():
            v = vehicles[i]
            where = _locate(trip, (v["lat"], v["lon"]), db)
            if claims[trip["id"]] == 1 and where is not None and where[0] <= ON_ROUTE_M:
                stops = _trip_stops(trip, db)
                v["course"] = (trip, stops[where[1]])
                v["rest"] = [[round(s[0], 5), round(s[1], 5)] for s in stops[where[1]:]]
        _add_routes(vehicles, trips, db)
        _mark_stale(vehicles)
    finally:
        db.close()


def _add_routes(vehicles, trips, db):
    """Pojazdom bez kursu, ale z wiarygodnym ruchem: v["route"] = (cel, następny
    przystanek), gdy wszystkie warianty trasy tej linii, których przebieg mija
    kropkę (≤ ROUTE_NEAR_M) w kierunku zgodnym z ruchem (< ROUTE_DEG), mają ten
    sam cel i ten sam następny przystanek. Pętla, rozjazd albo brak dopasowania
    - nic."""
    variants = {}
    for t in trips:
        stops = _trip_stops(t, db)
        key = (t["route"], t["type"], t["headsign"], len(stops), stops[0][:2], stops[-1][:2])
        variants.setdefault(key, t)
    by_line = {}
    for (route, kind, *_), t in variants.items():
        by_line.setdefault((route, kind), []).append(t)
    for v in vehicles:
        steps = v["steps"]
        if "course" in v or len(steps) != 2 or _angle_diff(steps[0], steps[1]) >= STRAIGHT_DEG:
            continue
        point = (v["lat"], v["lon"])
        found = set()
        for t in by_line.get((v["line"], _ROUTE_TYPE[v["kind"]]), []):
            stops = _trip_stops(t, db)
            hits = []
            for j in range(len(stops) - 1):
                m = _path_match(point, t, j, db)
                if m and m[0] <= ROUTE_NEAR_M and _angle_diff(steps[1], m[1]) < ROUTE_DEG:
                    hits.append((m[0], j))
            # Kropka przy przystanku pasuje do odcinka przed nim i za nim - to
            # wciąż jedno miejsce trasy, więc liczy się bliższy odcinek. Dwa
            # odległe kawałki jednego wariantu (pętla) zostają niejednoznaczne.
            if hits and max(j for _, j in hits) - min(j for _, j in hits) == len(hits) - 1:
                hits = [min(hits)]
            for _, j in hits:
                nxt = j + 1
                if nxt + 1 < len(stops) and _metres(point, stops[nxt][:2]) < AT_STOP_M:
                    nxt += 1
                found.add((t["headsign"], stops[nxt][3], stops[nxt][0], stops[nxt][1]))
        if len({f[:2] for f in found}) == 1:
            headsign, name, lat, lon = next(iter(found))
            v["route"] = (headsign, (lat, lon, None, name))


def _mark_stale(vehicles):
    """v["stale"]: kanał MPK od ponad STALE_SEC podaje pojazd co do cyfry w tym
    samym miejscu. Bez wyjątków dla pętli i zajezdni: pasażer ma widzieć, że o
    tym pojeździe nic świeżego nie wiemy, a nie zgadywać, czy stoi, czy kanał
    go nie odświeża (pomiar 2026-11-25: takie zamrożenie zwykle kończyło się
    skokiem o kilometr)."""
    for v in vehicles:
        v["stale"] = v["still_sec"] > STALE_SEC


def _add_headings(vehicles):
    """Składa z kursu (albo wariantu trasy) i ruchu to, co dostaje front: heading
    (stopnie), source ("trip"/"route") oraz to (cel) i next (następny przystanek).
    Strzałka jest tylko tam, gdzie znamy cel - bez celu pojazd ma samo kółko.
    Pojazd z nieaktualną pozycją (stale) nie ma strzałki: wskazywałaby z miejsca,
    w którym go już nie ma."""
    for v in vehicles:
        steps = v.pop("steps")
        course = v.pop("course", None)
        route = v.pop("route", None)
        v["heading"] = v["source"] = None
        if v["stale"]:
            v.pop("rest", None)
        elif course or route:
            headsign, stop = (course[0]["headsign"], course[1]) if course else route
            bearing = _bearing((v["lat"], v["lon"]), stop[:2])
            if steps and _angle_diff(steps[-1], bearing) > VETO_DEG:
                v.pop("rest", None)
                continue
            v["heading"], v["source"] = round(bearing), "trip" if course else "route"
            v["to"], v["next"] = headsign, stop[3]
