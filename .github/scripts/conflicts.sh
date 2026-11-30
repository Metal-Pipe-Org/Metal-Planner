# Ping autorów PR-ów, które push do ich bazy albo zmiana bazy właśnie wpędziły
# w konflikt — do `main` albo do niższego piętra stosu (#418, #571) — na
# Discordzie i komentarzem pod PR-em. Wołający robi `source`
# (razem z discord.sh i drafts.sh) i woła `ping_new_conflicts`; resztę
# bierze z env:
#
#   GH_TOKEN  token z `pull-requests: write` (zdejmuje prośby o recenzję)
#             i `contents: write` (przestawia PR na wersję roboczą, #417,
#             zob. drafts.sh); tylko w jobie, który nie uruchamia kodu z PR-ów
#   REPO      `właściciel/repozytorium`
#   BASE      gałąź, która dostała push, albo nowa baza PR-a przy zmianie bazy;
#             domyślnie `main`
#   ONLY_PR   opcjonalnie numer jednego PR-a, któremu właśnie zmieniła się baza
#             (`edited` z `changes.base.ref.from`); puste przy pushu do BASE
#   BEFORE    BASE przed pushem (`github.event.before`) albo stara baza przed
#             przestawieniem (`github.event.changes.base.sha.from`)
#   AFTER     BASE po pushu (`github.sha` przy `push`, `github.event.after`
#             przy `synchronize` PR-a z tej gałęzi) albo nowa baza
#             (`github.event.pull_request.base.sha` przy `edited`)
#   GIT_REPO  klon repo z historią, w którym liczymy konflikty; domyślnie `.`
#   DRY_RUN   `1` = tylko wypisz, co by poszło na Discorda, co by zdjęto
#             i co by wróciło do wersji roboczej;
#             do sprawdzenia na prawdziwych PR-ach tokenem tylko do odczytu
#
# Wołający pobiera ten plik z `main`, tak jak skrypt Discorda.

# conflicts_with BAZA PR — kod 0, gdy PR ma konflikt z BAZĄ, 1, gdy nie ma.
# Liczymy to samo, co GitHub przy merge'u, ale lokalnie i dla dowolnej bazy:
# `mergeable` z API mówi tylko o obecnej bazie, a my porównujemy dwa stany.
# Inny błąd niż konflikt (np. brak commita) wywraca bieg pod `set -e`, zamiast
# udawać, że konfliktu nie ma.
conflicts_with() {
  local rc=0
  git -C "${GIT_REPO:-.}" merge-tree --write-tree "$1" "$2" > /dev/null || rc=$?
  case $rc in
    0) return 1 ;;
    1) return 0 ;;
    *) echo "::error::merge-tree $1 $2 zakończył się kodem $rc." >&2; exit "$rc" ;;
  esac
}

# should_ping_conflict PRZED PO REF_PR SZKIC MA_PRZED — kod 0, gdy PR trzeba
# oznaczyć jako w nowym konflikcie (i gotowy PR cofnąć do wersji roboczej).
#
# Przy pushu do bazy (ONLY_PR puste) wymaga przejścia: brak konfliktu z PRZED
# i konflikt z PO, żeby jeden konflikt nie pingował przy każdym kolejnym merge'u.
# Przy zmianie bazy (ONLY_PR ustawione, np. automatyczne przestawienie bazy
# w stosie po scaleniu niższego piętra, #571):
#  • gotowy PR w konflikcie z nową bazą wraca do wersji roboczej zawsze;
#  • wersja robocza dostaje ping przy przejściu w konflikt względem starej
#    bazy (albo zawsze przy konflikcie z nową, gdy starego commitu bazy nie
#    da się pobrać).
should_ping_conflict() {
  local before=$1 after=$2 pr_ref=$3 draft=$4 has_before=${5:-1}

  conflicts_with "$after" "$pr_ref" || return 1
  if [ -n "${ONLY_PR:-}" ]; then
    [ "$draft" != true ] && return 0
    [ "$has_before" != 1 ] && return 0
  else
    [ "$has_before" = 1 ] || return 1
  fi
  ! conflicts_with "$before" "$pr_ref"
}

