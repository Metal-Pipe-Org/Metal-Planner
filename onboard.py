"""Start podróży Z POKŁADU pojazdu - "jestem w 145, następny przystanek Sucha".

Wyszukiwarka pyta zwykle "skąd", czyli o MIEJSCE, w którym się stoi. Pasażer
siedzący w autobusie nie jest w żadnym takim miejscu: jest w pojeździe, który
właśnie gdzieś jedzie, a pytanie brzmi "co z tego zrobić" - dojechać nim do
końca, wysiąść wcześniej i przesiąść się, wysiąść i dojść albo wziąć rower.

Cała sztuczka jest w jednym zdaniu: **z pokładu pojazdu podróż zaczyna się na
NASTĘPNYM przystanku, w chwili, gdy ten pojazd z niego rusza**. Wszystko, co
pasażer może zrobić, zaczyna się właśnie tam i wtedy:

  * zostać w pojeździe - to zwykłe wsiadanie w ten sam kurs na tym przystanku,
    z zerowym czekaniem (kurs stoi tam dokładnie o tej sekundzie);
  * wysiąść i przesiąść się - to zwykła przesiadka na inny kurs z tego
    przystanku, z jej minutą zapasu;
  * wysiąść i pójść pieszo (albo po rower, albo do auta) - to zwykłe przejście
    z tego przystanku.

Dzięki temu planer dostaje słupek i sekundę jak przy każdym innym
wyszukiwaniu (patrz planner.plan_flow_stages), a cały tryb sprowadza się do
ROZPOZNANIA KURSU - który to właściwie pojazd - i do opisania wyniku tak, żeby
było widać, gdzie z niego wysiąść. Jedyne, co planer musi o tym kursie
wiedzieć, to że na przystanek startowy się nim PRZYJEŻDŻA: każdy inny pojazd
jest stamtąd przesiadką (patrz planner._board_buffer).

Rozpoznanie idzie po trzech rzeczach, bo dokładnie tyle widzi pasażer
w pojeździe: numer linii, kierunek z czoła pojazdu i nazwa następnego
przystanku (zapowiedź albo tablica). Z tego wychodzi jeden konkretny kurs
rozkładu: ten, który z tego słupka rusza najbliżej godziny pytania.

Pasażer jest w pojeździe TERAZ - więc gdy rozpoznany kurs jest według
rozkładu przy przystanku wyraźnie wcześniej albo później, pojazd jedzie po
prostu nie o swojej porze, a liczenie od rozkładu przesunęłoby całą mapę
o tę różnicę (zgłoszenie #231). Wtedy kurs jedzie dalej od teraz, z tymi
samymi odstępami między przystankami, a wszystko inne zostaje przy
rozkładzie (tryb względny, patrz gtfs.with_shifted_trip).
"""

from bisect import bisect_left, bisect_right
import re

import gtfs
import timetables
import vehicles

# Jak daleko w przód i wstecz szukamy kursu. Pasażer siedzi w pojeździe, więc
# następny przystanek jest o minuty, nie o godziny - ale linia nocna potrafi
# mieć godzinny takt i wtedy "najbliższy kurs" wypada naprawdę daleko. Okno
# jest tylko sufitem pomyłki (zła linia, zły przystanek), nie miarą
# czegokolwiek.
SEARCH_WINDOW_SEC = 3 * 3600

# Pętla końcowa nie ma odjazdów (patrz gtfs.stop_departures), więc kurs, który
# na wskazanym przystanku KOŃCZY bieg, trzeba znaleźć po przyjeździe. Robimy to
# przeglądając połączenia z okna [pytanie - tyle, pytanie + okno]: połączenie
# przyjeżdżające o T wyjechało najwyżej tyle wcześniej.
LONGEST_HOP_SEC = 40 * 60

# Rozjazd z rozkładem, o którym nie ma co mówić - w obie strony tak samo
# (zgłoszenie #231). Do 3 minut kurs uchodzi w komunikacji miejskiej za
# punktualny, a pojazd, w którym się siedzi, i tak jest przy następnym
# przystanku za chwilę albo przed chwilą według rozkładu - liczymy więc
# z rozkładu. Większy rozjazd włącza tryb względny (patrz find_ride). Próg
# da się zmienić w ⚙ (sekcja „Jestem w pojeździe"); to jest jego domyślna
# wartość.
OFF_SCHEDULE_SLACK_SEC = 3 * 60


def _hhmm(sec):
    """Sekundy na osi doby -> 'GG:MM' (ten sam zapis, co planner._fmt_time:
    kurs po północy ma w rozkładzie 25:10, a na zegarze 01:10)."""
    return f"{(sec // 3600) % 24:02d}:{(sec % 3600) // 60:02d}"


def _line_of(day, trip):
    """('146', 'bus') dla kursu - ten sam podział etykiety, co w plannerze
    (_line_parts) i w rozkładach (timetables.MODE_OF_LABEL)."""
    label = day.trip_info[trip][0]
    kind, _, num = label.partition(" ")
    return (num or label), timetables.MODE_OF_LABEL.get(kind, "other")


def _digits(text):
    return "".join(c for c in text if c.isdigit())


def _matches(day, trip, num, mode, headsign):
    """Czy ten kurs jest tym, o którym mówi pasażer.

    Pociąg rozpoznajemy po samych cyfrach numeru (zgłoszenie #167): na
    bilecie i tablicy stoi „64402", a w rozkładzie „KD 64402" - przewoźnik
    nic tu nie rozstrzyga, nie trafia nawet do porównania. Numer bywa
    w ciągu doby wspólny dla dwóch przewoźników (IC 1130 i WKD 1130), a wtedy
    kurs rozstrzyga kierunek - front bez niego niczego nie wysyła.

    Kierunek porównujemy luźno (bez wielkości liter i białych znaków) i tylko
    wtedy, gdy pytający go podał: napis z czoła pojazdu bywa skrócony, a i tak
    rozstrzyga głównie sam przystanek - słupek we Wrocławiu należy do jednej
    krawędzi, więc linia mija go tylko w jedną stronę.
    """
    trip_num, trip_mode = _line_of(day, trip)
    if mode and trip_mode != mode:
        return False
    if trip_mode == "train":
        if not _digits(num) or _digits(trip_num) != _digits(num):
            return False
    elif trip_num.casefold() != num.casefold():
        return False
    if headsign:
        return day.trip_info[trip][1].strip().casefold() == headsign.strip().casefold()
    return True


