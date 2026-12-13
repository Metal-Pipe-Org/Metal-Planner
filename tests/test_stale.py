"""Decyzje o ciszy w `.github/scripts/stale.sh` (#427, #473, #599).

Wołamy funkcje basha na zmyślonych odpowiedziach API; daty liczymy względem `now`,
bo jq liczy ciszę od chwili wywołania. Zgłoszenia mierzą ciszę liczbą zgłoszeń
zamkniętych od ostatniej aktywności, PR-y — dniami.
"""

import json
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / ".github" / "scripts"
WORKFLOWS = ROOT / ".github" / "workflows"


def _iso(days_ago):
    t = datetime.now(timezone.utc) - timedelta(days=days_ago, minutes=5)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _run(tmp_path, issue, events, call, closed=()):
    (tmp_path / "i.json").write_text(json.dumps(issue))
    (tmp_path / "t.json").write_text(json.dumps(events))
    (tmp_path / "c.json").write_text(json.dumps(list(closed)))
    out = subprocess.run(
        ["bash", "-c", f'source "{SCRIPTS}/stale.sh"; {call}', "bash",
         str(tmp_path / "i.json"), str(tmp_path / "t.json"), str(tmp_path / "c.json")],
        check=True, capture_output=True, text=True, cwd=ROOT).stdout
    return out.strip()


def _config(name):
    return int(re.search(rf"^{name}=(\d+)$", (SCRIPTS / "config.sh").read_text(), re.M).group(1))


FIRST = _config("CLOSED_QUIET")


def _closed(count, days_ago=1):
    """Daty `count` zgłoszeń zamkniętych jako ukończone `days_ago` dni temu."""
    return [_iso(days_ago)] * count


def _issue_action(tmp_path, issue, events, closed):
    return _run(tmp_path, issue, events,
                'stale_action "$1" "$2" "$MARKER" "$LABEL_STALE" "$CLOSED_QUIET" "$DAYS_GRACE" "$3"',
                closed)


def _closed_since(tmp_path, issue, events, closed):
    return int(_run(tmp_path, issue, events, 'closed_since "$1" "$2" "$3"', closed))


def _pr_action(tmp_path, pr, events):
    return _run(tmp_path, pr, events,
                'stale_action "$1" "$2" "$MARKER" "$LABEL_STALE" "$DAYS_QUIET" "$DAYS_GRACE"')


def _issue(created=40, labels=()):
    return {"created_at": _iso(created), "labels": [{"name": n} for n in labels]}


def _pr(created=40, labels=()):
    return {**_issue(created, labels), "pull_request": {"url": "https://example.invalid"}}


def _comment(days_ago, body, bot=False):
    return {"event": "commented", "created_at": _iso(days_ago), "body": body,
            "user": {"type": "Bot" if bot else "User"}}


def _labeled(days_ago, bot, name="stale", event="labeled"):
    return {"event": event, "created_at": _iso(days_ago), "label": {"name": name},
            "actor": {"type": "Bot" if bot else "User"}}


def _marker(name):
    return re.search(rf'^{name}="(.*)"$', (SCRIPTS / "stale.sh").read_text(), re.M).group(1)


def _pinged(days_ago, active=60):
    """Oś czasu: ostatnia aktywność `active` dni temu, przypomnienie `days_ago` dni temu."""
    return [_comment(active, "x"), _labeled(days_ago, bot=True),
            _comment(days_ago, _marker("MARKER") + "\n@a", bot=True)]


def test_znaczniki_sa_rozne():
    assert _marker("MARKER") not in _marker("MARKER_REVIEW")
    assert _marker("MARKER_REVIEW") not in _marker("MARKER")


# --- Zgłoszenia: cisza liczona zamkniętymi zgłoszeniami (#599) ---

def test_przypomnienie_gdy_od_aktywnosci_zamknieto_ponad_pierwszy_prog(tmp_path):
    events = [_comment(30, "x")]
    assert _issue_action(tmp_path, _issue(), events, _closed(FIRST)) == "none"
    assert _issue_action(tmp_path, _issue(), events, _closed(FIRST + 1)) == "ping"


def test_licza_sie_tylko_zamkniecia_po_ostatniej_aktywnosci(tmp_path):
    events = [_comment(10, "x")]
    closed = _closed(100, days_ago=11) + _closed(3, days_ago=1)
    assert _closed_since(tmp_path, _issue(), events, closed) == 3
    assert _issue_action(tmp_path, _issue(), events, closed) == "none"