# conflict_comment AUTOR KTO — komentarz pod PR-em wersji roboczej, który
# push do bazy albo zmiana bazy wpędziły w konflikt. Gotowy PR dostaje zamiast
# niego DRAFT_ON_CONFLICT z drafts.sh przy przestawieniu. KTO — zdjęte prośby
# o recenzję (z `**`), pusty, gdy żadnych nie było.
conflict_comment() {
  local cause="push do \`${BASE:-main}\` wpędził"
  [ -z "${ONLY_PR:-}" ] || cause="zmiana bazy na \`${BASE:-main}\` wpędziła"
  printf '⚔️ @%s, %s ten PR w konflikt z bazą. Rozwiąż konflikt (scal `%s` do swojej gałęzi albo zrób rebase), a potem oznacz PR jako gotowy („Ready for review”) — to uruchomi ocenę Claude'"'"'a.' \
    "$1" "$cause" "${BASE:-main}"
  [ -z "$2" ] || printf ' Prośby o recenzję zdjęte (%s) — po rozwiązaniu konfliktu poproś o recenzję od nowa.' "$2"
}

# ping_conflict N TYTUŁ LINK AUTOR SZKIC UŻYTKOWNICY ZESPOŁY — mówi autorowi
# PR-a w konflikcie, co ma zrobić, na GitHubie (komentarz) i na Discordzie
# (ping), zdejmuje prośby o recenzję, jeśli jakieś czekają, a gotowy PR
# przestawia na wersję roboczą.
ping_conflict() {
  local n=$1 title=$2 url=$3 author=$4 draft=$5 users=${6:-} teams=${7:-}
  local who desc="" rc fail=0

  who=$(jq -rn --arg u "$users" --arg t "$teams" \
    '[($u | split(",") | map(select(. != "") | "**" + . + "**"))[],
      ($t | split(",") | map(select(. != "") | "zespół **" + . + "**"))[]] | join(", ")')
  if [ -n "$who" ]; then
    desc="Prośby o recenzję zdjęte ($who)"
  fi

  if [ "${DRY_RUN:-}" = 1 ]; then
    echo "[na sucho] #$n: nowy konflikt; wysłałbym:"
    echo "  @$author"
    echo "  Konflikt z ${BASE:-main}: #$n $title"
    [ -z "$desc" ] || echo "  $desc"
    if [ "$draft" = true ]; then
      echo "  i napisałbym pod PR-em: $(conflict_comment "$author" "$who")"
    else
      echo "  i przestawiłbym PR na wersję roboczą z komentarzem: $DRAFT_ON_CONFLICT"
    fi
    return 0
  fi

  # Niezdjęta prośba nikogo drugi raz nie zawoła, bo ping zależy od przejścia
  # w konflikt, nie od prośby — więc wiadomość wychodzi i bez zdjęcia.
  drop_review_requests "$n" "$users" "$teams"

  # Autor ma się dowiedzieć i z GitHuba, i z Discorda: gotowy PR dostaje
  # komentarz przy przestawieniu, wersja robocza — osobny.
  rc=1
  if [ "$draft" != true ]; then
    rc=0
    to_draft "$n" "$DRAFT_ON_CONFLICT${who:+ Prośby o recenzję zdjęte ($who) — po rozwiązaniu konfliktu poproś o recenzję od nowa.}" \
      || rc=$?
  fi
  case $rc in
    0|3) desc="PR wraca do wersji roboczej${desc:+. $desc}"
         [ "$rc" = 0 ] || fail=1 ;;
    1) gh pr comment "$n" --repo "$REPO" --body "$(conflict_comment "$author" "$who")" || fail=1 ;;
    *) fail=1 ;;
  esac

  echo "#$n: nowy konflikt z ${BASE:-main}${who:+ — zdjęte prośby o recenzję: $users $teams}" \
    | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
  discord_send warn "" "⚔️ Konflikt z ${BASE:-main}: #$n $title" "$url" "$desc" "" "$author"
  return "$fail"
}