def _by_departure(day, num, mode, stop_id, lo, hi, headsign, latest=False):
    """Kurs rozpoznany po ODJEŹDZIE z podanego słupka w oknie [lo, hi] -
    zwykły przypadek. Pierwszy w oknie, a z `latest` ostatni.

    Indeks słupek -> odjazdy jest i tak w dniu (gtfs.stop_departures), więc
    pytanie kosztuje jedno przeszukanie binarne, a nie przemiatanie doby.
    """
    deps = gtfs.departures_between(day, [stop_id], lo, hi)
    for dep, trip, _ in (reversed(deps) if latest else deps):
        if _matches(day, trip, num, mode, headsign):
            return trip, dep, dep
    return None


def _by_arrival(day, num, mode, stop_id, lo, hi, headsign, latest=False):
    """Kurs, który na podanym słupku KOŃCZY bieg - nie ma z niego odjazdu, więc
    nie ma go w indeksie odjazdów i trzeba go znaleźć po przyjeździe w oknie
    [lo, hi]. Najwcześniejszy, a z `latest` najpóźniejszy.

    Osobna, wolniejsza ścieżka, bo dotyczy osobnego, rzadszego pytania
    ("jadę na pętlę, co dalej"). Przeglądamy okno połączeń, nie całą dobę:
    tablica jest posortowana po odjeździe, a przyjazd jest od niego późniejszy
    najwyżej o LONGEST_HOP_SEC.
    """
    best = None
    start = bisect_left(day.dep_times, lo - LONGEST_HOP_SEC)
    stop = bisect_right(day.dep_times, hi)
    for _dep_t, arr_t, _from_s, to_s, trip in day.conns[start:stop]:
        if to_s != stop_id or not lo <= arr_t <= hi:
            continue
        if best is not None and (arr_t <= best[1] if latest else arr_t >= best[1]):
            continue
        if _matches(day, trip, num, mode, headsign):
            best = (trip, arr_t, arr_t)
    return best


def find_ride(day, num, mode, stop_id, from_sec, headsign=None,
              slack_sec=OFF_SCHEDULE_SLACK_SEC):
    """Którym kursem jedzie pasażer - {"error"} albo opis startu z pokładu.

    `stop_id` to NASTĘPNY przystanek pojazdu (słupek, nie miejsce): stamtąd
    zaczyna się cała dalsza podróż, bez względu na to, czy pasażer w pojeździe
    zostanie, czy z niego wysiądzie.

    Godziną startu jest ODJAZD kursu z tego słupka, a nie przyjazd na niego.
    To ta sama sekunda dla obu dostępnych wtedy decyzji: pojazd rusza dalej
    albo pasażer zostaje na przystanku - i dopiero od niej cokolwiek się
    liczy. Postoju to zresztą w tych danych prawie nie dotyczy: we wrocławskim
    GTFS przyjazd różni się od odjazdu w 1636 z 1,16 mln wierszy stop_times.

    Kursem jest ten NAJBLIŻSZY godziny pytania - w przód albo wstecz
    (zgłoszenie #231). Kurs, który według rozkładu minął przystanek pięć minut
    temu, a następny jest za pół godziny, to najpewniej spóźniony pojazd,
    w którym pasażer siedzi.

    Gdy jego rozkładowa godzina przy przystanku odjeżdża od godziny pytania
    o więcej niż `slack_sec`, wchodzi TRYB WZGLĘDNY: pasażer jest w nim teraz,
    więc kurs jedzie od teraz, przesunięty o `late_sec` (ujemne - jedzie przed
    rozkładem). Plan dostaje wtedy dzień z tym jednym kursem przesuniętym
    (gtfs.with_shifted_trip), a front mówi o tym żółtym komunikatem - bo
    rozjazd tej wielkości to także częsta pomyłka w linii, kierunku albo
    przystanku. Spóźnienia na żywo ten wybór nie zna; zgaduje je z tego, że
    pasażer w tym pojeździe siedzi.
    """
    num = " ".join((num or "").split())
    if not num:
        return {"error": "Podaj numer linii, którą jedziesz."}
    if stop_id not in day.stop_names:
        return {"error": "Nie znam takiego przystanku — wybierz go z listy."}

    hi = from_sec + SEARCH_WINDOW_SEC
    ahead = (_by_departure(day, num, mode, stop_id, from_sec, hi, headsign)
             or _by_arrival(day, num, mode, stop_id, from_sec, hi, headsign))
    lo = from_sec - SEARCH_WINDOW_SEC
    behind = (_by_departure(day, num, mode, stop_id, lo, from_sec - 1, headsign, True)
              or _by_arrival(day, num, mode, stop_id, lo, from_sec - 1, headsign, True))
    past = behind is not None and (ahead is None
                                   or from_sec - behind[1] < ahead[1] - from_sec)
    found = behind if past else ahead
    if found is None:
        nazwa = day.stop_names[stop_id]
        return {"error": f"Linia {num} nie przejeżdża już dziś przez przystanek "
                         f"„{nazwa}” — sprawdź numer, kierunek i przystanek."}

    trip, at_sec, dep_sec = found
    trip_num, trip_mode = _line_of(day, trip)
    late_sec = from_sec - at_sec if abs(from_sec - at_sec) > slack_sec else 0
    return {
        "trip": trip,
        "stop": stop_id,
        "stop_name": day.stop_names[stop_id],
        "num": trip_num,
        "mode": trip_mode,
        "line": day.trip_info[trip][0],
        "headsign": day.trip_info[trip][1],
        # Sekunda na osi doby - stąd rusza całe wyszukiwanie. W trybie
        # względnym już przesunięta: pojazd jest przy przystanku teraz.
        "sec": dep_sec + late_sec,
        "at": _hhmm(at_sec + late_sec),
        # Tryb względny (zgłoszenie #231): o ile pojazd jedzie po rozkładzie
        # (ujemne - przed nim), 0 gdy liczymy wprost z rozkładu. Rozkładowa
        # godzina przy przystanku idzie obok, bo to ją pasażer może sprawdzić
        # na tablicy i po niej poznać pomyłkę w linii albo przystanku.
        "late_sec": late_sec,
        "at_sched": _hhmm(at_sec),
    }


def _seated(journey, ride):
    legs = journey.get("legs") or []
    first = legs[0] if legs else None
    return (first is not None and first.get("kind") == "ride"
            and first.get("dep_sec") == ride["sec"]
            and first.get("line") == ride["line"]
            and first.get("from") == ride["stop_name"])


def count_exit(journeys, ride):
    """Wysiadka z pojazdu, w którym się siedzi, to przesiadka jak każda inna:
    karta ma mówić "jedna przesiadka", gdy trzeba wysiąść z 146 i wsiąść do
    7, choć etapów jazdy jest na niej tylko jeden. Wołane na każdej liście
    propozycji PRZED ich scaleniem, bo z tej liczby liczy się też kolejność
    (patrz planner._journey_key)."""
    for journey in journeys:
        if not _seated(journey, ride):
            journey["transfers"] += 1
    return journeys


