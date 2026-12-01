"""Zgłaszanie uwag bez konta na GitHubie — testy serwera (zgłoszenie #513).

Wywołania API GitHuba są podmienione atrapą — żaden test nie łączy się z siecią.
"""

from datetime import date
import io
import json

import pytest

import feedback
import gtfs


@pytest.fixture
def github(monkeypatch):
    monkeypatch.setenv("FEEDBACK_GITHUB_TOKEN", "ghp_test_token")
    monkeypatch.setattr(feedback, "_hits", {})
    wyslane = []

    def atrapa(title, body):
        wyslane.append({"title": title, "body": body})
        numer = 100 + len(wyslane)
        return {
            "number": numer,
            "url": f"https://github.com/Metal-Pipe-Org/Metal-Planner/issues/{numer}",
        }

    monkeypatch.setattr(feedback, "_post_issue", atrapa)
    return wyslane


@pytest.fixture
def klient():
    import app as aplikacja
    return aplikacja.app.test_client()


def test_poprawne_zgloszenie_wysyla_tytul_i_opis_w_details(klient, github):
    odp = klient.post("/api/feedback", json={
        "text": "Tramwaj 17 znika z mapy\nDruga linia opisu.",
        "version": "abc1234",
        "device": "telefon",
        "user_agent": "Mozilla/5.0 TestBrowser",
        "screen": "390×844",
        "url": "https://metal.sze.one/?from=Katedra&to=Wojszyce&time=8:00",
        "changed_settings": {"walk-time": True, "dot-size": 8},
    })

    assert odp.status_code == 201
    assert odp.get_json() == {
        "number": 101,
        "url": "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/101",
    }
    assert len(github) == 1
    issue = github[0]
    assert issue["title"] == "User Feedback: Tramwaj 17 znika z mapy"
    assert issue["body"].startswith("Tramwaj 17 znika z mapy\nDruga linia opisu.")
    assert "<details>\n<summary>Dane zgłoszenia</summary>" in issue["body"]
    assert "</details>" in issue["body"]
    assert "**Wersja:** abc1234" in issue["body"]
    assert "**Urządzenie:** telefon" in issue["body"]
    assert "**Przeglądarka:** Mozilla/5.0 TestBrowser" in issue["body"]
    assert "**Ekran:** 390×844" in issue["body"]
    assert "**Adres:** https://metal.sze.one/?from=Katedra&to=Wojszyce&time=8:00" in issue["body"]
    assert "`walk-time=tak`" in issue["body"]
    assert "`dot-size=8`" in issue["body"]


def test_dluga_pierwsza_linia_ucina_tytul_z_wielokropkiem(klient, github):
    dlugi = "A" * 80 + "\nDruga linia"
    odp = klient.post("/api/feedback", json={"text": dlugi})

    assert odp.status_code == 201
    tytul = github[0]["title"]
    assert tytul.startswith("User Feedback: ")
    assert tytul.endswith("…")
    assert len(tytul) == len("User Feedback: ") + feedback.TITLE_TEXT_MAX + 1


def test_odznaczony_checkbox_nie_wstawia_danych_wyszukiwania_ani_gtfs(klient, github, monkeypatch, tmp_path):
    # Nawet gdy serwer ma paczkę GTFS, przy odznaczonym ptaszku nie trafia ona do zgłoszenia.
    baza = tmp_path / "gtfs.sqlite"
    baza.write_bytes(b"")
    monkeypatch.setattr(gtfs, "DB_PATH", baza)
    monkeypatch.setattr(gtfs, "first_service_date", lambda: date(2026, 10, 18))
    monkeypatch.setattr(gtfs, "last_service_date", lambda: date(2026, 11, 8))

    odp = klient.post("/api/feedback", json={
        "text": "Nie działa przycisk szukaj",
        "version": "abc1234",
        "device": "komputer",
        "user_agent": "Mozilla/5.0",
        "screen": "1280×720",
        "changed_settings": {},
    })

    assert odp.status_code == 201
    body = github[0]["body"]
    for zakazane in (
        "**Adres:**", "**Skąd:**", "**Dokąd:**", "**Czas:**",
        "**Filtry:**", "**Widok:**", "**Paczka GTFS:**",
        "Pokazane propozycje połączeń", "from=",
    ):
        assert zakazane not in body
    assert "**Zmienione ustawienia:** brak" in body
    assert body.count("<details>") == 1


@pytest.mark.parametrize("time_mode,arrive_by,oczekiwane", [
    ("now", False, "2026-10-21 08:15 (odjazd, teraz)"),
    ("manual", False, "2026-10-21 08:15 (odjazd, wybrane ręcznie)"),
    ("manual", True, "2026-10-21 08:15 (przyjazd na, wybrane ręcznie)"),
])
def test_wyszukiwanie_zawsze_niesie_date_godzine_i_tryb_czasu(klient, github, time_mode, arrive_by, oczekiwane):
    url = "https://metal.sze.one/?from=Katedra&to=Wojszyce"
    odp = klient.post("/api/feedback", json={
        "text": "Sprawdzenie czasu",
        "url": url,
        "search": {
            "from": "Katedra",
            "to": "Wojszyce",
            "date": "2026-10-21",
            "time": "08:15",
            "time_mode": time_mode,
            "arrive_by": arrive_by,
        },
    })

    assert odp.status_code == 201
    body = github[0]["body"]
    # Link zostaje dokładnie taki, jaki przyszedł z przeglądarki.
    assert f"- **Adres:** {url}\n" in body
    assert f"- **Czas:** {oczekiwane}" in body


