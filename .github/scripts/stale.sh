# Progi ciszy (CLOSED_QUIET, DAYS_QUIET, DAYS_GRACE, DAYS_REVIEW), etykieta
# LABEL_STALE i etykiety stanu PR-a (LABEL_PR_AUTHOR, LABEL_PR_HUMAN) są
# w config.sh.
source "$(dirname "${BASH_SOURCE[0]}")/config.sh"
# Niewidoczny znacznik, po którym rozpoznajemy własne przypomnienie wśród
# innych komentarzy bota.
MARKER="<!-- stale-ping -->"
# Znacznik komentarza o spóźnionej recenzji (stale-prs.yml). Osobny od MARKER
# z rozmysłem: `stale_action` odlicza zamknięcie wyłącznie od MARKER, więc
# komentarz do recenzentów nigdy nie uruchomi zamykania PR-a po stronie autora.
MARKER_REVIEW="<!-- stale-review-ping -->"

# Stan PR-a z etykiety stanu (pr-state.yml): stale z komentarzem do autora
# i zamknięciem dotyczy tylko PR-ów, w których ruch ma autor. PR czekający na
# recenzję człowieka nie jest zamykany nigdy — to recenzent zwleka, więc nie ma
# powodu straszyć autora zamknięciem. Dostaje za to "stale" już po DAYS_REVIEW
# dniach ciszy i codzienne pingi recenzentów (uzasadnienie w stale-prs.yml).
# Etykiety: LABEL_PR_AUTHOR i LABEL_PR_HUMAN z config.sh.
#
# Kamień milowy (sprint) w stanie open i etykieta "PR in progress" (na
# zgłoszeniu) chronią przed ciszą tak samo jak "external blocked": dopóki są,
# licznik jest wstrzymany (nie ma przypomnień ani zamknięcia, a "stale" znika).
# Samo przypięcie do sprintu nie jest aktywnością, a "PR in progress" jest nią
# tylko wtedy, gdy nadał ją bot z issue-labels.yml, czyli w chwili, gdy PR
# z `Closes` albo `Refs` zaczął pracę nad zgłoszeniem (#599). Po zdjęciu
# etykiety albo zamknięciu sprintu licznik liczy od ostatniej aktywności.