def mark_journeys(journeys, ride):
    """Dopisuje do gotowych propozycji to, czego pasażer w pojeździe naprawdę
    potrzebuje: GDZIE WYSIĄŚĆ i za ile to przystanków.

    Każda propozycja zaczyna się na tym samym słupku (patrz nagłówek modułu),
    więc są dokładnie dwa przypadki i oba trzeba nazwać:

      * pierwszy etap jedzie NASZYM kursem - siedzimy dalej i wysiadamy tam,
        gdzie ten etap się kończy, `stops` przystanków dalej;
      * cokolwiek innego (inna linia, przejście, rower) - wysiadamy na
        NAJBLIŻSZYM przystanku, czyli `stops` = 0.

    "Nasz kurs" rozpoznajemy po tym, że pierwszy przejazd rusza z naszego
    słupka, naszą linią, dokładnie o naszej sekundzie - ta sama linia nie
    odjeżdża z tego samego przystanku dwa razy w tej samej chwili, więc to
    jest ten sam pojazd. Porównanie po trip_id byłoby ściślejsze, ale etapy
    listy powstają z kawałków mapy, a te niosą godziny jednego kursu, nie jego
    identyfikator (patrz planner._segment_ride_leg).
    """
    for journey in journeys:
        legs = journey.get("legs") or []
        first = legs[0] if legs else None
        if _seated(journey, ride):
            first["onboard"] = True
            journey["onboard"] = {
                "stop": first["to"],
                "stops": first["stops_count"],
                "time": first["to_time"],
                # Czy po wysiadce jedzie się dalej czymkolwiek, czy to już cel.
                "transfer": len(legs) > 1,
            }
        else:
            journey["onboard"] = {
                "stop": ride["stop_name"],
                "stops": 0,
                "time": ride["at"],
                "transfer": True,
            }
    return journeys


# Ile pociągów najwyżej w podpowiedziach numeru (patrz trains).
TRAIN_SUGGESTIONS = 8


def trains(day, query, limit=TRAIN_SUGGESTIONS):
    """Pociągi dnia, których numer zaczyna się od wpisanych cyfr - podpowiedzi
    w polu „linia" (zgłoszenie #167). Wszystkie pociągi doby, nie tylko te
    przez Wrocław: siedzący w pociągu może jechać skądkolwiek.

    Z serwera, nie w stronie jak lista linii: pociągów jest ok. 7 tys.
    dziennie, a lista zależy od daty - pół megabajta, z którego pasażer
    potrzebuje jednej pozycji.
    """
    wanted = _digits(query or "")
    if len(wanted) < 2:
        return []
    found = {}
    for trip, (label, headsign) in day.trip_info.items():
        if not label.startswith("Pociąg "):
            continue
        number = _digits(label)
        if number.startswith(wanted):
            found.setdefault((number, label, headsign), None)
    out = [{"num": number, "label": label.partition(" ")[2], "headsign": headsign}
           for number, label, headsign in sorted(found, key=lambda k: (len(k[0]), k))]
    return out[:limit]


def _train_directions(num, day):
    """Kierunki pociągu dla wyboru „jestem w pojeździe" - ten sam kształt, co
    directions dla linii. Kierunek jest zwykle jeden (stacja docelowa), a
    stacje biorą się z jego przebiegu w dniu (pkp.augment_day) - tylko te,
    które umiemy postawić na mapie, bo tylko z nich da się wystartować."""
    wanted = _digits(num or "")
    if not wanted:
        return {"error": "Podaj numer pociągu."}
    grouped = {}
    for trip, stops in day.pkp_trip_stops.items():
        label, headsign = day.trip_info.get(trip, ("", ""))
        if _digits(label) != wanted:
            continue
        entry = grouped.setdefault(headsign.strip().casefold(), {
            "headsign": headsign, "trips": 0, "stops": [], "label": label})
        entry["trips"] += 1
        if len(stops) > len(entry["stops"]):
            entry["stops"] = [{"id": s, "name": day.stop_names[s]} for s, _, _ in stops]
    if not grouped:
        return {"error": f"Pociąg {wanted} nie jedzie tego dnia."}
    out = []
    for entry in sorted(grouped.values(), key=lambda d: (-d["trips"], d["headsign"])):
        out.append({"headsign": entry["headsign"],
                    "from": entry["stops"][0]["name"], "to": entry["stops"][-1]["name"],
                    "trips": entry["trips"], "stops": entry["stops"]})
    label = next(iter(grouped.values()))["label"]
    return {"num": wanted, "mode": "train", "label": label, "directions": out}


def directions(num, day, mode=None):
    """Kierunki linii pod wybór "jestem w pojeździe": co pisze na czole
    pojazdu i jakie przystanki ma jeszcze przed sobą.

    Grupujemy po NAPISIE NA CZOLE, a nie po ciągu przystanków jak
    timetables.line_timetable: pasażer w pojeździe widzi kierunek, nie wariant
    rozkładu, i nie ma jak odróżnić "KRZYKI" od "KRZYKI, ale przez zajezdnię".
    Wybór między wariantami tego samego kierunku i tak rozstrzyga się sam -
    o tym, którym kursem jedzie pytający, decyduje potem przystanek i godzina
    (patrz find_ride).

    Lista przystanków kierunku idzie z tego wariantu, który ma NAJWIĘCEJ
    kursów; krótsze są w praktyce jego początkiem albo końcem, więc pasażer
    kursu skróconego i tak znajdzie na niej swój przystanek. `trips` sumuje
    wszystkie warianty kierunku - to liczba kursów jadących tam dzisiaj, a nie
    liczba kursów jednego wariantu.
    """
    if mode == "train":
        # Brak bazy to ten sam komunikat, co przy podpowiedziach pociągów
        # (/api/onboard/trains) - bez treści wyjątku, bo ta idzie do klienta.
        try:
            loaded = gtfs.load_day(day)
        except FileNotFoundError:
            return {"error": "Nie udało się wczytać danych rozkładu."}
        data = _train_directions(num, loaded)
        return data if "error" in data else {**data, "date": day.isoformat()}

    data = timetables.line_timetable(num, day, mode, geometry=False)
    if "error" in data:
        return data

    grouped = {}
    for variant in data["variants"]:
        key = variant["headsign"].strip().casefold()
        entry = grouped.get(key)
        if entry is None or variant["trips"] > entry["trips"]:
            grouped[key] = {
                "headsign": variant["headsign"],
                "from": variant["from"],
                "to": variant["to"],
                "trips": variant["trips"] + (entry["trips"] if entry else 0),
                "stops": variant["stops"],
            }
        else:
            entry["trips"] += variant["trips"]

    out = sorted(grouped.values(), key=lambda d: (-d["trips"], d["headsign"]))
    return {"num": data["num"], "mode": data["mode"], "label": data["label"],
            "date": data["date"], "directions": out,
            **({"note": data["note"]} if data.get("note") else {})}