# ping_new_conflicts
#
# Bierzemy wszystkie otwarte PR-y do BASE (albo jeden wskazany przez ONLY_PR
# przy zmianie bazy): zatwierdzony PR albo PR bez recenzentów też ktoś chce
# zmergować, a w konflikcie GitHub nie puszcza jego automatów (#245), więc bez
# pingu nikt się nie dowie. Szkice też, bo wersja robocza to zwykły etap PR-a
# (#349): poprawki po ocenie czy recenzji, które przed powrotem do gotowych
# i tak muszą się zmieścić na bazie.
#
# Ping idzie tylko przy przejściu: PR nie miał konfliktu ze starą bazą,
# a z nową ma. Jeden konflikt to jeden ping, a nie ping po każdym kolejnym
# merge'u, i nie musimy niczego zapamiętywać między biegami. Oba stany liczy
# `merge-tree` tak samo, więc przejście nie wynika z różnicy dwóch metod,
# a bieg nie czeka, aż GitHub policzy `mergeable`. Za nową bazę bierzemy
# commit z pushu (albo nową bazę ze zdarzenia zmiany bazy), nie obecny czubek:
# inaczej dwa szybkie merge'e dałyby ten sam konflikt w obu biegach.
#
# Zdjęcie próśb o recenzję zostaje: recenzent nie traci czasu na PR, który
# i tak się jeszcze zmieni, a autor po rozwiązaniu konfliktu prosi od nowa.
#
# Którym merge'em konflikt powstał, nie piszemy: autorowi do rozwiązania
# konfliktu niepotrzebne.
ping_new_conflicts() {
  local prs=() refs=() line n f failed=0 has_before=1 before=${BEFORE:-} git=(git -C "${GIT_REPO:-.}")
  local jq_row='[(.number | tostring), .title, .html_url, .user.login, (.draft | tostring),
     (.requested_reviewers | map(.login) | join(",")),
     (.requested_teams | map(.slug) | join(","))]
    | join("\u001f")'

  if [ -n "${ONLY_PR:-}" ]; then
    while IFS= read -r line; do
      [ -n "$line" ] && prs+=("$line")
    done < <(gh api "repos/$REPO/pulls/$ONLY_PR" --jq "select(.state == \"open\") | $jq_row")
  else
    while IFS= read -r line; do
      prs+=("$line")
    done < <(gh api --paginate "repos/$REPO/pulls?state=open&base=$(jq -rn --arg b "${BASE:-main}" '$b | @uri')&per_page=100" --jq ".[] | $jq_row")
  fi

  [ ${#prs[@]} -gt 0 ] || return 0

  # Pola dzieli znak \x1f, nie tabulator: `read` skleja kolejne tabulatory,
  # więc pusta lista osób przesunęłaby zespoły na jej miejsce.
  for line in "${prs[@]}"; do
    n=${line%%$'\x1f'*}
    refs+=("+refs/pull/$n/head:refs/remotes/pr/$n")
  done
  "${git[@]}" fetch -q --no-tags origin "$AFTER" "${refs[@]}"

  # Bez starej bazy przy pushu nie da się powiedzieć, co jest nowym konfliktem:
  # przy pierwszym pushu `before` to same zera, a po nadpisaniu historii (np.
  # „Rebase stack”) stary commit bywa już nieosiągalny. Wtedy milczymy, zamiast
  # pingować o każdy konflikt od nowa — przegapiony ping to mniejsze zło niż
  # powtórka dla wszystkich, a GitHub i tak pokazuje konflikt na stronie PR-a.
  # Przy zmianie bazy (ONLY_PR) stary commit (np. z usuniętej gałęzi scalonego
  # piętra) też bywa nieosiągalny — wtedy sprawdzamy konflikt z nową bazą.
  if [ -z "${before//0/}" ] \
      || ! "${git[@]}" fetch -q --no-tags origin "$before" 2> /dev/null \
      || ! "${git[@]}" cat-file -e "$before^{commit}" 2> /dev/null; then
    has_before=0
    if [ -z "${ONLY_PR:-}" ]; then
      echo "::warning::Brak poprzedniego ${BASE:-main} ($before) — nie da się ustalić nowych konfliktów, pomijam."
      return 0
    fi
    echo "::warning::Brak poprzedniej bazy ($before) dla #$ONLY_PR — sprawdzam konflikt względem nowej bazy ${BASE:-main}."
  fi

  for line in "${prs[@]}"; do
    IFS=$'\x1f' read -r -a f <<<"$line"
    n=${f[0]}
    if should_ping_conflict "$before" "$AFTER" "refs/remotes/pr/$n" "${f[4]}" "$has_before"; then
      # Błąd przy jednym PR-ze nie zatrzymuje pingów do pozostałych.
      ping_conflict "${f[@]}" || failed=1
    fi
  done

  [ "$failed" = 0 ]
}
