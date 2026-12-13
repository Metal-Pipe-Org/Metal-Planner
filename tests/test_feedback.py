"""Zgłaszanie uwag bez konta na GitHubie — testy serwera (zgłoszenie #513).

Wywołania API GitHuba są podmienione atrapą — żaden test nie łączy się z siecią.
"""

import io
import json

import pytest

import feedback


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
        "changed_settings": {"walk-time": True, "names-zoom": 16},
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
    assert "`names-zoom=16`" in issue["body"]


def test_dluga_pierwsza_linia_ucina_tytul_z_wielokropkiem(klient, github):
    dlugi = "A" * 80 + "\nDruga linia"
    odp = klient.post("/api/feedback", json={"text": dlugi})

    assert odp.status_code == 201
    tytul = github[0]["title"]
    assert tytul.startswith("User Feedback: ")
    assert tytul.endswith("…")
    assert len(tytul) == len("User Feedback: ") + feedback.TITLE_TEXT_MAX + 1


def test_odznaczony_checkbox_nie_wstawia_adresu_wyszukiwania(klient, github):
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
    assert "**Adres:**" not in body
    assert "from=" not in body
    assert "**Zmienione ustawienia:** brak" in body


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