# ------------------------------------ wyszukiwanie pojazdu jednym polem (#477)

# Kurs, który zaraz ruszy z przystanku (np. stoi na pętli) albo właśnie jedzie
# między przystankami - tyle w przód łapiemy z rozkładu.
UPCOMING_WINDOW_SEC = 5 * 60
# Zasięg dla pustego pola (z lokalizacją) i dla nazwy przystanku w zapytaniu.
NEARBY_RADIUS_M = 1200
NEAR_STOP_M = 1500
# Do jakiej odległości od pozycji rozkładowej wiążemy pojazd na żywo z kursem.
LIVE_MATCH_MAX_M = 1500
# Przewaga kursu potwierdzonego na żywo nad samym rozkładem (w metrach rankingu).
LIVE_BONUS_M = 350
# Poniżej ilu trafnych (bliskich) wyników dokładamy opcje fikcyjne.
FICTIONAL_THRESHOLD = 2
FICTIONAL_NEAR_M = 1000
SEARCH_LIMIT = 12

_TRAIN_TOKEN = re.compile(r"^([a-z]{0,4})(\d{2,})$", re.IGNORECASE)
_QUERY_WORD = re.compile(r"[\w.]+")


def _edit_distance_le(a, b, max_dist):
    """Odległość Damerau-Levenshteina obcięta do max_dist (True gdy <= max_dist)."""
    la, lb = len(a), len(b)
    if abs(la - lb) > max_dist:
        return False
    prev2 = None
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        curr = [i] + [0] * lb
        ca = a[i - 1]
        row_min = i
        for j in range(1, lb + 1):
            cb = b[j - 1]
            cost = 0 if ca == cb else 1
            val = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                val = min(val, prev2[j - 2] + cost)
            curr[j] = val
            if val < row_min:
                row_min = val
        if row_min > max_dist:
            return False
        prev2, prev = prev, curr
    return prev[lb] <= max_dist


def _word_match_score(query_word, target_word):
    """Jak dobrze słowo z zapytania pasuje do słowa z nazwy (0 = brak)."""
    if not query_word or not target_word:
        return 0.0
    if query_word == target_word:
        return 1.0
    if target_word.startswith(query_word):
        return 0.9
    if len(query_word) >= 3 and query_word in target_word:
        return 0.75
    if len(query_word) >= 4:
        max_d = 1 if len(query_word) < 7 else 2
        if _edit_distance_le(query_word, target_word, max_d):
            return 0.65
        if len(target_word) > len(query_word):
            prefix = target_word[:len(query_word) + 1]
            if _edit_distance_le(query_word, prefix, 1):
                return 0.6
    return 0.0


def _tokens_match_text(tokens, text_words):
    """Dla każdego tokenu zwraca najlepszy wynik dopasowania do słów tekstu."""
    if not tokens or not text_words:
        return []
    return [max((_word_match_score(tok, w) for w in text_words), default=0.0)
            for tok in tokens]


def _trip_stop_ids(day, trip):
    """Lista stop_id kursu w kolejności przejazdu."""
    conns = gtfs.trip_conns(day, trip)
    if not conns:
        return []
    stops = [day.conns[conns[0]][2]]
    for idx in conns:
        stops.append(day.conns[idx][3])
    return stops


def _heading_after(day, stops, stop_id):
    """Kierunek (stopnie, jak strzałka warstwy pojazdów) od `stop_id` do
    następnego przystanku na liście `stops`; None na końcu listy."""
    if stop_id not in stops:
        return None
    i = stops.index(stop_id)
    if i + 1 >= len(stops):
        return None
    here, ahead = day.stop_coords.get(stop_id), day.stop_coords.get(stops[i + 1])
    if not here or not ahead:
        return None
    return round(vehicles._bearing(here, ahead))


def _course_heading(day, trip, num, mode, headsign, stop_id):
    """Strzałka pojazdu z rozkładu i opcji fikcyjnej: w stronę następnego
    przystanku kursu za `stop_id`. Bez znanego kursu - pierwszy kurs linii
    w tym kierunku, który przez ten przystanek przejeżdża dalej."""
    if trip is not None:
        return _heading_after(day, _trip_stop_ids(day, trip), stop_id)
    key = (_digits(num) if mode == "train" else num.casefold(), mode)
    wanted = headsign.strip().casefold()
    for t in _day_index(day)["trips_by_line"].get(key, ()):
        if day.trip_info[t][1].strip().casefold() != wanted:
            continue
        heading = _heading_after(day, _trip_stop_ids(day, t), stop_id)
        if heading is not None:
            return heading
    return None


def _map_spot(day, c):
    """Gdzie i w którą stronę wynik stoi na mapie (#477): pojazd na żywo
    w swojej pozycji ze swoją strzałką, pozostałe przy przystanku z listy,
    ze strzałką w stronę następnego przystanku."""
    if c["live"]:
        lat, lon = c["lat"], c["lon"]
    else:
        lat, lon = day.stop_coords.get(c["stop"], (None, None))
    heading = c.get("heading")
    if heading is None:
        heading = _course_heading(day, c.get("trip"), c["num"], c["mode"], c["headsign"], c["stop"])
    return {"lat": lat, "lon": lon, "heading": heading}


def _active_trips(day, now_sec, trains=True):
    """Kursy z rozkładu jadące teraz (w trasie albo ruszające za chwilę)."""
    lo = bisect_left(day.dep_times, now_sec - LONGEST_HOP_SEC)
    hi = bisect_right(day.dep_times, now_sec + UPCOMING_WINDOW_SEC)
    active = {}  # trip -> (priority, eta_sec, stop_id, pos)
    for dep_t, arr_t, from_s, to_s, trip in day.conns[lo:hi]:
        num, mode = _line_of(day, trip)
        if mode == "train" and not trains:
            continue
        if dep_t <= now_sec <= arr_t:
            p1 = day.stop_coords.get(from_s)
            p2 = day.stop_coords.get(to_s)
            if p1 and p2:
                span = arr_t - dep_t
                f = (now_sec - dep_t) / span if span > 0 else 0.0
                pos = (p1[0] + (p2[0] - p1[0]) * f, p1[1] + (p2[1] - p1[1]) * f)
            else:
                pos = p2 or p1
            active[trip] = (0, arr_t - now_sec, to_s, pos)
        elif now_sec < dep_t <= now_sec + UPCOMING_WINDOW_SEC:
            prev = active.get(trip)
            eta = dep_t - now_sec
            if prev is None or (prev[0] == 1 and eta < prev[1]):
                active[trip] = (1, eta, from_s, day.stop_coords.get(from_s))

    out = []
    for trip, (_prio, eta_sec, stop_id, pos) in active.items():
        if stop_id not in day.stop_names:
            continue
        num, mode = _line_of(day, trip)
        out.append({
            "trip": trip,
            "num": num,
            "mode": mode,
            "headsign": day.trip_info[trip][1],
            "stop": stop_id,
            "stop_name": day.stop_names[stop_id],
            "lat": pos[0] if pos else None,
            "lon": pos[1] if pos else None,
            "eta_sec": eta_sec,
            "heading": None,
            "live": False,
            "fictional": False,
        })
    return out