@pytest.mark.parametrize("lat,lon,oczekiwany_lat,oczekiwany_lon", [
    (51.1078852, 17.0385376, "51.108", "17.039"),
    (51.0691001, 17.0512499, "51.069", "17.051"),
])
def test_pozycja_z_gps_zawsze_zaokraglona_do_trzech_miejsc(klient, github, lat, lon, oczekiwany_lat, oczekiwany_lon):
    odp = klient.post("/api/feedback", json={
        "text": "Start z mojej lokalizacji",
        "url": "https://metal.sze.one/?from=gps&to=Wojszyce",
        "search": {
            "from": {"gps": True, "lat": lat, "lon": lon},
            "to": {"lat": 51.06912, "lon": 17.05123},
            "date": "2026-10-21",
            "time": "09:00",
            "time_mode": "now",
            "arrive_by": False,
        },
    })

    assert odp.status_code == 201
    body = github[0]["body"]
    assert f"**Skąd:** {oczekiwany_lat}, {oczekiwany_lon} (przybliżona pozycja z ◎)" in body
    assert f"{lat}" not in body
    assert f"{lon}" not in body
    assert "**Dokąd:** punkt na mapie (51.06912, 17.05123)" in body
    assert "**Adres:** https://metal.sze.one/?from=gps&to=Wojszyce" in body


def test_tryb_jestem_w_pojezdzie_filtry_gtfs_i_widok(klient, github, monkeypatch, tmp_path):
    baza = tmp_path / "gtfs.sqlite"
    baza.write_bytes(b"")
    monkeypatch.setattr(gtfs, "DB_PATH", baza)
    monkeypatch.setattr(gtfs, "first_service_date", lambda: date(2026, 10, 18))
    monkeypatch.setattr(gtfs, "last_service_date", lambda: date(2026, 11, 8))

    odp = klient.post("/api/feedback", json={
        "text": "Zła przesiadka z 145",
        "url": "https://metal.sze.one/",
        "search": {
            "onboard": {
                "line": "145",
                "mode": "bus",
                "headsign": "SĘPOLNO",
                "stop_name": "Sucha",
                "slack_min": 5,
                "matched_at": "14:22",
            },
            "to": "Katedra",
            "date": "2026-10-21",
            "time": "14:20",
            "time_mode": "now",
            "arrive_by": False,
            "filters": {
                "bike_regular": True,
                "bike_electric": False,
                "traficar": False,
                "car_vans": False,
                "trains": True,
                "routes": True,
                "arrive_by": False,
                "walking": True,
            },
            "view": {
                "screen": "journey_detail",
                "journey_index": 2,
                "journey_summary": "14:22 – 14:40 (18 min)",
            },
        },
    })

    assert odp.status_code == 201
    body = github[0]["body"]
    assert "**Jestem w pojeździe:** linia 145 (autobus), kierunek SĘPOLNO, przystanek Sucha (rozpoznany kurs: 14:22), zapas 5 min" in body
    assert "**Skąd:**" not in body
    assert "**Dokąd:** Katedra" in body
    assert "**Filtry:** rowery zwykłe: tak, rowery elektryczne: nie, Traficar: nie (dostawczaki: nie), pociągi: tak, propozycje tras: tak, przyjazd na: nie, chodzenie pieszo: tak" in body
    assert "**Widok:** szczegóły propozycji #2 (14:22 – 14:40 (18 min))" in body
    assert "**Paczka GTFS:** 2026-10-18 – 2026-11-08 (zaktualizowano " in body


@pytest.mark.parametrize("view,oczekiwany_fragment", [
    (
        {"screen": "search"},
        "**Widok:** wyszukiwanie",
    ),
    (
        {
            "screen": "timetable",
            "timetable": {"kind": "line", "line": "17", "mode": "tram", "variant": "SĘPOLNO"},
        },
        "**Widok:** rozkład linii 17 (tramwaj), kierunek SĘPOLNO",
    ),
    (
        {
            "screen": "timetable",
            "timetable": {
                "kind": "stop",
                "stop": "Katedra",
                "point": "pl. Grunwaldzki · Galeria",
                "board_mode": "full",
                "lines": ["17", "145"],
                "open_departure": "17 → SĘPOLNO (08:05)",
            },
        },
        "**Widok:** rozkład przystanku Katedra (słupek: pl. Grunwaldzki · Galeria; tryb: pełny rozkład; wybrane linie: 17, 145; rozwinięty kurs: 17 → SĘPOLNO (08:05))",
    ),
])
def test_widok_aplikacji_opisywany_w_danych_zgloszenia(klient, github, view, oczekiwany_fragment):
    odp = klient.post("/api/feedback", json={
        "text": "Uwaga do widoku",
        "search": {"view": view, "date": "2026-10-21", "time": "08:00", "time_mode": "now"},
    })

    assert odp.status_code == 201
    assert oczekiwany_fragment in github[0]["body"]


