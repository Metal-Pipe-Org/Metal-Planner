"""Zgłaszanie uwag z aplikacji bez konta na GitHubie (zgłoszenie #513).

Formularz w „O aplikacji” wysyła tekst i podstawowe dane techniczne na serwer,
który zakłada zgłoszenie w repozytorium przez API GitHuba (etykietę `external`
nadaje automat z .github/workflows/issue-triage.yml, bo konto bota jest spoza zespołu).

Limit zgłoszeń z jednego adresu IP żyje wyłącznie w pamięci procesu (tak jak
stan kodów w devcode.py; gunicorn.conf.py trzyma jednego workera). Adres IP
służy wyłącznie do ochrony przed zalewem i nigdy nie trafia do zgłoszenia.
"""

from datetime import datetime
import json
import math
import threading
import time
import urllib.request

import config
import gtfs

GITHUB_ISSUES_URL = "https://api.github.com/repos/Metal-Pipe-Org/Metal-Planner/issues"
HTTP_TIMEOUT_SEC = 10
USER_AGENT = "Metal-Planner/0.1 (+https://metal.sze.one)"

MAX_TEXT_LEN = 5000
TITLE_TEXT_MAX = 60
MAX_META_VALUE_LEN = 500
MAX_SETTINGS_ITEMS = 50
MAX_JOURNEYS = 200
MAX_LEGS_PER_JOURNEY = 20
MAX_MAP_SEGMENTS = 300
MAX_MAP_NODES = 150
MAX_MAP_WALKS = 100
MAX_MAP_BIKES = 50
MAX_MAP_CARS = 50
# Treść do 5000 znaków (w UTF-8 do 4 bajtów na znak), pełne dane wyszukiwania,
# zawartość mapy oraz lista pokazanych propozycji połączeń.
MAX_REQUEST_BYTES = 256 * 1024
# Limit długości treści zgłoszenia w API GitHuba.
MAX_BODY_LEN = 65536

RATE_LIMIT_MAX = 5
RATE_LIMIT_WINDOW_SEC = 60 * 60

_MODE_LABELS = {
    "bus": "Autobus",
    "tram": "Tramwaj",
    "train": "Pociąg",
    "cable": "Kolej linowa",
}

_MODE_LABELS_LOWER = {k: v.lower() for k, v in _MODE_LABELS.items()}

_lock = threading.Lock()
_hits = {}  # ip -> [monotonic timestamps]


class InvalidFeedback(Exception):
    """Treść zgłoszenia odrzucona; komunikat jest dla pasażera."""


class RateLimitExceeded(Exception):
    """Przekroczony limit zgłoszeń z jednego adresu IP."""


def available():
    return bool(config.feedback_github_token())


def _clean_line(value, limit=MAX_META_VALUE_LEN):
    if not isinstance(value, str):
        return ""
    # Jedna linia + ucieczka nawiasów kątowych: nic z przeglądarki nie złamie
    # listy markdown ani nie zamknie przedwcześnie bloku <details>.
    cleaned = " ".join(value.split()).replace("<", "&lt;").replace(">", "&gt;")
    if len(cleaned) > limit:
        return cleaned[:limit].rstrip() + "…"
    return cleaned