_index_cache = {"key": None, "data": None}


def _day_index(day):
    """Lekki indeks linii, kursów linii i kluczy przystanków dla `day`.

    Budowany raz na egzemplarz `day`, żeby nie przemiatać 42 tys. kursów
    i 1,1 mln połączeń przy każdej wpisanej literze."""
    key = (id(day), len(day.trip_info), len(day.stops_by_alias_key), len(day.conns))
    if _index_cache["key"] == key and _index_cache["data"] is not None:
        return _index_cache["data"]
    mpk = {}
    train_set = {}
    trips_by_line = {}
    for trip in day.trip_info:
        num, mode = _line_of(day, trip)
        if mode == "train":
            d = _digits(num)
            if d:
                train_set.setdefault(d, set()).add(num)
                trips_by_line.setdefault((d, "train"), []).append(trip)
        else:
            cf = num.casefold()
            mpk.setdefault(cf, (num, mode))
            trips_by_line.setdefault((cf, mode), []).append(trip)
    alias_entries = [
        (ak, tuple(ak.split()), stop_ids)
        for ak, stop_ids in day.stops_by_alias_key.items()
    ]
    data = {
        "mpk": mpk,
        "train_set": train_set,
        "trips_by_line": trips_by_line,
        "alias_entries": alias_entries,
        "stop_words": {w for _ak, words, _ids in alias_entries for w in words},
        "dirs": {},
    }
    _index_cache["key"] = key
    _index_cache["data"] = data
    return data


def _line_direction_stops(day, num, mode):
    """Kierunki linii z dnia (bez SQLite): [(headsign, set(stop_id), trips), ...],
    posortowane malejąco po liczbie kursów (jak w onboard.directions).

    Korzysta z gtfs.trip_conns zamiast przemiatać całą tablicę day.conns."""
    idx = _day_index(day)
    cache_key = (_digits(num) if mode == "train" else num.casefold(), mode)
    cached = idx["dirs"].get(cache_key)
    if cached is not None:
        return cached

    dirs = {}  # key -> [headsign, set(stop_id), set(trip_id)]
    if mode == "train":
        wanted_digits = cache_key[0]
        for trip, stops in getattr(day, "pkp_trip_stops", {}).items():
            t_num, t_mode = _line_of(day, trip)
            if t_mode != "train" or _digits(t_num) != wanted_digits:
                continue
            headsign = day.trip_info[trip][1]
            key = headsign.strip().casefold()
            entry = dirs.setdefault(key, [headsign, set(), set()])
            entry[2].add(trip)
            for s, _, _ in stops:
                if s in day.stop_names:
                    entry[1].add(s)
        if dirs:
            out = sorted(
                ((hs, sids, len(tids)) for hs, sids, tids in dirs.values()),
                key=lambda d: (-d[2], d[0]),
            )
            idx["dirs"][cache_key] = out
            return out

    matching_trips = idx["trips_by_line"].get(cache_key, ())
    if not matching_trips and mode is None:
        cf = num.casefold()
        matching_trips = [t for (k, _m), ts in idx["trips_by_line"].items() if k == cf for t in ts]
    for trip in matching_trips:
        conns = gtfs.trip_conns(day, trip)
        if not conns:
            continue
        headsign = day.trip_info[trip][1]
        key = headsign.strip().casefold()
        entry = dirs.setdefault(key, [headsign, set(), set()])
        entry[2].add(trip)
        first_s = day.conns[conns[0]][2]
        if first_s in day.stop_names:
            entry[1].add(first_s)
        for ci in conns:
            to_s = day.conns[ci][3]
            if to_s in day.stop_names:
                entry[1].add(to_s)
    out = sorted(
        ((hs, sids, len(tids)) for hs, sids, tids in dirs.values()),
        key=lambda d: (-d[2], d[0]),
    )
    idx["dirs"][cache_key] = out
    return out


def _nearest_stop_in(day, stop_ids, point):
    """(stop_id, dist_m) najbliższego słupka ze zbioru względem `point`."""
    best = None
    for s in stop_ids:
        coord = day.stop_coords.get(s)
        if not coord:
            continue
        d = gtfs._haversine_m(point[0], point[1], coord[0], coord[1])
        if best is None or d < best[1]:
            best = (s, d)
    return best


def _merge_live(day, candidates, live_vehicles):
    """Łączy kursy rozkładowe z pojazdami na żywo.

    Kurs potwierdzony przez pojazd na żywo dostaje live=True oraz położenie
    (i następny przystanek, gdy znany) z danych na żywo. Pojazd na żywo ze
    znanym kierunkiem, który nie pasuje do żadnego aktywnego kursu (np. duże
    opóźnienie), dochodzi jako osobny kandydat.
    """
    if not live_vehicles:
        return candidates
    by_line = {}
    for c in candidates:
        by_line.setdefault((c["num"].upper(), c["mode"]), []).append(c)
    matched_trips = set()
    extra = []

    for v in live_vehicles:
        if v.get("stale"):
            continue
        v_line = (v.get("line") or "").strip().upper()
        v_kind = v.get("kind")
        v_lat, v_lon = v.get("lat"), v.get("lon")
        if not v_line or not v_kind or v_lat is None or v_lon is None:
            continue
        v_to = (v.get("to") or "").strip()
        v_next = (v.get("next") or "").strip()

        best_c = None
        best_d = LIVE_MATCH_MAX_M
        for c in by_line.get((v_line, v_kind), ()):
            if c["trip"] in matched_trips:
                continue
            if v_to and c["headsign"].strip().casefold() != v_to.casefold():
                continue
            if c["lat"] is None:
                continue
            d = gtfs._haversine_m(v_lat, v_lon, c["lat"], c["lon"])
            if d <= best_d:
                best_d = d
                best_c = c

        if best_c is not None:
            matched_trips.add(best_c["trip"])
            best_c["live"] = True
            best_c["lat"], best_c["lon"] = v_lat, v_lon
            best_c["heading"] = v.get("heading")
            stops = _trip_stop_ids(day, best_c["trip"])
            if stops:
                chosen = None
                if v_next:
                    v_next_cf = v_next.casefold()
                    named = [s for s in stops if day.stop_names.get(s, "").casefold() == v_next_cf]
                    if named:
                        near = _nearest_stop_in(day, named, (v_lat, v_lon))
                        chosen = near[0] if near else named[0]
                if chosen is None:
                    cur_coord = day.stop_coords.get(best_c["stop"])
                    if not cur_coord or gtfs._haversine_m(v_lat, v_lon, *cur_coord) > 250:
                        near = _nearest_stop_in(day, stops, (v_lat, v_lon))
                        if near:
                            chosen = near[0]
                if chosen is not None and chosen in day.stop_names:
                    best_c["stop"] = chosen
                    best_c["stop_name"] = day.stop_names[chosen]
        elif v_to:
            dirs = _line_direction_stops(day, v_line, v_kind)
            v_to_cf = v_to.casefold()
            stop_ids = set()
            canonical_headsign = v_to
            for hs, sids, _cnt in dirs:
                if hs.strip().casefold() == v_to_cf:
                    stop_ids |= sids
                    canonical_headsign = hs
            if stop_ids:
                chosen = None
                if v_next:
                    v_next_cf = v_next.casefold()
                    named = [s for s in stop_ids if day.stop_names.get(s, "").casefold() == v_next_cf]
                    if named:
                        near = _nearest_stop_in(day, named, (v_lat, v_lon))
                        chosen = near[0] if near else named[0]
                if chosen is None:
                    near = _nearest_stop_in(day, stop_ids, (v_lat, v_lon))
                    if near:
                        chosen = near[0]
                if chosen is not None:
                    extra.append({
                        "trip": None,
                        "num": v_line,
                        "mode": v_kind,
                        "headsign": canonical_headsign,
                        "stop": chosen,
                        "stop_name": day.stop_names[chosen],
                        "lat": v_lat,
                        "lon": v_lon,
                        "eta_sec": 0,
                        "heading": v.get("heading"),
                        "live": True,
                        "fictional": False,
                    })

    return candidates + extra