# Ostatnia aktywność (sekundy od epoki) — wspólna definicja dla
# `stale_action`, `closed_since` i `quiet_days`. Aktywność to:
#  • założenie,
#  • wpis człowieka,
#  • PR, który pracuje nad zgłoszeniem: ma `Closes` albo `Refs` (wtedy bot
#    z issue-labels.yml nadaje "PR in progress", #599) albo jest podpięty
#    w „Development” (`connected`). Samo wspomnienie `cross-referenced`
#    z innego PR-a aktywnością nie jest (#485),
#  • scalenie takiego PR-a — nadanie "merged - is it ok?", także przez bota
#    z issue-labels.yml (#485),
#  • ponowne otwarcie przez człowieka (uzasadnienie w stale-issues.yml).
# W PR-ze dochodzi to, co znaczy, że PR żyje: recenzja i komentarz w kodzie
# człowieka, commit (data commitera — oś czasu nie zapisuje samego pushu),
# force push, „Ready for review” i prośba o recenzję od człowieka.
# W zgłoszeniach tych zdarzeń nie ma, więc dla nich nic się nie zmienia.
STALE_JQ='
  def ts: fromdateiso8601;
  def last_active($issue; $events):
    [$issue.created_at | ts]
    + [$events[]
       | select(
           (.event == "commented" and .user.type != "Bot")
           or .event == "connected"
           or (.event == "labeled" and .label.name == "PR in progress" and .actor.type == "Bot")
           or (.event == "labeled" and .label.name == "merged - is it ok?")
           or (.event == "reopened" and .actor.type != "Bot")
           or (.event == "reviewed" and .user.type != "Bot")
           or .event == "committed"
           or ((.event == "head_ref_force_pushed"
                or .event == "ready_for_review"
                or .event == "review_requested") and .actor.type != "Bot"))
       | (.created_at // .submitted_at // .committer.date)
       # Niewysłana recenzja nie ma daty — i nie jest aktywnością.
       | select(. != null) | ts]
    + [$events[]
       | select(.event == "line-commented") | .comments[]?
       | select(.user.type != "Bot") | .created_at | ts]
    | max;
  # Ile dat zamknięć (lista ISO z `closed_completed`) wypada po ostatniej
  # aktywności.
  def closed_after($active; $dates): [$dates[] | ts | select(. > $active)] | length;
'

# Decyzja o zgłoszeniu albo PR-ze po ciszy, wspólna dla biegów dziennych
# (stale-issues.yml, stale-prs.yml) i natychmiastowego zdejmowania etykiety
# (stale-unlabel.yml). Wołający robi `source`; plik bierze z `main`.
#
# stale_action ZGŁOSZENIE.json OŚ_CZASU.json ZNACZNIK ETYKIETA PRÓG DNI_ŁASKI [ZAMKNIĘTE.json]
#
# ZGŁOSZENIE.json to odpowiedź API zgłoszeń albo PR-ów — potrzebne są tylko
# `created_at` i `labels`, a oba API je mają. Oś czasu jest wspólna
# (`issues/N/timeline`). Wypisuje jedno z: ping / close / unlabel / none.
#
# Ciszę mierzymy na dwa sposoby (#599):
#  • z ZAMKNIĘTE.json (zgłoszenia, lista z `closed_completed`) — liczbą
#    zgłoszeń zamkniętych jako ukończone od ostatniej aktywności. "ping", gdy
#    przekroczy PRÓG; "close", gdy po przypomnieniu przekroczy PRÓG × 2 i od
#    przypomnienia minie DNI_ŁASKI dni. Czas liczony w zamkniętych, a nie
#    w dniach, mówi „zajmujemy się metalem, a o tym zapomnieliśmy”: gdy
#    zespół stoi, nic nie robi się stale;
#  • bez niego (PR-y) — dniami: "ping" po PRÓG dniach ciszy, "close" po
#    DNI_ŁASKI dniach od przypomnienia.
#
# Zgłoszenie z etykietą "PR in progress" ma wstrzymany licznik (#485): nigdy
# nie dostaje przypomnienia ani zamknięcia, a jeśli ma "stale", zwraca
# "unlabel".
#
# "unlabel" także wtedy, gdy etykietę nadał bot, a nie ma po niej przypomnienia
# do autora (ZNACZNIK): to etykieta ze spóźnionej recenzji, a PR wrócił do
# autora. Nie może zacząć odliczać zamknięcia, bo tego nie zrobił autor.
# Etykieta nadana ręcznie przez człowieka zostaje jak dotąd.
stale_action() {
  jq -nr \
    --slurpfile i "$1" --slurpfile t "$2" --slurpfile c "${7:-/dev/null}" \
    --arg marker "$3" --arg label "$4" \
    --argjson quiet "$5" --argjson grace "$6" "$STALE_JQ"'
      $i[0] as $issue | $t[0] as $events |
      last_active($issue; $events) as $active
      | (if $c[0] == null then null else closed_after($active; $c[0]) end) as $closed
      | ([$events[]
          | select(.event == "commented" and .user.type == "Bot" and (.body | contains($marker)))
          | .created_at | ts] | max) as $ping
      | (any($issue.labels[]; .name == $label)) as $labeled
      | (([$events[] | select(.event == "labeled" and .label.name == $label)]
          | last | .actor.type // "") == "Bot") as $bot_labeled
      | if $issue.pull_request == null and any($issue.labels[]; .name == "PR in progress") then
          (if $labeled then "unlabel" else "none" end)
        elif $ping != null and $ping > $active then
          (if now - $ping >= $grace * 86400 and ($closed == null or $closed > $quiet * 2)
           then "close" else "none" end)
        elif (if $closed == null then now - $active >= $quiet * 86400 else $closed > $quiet end)
        then "ping"
        elif $labeled and ($ping != null or $bot_labeled) then "unlabel"
        else "none" end'
}

# closed_since ZGŁOSZENIE.json OŚ_CZASU.json ZAMKNIĘTE.json — ile zgłoszeń
# zamknięto jako ukończone od ostatniej aktywności. Liczba do komunikatów.
closed_since() {
  jq -nr --slurpfile i "$1" --slurpfile t "$2" --slurpfile c "$3" "$STALE_JQ"'
    closed_after(last_active($i[0]; $t[0]); $c[0])'
}

# closed_completed OD — daty zamknięcia (ISO) zgłoszeń zamkniętych jako
# ukończone, jako tablica JSON. Bez PR-ów i bez „not planned” czy duplikatów:
# liczy się tylko zrobiona praca. OD (ISO) to założenie najstarszego
# rozpatrywanego zgłoszenia: wcześniej nie ma jego aktywności, więc starsze
# zamknięcia nic nie zmieniają, a bez granicy pobieralibyśmy całą historię
# repo. `since` filtruje po ostatniej zmianie, a zamknięcie jest zmianą, więc
# żadne zamknięcie po OD nie odpada.
closed_completed() {
  gh api --paginate "repos/$REPO/issues?state=closed&since=$1&per_page=100" \
    --jq '.[] | select((.pull_request | not) and .state_reason == "completed") | .closed_at' \
    | jq -nR '[inputs]'
}

# issue_owners ZGŁOSZENIE.json — kogo woła przypomnienie o zgłoszeniu, jako
# `@login` po spacji: przypisanych, bo mają je na sobie, a bez nich autora,
# który najlepiej wie, czy temat jest potrzebny (#599). Tak samo woła
# codzienne podsumowanie (daily-digest.yml).
issue_owners() {
  jq -r 'if (.assignees | length) > 0 then [.assignees[].login] else [.user.login] end
         | map("@" + .) | join(" ")' "$1"
}

# quiet_days ZGŁOSZENIE.json OŚ_CZASU.json — pełne dni od ostatniej
# aktywności. Na nim stale-prs.yml odmierza przypomnienia dla recenzentów.
quiet_days() {
  jq -nr --slurpfile i "$1" --slurpfile t "$2" "$STALE_JQ"'
    ((now - last_active($i[0]; $t[0])) / 86400 | floor)'
}

# remove_stale NUMER — zdejmuje etykietę po świeżym odczycie. Migawka z
# początku biegu bywa już nieaktualna (stale-unlabel.yml mógł ją zdjąć), a
# zdjęcie brakującej etykiety kończy się błędem. Idzie przez API zgłoszeń,
# bo to ono trzyma etykiety i zgłoszeń, i PR-ów — jedna droga dla obu.
remove_stale() {
  if [ "$(gh api "repos/$REPO/issues/$1/labels" --jq "any(.[]; .name == \"$LABEL_STALE\")")" = true ]; then
    gh api -X DELETE "repos/$REPO/issues/$1/labels/$LABEL_STALE" --silent
  fi
}