def _clean_float(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def _clean_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return int(round(value))
    return None


def _yes_no(value):
    return "tak" if value else "nie"


def _plural_transfers(count):
    if count == 0:
        return "bez przesiadek"
    if count == 1:
        return "1 przesiadka"
    if 2 <= count % 10 <= 4 and not (12 <= count % 100 <= 14):
        return f"{count} przesiadki"
    return f"{count} przesiadek"


def gtfs_package_info():
    """Zakres dat i czas aktualizacji bieżącej paczki GTFS z data/gtfs.sqlite."""
    first = gtfs.first_service_date()
    last = gtfs.last_service_date()
    if not first and not last:
        return ""
    if first and last:
        span = f"{first.isoformat()} – {last.isoformat()}"
    else:
        span = (first or last).isoformat()
    try:
        mtime = datetime.fromtimestamp(gtfs.DB_PATH.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        return f"{span} (zaktualizowano {mtime})"
    except OSError:
        return span


def build_title(text):
    """Tytuł zgłoszenia: `User Feedback: ` + początek pierwszej niepustej linii."""
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    first_line = " ".join(first_line.split())
    if len(first_line) > TITLE_TEXT_MAX:
        first_line = first_line[:TITLE_TEXT_MAX].rstrip() + "…"
    return f"User Feedback: {first_line}"


def _format_changed_settings(changed):
    if not isinstance(changed, dict) or not changed:
        return "brak"
    items = []
    for key, val in list(changed.items())[:MAX_SETTINGS_ITEMS]:
        k = _clean_line(str(key), 80)
        if not k:
            continue
        if isinstance(val, bool):
            v = "tak" if val else "nie"
        else:
            v = _clean_line(str(val), 80)
        items.append(f"`{k}={v}`")
    return ", ".join(items) if items else "brak"


def _format_place(place):
    if isinstance(place, str):
        return _clean_line(place, 160)
    if isinstance(place, dict):
        lat = _clean_float(place.get("lat"))
        lon = _clean_float(place.get("lon"))
        if lat is None or lon is None:
            return ""
        if place.get("gps"):
            return f"{lat:.3f}, {lon:.3f} (przybliżona pozycja z ◎)"
        return f"punkt na mapie ({lat:.5f}, {lon:.5f})"
    return ""


def _format_time(search):
    date_s = _clean_line(search.get("date"), 20)
    time_s = _clean_line(search.get("time"), 20)
    when = " ".join(p for p in (date_s, time_s) if p)
    if not when:
        return ""
    mode = "przyjazd na" if search.get("arrive_by") else "odjazd"
    source = "wybrane ręcznie" if search.get("time_mode") == "manual" else "teraz"
    return f"{when} ({mode}, {source})"


def _format_onboard(onboard):
    if not isinstance(onboard, dict):
        return ""
    parts = []
    line = _clean_line(onboard.get("line"), 40)
    mode_raw = onboard.get("mode")
    mode = _MODE_LABELS_LOWER.get(mode_raw, _clean_line(mode_raw, 30)) if isinstance(mode_raw, str) else ""
    if line:
        parts.append(f"linia {line} ({mode})" if mode else f"linia {line}")
    headsign = _clean_line(onboard.get("headsign"), 120)
    if headsign:
        parts.append(f"kierunek {headsign}")
    stop_name = _clean_line(onboard.get("stop_name"), 120)
    matched_at = _clean_line(onboard.get("matched_at"), 20)
    if stop_name:
        if matched_at:
            parts.append(f"przystanek {stop_name} (rozpoznany kurs: {matched_at})")
        else:
            parts.append(f"przystanek {stop_name}")
    elif matched_at:
        parts.append(f"rozpoznany kurs: {matched_at}")
    slack_min = _clean_int(onboard.get("slack_min"))
    if slack_min is not None:
        parts.append(f"zapas {slack_min} min")
    return ", ".join(parts) if parts else "aktywny (niepełny wybór)"


def _format_filters(filters):
    if not isinstance(filters, dict) or not filters:
        return ""
    parts = []
    if "bike_regular" in filters:
        parts.append(f"rowery zwykłe: {_yes_no(filters.get('bike_regular'))}")
    if "bike_electric" in filters:
        parts.append(f"rowery elektryczne: {_yes_no(filters.get('bike_electric'))}")
    if "traficar" in filters:
        traf = f"Traficar: {_yes_no(filters.get('traficar'))}"
        if "car_vans" in filters:
            traf += f" (dostawczaki: {_yes_no(filters.get('car_vans'))})"
        parts.append(traf)
    if "trains" in filters:
        parts.append(f"pociągi: {_yes_no(filters.get('trains'))}")
    if "routes" in filters:
        parts.append(f"propozycje tras: {_yes_no(filters.get('routes'))}")
    if "arrive_by" in filters:
        parts.append(f"przyjazd na: {_yes_no(filters.get('arrive_by'))}")
    if "walking" in filters:
        parts.append(f"chodzenie pieszo: {_yes_no(filters.get('walking'))}")
    return ", ".join(parts)


def _format_view(view):
    if not isinstance(view, dict):
        return ""
    screen = view.get("screen")
    if screen == "search":
        return "wyszukiwanie"
    if screen == "journey_detail":
        idx = _clean_int(view.get("journey_index"))
        summary = _clean_line(view.get("journey_summary"), 160)
        label = f"szczegóły propozycji #{idx}" if idx else "szczegóły propozycji"
        return f"{label} ({summary})" if summary else label
    if screen == "timetable":
        tt = view.get("timetable")
        if not isinstance(tt, dict):
            return "rozkład jazdy"
        tt_kind = tt.get("kind")
        if tt_kind == "line":
            line = _clean_line(tt.get("line"), 40)
            mode_raw = tt.get("mode")
            mode = _MODE_LABELS_LOWER.get(mode_raw, _clean_line(mode_raw, 30)) if isinstance(mode_raw, str) else ""
            variant = _clean_line(tt.get("variant"), 120)
            head = f"rozkład linii {line}" if line else "rozkład linii"
            if mode:
                head += f" ({mode})"
            if variant:
                head += f", kierunek {variant}"
            return head
        if tt_kind == "stop":
            stop = _clean_line(tt.get("stop"), 120)
            head = f"rozkład przystanku {stop}" if stop else "rozkład przystanku"
            extra = []
            point = _clean_line(tt.get("point"), 120)
            if point:
                extra.append(f"słupek: {point}")
            board_mode = tt.get("board_mode")
            if board_mode == "full":
                extra.append("tryb: pełny rozkład")
            elif board_mode == "time":
                extra.append("tryb: podana godzina")
            lines = tt.get("lines")
            if isinstance(lines, list) and lines:
                cleaned_lines = [_clean_line(str(n), 20) for n in lines[:30]]
                cleaned_lines = [n for n in cleaned_lines if n]
                if cleaned_lines:
                    extra.append("wybrane linie: " + ", ".join(cleaned_lines))
            open_dep = _clean_line(tt.get("open_departure"), 160)
            if open_dep:
                extra.append(f"rozwinięty kurs: {open_dep}")
            return f"{head} ({'; '.join(extra)})" if extra else head
        query = _clean_line(tt.get("query"), 120)
        return f"rozkład jazdy (wpisano: {query})" if query else "rozkład jazdy (brak wyboru)"
    return ""


def _format_stop_time(time_str, delay):
    t = _clean_line(time_str, 20)
    d = _clean_int(delay)
    if d is not None:
        delay_txt = f"+{d} min" if d > 0 else "o czasie"
        return f"{t}, {delay_txt}" if t else delay_txt
    return t


def _format_leg(leg):
    if not isinstance(leg, dict):
        return ""
    kind = leg.get("kind")
    mins = _clean_int(leg.get("minutes"))
    frm = _clean_line(leg.get("from"), 120)
    to = _clean_line(leg.get("to"), 120)

    if kind == "walk":
        note = _clean_line(leg.get("note"), 160)
        metres = _clean_int(leg.get("metres"))
        if note:
            desc = f"Pieszo: {note}"
        elif leg.get("to_car"):
            place = f" ({to}" + (f", {metres} m)" if metres else ")") if to else (f" ({metres} m)" if metres else "")
            desc = f"Pieszo: dojście do auta{place}"
        elif frm and to:
            if frm == to:
                desc = f"Pieszo: przejście na inne stanowisko ({frm})"
            else:
                desc = f"Pieszo: {frm} → {to}"
        elif to:
            desc = f"Pieszo: dojście do {to}"
        else:
            desc = "Pieszo"
        return f"{desc}, ok. {mins} min" if mins is not None else desc

    if kind == "bike":
        ft = _clean_line(leg.get("from_time"), 20)
        tt = _clean_line(leg.get("to_time"), 20)
        left = f"{frm} ({ft})" if ft else frm
        right = f"{to} ({tt})" if tt else to
        route = f"{left} → {right}" if (left or right) else ""
        tail = f", {mins} min" if mins is not None else ""
        return f"Rower WRM: {route}{tail}" if route else f"Rower WRM{tail}"

    if kind == "drive":
        model = _clean_line(leg.get("model"), 80)
        ft = _clean_line(leg.get("from_time"), 20)
        tt = _clean_line(leg.get("to_time"), 20)
        left = f"{frm} ({ft})" if ft else frm
        right = f"{to} ({tt})" if tt else to
        head = f"Traficar ({model})" if model else "Traficar"
        route = f": {left} → {right}" if (left or right) else ""
        tail = f", ok. {mins} min" if mins is not None else ""
        return f"{head}{route}{tail}"

    # Zwykły przejazd (autobus, tramwaj, pociąg, kolej linowa).
    mode_raw = leg.get("mode")
    mode = _MODE_LABELS.get(mode_raw, _clean_line(mode_raw, 30) if isinstance(mode_raw, str) else "") or "Linia"
    line = _clean_line(leg.get("line"), 40)
    headsign = _clean_line(leg.get("headsign"), 120)
    ft = _format_stop_time(leg.get("from_time"), leg.get("dep_delay"))
    tt = _format_stop_time(leg.get("to_time"), leg.get("arr_delay"))

    head = f"{mode} **{line}**" if line else mode
    if headsign:
        head += f" (kier. {headsign})"
    if leg.get("onboard"):
        head += " [obecny pojazd]"

    left = f"{frm} ({ft})" if (frm and ft) else (frm or ft)
    right = f"{to} ({tt})" if (to and tt) else (to or tt)
    route = f": {left} → {right}" if (left or right) else ""
    tail = f", {mins} min" if mins is not None else ""
    return f"{head}{route}{tail}"


def _format_journey(index, journey):
    if not isinstance(journey, dict):
        return ""
    dep = _clean_line(journey.get("departure"), 20)
    arr = _clean_line(journey.get("arrival"), 20)
    dur = _clean_int(journey.get("duration_min"))
    transfers = _clean_int(journey.get("transfers"))

    meta_parts = []
    if dur is not None:
        meta_parts.append(f"ok. {dur} min" if journey.get("traficar") else f"{dur} min")
    if transfers is not None:
        meta_parts.append(_plural_transfers(transfers))
    meta_str = f" ({', '.join(meta_parts)})" if meta_parts else ""
    sel_str = " *(rozwinięta)*" if journey.get("selected") else ""
    clock = f"**{dep} – {arr}**" if (dep or arr) else "**połączenie**"

    lines = [f"{index}. {clock}{meta_str}{sel_str}"]
    raw_legs = journey.get("legs")
    if isinstance(raw_legs, list):
        for leg in raw_legs[:MAX_LEGS_PER_JOURNEY]:
            formatted = _format_leg(leg)
            if formatted:
                lines.append(f"   - {formatted}")
    return "\n".join(lines)


def _fmt_mins(sec):
    mins = max(0, int(round(sec / 60)))
    if mins < 60:
        return f"{mins} min"
    h, m = divmod(mins, 60)
    return f"{h} h {m} min" if m else f"{h} h"


def _day_offset_label(offset):
    if offset == 1:
        return "jutro"
    if offset > 1:
        return f"za {offset} dni"
    if offset == -1:
        return "dzień wcześniej"
    if offset < -1:
        return f"{abs(offset)} dni wcześniej"
    return ""


def _format_headline(headline):
    """Czytelna linijka paska „Najszybciej…” (także bez listy propozycji)."""
    if not isinstance(headline, dict):
        return None
    starts = _clean_line(headline.get("starts"), 20)
    best_arr = _clean_line(headline.get("best_arrival"), 20)
    best_sec = _clean_int(headline.get("best_sec"))
    departure = _clean_line(headline.get("departure"), 20)
    arrive_by = _clean_line(headline.get("arrive_by"), 20)
    day_offset = _clean_int(headline.get("day_offset")) or 0
    map_from = _clean_line(headline.get("map_from"), 20)
    deadline = _clean_line(headline.get("deadline"), 20)

    if not starts and not best_arr and best_sec is None:
        return None

    label = f"Najpóźniej (na {arrive_by})" if arrive_by else "Najszybciej"
    parts = []
    if starts or best_arr:
        span = f"{starts} → {best_arr}" if (starts and best_arr) else (starts or best_arr)
        meta_bits = []
        if best_sec is not None:
            if not arrive_by and departure:
                meta_bits.append(f"{_fmt_mins(best_sec)} od {departure}")
            else:
                meta_bits.append(_fmt_mins(best_sec))
        day_lbl = _day_offset_label(day_offset)
        if day_lbl:
            meta_bits.append(day_lbl)
        if meta_bits:
            span += f" ({', '.join(meta_bits)})"
        parts.append(span)

    raw_legs = headline.get("legs")
    if isinstance(raw_legs, list) and raw_legs:
        leg_strs = []
        for leg in raw_legs[:MAX_LEGS_PER_JOURNEY]:
            if not isinstance(leg, dict):
                continue
            if leg.get("kind") == "walk":
                mins = _clean_int(leg.get("minutes"))
                leg_strs.append(f"pieszo {mins} min" if mins is not None else "pieszo")
            else:
                kind_raw = leg.get("kind")
                mode = _MODE_LABELS_LOWER.get(kind_raw, _clean_line(kind_raw, 30)) if isinstance(kind_raw, str) else ""
                num = _clean_line(leg.get("num"), 40)
                if mode and num:
                    leg_strs.append(f"{mode} {num}")
                elif num or mode:
                    leg_strs.append(num or mode)
        if leg_strs:
            parts.append("linie: " + " → ".join(leg_strs))

    if map_from and deadline:
        parts.append(f"zakres mapy: {map_from}–{deadline}")

    return (label, "; ".join(parts)) if parts else None


def _format_map_segment(seg):
    if not isinstance(seg, dict):
        return ""
    kind_raw = seg.get("kind")
    mode = _MODE_LABELS.get(kind_raw, _clean_line(kind_raw, 30) if isinstance(kind_raw, str) else "") or "Linia"
    num = _clean_line(seg.get("num"), 40)
    headsign = _clean_line(seg.get("headsign"), 120)
    frm = _clean_line(seg.get("from"), 120)
    to = _clean_line(seg.get("to"), 120)
    ft = _clean_line(seg.get("from_time"), 20)
    tt = _clean_line(seg.get("to_time"), 20)
    arrive = _clean_line(seg.get("arrive"), 20)

    head = f"{mode} **{num}**" if num else mode
    if headsign:
        head += f" (kier. {headsign})"
    left = f"{frm} ({ft})" if (frm and ft) else (frm or ft)
    right = f"{to} ({tt})" if (to and tt) else (to or tt)
    route = f": {left} → {right}" if (left or right) else ""
    tail = f", do celu {arrive}" if arrive else ""
    return f"- {head}{route}{tail}"


def _format_map_node(node):
    if not isinstance(node, dict):
        return ""
    name = _clean_line(node.get("name"), 120)
    if not name:
        return ""
    role_map = {"start": "start", "end": "cel", "transfer": "przesiadka"}
    role = role_map.get(node.get("role"), "")
    at = _clean_line(node.get("at"), 20)
    tag_bits = [b for b in (role, f"od {at}" if at else "") if b]
    header = f"**{name}**" + (f" ({', '.join(tag_bits)})" if tag_bits else "")

    def _fmt_node_line(entry, time_key, time_prefix):
        if not isinstance(entry, dict):
            return ""
        num = _clean_line(entry.get("num"), 40)
        headsign = _clean_line(entry.get("headsign"), 100)
        t = _clean_line(entry.get(time_key), 20)
        if not num:
            return ""
        s = f"{num} kier. {headsign}" if headsign else num
        if t:
            s += f" ({time_prefix} {t})"
        return s

    clauses = []
    board = node.get("board")
    if isinstance(board, list) and board:
        items = [_fmt_node_line(x, "depart_by", "do") for x in board[:30]]
        items = [x for x in items if x]
        if items:
            clauses.append("wsiadanie w " + ", ".join(items))
    arrive = node.get("arrive")
    if isinstance(arrive, list) and arrive:
        items = [_fmt_node_line(x, "at", "o") for x in arrive[:30]]
        items = [x for x in items if x]
        if items:
            clauses.append("przyjazd " + ", ".join(items))
    return f"- {header}: {'; '.join(clauses)}" if clauses else f"- {header}"


def _format_map_walk(walk):
    if not isinstance(walk, dict):
        return ""
    frm = _clean_line(walk.get("from"), 120)
    to = _clean_line(walk.get("to"), 120)
    if not frm or not to:
        return ""
    mins = _clean_int(walk.get("minutes"))
    metres = _clean_int(walk.get("metres"))
    bits = []
    if mins is not None:
        bits.append(f"ok. {mins} min")
    if metres is not None:
        bits.append(f"{metres} m")
    suffix = f" ({', '.join(bits)})" if bits else ""
    return f"- {frm} → {to}{suffix}"


def _format_map_bike(bike):
    if not isinstance(bike, dict):
        return ""
    name = _clean_line(bike.get("name"), 120)
    if not name:
        return ""
    frm = _clean_line(bike.get("from"), 120)
    at = _clean_line(bike.get("at"), 20)
    count = _clean_int(bike.get("bikes"))
    electric = _clean_int(bike.get("electric"))
    bits = []
    if frm:
        bits.append(f"dojście z {frm}")
    if at:
        bits.append(at)
    if count is not None:
        info = f"{count} szt."
        if electric:
            info += f" (w tym {electric} elektr.)"
        bits.append(info)
    head = name + (f" ({', '.join(bits)})" if bits else "")
    rides = bike.get("rides")
    ride_strs = []
    if isinstance(rides, list):
        for r in rides[:15]:
            if not isinstance(r, dict):
                continue
            to = _clean_line(r.get("to"), 120)
            if not to:
                continue
            mins = _clean_int(r.get("minutes"))
            rat = _clean_line(r.get("at"), 20)
            rbits = [b for b in (f"{mins} min" if mins is not None else "", rat) if b]
            ride_strs.append(f"{to} ({', '.join(rbits)})" if rbits else to)
    return f"- {head} → " + ", ".join(ride_strs) if ride_strs else f"- {head}"


def _format_map_car(car):
    if not isinstance(car, dict):
        return ""
    model = _clean_line(car.get("model"), 80)
    plate = _clean_line(car.get("plate"), 30)
    frm = _clean_line(car.get("from"), 120)
    at = _clean_line(car.get("at"), 20)
    arrival = _clean_line(car.get("arrival"), 20)
    drive_min = _clean_int(car.get("drive_min"))
    to_dest_m = _clean_int(car.get("to_dest_m"))

    name = f"{model} ({plate})" if (model and plate) else (model or plate or "Auto")
    parts = [name]
    if frm:
        parts.append(f"przy {frm}" + (f" ({at})" if at else ""))
    elif at:
        parts.append(f"o {at}")
    if arrival:
        parts.append(f"w celu ok. {arrival}")
    extra = []
    if drive_min is not None:
        extra.append(f"ok. {drive_min} min jazdy")
    if to_dest_m is not None:
        extra.append(f"{to_dest_m} m do celu")
    if extra:
        parts.append(", ".join(extra))
    return "- " + " · ".join(parts)


def _format_map_block(map_data, budget):
    if not isinstance(map_data, dict) or not map_data:
        return ""

    sections = []

    raw_segs = map_data.get("segments")
    if isinstance(raw_segs, list) and raw_segs:
        lines = [_format_map_segment(s) for s in raw_segs[:MAX_MAP_SEGMENTS]]
        lines = [x for x in lines if x]
        if lines:
            sections.append(("**Linie na mapie:**", lines))

    raw_nodes = map_data.get("nodes")
    if isinstance(raw_nodes, list) and raw_nodes:
        lines = [_format_map_node(n) for n in raw_nodes[:MAX_MAP_NODES]]
        lines = [x for x in lines if x]
        if lines:
            sections.append(("**Przesiadki i węzły:**", lines))

    raw_walks = map_data.get("walks")
    if isinstance(raw_walks, list) and raw_walks:
        lines = [_format_map_walk(w) for w in raw_walks[:MAX_MAP_WALKS]]
        lines = [x for x in lines if x]
        if lines:
            sections.append(("**Przejścia piesze:**", lines))

    raw_bikes = map_data.get("bikes")
    if isinstance(raw_bikes, list) and raw_bikes:
        lines = [_format_map_bike(b) for b in raw_bikes[:MAX_MAP_BIKES]]
        lines = [x for x in lines if x]
        if lines:
            sections.append(("**Rowery WRM na mapie:**", lines))

    raw_cars = map_data.get("cars")
    if isinstance(raw_cars, list) and raw_cars:
        lines = [_format_map_car(c) for c in raw_cars[:MAX_MAP_CARS]]
        lines = [x for x in lines if x]
        if map_data.get("cars_dest_in_zone") is False:
            lines.append("- Uwaga: cel poza strefą Traficara")
        if lines:
            sections.append(("**Auta Traficara na mapie:**", lines))

    scheme_extra = map_data.get("scheme_extra")
    if isinstance(scheme_extra, dict):
        extra_lines = []
        for e in (scheme_extra.get("edges") or [])[:MAX_MAP_SEGMENTS]:
            if not isinstance(e, dict):
                continue
            frm = _clean_line(e.get("from"), 120)
            to = _clean_line(e.get("to"), 120)
            num = _clean_line(e.get("num"), 40)
            kind_raw = e.get("kind")
            mode = _MODE_LABELS.get(kind_raw, _clean_line(kind_raw, 30) if isinstance(kind_raw, str) else "") or "Linia"
            if frm and to and num:
                extra_lines.append(f"- {mode} **{num}**: {frm} → {to}")
        bare = [_clean_line(b, 120) for b in (scheme_extra.get("bare_nodes") or [])[:50] if isinstance(b, str)]
        bare = [b for b in bare if b]
        if bare:
            extra_lines.append("- Końce linii bez kropki przesiadki: " + ", ".join(bare))
        for bp in (scheme_extra.get("bikes") or [])[:MAX_MAP_BIKES]:
            if not isinstance(bp, dict):
                continue
            frm = _clean_line(bp.get("from"), 120)
            to = _clean_line(bp.get("to"), 120)
            mins = _clean_int(bp.get("minutes"))
            if frm and to:
                extra_lines.append(
                    f"- Rower na schemacie: {frm} → {to}" + (f" ({mins} min)" if mins is not None else "")
                )
        if extra_lines:
            sections.append(("**Dodatkowo na schemacie blokowym:**", extra_lines))

    if not sections:
        return ""

    prefix = "\n\n<details>\n<summary>Pokazany wynik na mapie</summary>\n\n"
    suffix = "\n\n</details>"
    trunc_note = "\n\n… (ucięto część zawartości mapy ze względu na limit długości zgłoszenia)"
    if len(prefix) + len(suffix) + len(trunc_note) > budget:
        return ""

    out_lines = []
    used = len(prefix) + len(suffix)
    truncated = False

    for heading, items in sections:
        if truncated:
            break
        lead = "\n\n" if out_lines else ""
        head_cost = len(lead) + len(heading)
        if used + head_cost + len(trunc_note) > budget:
            truncated = True
            break
        # Dodajemy nagłówek dopiero, gdy zmieści się przynajmniej jeden wiersz sekcji.
        first_item = items[0]
        if used + head_cost + 1 + len(first_item) + len(trunc_note) > budget:
            truncated = True
            break
        out_lines.append(lead + heading)
        used += head_cost
        for idx, item in enumerate(items):
            is_last_overall = (heading is sections[-1][0]) and (idx == len(items) - 1)
            reserve = 0 if is_last_overall else len(trunc_note)
            if used + 1 + len(item) + reserve > budget:
                truncated = True
                break
            out_lines.append("\n" + item)
            used += 1 + len(item)

    if not out_lines:
        return ""

    body = "".join(out_lines)
    if truncated:
        body += trunc_note
    return prefix + body + suffix


def _format_journeys_block(journeys, budget):
    if not isinstance(journeys, list) or not journeys:
        return ""
    valid = [j for j in journeys[:MAX_JOURNEYS] if isinstance(j, dict)]
    if not valid:
        return ""

    total = len(journeys)
    prefix = f"\n\n<details>\n<summary>Pokazane propozycje połączeń ({total})</summary>\n\n"
    suffix = "\n\n</details>"
    note_reserve = len(
        f"\n\n… (ucięto — pokazano {total} z {total} propozycji ze względu na limit długości zgłoszenia)"
    )

    if len(prefix) + len(suffix) + note_reserve > budget:
        return ""

    chunks = []
    used = len(prefix) + len(suffix)
    truncated = len(valid) < total

    for i, journey in enumerate(valid, 1):
        entry = _format_journey(i, journey)
        if not entry:
            continue
        sep = "\n" if chunks else ""
        reserve = note_reserve if (i < len(valid) or truncated) else 0
        if used + len(sep) + len(entry) + reserve > budget:
            truncated = True
            break
        chunks.append(entry)
        used += len(sep) + len(entry)

    if not chunks:
        skip_note = (
            f"… (pominięto wszystkie {total} propozycji "
            "ze względu na limit długości zgłoszenia)"
        )
        if len(prefix) + len(skip_note) + len(suffix) <= budget:
            return prefix + skip_note + suffix
        return ""

    body = "\n".join(chunks)
    if truncated:
        body += (
            f"\n\n… (ucięto — pokazano {len(chunks)} z {total} propozycji "
            "ze względu na limit długości zgłoszenia)"
        )
    return prefix + body + suffix


def build_body(text, meta):
    """Treść zgłoszenia: uwagi pasażera, zwinięte dane zgłoszenia, mapa i ew. propozycje."""
    meta = meta if isinstance(meta, dict) else {}
    version = _clean_line(meta.get("version"), 80) or "nieznana"
    device = _clean_line(meta.get("device"), 40) or "nieznane"
    user_agent = _clean_line(meta.get("user_agent"), MAX_META_VALUE_LEN) or "nieznana"
    screen = _clean_line(meta.get("screen"), 60) or "nieznany"
    url = _clean_line(meta.get("url"), MAX_META_VALUE_LEN)
    settings_str = _format_changed_settings(meta.get("changed_settings"))
    search = meta.get("search") if isinstance(meta.get("search"), dict) else None
    gtfs_pkg = _clean_line(meta.get("gtfs_package"), 120)

    details = [
        f"- **Wersja:** {version}",
        f"- **Urządzenie:** {device}",
        f"- **Przeglądarka:** {user_agent}",
        f"- **Ekran:** {screen}",
    ]
    if url:
        details.append(f"- **Adres:** {url}")
    if search is not None:
        view_str = _format_view(search.get("view"))
        if view_str:
            details.append(f"- **Widok:** {view_str}")
        if "onboard" in search and isinstance(search.get("onboard"), dict):
            details.append(f"- **Jestem w pojeździe:** {_format_onboard(search.get('onboard'))}")
        else:
            from_str = _format_place(search.get("from"))
            if from_str:
                details.append(f"- **Skąd:** {from_str}")
        to_str = _format_place(search.get("to"))
        if to_str:
            details.append(f"- **Dokąd:** {to_str}")
        time_str = _format_time(search)
        if time_str:
            details.append(f"- **Czas:** {time_str}")
        headline_pair = _format_headline(search.get("headline"))
        if headline_pair:
            details.append(f"- **{headline_pair[0]}:** {headline_pair[1]}")
        else:
            no_result = _clean_line(search.get("no_result"), 300)
            if no_result:
                details.append(f"- **Wynik:** {no_result}")
        filters_str = _format_filters(search.get("filters"))
        if filters_str:
            details.append(f"- **Filtry:** {filters_str}")
    if gtfs_pkg:
        details.append(f"- **Paczka GTFS:** {gtfs_pkg}")
    details.append(f"- **Zmienione ustawienia:** {settings_str}")

    details_block = (
        "\n\n<details>\n"
        "<summary>Dane zgłoszenia</summary>\n\n"
        + "\n".join(details)
        + "\n\n</details>"
    )
    text_clean = text.strip()
    if len(text_clean) + len(details_block) > MAX_BODY_LEN:
        allowed_text = max(0, MAX_BODY_LEN - len(details_block) - 1)
        text_clean = text_clean[:allowed_text].rstrip() + "…"
    base = text_clean + details_block

    # Budżet 65536 znaków dzielą mapa i propozycje: najpierw mieści się mapa,
    # a propozycje ucinają się przed mapą.
    map_block = _format_map_block(meta.get("map"), MAX_BODY_LEN - len(base))
    journeys_block = _format_journeys_block(
        meta.get("journeys"),
        MAX_BODY_LEN - len(base) - len(map_block),
    )
    return base + map_block + journeys_block


def _check_limit(client_ip):
    cutoff = time.monotonic() - RATE_LIMIT_WINDOW_SEC
    with _lock:
        recent = [t for t in _hits.get(client_ip, ()) if t > cutoff]
        _hits[client_ip] = recent
        if len(recent) >= RATE_LIMIT_MAX:
            raise RateLimitExceeded()


def _record_hit(client_ip):
    with _lock:
        _hits.setdefault(client_ip, []).append(time.monotonic())


def _post_issue(title, body):
    token = config.feedback_github_token()
    payload = json.dumps({
        "title": title,
        "body": body,
    }).encode("utf-8")
    request = urllib.request.Request(
        GITHUB_ISSUES_URL,
        data=payload,
        method="POST",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SEC) as response:
        data = json.loads(response.read().decode("utf-8"))
    return {"number": data["number"], "url": data["html_url"]}


def submit(text, meta, client_ip):
    """Waliduje treść, pilnuje limitu z IP i zakłada zgłoszenie na GitHubie.

    InvalidFeedback przy pustej albo za długiej treści; RateLimitExceeded po
    przekroczeniu limitu z jednego IP; OSError przy błędzie połączenia z GitHubem.
    Do limitu liczą się tylko założone zgłoszenia, żeby awaria GitHuba nie
    blokowała pasażerowi kolejnych prób.
    """
    if not isinstance(text, str) or not text.strip():
        raise InvalidFeedback("Wpisz treść zgłoszenia.")
    cleaned = text.strip()
    if len(cleaned) > MAX_TEXT_LEN:
        raise InvalidFeedback(f"Zgłoszenie jest za długie (maksymalnie {MAX_TEXT_LEN} znaków).")

    enriched = dict(meta) if isinstance(meta, dict) else {}
    include_search = (
        isinstance(enriched.get("search"), dict)
        or isinstance(enriched.get("map"), dict)
        or bool(enriched.get("url"))
    )
    if include_search and "gtfs_package" not in enriched:
        enriched["gtfs_package"] = gtfs_package_info()

    _check_limit(client_ip)
    created = _post_issue(build_title(cleaned), build_body(cleaned, enriched))
    _record_hit(client_ip)
    return created