def _day_lines(day, trains=True):
    """Zbiór linii dnia: (mpk_map, train_entries)."""
    idx = _day_index(day)
    return idx["mpk"], (idx["train_set"] if trains else {})


def _parse_query(day, query, trains=True):
    """Rozbija wpis pasażera na linię/pociąg (opcjonalnie) i słowa tekstu."""
    mpk, train_set = _day_lines(day, trains=trains)
    # Przecinki i inne znaki między słowami nie są częścią słów; kropki
    # zostają, bo _alias_key rozwija przez nie skróty („pl.”).
    raw_tokens = [t for t in _QUERY_WORD.findall(query or "") if t.strip(".")]
    line_token = None
    line_exact = False
    train_digits = None
    train_carrier = ""
    used = set()

    for i, tok in enumerate(raw_tokens):
        cf = tok.casefold().strip(".")
        if cf in mpk:
            line_token = mpk[cf][0]
            line_exact = True
            used.add(i)
            if trains and cf.isdigit() and any(d.startswith(cf) for d in train_set):
                train_digits = cf
            break
        m = _TRAIN_TOKEN.fullmatch(tok) if trains else None
        if m:
            carrier, digits = m.group(1), m.group(2)
            if any(d.startswith(digits) for d in train_set):
                train_digits = digits
                train_carrier = carrier.upper()
                used.add(i)
                if not train_carrier and i > 0 and i - 1 not in used:
                    prev = raw_tokens[i - 1]
                    if prev.isalpha() and len(prev) <= 4:
                        pu = prev.upper()
                        if any(any(lbl.upper().startswith(pu) for lbl in train_set[d])
                               for d in train_set if d.startswith(digits)):
                            train_carrier = pu
                            used.add(i - 1)
                break

    if line_token is None and train_digits is None:
        for i, tok in enumerate(raw_tokens):
            cf = tok.casefold().strip(".")
            if cf[0].isdigit() and any(k.startswith(cf) for k in mpk):
                line_token = tok
                line_exact = False
                used.add(i)
                break

    rest_raw = [tok for i, tok in enumerate(raw_tokens) if i not in used]
    # Para (znormalizowany token, oryginalny fragment) - żeby nierozpoznane słowa
    # pokazać pasażerowi tak, jak je wpisał.
    text_pairs = []
    for raw in rest_raw:
        for norm in gtfs._alias_key(raw).split():
            text_pairs.append((norm, raw))
    return {
        "line_token": line_token,
        "line_exact": line_exact,
        "train_digits": train_digits,
        "train_carrier": train_carrier,
        "text_pairs": text_pairs,
        "mpk": mpk,
        "train_set": train_set,
    }


def _fast_word_score(query_word, target_word):
    """Szybkie dopasowanie bez odległości edycyjnej (0 = brak)."""
    if query_word == target_word:
        return 1.0
    if target_word.startswith(query_word):
        return 0.9
    if len(query_word) >= 3 and query_word in target_word:
        return 0.75
    return 0.0


def _find_matching_stop_point(day, tokens, prefer=None):
    """Znajduje najlepszy przystanek w `day` pasujący do `tokens` (po _alias_key
    i z tolerancją literówek). Zwraca ((lat, lon), score, display_name) albo
    (None, 0.0, None).

    Przy równym dopasowaniu wygrywa przystanek ze zbioru `prefer` (słupki
    wpisanej linii): „16 most” to raczej most, przez który jedzie 16-tka."""
    if not tokens:
        return None, 0.0, None
    joined = " ".join(tokens)
    exact_ids = day.stops_by_alias_key.get(joined)
    if exact_ids:
        coords = [day.stop_coords[s] for s in exact_ids if s in day.stop_coords]
        if coords:
            lat = sum(c[0] for c in coords) / len(coords)
            lon = sum(c[1] for c in coords) / len(coords)
            name = day.alias_display_name.get(joined) or day.stop_names.get(exact_ids[0])
            return (lat, lon), 1.0, name

    entries = _day_index(day)["alias_entries"]
    n_tok = len(tokens)

    # Przebieg 1 (szybki, bez literówek): dokładne / prefiks / podciąg.
    best_score = 0.0
    best_rank = (0.0, False)
    best_key = None
    best_ids = None
    for alias_key, words, stop_ids in entries:
        total = 0.0
        for tok in tokens:
            s = max((_fast_word_score(tok, w) for w in words), default=0.0)
            if s <= 0.0:
                total = 0.0
                break
            total += s
        if total <= 0.0:
            continue
        score = total / n_tok + (0.05 if len(words) == n_tok else 0.0)
        rank = (score, bool(prefer) and any(sid in prefer for sid in stop_ids))
        if rank > best_rank:
            best_rank = rank
            best_score = score
            best_key = alias_key
            best_ids = stop_ids

    # Przebieg 2 (literówki): tylko gdy przebieg szybki nie znalazł pewnego trafienia.
    if best_score < 0.75 and any(len(t) >= 4 for t in tokens):
        for alias_key, words, stop_ids in entries:
            total = 0.0
            for tok in tokens:
                s = max((_word_match_score(tok, w) for w in words), default=0.0)
                if s <= 0.0:
                    total = 0.0
                    break
                total += s
            if total <= 0.0:
                continue
            score = total / n_tok + (0.05 if len(words) == n_tok else 0.0)
            rank = (score, bool(prefer) and any(sid in prefer for sid in stop_ids))
            if rank > best_rank:
                best_rank = rank
                best_score = score
                best_key = alias_key
                best_ids = stop_ids

    if not best_ids:
        return None, 0.0, None
    coords = [day.stop_coords[s] for s in best_ids if s in day.stop_coords]
    if not coords:
        return None, 0.0, None
    lat = sum(c[0] for c in coords) / len(coords)
    lon = sum(c[1] for c in coords) / len(coords)
    name = day.alias_display_name.get(best_key) or day.stop_names.get(best_ids[0])
    return (lat, lon), best_score, name


