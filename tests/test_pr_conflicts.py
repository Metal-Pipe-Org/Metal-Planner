"""Wykrywanie nowych konfliktów w `.github/scripts/conflicts.sh` i `pr-conflicts.yml` (#571).

Budujemy minimalne lokalne repozytorium gita w `tmp_path` bez sieci i wołamy
funkcje z `conflicts.sh` wprost.
"""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / ".github" / "scripts"
WORKFLOW = ROOT / ".github" / "workflows" / "pr-conflicts.yml"


def _git(repo, *args):
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True, env=env,
    ).stdout.strip()


def _commit(repo, filename, content, msg):
    (repo / filename).write_text(content)
    _git(repo, "add", filename)
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def _stack_repo(tmp_path):
    """Odtwarza układ stosu jak w #550 na #541:
    - `main_old` zmienia `a.txt`,
    - `lower` (od wspólnego przodka) zmienia `b.txt`,
    - `main_new` scala `lower` do `main_old` (bez konfliktu),
    - `upper_conflict` (na `lower`) zmienia `a.txt` inaczej: czysty wobec `lower`,
      w konflikcie zarówno z `main_old`, jak i z `main_new`,
    - `upper_clean` (na `lower`) zmienia `c.txt`: czysty wobec `lower` i `main_new`.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    c0 = _commit(repo, "a.txt", "start\n", "start")

    # main idzie do przodu podczas otwartego stosu
    main_old = _commit(repo, "a.txt", "zmiana na main\n", "main_old")

    # niższe piętro stosu odbite od wcześniejszego main
    _git(repo, "checkout", "-q", "-b", "lower", c0)
    lower = _commit(repo, "b.txt", "dolne pietro\n", "lower")

    # wyższe piętro w konflikcie z main, ale czyste wobec niższego piętra
    _git(repo, "checkout", "-q", "-b", "upper_conflict", lower)
    upper_conflict = _commit(repo, "a.txt", "zmiana w gornym pietrze\n", "upper_conflict")

    # wyższe piętro bez konfliktu z main
    _git(repo, "checkout", "-q", "-b", "upper_clean", lower)
    upper_clean = _commit(repo, "c.txt", "osobny plik\n", "upper_clean")

    # scalenie niższego piętra do main
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge lower", "lower")
    main_new = _git(repo, "rev-parse", "HEAD")

    return repo, {
        "c0": c0,
        "main_old": main_old,
        "main_new": main_new,
        "lower": lower,
        "upper_conflict": upper_conflict,
        "upper_clean": upper_clean,
    }


def _should_ping(repo, before, after, pr_ref, draft, has_before=1, only_pr=""):
    env = {**os.environ, "GIT_REPO": str(repo), "ONLY_PR": only_pr}
    res = subprocess.run(
        ["bash", "-c",
         f'source "{SCRIPTS}/conflicts.sh"; should_ping_conflict "$1" "$2" "$3" "$4" "$5"',
         "bash", before, after, pr_ref, draft, str(has_before)],
        capture_output=True, text=True, cwd=ROOT, env=env,
    )
    assert res.returncode in (0, 1), res.stderr
    return res.returncode == 0


def test_przestawienie_bazy_w_stosie_wykrywa_konflikt_gotowego_pr(tmp_path):
    repo, sha = _stack_repo(tmp_path)
    # Jak w #550: wobec starej bazy (lower) czysto, po przestawieniu na main_new konflikt.
    assert _should_ping(repo, sha["lower"], sha["main_new"], sha["upper_conflict"],
                        draft="false", only_pr="550")
    # Szkic po przestawieniu w konflikt też dostaje ping.
    assert _should_ping(repo, sha["lower"], sha["main_new"], sha["upper_conflict"],
                        draft="true", only_pr="550")


def test_przestawienie_bazy_bez_konfliktu_milczy(tmp_path):
    repo, sha = _stack_repo(tmp_path)
    assert not _should_ping(repo, sha["lower"], sha["main_new"], sha["upper_clean"],
                            draft="false", only_pr="550")
    assert not _should_ping(repo, sha["lower"], sha["main_new"], sha["upper_clean"],
                            draft="true", only_pr="550")


def test_przestawienie_bazy_bez_starego_commitu_tez_lapie_konflikt(tmp_path):
    repo, sha = _stack_repo(tmp_path)
    # Nawet gdy starego commitu usuniętej gałęzi piętra nie da się pobrać,
    # konflikt z nową bazą musi zostać wykryty.
    assert _should_ping(repo, "", sha["main_new"], sha["upper_conflict"],
                        draft="false", has_before=0, only_pr="550")
    assert not _should_ping(repo, "", sha["main_new"], sha["upper_clean"],
                            draft="false", has_before=0, only_pr="550")


def test_push_do_main_nie_powtarza_pingu_dla_starego_konfliktu(tmp_path):
    repo, sha = _stack_repo(tmp_path)
    # Przy zwykłym pushu do main PR, który był w konflikcie już z main_old,
    # nie dostaje drugiego pingu — właśnie dlatego #550 nie złapał bieg po pushu.
    assert not _should_ping(repo, sha["main_old"], sha["main_new"], sha["upper_conflict"],
                            draft="false", only_pr="")
    # Natomiast przejście z czystego (c0) w konflikt (main_old) daje ping.
    assert _should_ping(repo, sha["c0"], sha["main_old"], sha["upper_conflict"],
                        draft="false", only_pr="")


def test_komentarz_rozroznia_push_i_zmiane_bazy():
    out_push = subprocess.run(
        ["bash", "-c", f'source "{SCRIPTS}/conflicts.sh"; BASE=main ONLY_PR="" conflict_comment jan ""'],
        check=True, capture_output=True, text=True, cwd=ROOT,
    ).stdout
    out_retarget = subprocess.run(
        ["bash", "-c", f'source "{SCRIPTS}/conflicts.sh"; BASE=main ONLY_PR=550 conflict_comment jan ""'],
        check=True, capture_output=True, text=True, cwd=ROOT,
    ).stdout
    assert "push do `main`" in out_push
    assert "zmiana bazy na `main`" in out_retarget


def test_workflow_slucha_zmiany_bazy_bezpiecznie():
    text = WORKFLOW.read_text()
    assert "pull_request_target:" in text
    assert "edited" in text
    assert "github.event.changes.base.ref.from != null" in text
    assert "github.event.pull_request.base.ref != 'stable'" in text
    # Zasada 9: checkout wyłącznie z main i tylko skrypty.
    assert "ref: main" in text
    assert "sparse-checkout: .github/scripts" in text