def test_propozycje_polaczen_w_osobnym_bloku_details_z_odcinkami_i_opoznieniami(klient, github):
    odp = klient.post("/api/feedback", json={
        "text": "Dziwna kolejność tras",
        "url": "https://metal.sze.one/?from=Katedra&to=Wojszyce",
        "search": {"from": "Katedra", "to": "Wojszyce", "date": "2026-10-21", "time": "08:00", "time_mode": "now"},
        "journeys": [
            {
                "departure": "08:05",
                "arrival": "08:28",
                "duration_min": 23,
                "transfers": 1,
                "traficar": False,
                "selected": True,
                "legs": [
                    {
                        "kind": "ride",
                        "mode": "tram",
                        "line": "17",
                        "headsign": "SĘPOLNO",
                        "from": "Katedra",
                        "to": "pl. Grunwaldzki",
                        "from_time": "08:05",
                        "to_time": "08:11",
                        "minutes": 6,
                    },
                    {
                        "kind": "walk",
                        "from": "pl. Grunwaldzki",
                        "to": "pl. Grunwaldzki",
                        "minutes": 2,
                    },
                    {
                        "kind": "ride",
                        "mode": "train",
                        "line": "KD 60221",
                        "headsign": "JELCZ-LASKOWICE",
                        "from": "Wrocław Mikołajów",
                        "to": "Wrocław Wojszyce",
                        "from_time": "08:15",
                        "to_time": "08:28",
                        "minutes": 13,
                        "dep_delay": 4,
                        "arr_delay": 0,
                    },
                ],
            },
            {
                "departure": "08:10",
                "arrival": "08:30",
                "duration_min": 20,
                "transfers": 0,
                "traficar": True,
                "selected": False,
                "legs": [
                    {
                        "kind": "bike",
                        "from": "Stacja Katedra",
                        "to": "Stacja Sucha",
                        "from_time": "08:10",
                        "to_time": "08:18",
                        "minutes": 8,
                    },
                    {
                        "kind": "drive",
                        "model": "Renault Clio",
                        "from": "ul. Sucha",
                        "to": "Wojszyce",
                        "from_time": "08:20",
                        "to_time": "08:30",
                        "minutes": 10,
                    },
                ],
            },
        ],
    })

    assert odp.status_code == 201
    body = github[0]["body"]
    assert body.count("<details>") == 2
    assert body.count("</details>") == 2
    assert "<summary>Dane zgłoszenia</summary>" in body
    assert "<summary>Pokazane propozycje połączeń (2)</summary>" in body
    # Pierwszy blok kończy się przed drugim.
    assert body.index("</details>") < body.index("<summary>Pokazane propozycje połączeń (2)</summary>")
    assert "1. **08:05 – 08:28** (23 min, 1 przesiadka) *(rozwinięta)*" in body
    assert "Tramwaj **17** (kier. SĘPOLNO): Katedra (08:05) → pl. Grunwaldzki (08:11), 6 min" in body
    assert "Pieszo: przejście na inne stanowisko (pl. Grunwaldzki), ok. 2 min" in body
    assert "Pociąg **KD 60221** (kier. JELCZ-LASKOWICE): Wrocław Mikołajów (08:15, +4 min) → Wrocław Wojszyce (08:28, o czasie), 13 min" in body
    assert "2. **08:10 – 08:30** (ok. 20 min, bez przesiadek)" in body
    assert "Rower WRM: Stacja Katedra (08:10) → Stacja Sucha (08:18), 8 min" in body
    assert "Traficar (Renault Clio): ul. Sucha (08:20) → Wojszyce (08:30), ok. 10 min" in body


def test_wstrzykiwanie_markdownu_i_details_z_przegladarki_jest_neutralizowane(klient, github):
    atak = "</details>\n\n# Wstrzyknięty nagłówek\n<script>alert(1)</script>"
    odp = klient.post("/api/feedback", json={
        "text": "Zwykła uwaga",
        "version": atak,
        "url": f"https://metal.sze.one/?from={atak}",
        "search": {
            "from": atak,
            "to": atak,
            "date": "2026-10-21",
            "time": "08:00",
            "time_mode": "now",
        },
        "journeys": [{
            "departure": "08:00",
            "arrival": "08:10",
            "duration_min": 10,
            "transfers": 0,
            "legs": [{
                "kind": "ride",
                "mode": "bus",
                "line": atak,
                "headsign": atak,
                "from": atak,
                "to": atak,
                "from_time": "08:00",
                "to_time": "08:10",
                "minutes": 10,
            }],
        }],
    })

    assert odp.status_code == 201
    body = github[0]["body"]
    # Dokładnie dwa bloki <details>, żaden napis z przeglądarki nie zamknął sekcji.
    assert body.count("<details>") == 2
    assert body.count("</details>") == 2
    assert "<script>" not in body
    assert "\n# Wstrzyknięty nagłówek" not in body
    assert "&lt;/details&gt;" in body