def _candidate_line_score(c, parsed):
    """Jak dobrze kandydat pasuje do wpisanej linii/pociągu (0 = odrzucony)."""
    line_token = parsed["line_token"]
    train_digits = parsed["train_digits"]
    if line_token is None and train_digits is None:
        return 1.0
    if c["mode"] == "train":
        if not train_digits:
            return 0.0
        carrier = parsed["train_carrier"]
        if carrier and not c["num"].upper().startswith(carrier):
            return 0.0
        d = _digits(c["num"])
        if d == train_digits:
            return 2.0
        if d.startswith(train_digits):
            return 1.5
        return 0.0
    if line_token is None:
        return 0.0
    c_cf = c["num"].casefold()
    t_cf = line_token.casefold()
    if c_cf == t_cf:
        return 2.0
    if not parsed["line_exact"] and c_cf.startswith(t_cf):
        return 1.2
    return 0.0


def _line_dirs(day, parsed):
    """Kierunki wpisanej linii i pociągów: [(num, mode, headsign, stop_ids, trips)].

    None, gdy wpis nie wskazuje konkretnej linii ani pociągu; wtedy słowa
    kierunku porównuje się z kierunkami jadących teraz kursów."""
    if not (parsed["line_exact"] or parsed["train_digits"]):
        return None
    out = []
    if parsed["line_exact"]:
        num, mode = parsed["mpk"][parsed["line_token"].casefold()]
        out += [(num, mode, hs, sids, cnt) for hs, sids, cnt in _line_direction_stops(day, num, mode)]
    if parsed["train_digits"]:
        digits = parsed["train_digits"]
        carrier = parsed["train_carrier"]
        labels = []
        for d, lbls in sorted(parsed["train_set"].items(), key=lambda kv: (len(kv[0]), kv[0])):
            if not d.startswith(digits):
                continue
            labels += [lbl for lbl in sorted(lbls) if not carrier or lbl.upper().startswith(carrier)]
        for lbl in labels[:4]:
            out += [(lbl, "train", hs, sids, cnt) for hs, sids, cnt in _line_direction_stops(day, lbl, "train")]
    return out


def _read_query(day, query, candidates, trains=True):
    """Jeden odczyt wpisu (#477): linia, słowa kierunku, słowa przystanku
    (z punktem na mapie) i słowa nierozpoznane.

    Z tego jednego odczytu korzystają lista kursów, opcje fikcyjne i linijka
    „co rozpoznało”, więc linijka mówi dokładnie to, czego użyła lista.
    Kolejność: najpierw linia, potem słowa pasujące do kierunku, z reszty
    przystanek. Słowo pasujące do kierunku co najmniej tak dobrze jak do
    nazwy przystanku jest kierunkiem."""
    parsed = _parse_query(day, query, trains=trains)
    pairs = parsed["text_pairs"]
    norms = [norm for norm, _raw in pairs]
    dirs = _line_dirs(day, parsed)
    if dirs is not None:
        vocab = [d[2] for d in dirs]
    else:
        vocab = [c["headsign"] for c in candidates if _candidate_line_score(c, parsed) > 0]

    # Słowo, które do nazwy przystanku pasuje lepiej niż do kierunku
    # („osobowicka” wobec kierunku OSOBOWICE), nie jest kierunkiem.
    stop_words = _day_index(day)["stop_words"]
    stop_fit = [max((_fast_word_score(n, w) for w in stop_words), default=0.0) for n in norms]

    totals = {}
    best = None  # (suma, kierunek, indeksy słów)
    if norms:
        for hs in vocab:
            key = hs.strip().casefold()
            if key in totals:
                continue
            scores = [s if s >= fit else 0.0 for s, fit in
                      zip(_tokens_match_text(norms, gtfs._alias_key(hs).split()), stop_fit)]
            totals[key] = sum(scores)
            if totals[key] > 0 and (best is None or totals[key] > best[0]):
                best = (totals[key], hs, [i for i, s in enumerate(scores) if s > 0])
    headsign = None
    dir_keys = None
    used = set()
    if best is not None:
        headsign = best[1]
        dir_keys = {k for k, t in totals.items() if t > 0 and t >= best[0] - 0.15}
        used.update(best[2])

    prefer = {s for d in dirs for s in d[3]} if dirs else None
    rest = [i for i in range(len(pairs)) if i not in used]
    stop_point = stop_name = None
    stop_idx = []
    if rest:
        point, _score, name = _find_matching_stop_point(day, [norms[i] for i in rest], prefer)
        if point is not None:
            stop_point, stop_name, stop_idx = point, name, rest
        else:
            # Nie wszystkie słowa należą do jednej nazwy: przystanek z tych,
            # które do jakiejś pasują, reszta zostaje nierozpoznana.
            found = {}
            for i in rest:
                p, sc, nm = _find_matching_stop_point(day, [norms[i]], prefer)
                if p is not None:
                    found[i] = (sc, p, nm)
            if len(found) > 1:
                p, _sc, nm = _find_matching_stop_point(day, [norms[i] for i in found], prefer)
                if p is not None:
                    stop_point, stop_name, stop_idx = p, nm, list(found)
            if stop_point is None and found:
                i = max(found, key=lambda k: found[k][0])
                _sc, stop_point, stop_name = found[i]
                stop_idx = [i]
    used.update(stop_idx)

    unknown = []
    for i, (_norm, raw) in enumerate(pairs):
        if i not in used and raw not in unknown:
            unknown.append(raw)

    return {
        **parsed,
        "dirs": dirs,
        "headsign": headsign,
        "dir_keys": dir_keys,
        "stop_point": stop_point,
        "stop_name": stop_name,
        "unknown": unknown,
    }


