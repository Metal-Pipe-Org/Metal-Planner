"""Decyzje o ciszy w `.github/scripts/stale.sh` (#427, #473).

Wołamy funkcje basha na zmyślonych odpowiedziach API; daty liczymy względem `now`,
bo jq liczy ciszę od chwili wywołania.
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


def _run(tmp_path, issue, events, call):
    (tmp_path / "i.json").write_text(json.dumps(issue))
    (tmp_path / "t.json").write_text(json.dumps(events))
    out = subprocess.run(
        ["bash", "-c", f'source "{SCRIPTS}/stale.sh"; {call}', "bash",
         str(tmp_path / "i.json"), str(tmp_path / "t.json")],
        check=True, capture_output=True, text=True, cwd=ROOT).stdout
    return out.strip()


def _action(tmp_path, issue, events):
    return _run(tmp_path, issue, events,
                'stale_action "$1" "$2" "$MARKER" "$LABEL_STALE" "$DAYS_QUIET" "$DAYS_GRACE"')


def _issue(created=40, labels=()):
    return {"created_at": _iso(created), "labels": [{"name": n} for n in labels]}


def _comment(days_ago, body, bot=False):
    return {"event": "commented", "created_at": _iso(days_ago), "body": body,
            "user": {"type": "Bot" if bot else "User"}}


def _labeled(days_ago, bot, name="stale"):
    return {"event": "labeled", "created_at": _iso(days_ago), "label": {"name": name},
            "actor": {"type": "Bot" if bot else "User"}}


def _marker(name):
    return re.search(rf'^{name}="(.*)"$', (SCRIPTS / "stale.sh").read_text(), re.M).group(1)


def test_znaczniki_sa_rozne():
    assert _marker("MARKER") not in _marker("MARKER_REVIEW")
    assert _marker("MARKER_REVIEW") not in _marker("MARKER")


def test_przypiecie_do_sprintu_nie_jest_aktywnoscia(tmp_path):
    events = [_comment(10, "x"), {"event": "milestoned", "created_at": _iso(0),
                                   "actor": {"type": "User"}, "milestone": {"title": "Sprint"}}]
    assert _run(tmp_path, _issue(), events, 'quiet_days "$1" "$2"') == "10"


def test_etykieta_ze_spoznionej_recenzji_znika_gdy_pr_wraca_do_autora(tmp_path):
    events = [_comment(5, "x"), _labeled(3, bot=True),
              _comment(3, _marker("MARKER_REVIEW") + "\n@a recenzja czeka", bot=True)]
    assert _action(tmp_path, _issue(labels=["stale"]), events) == "unlabel"


def test_etykieta_ze_spoznionej_recenzji_bez_komentarza_tez_znika(tmp_path):
    events = [_comment(5, "x"), _labeled(3, bot=True)]
    assert _action(tmp_path, _issue(labels=["stale"]), events) == "unlabel"


def test_komentarz_do_recenzentow_nie_odlicza_zamkniecia_autora(tmp_path):
    # Dawny komentarz recenzyjny przy 30 dniach ciszy: autor dostaje pierwsze
    # przypomnienie (ping), a nie zamknięcie.
    events = [_comment(30, "x"), _labeled(25, bot=True),
              _comment(25, _marker("MARKER_REVIEW") + "\n@a", bot=True)]
    assert _action(tmp_path, _issue(labels=["stale"]), events) == "ping"


def test_etykieta_nadana_recznie_zostaje(tmp_path):
    events = [_comment(5, "x"), _labeled(3, bot=False)]
    assert _action(tmp_path, _issue(labels=["stale"]), events) == "none"


def test_zamkniecie_autora_dalej_liczy_sie_od_znacznika_autora(tmp_path):
    events = [_comment(30, "x"), _labeled(10, bot=True),
              _comment(10, _marker("MARKER") + "\n@a", bot=True)]
    assert _action(tmp_path, _issue(labels=["stale"]), events) == "close"


def test_wspomnienie_w_pr_nie_zeruje_licznika(tmp_path):
    # Przypadek #438 / #485a: PR, który tylko wspomina zgłoszenie (cross-referenced),
    # nie zdejmuje "stale" i nie przesuwa ostatniej aktywności.
    cross_ref = {
        "event": "cross-referenced",
        "created_at": _iso(1),
        "source": {"type": "issue", "issue": {"number": 500, "pull_request": {"url": "https://example.invalid"}}},
    }
    events = [_comment(30, "x"), _labeled(3, bot=True),
              _comment(3, _marker("MARKER") + "\n@a", bot=True), cross_ref]
    assert _run(tmp_path, _issue(labels=["stale"]), events, 'quiet_days "$1" "$2"') == "30"
    assert _action(tmp_path, _issue(labels=["stale"]), events) == "none"


def test_podpiety_pr_jest_aktywnoscia(tmp_path):
    # #485a: PR, który naprawdę realizuje zgłoszenie (connected), zeruje licznik
    # i zdejmuje "stale".
    connected = {"event": "connected", "created_at": _iso(1), "actor": {"type": "User"}}
    events = [_comment(30, "x"), _labeled(3, bot=True),
              _comment(3, _marker("MARKER") + "\n@a", bot=True), connected]
    assert _run(tmp_path, _issue(labels=["stale"]), events, 'quiet_days "$1" "$2"') == "1"
    assert _action(tmp_path, _issue(labels=["stale"]), events) == "unlabel"


def test_pr_in_progress_wstrzymuje_licznik(tmp_path):
    # #485b: dopóki zgłoszenie ma "PR in progress", nie dostaje przypomnienia
    # ani zamknięcia, a ewentualne "stale" zostaje zdjęte.
    events = [_comment(30, "x"), _labeled(10, bot=True),
              _comment(10, _marker("MARKER") + "\n@a", bot=True)]
    assert _action(tmp_path, _issue(labels=["PR in progress"]), events) == "none"
    assert _action(tmp_path, _issue(labels=["PR in progress", "stale"]), events) == "unlabel"


def test_zdjecie_pr_in_progress_wraca_do_ostatniej_aktywnosci(tmp_path):
    # #485b: samo nadanie i zdjęcie "PR in progress" nie zeruje licznika.
    events = [
        _comment(20, "x"),
        _labeled(2, bot=True, name="PR in progress"),
        {"event": "unlabeled", "created_at": _iso(1),
         "label": {"name": "PR in progress"}, "actor": {"type": "Bot"}},
    ]
    assert _run(tmp_path, _issue(), events, 'quiet_days "$1" "$2"') == "20"
    assert _action(tmp_path, _issue(), events) == "ping"


@pytest.mark.parametrize("bot", [True, False])
def test_merged_is_it_ok_zeruje_licznik(tmp_path, bot):
    # #485c: nadanie "merged - is it ok?" (przez bota albo człowieka) jest
    # aktywnością i zdejmuje "stale".
    events = [_comment(30, "x"), _labeled(10, bot=True),
              _comment(10, _marker("MARKER") + "\n@a", bot=True),
              _labeled(2, bot=bot, name="merged - is it ok?")]
    assert _run(tmp_path, _issue(labels=["stale", "merged - is it ok?"]), events, 'quiet_days "$1" "$2"') == "2"
    assert _action(tmp_path, _issue(labels=["stale", "merged - is it ok?"]), events) == "unlabel"


def test_po_14_dniach_od_merged_is_it_ok_wraca_przypomnienie(tmp_path):
    # #485c: "merged - is it ok?" zeruje licznik, ale go nie wstrzymuje na zawsze.
    events = [_comment(30, "x"), _labeled(15, bot=True, name="merged - is it ok?")]
    assert _action(tmp_path, _issue(labels=["merged - is it ok?"]), events) == "ping"


@pytest.mark.parametrize("name", ["stale-issues.yml", "stale-prs.yml", "stale-unlabel.yml"])
def test_workflow_zna_otwarty_sprint(name):
    assert '.milestone.state == "open"' in (WORKFLOWS / name).read_text()


@pytest.mark.parametrize("name", ["stale-issues.yml", "stale-unlabel.yml"])
def test_workflow_zna_pr_in_progress(name):
    assert '"PR in progress"' in (WORKFLOWS / name).read_text()


def test_unlabel_reaguje_na_merged_is_it_ok():
    assert "'merged - is it ok?'" in (WORKFLOWS / "stale-unlabel.yml").read_text()


def test_unlabel_reaguje_na_przypiecie_do_sprintu():
    text = (WORKFLOWS / "stale-unlabel.yml").read_text()
    assert len(re.findall(r"types: \[[^\]]*milestoned", text)) == 2