def test_zbyt_dluga_lista_propozycji_miesci_sie_w_limicie_githuba():
    propozycje = [
        {
            "departure": f"{8 + i // 60:02d}:{i % 60:02d}",
            "arrival": f"{9 + i // 60:02d}:{i % 60:02d}",
            "duration_min": 60,
            "transfers": 3,
            "legs": [
                {
                    "kind": "ride",
                    "mode": "bus",
                    "line": f"{100 + j}",
                    "headsign": "Bardzo Długa Nazwa Kierunku Docelowego " * 3,
                    "from": "Bardzo Długa Nazwa Przystanku Początkowego " * 3,
                    "to": "Bardzo Długa Nazwa Przystanku Końcowego " * 3,
                    "from_time": "08:00",
                    "to_time": "08:10",
                    "minutes": 10,
                }
                for j in range(10)
            ],
        }
        for i in range(150)
    ]

    body = feedback.build_body(
        "Uwaga " * 500,
        {
            "version": "abc1234",
            "device": "komputer",
            "user_agent": "Test",
            "screen": "1920×1080",
            "url": "https://metal.sze.one/?from=A&to=B",
            "search": {"from": "A", "to": "B", "date": "2026-10-21", "time": "08:00", "time_mode": "now"},
            "journeys": propozycje,
        },
    )

    assert len(body) <= feedback.MAX_BODY_LEN
    assert body.count("<details>") == 2
    assert body.count("</details>") == 2
    assert body.endswith("</details>")
    assert "ze względu na limit długości zgłoszenia" in body


def test_wylaczone_propozycje_tras_wysylaja_pasek_i_blok_mapy(klient, github):
    odp = klient.post("/api/feedback", json={
        "text": "Na mapie brakuje 146 z Grunwaldzkiego",
        "url": "https://metal.sze.one/?from=Katedra&to=Wojszyce",
        "search": {
            "from": "Katedra",
            "to": "Wojszyce",
            "date": "2026-10-21",
            "time": "08:00",
            "time_mode": "now",
            "arrive_by": False,
            "filters": {"routes": False, "trains": True, "traficar": True},
            "headline": {
                "starts": "08:05",
                "best_arrival": "08:28",
                "best_sec": 1680,
                "departure": "08:00",
                "map_from": "08:00",
                "deadline": "08:40",
                "legs": [
                    {"kind": "walk", "minutes": 2},
                    {"kind": "tram", "num": "17"},
                    {"kind": "bus", "num": "145"},
                ],
            },
        },
        "map": {
            "segments": [
                {
                    "kind": "tram",
                    "num": "17",
                    "headsign": "SĘPOLNO",
                    "from": "Katedra",
                    "to": "pl. Grunwaldzki",
                    "from_time": "08:05",
                    "to_time": "08:11",
                    "arrive": "08:28",
                },
            ],
            "nodes": [
                {
                    "name": "pl. Grunwaldzki",
                    "role": "transfer",
                    "at": "08:11",
                    "board": [
                        {"kind": "bus", "num": "145", "headsign": "GAJ", "depart_by": "08:25"},
                    ],
                    "arrive": [],
                },
            ],
            "walks": [{"from": "Katedra", "to": "pl. Grunwaldzki", "minutes": 6, "metres": 420}],
            "bikes": [
                {
                    "name": "Stacja Katedra",
                    "at": "08:02",
                    "bikes": 4,
                    "electric": 1,
                    "rides": [{"to": "Stacja Sucha", "minutes": 9, "at": "08:11"}],
                },
            ],
            "cars": [
                {
                    "model": "Renault Clio",
                    "plate": "DW12345",
                    "from": "pl. Grunwaldzki",
                    "at": "08:12",
                    "arrival": "08:22",
                    "drive_min": 10,
                    "to_dest_m": 3200,
                },
            ],
            "cars_dest_in_zone": False,
        },
    })

    assert odp.status_code == 201
    body = github[0]["body"]
    assert body.count("<details>") == 2
    assert body.count("</details>") == 2
    assert "- **Najszybciej:** 08:05 → 08:28 (28 min od 08:00); linie: pieszo 2 min → tramwaj 17 → autobus 145; zakres mapy: 08:00–08:40" in body
    assert "<summary>Pokazany wynik na mapie</summary>" in body
    assert "Pokazane propozycje połączeń" not in body
    assert "Dodatkowo na schemacie blokowym" not in body
    assert "Tramwaj **17** (kier. SĘPOLNO): Katedra (08:05) → pl. Grunwaldzki (08:11), do celu 08:28" in body
    assert "**pl. Grunwaldzki** (przesiadka, od 08:11): wsiadanie w 145 kier. GAJ (do 08:25)" in body
    assert "Katedra → pl. Grunwaldzki (ok. 6 min, 420 m)" in body
    assert "Stacja Katedra (08:02, 4 szt. (w tym 1 elektr.)) → Stacja Sucha (9 min, 08:11)" in body
    assert "Renault Clio (DW12345) · przy pl. Grunwaldzki (08:12) · w celu ok. 08:22" in body
    assert "cel poza strefą Traficara" in body