def _build_fictional_options(day, reading, ref_point, existing_keys):
    """Opcje fikcyjne (punkt 8): wpisana linia w odczytanym kierunku (bez
    kierunku: w jej głównych kierunkach) przy jej przystanku najbliższym
    `ref_point` - wpisanemu przystankowi albo lokalizacji pasażera."""
    dirs = reading["dirs"] or []
    if reading["dir_keys"] is not None:
        dirs = [d for d in dirs if d[2].strip().casefold() in reading["dir_keys"]]
    else:
        # Pociąg bez odczytanego kierunku tylko przy samym numerze: obok
        # przystanku czy innych słów pociąg o pasującym początku numeru
        # jest przypadkiem, nie tym, czego pasażer szuka.
        max_cnt = max((d[4] for d in dirs if d[1] != "train"), default=0)
        dirs = [d for d in dirs
                if (d[1] == "train" and not reading["text_pairs"])
                or (d[1] != "train" and d[4] >= max_cnt * 0.15)]

    out = []
    for num, mode, hs, sids, _cnt in dirs:
        if ref_point is not None:
            near = _nearest_stop_in(day, sids, ref_point)
            if not near:
                continue
            stop_id, dist_m = near
        elif mode == "train":
            stop_id = None
            for trip, stops in getattr(day, "pkp_trip_stops", {}).items():
                tn, tm = _line_of(day, trip)
                if tm == "train" and _digits(tn) == _digits(num) and stops:
                    stop_id = stops[0][0]
                    break
            if stop_id is None and sids:
                stop_id = next(iter(sids))
            if stop_id is None or stop_id not in day.stop_names:
                continue
            dist_m = None
        else:
            continue
        key = (num.casefold(), mode, hs.strip().casefold(), stop_id)
        if key in existing_keys:
            continue
        existing_keys.add(key)
        out.append({
            "num": num,
            "mode": mode,
            "headsign": hs,
            "stop": stop_id,
            "stop_name": day.stop_names[stop_id],
            "live": False,
            "fictional": True,
            "distance_m": round(dist_m) if dist_m is not None else None,
            **_map_spot(day, {"live": False, "num": num, "mode": mode,
                              "headsign": hs, "stop": stop_id}),
        })
    return out


def _parsed_line(query, reading, near_me):
    """Linijka „co rozpoznało” (#477 pkt 3) prosto z odczytu wpisu."""
    if not query:
        return None
    if reading["line_token"]:
        line, line_kind = reading["line_token"], "line"
    elif reading["train_digits"]:
        line = f"{reading['train_carrier']} {reading['train_digits']}".strip()
        line_kind = "train"
    else:
        line, line_kind = None, None
    return {
        "line": line,
        "line_kind": line_kind,
        "headsign": reading["headsign"],
        "stop": reading["stop_name"],
        "unknown": reading["unknown"],
        "near_me": near_me,
    }


def _search_vehicles(day, query="", now_sec=0, lat=None, lon=None,
                     live_vehicles=None, trains=True, limit=SEARCH_LIMIT):
    query = (query or "").strip()
    user_point = (lat, lon) if lat is not None and lon is not None else None

    if not query and user_point is None:
        return [], None

    candidates = _active_trips(day, now_sec, trains=trains)
    candidates = _merge_live(day, candidates, live_vehicles)

    reading = _read_query(day, query, candidates, trains=trains)
    stop_point = reading["stop_point"]
    if query and not (reading["line_token"] or reading["train_digits"]
                      or reading["headsign"] or stop_point):
        return [], _parsed_line(query, reading, False)

    # Wpisany przystanek wygrywa z lokalizacją: według niego układa się
    # lista i przy nim stają opcje fikcyjne.
    ref_point = stop_point or user_point

    scored = []
    for c in candidates:
        line_score = _candidate_line_score(c, reading)
        if line_score <= 0:
            continue
        if reading["dir_keys"] is not None and c["headsign"].strip().casefold() not in reading["dir_keys"]:
            continue

        c_point = (c["lat"], c["lon"]) if c["lat"] is not None else None
        dist_m = (gtfs._haversine_m(c_point[0], c_point[1], ref_point[0], ref_point[1])
                  if ref_point is not None and c_point is not None else None)
        if stop_point is not None and (dist_m is None or dist_m > NEAR_STOP_M):
            continue

        if not query and (dist_m is None or dist_m > NEARBY_RADIUS_M):
            continue

        eff_dist = ((dist_m - (LIVE_BONUS_M if c["live"] else 0))
                    if dist_m is not None else (0 if c["live"] else 1))
        rank_key = (
            -round(line_score, 2),
            eff_dist,
            0 if c["live"] else 1,
            c["eta_sec"],
            c["num"],
        )
        scored.append((rank_key, dist_m, c))

    scored.sort(key=lambda item: item[0])

    results = []
    seen = set()
    for _rk, dist_m, c in scored:
        key = (c["num"].casefold(), c["mode"], c["headsign"].strip().casefold(), c["stop"])
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "num": c["num"],
            "mode": c["mode"],
            "headsign": c["headsign"],
            "stop": c["stop"],
            "stop_name": c["stop_name"],
            "live": c["live"],
            "fictional": False,
            "distance_m": round(dist_m) if dist_m is not None else None,
            **_map_spot(day, c),
        })
        if len(results) >= limit:
            break

    if reading["dirs"]:
        if ref_point is not None:
            relevant = sum(1 for r in results
                           if r["distance_m"] is not None and r["distance_m"] <= FICTIONAL_NEAR_M)
        else:
            relevant = len(results)
        if relevant < FICTIONAL_THRESHOLD:
            results.extend(_build_fictional_options(day, reading, ref_point, seen))

    # Lokalizacja pasażera działa tylko wtedy, gdy wpis nie ma przystanku:
    # wtedy według niej ułożona jest lista i postawione opcje fikcyjne.
    near_me = user_point is not None and stop_point is None and bool(results)
    return results, _parsed_line(query, reading, near_me)


def search_vehicles(day, query="", now_sec=0, lat=None, lon=None,
                    live_vehicles=None, trains=True, limit=SEARCH_LIMIT):
    """Wyszukiwanie pojazdu, w którym siedzi pasażer (#477)."""
    results, _meta = _search_vehicles(
        day, query=query, now_sec=now_sec, lat=lat, lon=lon,
        live_vehicles=live_vehicles, trains=trains, limit=limit,
    )
    return results


def search_vehicles_meta(day, query="", now_sec=0, lat=None, lon=None,
                         live_vehicles=None, trains=True, limit=SEARCH_LIMIT):
    """Jak search_vehicles, ale zwraca też słownik `parsed` pod linijkę
    „co rozpoznało” (#477 pkt 3)."""
    results, meta = _search_vehicles(
        day, query=query, now_sec=now_sec, lat=lat, lon=lon,
        live_vehicles=live_vehicles, trains=trains, limit=limit,
    )
    return {"vehicles": results, "parsed": meta}
