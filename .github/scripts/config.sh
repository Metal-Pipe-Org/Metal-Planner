# Ustawienia automatów repo w jednym miejscu (#392): progi ciszy i słowa,
# które rozpoznają workflowy. Wczytują go same skrypty z tego katalogu
# (`source` na ich początku), więc workflow, który robi `source` na stale.sh,
# refs.sh, guard.sh czy pr-state.sh, dostaje te wartości bez dodatkowego kroku.
# Workflowy pobierają skrypty z `main`, więc zmiana działa po merge'u — PR nie
# zmieni tych wartości dla własnych biegów.
#
# Czego stąd zmienić się nie da:
# - godzin biegów (`cron:` w stale-issues.yml, stale-prs.yml,
#   daily-digest.yml) — GitHub czyta harmonogram wprost z pliku workflowu;
# - wstępnego sita w `if:` (wołanie `@claude`, etykieta `stale`) — wyrażenie
#   liczy się przed checkoutem, więc pliku nie widzi. Tam stoi kopia
#   literału; test tests/test_konfiguracja_automatow.py pilnuje, żeby była
#   taka sama jak tutaj.
#
# Format: zwykłe przypisania basha, bez spacji wokół `=`.

# --- Cisza w zgłoszeniach i PR-ach (stale-issues.yml, stale-prs.yml,
# stale-unlabel.yml, issue-labels.yml) ---
# Zgłoszenie: gdy od ostatniej aktywności w nim zamkniemy jako ukończone
# więcej niż tyle innych zgłoszeń, dostaje etykietę i komunikat. Gdy po
# komunikacie liczba przekroczy dwa razy tyle, zamyka się — ale najwcześniej
# DAYS_GRACE dni po komunikacie (#599).
CLOSED_QUIET=25
# PR czekający na autora: po tylu dniach ciszy przypomnienie i etykieta.
DAYS_QUIET=14
# Gwarantowany czas na odpowiedź po przypomnieniu: PR bez odpowiedzi zamyka
# się po tylu dniach, zgłoszenie najwcześniej po tylu (patrz CLOSED_QUIET).
DAYS_GRACE=7
# PR czekający na recenzję człowieka (LABEL_PR_HUMAN) ma osobny, krótszy próg:
# po tylu dniach ciszy dostaje etykietę, jednorazowy komentarz z @-oznaczeniem
# recenzentów, a potem codzienny ping na Discordzie. Nigdy nie jest zamykany.
DAYS_REVIEW=3
LABEL_STALE="stale"

# --- Etykiety stanu PR-a (pr-state.sh, stale.sh) ---
LABEL_PR_AUTHOR="waiting for author"
LABEL_PR_CLAUDE="waiting for claude review"
LABEL_PR_HUMAN="waiting for human review"
LABEL_PR_OTHER="waiting for other PR"

# --- Wołanie Claude'a (guard.sh, claude-issue.yml, claude-review-pr.yml) ---
CLAUDE_MENTION="@claude"
# Gałąź solvera to `<przedrostek><numer zgłoszenia>`, a jej robocze odnogi
# `<przedrostek><numer>-run<id biegu>`.
CLAUDE_BRANCH_PREFIX="claude/issue-"

# --- Cotygodniowe sprzątanie (sprzatanie.yml, sprzatanie.sh, #531) ---
# Zgłoszenie, z którego wziął się automat; zgłoszenia tygodniowe podają je
# jako źródło. Każdy bieg zakłada własne zgłoszenie, a PR zamyka to nowe.
SPRZATANIE_ZGLOSZENIE=531
# Kolejka opiekunów (loginy GitHuba, rozdzielone spacją): co tydzień
# następny, po kolei. Opiekun dostaje przypisanie do nowego zgłoszenia
# i zakłada PR, więc musi mieć w repo prawo zapisu.
SPRZATANIE_OPIEKUNOWIE="EgorexW SzymonEls"
# Poniedziałek tygodnia pierwszego opiekuna z listy (RRRR-MM-DD).
SPRZATANIE_START="2026-11-30"
# Typ i etykieta zgłoszenia tygodniowego; gdy GitHub któregoś nie przyjmie,
# zgłoszenie i tak powstaje, a log biegu o tym mówi.
SPRZATANIE_TYP="Task"
SPRZATANIE_ETYKIETA="claude"
# Gałąź sprzątania to `<przedrostek><id obszaru>-<data>`.
SPRZATANIE_GALAZ="sprzatanie/"
# Bramka: najwyżej tyle zmienionych linii (dodane + usunięte)…
SPRZATANIE_MAX_LINII=200
# …a usuniętych co najmniej tyle razy więcej niż dodanych.
SPRZATANIE_USUNIETE_NA_DODANE=3
# Plik obszaru jest zajęty (obszar w tym tygodniu odpada przed Claude'em),
# gdy otwarty PR go usuwa, przenosi albo zmienia co najmniej tyle procent
# jego linii.
SPRZATANIE_ZAJETY_PROCENT=25
# Początki ścieżek, których sprzątanie nie rusza nigdy, nawet gdyby trafiły
# na listę obszaru. Rozdzielone spacją.
SPRZATANIE_ZAKAZANE=".github/ .claude/ CLAUDE.md docs/ settings.json settings.schema.json requirements Dockerfile docker/ docker-compose.yml data/"

# --- Słowa wskazujące zgłoszenie w PR-ze (refs.sh, syntax.sh) ---
# Słowo przed `#numer` w tytule albo opisie, bez względu na wielkość liter.
# Rozdzielone `|`; same litery, a w słowie z kilku wyrazów zwykła spacja
# (przed numerem może stać dowolny odstęp i dwukropek).
# Zamyka zgłoszenie po merge'u (ścieżka A w issue-labels.yml) — te same słowa,
# które rozumie GitHub:
REFS_CLOSE_WORDS="close|closes|closed|fix|fixes|fixed|resolve|resolves|resolved"
# Tylko wskazuje zgłoszenie, bez zamykania (ścieżka B):
REFS_MENTION_WORDS="ref|refs|related to|relates to|part of|dotyczy"