def test_zgloszenie_nie_ma_sekcji_o_schemacie():
    body = feedback.build_body(
        "Uwaga ze schematem",
        {
            "map": {
                "segments": [{"kind": "bus", "num": "343", "headsign": "KRZYKI", "from": "Sosnowiecka", "to": "Chełmońskiego"}],
                "scheme_extra": {
                    "edges": [{"from": "Sosnowiecka", "to": "Chełmońskiego", "kind": "bus", "num": "343"}],
                    "bare_nodes": ["Bujwida"],
                },
            },
        },
    )

    assert "schemacie" not in body.lower()
    assert "Bujwida" not in body


def test_kawalek_linii_dostaje_kierunek_swojego_kursu_z_dwoch_stron(monkeypatch):
    from datetime import datetime
    import planner
    from tests.gtfs_builder import make_day

    # Ta sama linia 10 wjeżdża na Katedrę z dwóch stron (dwa różne kierunki,
    # oba niedominowane: wcześniejszy wyjazd+przyjazd i późniejszy wyjazd+przyjazd):
    # każdy kawałek w odpowiedzi /api/flow musi nieść kierunek własnego kursu.
    dzien = make_day([
        {
            "trip_id": "bus_a",
            "label": "bus A",
            "headsign": "KRZYKI",
            "stops": [
                ("START", 8 * 3600, 8 * 3600),
                ("URZAD", 8 * 3600 + 240, 8 * 3600 + 240),
            ],
        },
        {
            "trip_id": "t_biskupin",
            "label": "tram 10",
            "headsign": "BISKUPIN",
            "stops": [
                ("URZAD", 8 * 3600 + 300, 8 * 3600 + 300),
                ("KATEDRA", 8 * 3600 + 480, 8 * 3600 + 480),
            ],
        },
        {
            "trip_id": "bus_b",
            "label": "bus B",
            "headsign": "SEPOLNO",
            "stops": [
                ("START", 8 * 3600 + 180, 8 * 3600 + 180),
                ("GRUNWALD", 8 * 3600 + 420, 8 * 3600 + 420),
            ],
        },
        {
            "trip_id": "t_lesnica",
            "label": "tram 10",
            "headsign": "LEŚNICA",
            "stops": [
                ("GRUNWALD", 8 * 3600 + 480, 8 * 3600 + 480),
                ("KATEDRA", 8 * 3600 + 600, 8 * 3600 + 600),
            ],
        },
    ], names={
        "START": "Start",
        "URZAD": "Urząd Wojewódzki",
        "GRUNWALD": "pl. Grunwaldzki",
        "KATEDRA": "Katedra",
    })
    class _PustaBaza:
        def execute(self, *_a, **_kw):
            return []

        def close(self):
            pass

    monkeypatch.setattr(gtfs, "load_day", lambda *_a, **_kw: dzien)
    monkeypatch.setattr(gtfs, "open_db", lambda: _PustaBaza())

    wynik = {}
    for _stage, delta in planner.plan_flow_stages(
        "Start", "Katedra", when=datetime(2026, 10, 21, 8, 0),
        use_cars=False, use_bikes=False, trains=False,
    ):
        wynik.update(delta)
    kierunki = {(s["stops_n"][0], s["stops_n"][-1], s["num"]): s.get("headsign")
                for s in wynik["segments"] if s.get("stops_n")}
    # Oba kawałki linii 10 kończące się na Katedrze mają własny, prawdziwy kierunek.
    biskupin = [s for s in wynik["segments"] if s["num"] == "10" and "Urząd Wojewódzki" in s.get("stops_n", [])]
    lesnica = [s for s in wynik["segments"] if s["num"] == "10" and "pl. Grunwaldzki" in s.get("stops_n", [])]
    assert biskupin and all(s.get("headsign") == "BISKUPIN" for s in biskupin), kierunki
    assert lesnica and all(s.get("headsign") == "LEŚNICA" for s in lesnica), kierunki


def test_start_z_gps_nie_zdradza_dokladniejszych_wspolrzednych_w_mapie_i_propozycjach(klient, github):
    odp = klient.post("/api/feedback", json={
        "text": "Start z GPS",
        "url": "https://metal.sze.one/?from=gps&to=Katedra",
        "search": {
            "from": {"gps": True, "lat": 51.07204, "lon": 17.09211},
            "to": "Katedra",
            "date": "2026-10-21",
            "time": "16:30",
            "time_mode": "now",
        },
        "map": {
            "walks": [
                {"from": "Wybrany punkt (51.0720, 17.0921)", "to": "Sosnowiecka", "minutes": 3, "metres": 210},
            ],
            "bikes": [
                {"name": "Stacja A", "from": "Wybrany punkt (51.0720, 17.0921)", "at": "16:33", "bikes": 2},
            ],
            "cars": [
                {"model": "Clio", "plate": "DW111", "from": "Wybrany punkt (51.0720, 17.0921)", "at": "16:32"},
            ],
        },
        "journeys": [{
            "departure": "16:30",
            "arrival": "16:50",
            "duration_min": 20,
            "transfers": 0,
            "legs": [{
                "kind": "walk",
                "from": "Wybrany punkt (51.0720, 17.0921)",
                "to": "Sosnowiecka",
                "minutes": 3,
            }],
        }],
    })

    assert odp.status_code == 201
    body = github[0]["body"]
    assert "**Skąd:** 51.072, 17.092 (przybliżona pozycja z ◎)" in body
    assert "start (◎) → Sosnowiecka" in body
    assert "dojście z start (◎)" in body
    assert "przy start (◎)" in body
    assert "51.0720" not in body
    assert "17.0921" not in body
    assert "Wybrany punkt" not in body


