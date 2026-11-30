# Progi ciszy (DAYS_QUIET, DAYS_GRACE, DAYS_REVIEW), etykieta LABEL_STALE i etykiety stanu
# PR-a (LABEL_PR_AUTHOR, LABEL_PR_HUMAN) są w config.sh.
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
# Samo przypięcie do sprintu ani nadanie/zdjęcie "PR in progress" nie są
# aktywnością: po ich zdjęciu/zamknięciu licznik liczy od ostatniej prawdziwej
# aktywności (#473, #485).

# Ostatnia aktywność (sekundy od epoki) — wspólna definicja dla
# `stale_action` i `quiet_days`. Aktywność to założenie, wpis człowieka, PR
# podpięty do zgłoszenia (`connected` — przez słowo zamykające albo ręcznie;
# samo wspomnienie `cross-referenced` z innego PR-a nie jest aktywnością, #485),
# nadanie etykiety "merged - is it ok?" (także przez bota z issue-labels.yml,
# #485) i ponowne otwarcie przez człowieka (uzasadnienie w stale-issues.yml).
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
'

# Decyzja o zgłoszeniu albo PR-ze po ciszy, wspólna dla biegów dziennych
# (stale-issues.yml, stale-prs.yml) i natychmiastowego zdejmowania etykiety
# (stale-unlabel.yml). Wołający robi `source`; plik bierze z `main`.
#
# stale_action ZGŁOSZENIE.json OŚ_CZASU.json ZNACZNIK ETYKIETA DNI_CISZY DNI_ŁASKI
#
# ZGŁOSZENIE.json to odpowiedź API zgłoszeń albo PR-ów — potrzebne są tylko
# `created_at` i `labels`, a oba API je mają. Oś czasu jest wspólna
# (`issues/N/timeline`). Wypisuje jedno z: ping / close / unlabel / none.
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
    --slurpfile i "$1" --slurpfile t "$2" \
    --arg marker "$3" --arg label "$4" \
    --argjson quiet "$5" --argjson grace "$6" "$STALE_JQ"'
      $i[0] as $issue | $t[0] as $events |
      last_active($issue; $events) as $active
      | ([$events[]
          | select(.event == "commented" and .user.type == "Bot" and (.body | contains($marker)))
          | .created_at | ts] | max) as $ping
      | (any($issue.labels[]; .name == $label)) as $labeled
      | (([$events[] | select(.event == "labeled" and .label.name == $label)]
          | last | .actor.type // "") == "Bot") as $bot_labeled
      | if $issue.pull_request == null and any($issue.labels[]; .name == "PR in progress") then
          (if $labeled then "unlabel" else "none" end)
        elif $ping != null and $ping > $active then
          (if now - $ping >= $grace * 86400 then "close" else "none" end)
        elif now - $active >= $quiet * 86400 then "ping"
        elif $labeled and ($ping != null or $bot_labeled) then "unlabel"
        else "none" end'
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