def test_same_dni_ciszy_nie_daja_przypomnienia(tmp_path):
    assert _issue_action(tmp_path, _issue(created=365), [], []) == "none"


def test_zamkniecie_po_drugim_progu_i_czasie_na_odpowiedz(tmp_path):
    # Drugi próg to pierwszy × 2, liczony od ostatniej aktywności, i musi minąć
    # co najmniej DAYS_GRACE dni od przypomnienia — oba warunki naraz.
    assert _issue_action(tmp_path, _issue(labels=["stale"]), _pinged(10), _closed(2 * FIRST)) == "none"
    assert _issue_action(tmp_path, _issue(labels=["stale"]), _pinged(10), _closed(2 * FIRST + 1)) == "close"
    assert _issue_action(tmp_path, _issue(labels=["stale"]), _pinged(3), _closed(5 * FIRST)) == "none"


def test_komentarz_po_przypomnieniu_zdejmuje_stale_i_zeruje_licznik(tmp_path):
    events = _pinged(10) + [_comment(2, "zostaje, bo…")]
    closed = _closed(3 * FIRST, days_ago=5)
    assert _closed_since(tmp_path, _issue(labels=["stale"]), events, closed) == 0
    assert _issue_action(tmp_path, _issue(labels=["stale"]), events, closed) == "unlabel"


def test_etykieta_nadana_recznie_zostaje(tmp_path):
    events = [_comment(5, "x"), _labeled(3, bot=False)]
    assert _issue_action(tmp_path, _issue(labels=["stale"]), events, []) == "none"


def test_wspomnienie_w_pr_nie_zeruje_licznika(tmp_path):
    # Przypadek #438 / #485a: PR, który tylko wspomina zgłoszenie (cross-referenced),
    # nie zdejmuje "stale" i nie przesuwa ostatniej aktywności.
    cross_ref = {
        "event": "cross-referenced",
        "created_at": _iso(1),
        "source": {"type": "issue", "issue": {"number": 500, "pull_request": {"url": "https://example.invalid"}}},
    }
    events = _pinged(3, active=30) + [cross_ref]
    assert _closed_since(tmp_path, _issue(labels=["stale"]), events, _closed(FIRST + 1)) == FIRST + 1
    assert _issue_action(tmp_path, _issue(labels=["stale"]), events, _closed(FIRST + 1)) == "none"


def test_pr_podpiety_w_development_jest_aktywnoscia(tmp_path):
    connected = {"event": "connected", "created_at": _iso(1), "actor": {"type": "User"}}
    events = _pinged(3, active=30) + [connected]
    closed = _closed(FIRST + 1, days_ago=2)
    assert _closed_since(tmp_path, _issue(labels=["stale"]), events, closed) == 0
    assert _issue_action(tmp_path, _issue(labels=["stale"]), events, closed) == "unlabel"


def test_pr_z_closes_albo_refs_jest_aktywnoscia(tmp_path):
    # #599: PR z `Closes` albo `Refs` daje zgłoszeniu "PR in progress" od bota.
    # Po zamknięciu PR-a bez merge'a licznik liczy od otwarcia tego PR-a.
    events = [_comment(30, "x"), _labeled(10, bot=True, name="PR in progress"),
              _labeled(5, bot=True, name="PR in progress", event="unlabeled")]
    closed = _closed(FIRST + 1, days_ago=20) + _closed(2, days_ago=7)
    assert _closed_since(tmp_path, _issue(), events, closed) == 2
    assert _issue_action(tmp_path, _issue(), events, closed) == "none"


def test_pr_in_progress_nadane_recznie_nie_jest_aktywnoscia(tmp_path):
    events = [_comment(30, "x"), _labeled(10, bot=False, name="PR in progress"),
              _labeled(5, bot=False, name="PR in progress", event="unlabeled")]
    assert _issue_action(tmp_path, _issue(), events, _closed(FIRST + 1, days_ago=20)) == "ping"


def test_pr_in_progress_wstrzymuje_licznik(tmp_path):
    # #485b: dopóki zgłoszenie ma "PR in progress", nie dostaje przypomnienia
    # ani zamknięcia, a ewentualne "stale" zostaje zdjęte.
    closed = _closed(5 * FIRST)
    assert _issue_action(tmp_path, _issue(labels=["PR in progress"]), _pinged(10), closed) == "none"
    assert _issue_action(tmp_path, _issue(labels=["PR in progress", "stale"]), _pinged(10), closed) == "unlabel"