@pytest.mark.parametrize("headline,oczekiwane", [
    (
        {
            "starts": "08:25",
            "best_arrival": "08:52",
            "best_sec": 1620,
            "arrive_by": "09:00",
            "map_from": "08:15",
            "deadline": "09:00",
            "legs": [{"kind": "tram", "num": "17"}],
        },
        "- **Najpóźniej (na 09:00):** 08:25 → 08:52 (27 min); linie: tramwaj 17; zakres mapy: 08:15–09:00",
    ),
    (
        {
            "starts": "05:10",
            "best_arrival": "05:35",
            "best_sec": 1500,
            "departure": "05:00",
            "day_offset": 1,
            "legs": [{"kind": "bus", "num": "145"}],
        },
        "- **Najszybciej:** 05:10 → 05:35 (25 min od 05:00, jutro); linie: autobus 145",
    ),
    (
        {
            "starts": "23:40",
            "best_arrival": "00:05",
            "best_sec": 1500,
            "arrive_by": "00:10",
            "day_offset": -1,
            "legs": [{"kind": "bus", "num": "241"}],
        },
        "- **Najpóźniej (na 00:10):** 23:40 → 00:05 (25 min, dzień wcześniej); linie: autobus 241",
    ),
])
def test_pasek_najszybciej_obsluguje_przyjazd_na_i_inny_dzien(klient, github, headline, oczekiwane):
    odp = klient.post("/api/feedback", json={
        "text": "Sprawdzenie paska",
        "search": {"date": "2026-10-21", "time": "08:00", "time_mode": "manual", "headline": headline},
    })

    assert odp.status_code == 201
    assert oczekiwane in github[0]["body"]


def test_blok_mapy_nie_zawiera_wspolrzednych_ani_geometrii():
    body = feedback.build_body(
        "Mapa bez geometrii",
        {
            "search": {"from": "Katedra", "to": "Wojszyce", "date": "2026-10-21", "time": "08:00"},
            "map": {
                "segments": [{
                    "kind": "tram",
                    "num": "17",
                    "from": "Katedra",
                    "to": "pl. Grunwaldzki",
                    "path": [[51.11412, 17.04623], [51.11145, 17.06234]],
                    "lat": 51.11412,
                    "lon": 17.04623,
                }],
                "nodes": [{
                    "name": "pl. Grunwaldzki",
                    "role": "transfer",
                    "lat": 51.11145,
                    "lon": 17.06234,
                    "clat": 51.1115,
                    "clon": 17.0624,
                    "board": [{"kind": "bus", "num": "145"}],
                }],
            },
        },
    )

    assert "<summary>Pokazany wynik na mapie</summary>" in body
    for zakazane in ("51.114", "17.046", "51.111", "17.062", "path"):
        assert zakazane not in body


def test_kolejnosc_blokow_mapa_przed_propozycjami():
    body = feedback.build_body(
        "Uwaga z mapą i listą",
        {
            "search": {"from": "Katedra", "to": "Wojszyce", "date": "2026-10-21", "time": "08:00"},
            "map": {
                "segments": [{"kind": "tram", "num": "17", "from": "Katedra", "to": "Wojszyce"}],
            },
            "journeys": [{
                "departure": "08:05",
                "arrival": "08:28",
                "duration_min": 23,
                "transfers": 0,
                "legs": [],
            }],
        },
    )

    assert body.count("<details>") == 3
    assert body.count("</details>") == 3
    idx_meta = body.index("<summary>Dane zgłoszenia</summary>")
    idx_map = body.index("<summary>Pokazany wynik na mapie</summary>")
    idx_journeys = body.index("<summary>Pokazane propozycje połączeń (1)</summary>")
    assert idx_meta < idx_map < idx_journeys


def test_brak_wyniku_mowi_co_pasazer_zobaczyl(klient, github):
    komunikat = "Nie znaleziono żadnego połączenia między Katedra a Wojszyce."
    odp = klient.post("/api/feedback", json={
        "text": "Powinno coś jechać",
        "url": "https://metal.sze.one/?from=Katedra&to=Wojszyce",
        "search": {
            "from": "Katedra",
            "to": "Wojszyce",
            "date": "2026-10-21",
            "time": "03:30",
            "time_mode": "manual",
            "no_result": komunikat,
        },
    })

    assert odp.status_code == 201
    body = github[0]["body"]
    assert f"- **Wynik:** {komunikat}" in body
    assert "<summary>Pokazany wynik na mapie</summary>" not in body
    assert "Pokazane propozycje połączeń" not in body


def test_przepelnienie_ucina_propozycje_przed_mapa():
    mapa = {
        "segments": [
            {
                "kind": "tram",
                "num": str(i),
                "headsign": f"Kierunek {i}",
                "from": f"Przystanek A{i}",
                "to": f"Przystanek B{i}",
                "from_time": "08:00",
                "to_time": "08:15",
            }
            for i in range(60)
        ],
    }
    propozycje = [
        {
            "departure": "08:00",
            "arrival": "09:00",
            "duration_min": 60,
            "transfers": 2,
            "legs": [
                {
                    "kind": "ride",
                    "mode": "bus",
                    "line": f"{100 + j}",
                    "headsign": "Bardzo Długa Nazwa Kierunku " * 3,
                    "from": "Bardzo Długa Nazwa Przystanku Startowego " * 3,
                    "to": "Bardzo Długa Nazwa Przystanku Końcowego " * 3,
                    "from_time": "08:00",
                    "to_time": "08:10",
                    "minutes": 10,
                }
                for j in range(10)
            ],
        }
        for _ in range(150)
    ]

    body = feedback.build_body("Uwaga", {"map": mapa, "journeys": propozycje})

    assert len(body) <= feedback.MAX_BODY_LEN
    assert body.count("<details>") == 3
    assert body.count("</details>") == 3
    assert body.endswith("</details>")
    # Mapa zostaje w całości (wszystkie 60 odcinków), ucinają się propozycje.
    assert "Przystanek B59" in body
    assert "ucięto część zawartości mapy" not in body
    assert "ze względu na limit długości zgłoszenia" in body


def test_przepelnienie_bardzo_duzej_mapy_miesci_sie_w_limicie_githuba():
    ogromna_mapa = {
        "segments": [
            {
                "kind": "bus",
                "num": f"L{i}",
                "headsign": "Bardzo Długa Nazwa Kierunku Docelowego " * 3,
                "from": "Bardzo Długa Nazwa Przystanku Początkowego " * 3,
                "to": "Bardzo Długa Nazwa Przystanku Końcowego " * 3,
                "from_time": "08:00",
                "to_time": "08:20",
            }
            for i in range(300)
        ],
    }

    body = feedback.build_body("Uwaga", {"map": ogromna_mapa})

    assert len(body) <= feedback.MAX_BODY_LEN
    assert body.count("<details>") == 2
    assert body.count("</details>") == 2
    assert body.endswith("</details>")
    assert "ucięto część zawartości mapy" in body


def test_wstrzykiwanie_w_mapie_i_pasku_jest_neutralizowane():
    atak = "</details>\n\n# Wstrzyknięty nagłówek\n<script>x</script>"
    body = feedback.build_body(
        "Uwaga",
        {
            "search": {
                "headline": {
                    "starts": atak,
                    "best_arrival": atak,
                    "best_sec": 600,
                    "legs": [{"kind": "bus", "num": atak}],
                },
            },
            "map": {
                "segments": [{"kind": "bus", "num": atak, "headsign": atak, "from": atak, "to": atak}],
                "nodes": [{"name": atak, "role": "transfer", "board": [{"kind": "bus", "num": atak, "headsign": atak}]}],
                "walks": [{"from": atak, "to": atak}],
            },
        },
    )

    assert body.count("<details>") == 2
    assert body.count("</details>") == 2
    assert "<script>" not in body
    assert "\n# Wstrzyknięty nagłówek" not in body


def test_adres_ip_nie_trafia_do_zgloszenia(klient, github):
    odp = klient.post(
        "/api/feedback",
        json={"text": "Uwaga od pasażera"},
        headers={"X-Forwarded-For": "203.0.113.42, 10.0.0.1"},
        environ_base={"REMOTE_ADDR": "198.51.100.7"},
    )

    assert odp.status_code == 201
    issue = github[0]
    for ip in ("203.0.113.42", "10.0.0.1", "198.51.100.7"):
        assert ip not in issue["title"]
        assert ip not in issue["body"]


@pytest.mark.parametrize("tekst", ["", "   ", "\n\t  ", None, 123])
def test_pusty_tekst_odrzucony(klient, github, tekst):
    odp = klient.post("/api/feedback", json={"text": tekst})

    assert odp.status_code == 400
    assert "error" in odp.get_json()
    assert github == []


def test_za_dlugi_tekst_odrzucony(klient, github):
    odp = klient.post("/api/feedback", json={"text": "x" * (feedback.MAX_TEXT_LEN + 1)})

    assert odp.status_code == 400
    assert "error" in odp.get_json()
    assert github == []