@pytest.mark.parametrize("bot", [True, False])
def test_merged_is_it_ok_zeruje_licznik(tmp_path, bot):
    # #485c: nadanie "merged - is it ok?" (przez bota albo człowieka) jest
    # aktywnością i zdejmuje "stale"; potem licznik liczy od nowa.
    labels = ["stale", "merged - is it ok?"]
    events = _pinged(10) + [_labeled(4, bot=bot, name="merged - is it ok?")]
    assert _issue_action(tmp_path, _issue(labels=labels), events, _closed(3 * FIRST, days_ago=5)) == "unlabel"
    later = _closed(3 * FIRST, days_ago=5) + _closed(FIRST + 1, days_ago=1)
    assert _issue_action(tmp_path, _issue(labels=["merged - is it ok?"]), events[:1] + events[3:], later) == "ping"


def test_przypomnienie_wola_przypisanych_a_bez_nich_autora(tmp_path):
    def owners(issue):
        return _run(tmp_path, issue, [], 'issue_owners "$1"')
    assert owners({"user": {"login": "autor"}, "assignees": [{"login": "a"}, {"login": "b"}]}) == "@a @b"
    assert owners({"user": {"login": "autor"}, "assignees": []}) == "@autor"


# --- PR-y: cisza liczona dniami, bez zmian ---

def test_przypiecie_do_sprintu_nie_jest_aktywnoscia(tmp_path):
    events = [_comment(10, "x"), {"event": "milestoned", "created_at": _iso(0),
                                   "actor": {"type": "User"}, "milestone": {"title": "Sprint"}}]
    assert _run(tmp_path, _issue(), events, 'quiet_days "$1" "$2"') == "10"


def test_etykieta_ze_spoznionej_recenzji_znika_gdy_pr_wraca_do_autora(tmp_path):
    events = [_comment(5, "x"), _labeled(3, bot=True),
              _comment(3, _marker("MARKER_REVIEW") + "\n@a recenzja czeka", bot=True)]
    assert _pr_action(tmp_path, _pr(labels=["stale"]), events) == "unlabel"


def test_etykieta_ze_spoznionej_recenzji_bez_komentarza_tez_znika(tmp_path):
    events = [_comment(5, "x"), _labeled(3, bot=True)]
    assert _pr_action(tmp_path, _pr(labels=["stale"]), events) == "unlabel"


def test_komentarz_do_recenzentow_nie_odlicza_zamkniecia_autora(tmp_path):
    # Dawny komentarz recenzyjny przy 30 dniach ciszy: autor dostaje pierwsze
    # przypomnienie (ping), a nie zamknięcie.
    events = [_comment(30, "x"), _labeled(25, bot=True),
              _comment(25, _marker("MARKER_REVIEW") + "\n@a", bot=True)]
    assert _pr_action(tmp_path, _pr(labels=["stale"]), events) == "ping"


def test_zamkniecie_autora_dalej_liczy_sie_od_znacznika_autora(tmp_path):
    assert _pr_action(tmp_path, _pr(labels=["stale"]), _pinged(10, active=30)) == "close"


@pytest.mark.parametrize("name", ["stale-issues.yml", "stale-prs.yml", "stale-unlabel.yml"])
def test_workflow_zna_otwarty_sprint(name):
    assert '.milestone.state == "open"' in (WORKFLOWS / name).read_text()


@pytest.mark.parametrize("name", ["stale-issues.yml", "stale-unlabel.yml"])
def test_zgloszenia_mierza_cisze_zamknietymi_w_obu_workflowach(name):
    # Bieg dzienny i natychmiastowe zdejmowanie decydują tymi samymi progami.
    assert '"$CLOSED_QUIET" "$DAYS_GRACE" "$RUNNER_TEMP/closed.json"' in (WORKFLOWS / name).read_text()


@pytest.mark.parametrize("name", ["stale-issues.yml", "stale-unlabel.yml"])
def test_workflow_zna_pr_in_progress(name):
    assert '"PR in progress"' in (WORKFLOWS / name).read_text()


def test_unlabel_reaguje_na_merged_is_it_ok():
    assert "'merged - is it ok?'" in (WORKFLOWS / "stale-unlabel.yml").read_text()


def test_unlabel_reaguje_na_przypiecie_do_sprintu():
    text = (WORKFLOWS / "stale-unlabel.yml").read_text()
    assert len(re.findall(r"types: \[[^\]]*milestoned", text)) == 2