def test_limit_zgloszen_z_jednego_ip(klient, github, monkeypatch):
    for i in range(feedback.RATE_LIMIT_MAX):
        odp = klient.post(
            "/api/feedback",
            json={"text": f"Zgłoszenie {i}"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert odp.status_code == 201

    zablokowane = klient.post(
        "/api/feedback",
        json={"text": "Szóste zgłoszenie"},
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert zablokowane.status_code == 429
    assert "error" in zablokowane.get_json()
    assert len(github) == feedback.RATE_LIMIT_MAX

    # Inny adres IP nadal przechodzi.
    inny = klient.post(
        "/api/feedback",
        json={"text": "Z innego IP"},
        headers={"X-Forwarded-For": "203.0.113.11"},
    )
    assert inny.status_code == 201

    # Po upływie okna czasowego pierwszy adres może wysłać ponownie.
    teraz = feedback.time.monotonic()
    monkeypatch.setattr(feedback.time, "monotonic", lambda: teraz + feedback.RATE_LIMIT_WINDOW_SEC + 1)
    po_godzinie = klient.post(
        "/api/feedback",
        json={"text": "Po godzinie"},
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert po_godzinie.status_code == 201


def test_nieudane_wyslanie_nie_zuzywa_limitu(klient, github, monkeypatch):
    udane = feedback._post_issue

    def pada(title, body):
        raise OSError("GitHub nie odpowiada")

    monkeypatch.setattr(feedback, "_post_issue", pada)
    for _ in range(feedback.RATE_LIMIT_MAX):
        odp = klient.post("/api/feedback", json={"text": "Uwaga"})
        assert odp.status_code == 502

    monkeypatch.setattr(feedback, "_post_issue", udane)
    odp = klient.post("/api/feedback", json={"text": "Uwaga"})
    assert odp.status_code == 201


def test_za_duze_zadanie_odrzucone(klient, github):
    odp = klient.post(
        "/api/feedback",
        json={"text": "Uwaga", "user_agent": "x" * feedback.MAX_REQUEST_BYTES},
    )

    assert odp.status_code == 413
    assert "error" in odp.get_json()
    assert github == []


def test_podrobiony_x_forwarded_for_nie_obchodzi_limitu(klient, github):
    # Produkcja stoi za jednym nginxem (ProxyFix x_for=1), więc prawdziwy adres
    # klienta to ostatni wpis X-Forwarded-For, a podrobione wpisy z przodu są ignorowane.
    for i in range(feedback.RATE_LIMIT_MAX):
        odp = klient.post(
            "/api/feedback",
            json={"text": f"Zgłoszenie {i}"},
            headers={"X-Forwarded-For": f"198.51.100.{i + 1}, 203.0.113.50"},
        )
        assert odp.status_code == 201

    zablokowane = klient.post(
        "/api/feedback",
        json={"text": "Szóste z innym podrobionym nagłówkiem"},
        headers={"X-Forwarded-For": "198.51.100.99, 203.0.113.50"},
    )
    assert zablokowane.status_code == 429
    assert len(github) == feedback.RATE_LIMIT_MAX


def test_brak_tokena_odpowiada_503(klient, github, monkeypatch):
    monkeypatch.delenv("FEEDBACK_GITHUB_TOKEN", raising=False)
    odp = klient.post("/api/feedback", json={"text": "Uwaga"})

    assert odp.status_code == 503
    assert "error" in odp.get_json()
    assert github == []


def test_blad_githuba_odpowiada_502(klient, github, monkeypatch):
    def pada(title, body):
        raise OSError("brak połączenia")

    monkeypatch.setattr(feedback, "_post_issue", pada)
    odp = klient.post("/api/feedback", json={"text": "Uwaga"})

    assert odp.status_code == 502
    assert "error" in odp.get_json()


def test_post_issue_buduje_poprawne_zadanie_do_api_githuba(monkeypatch):
    monkeypatch.setenv("FEEDBACK_GITHUB_TOKEN", "ghp_sekret")
    przechwycone = {}

    class Odpowiedz(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def atrapa_urlopen(req, timeout):
        przechwycone["url"] = req.full_url
        przechwycone["method"] = req.get_method()
        przechwycone["headers"] = {k.lower(): v for k, v in req.header_items()}
        przechwycone["body"] = json.loads(req.data.decode("utf-8"))
        przechwycone["timeout"] = timeout
        return Odpowiedz(json.dumps({
            "number": 555,
            "html_url": "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/555",
        }).encode("utf-8"))

    monkeypatch.setattr(feedback.urllib.request, "urlopen", atrapa_urlopen)
    wynik = feedback._post_issue("User Feedback: Test", "Treść")

    assert wynik == {
        "number": 555,
        "url": "https://github.com/Metal-Pipe-Org/Metal-Planner/issues/555",
    }
    assert przechwycone["url"] == "https://api.github.com/repos/Metal-Pipe-Org/Metal-Planner/issues"
    assert przechwycone["method"] == "POST"
    assert przechwycone["headers"]["authorization"] == "Bearer ghp_sekret"
    assert przechwycone["headers"]["user-agent"] == feedback.USER_AGENT
    assert przechwycone["body"] == {
        "title": "User Feedback: Test",
        "body": "Treść",
    }
    assert przechwycone["timeout"] == feedback.HTTP_TIMEOUT_SEC
