# Workflow GitHuba

Krótka mapa automatów w `.github/workflows/` i zasad, których trzeba pilnować
przy dokładaniu nowych. Szczegóły i uzasadnienia siedzą w komentarzach na
początku każdego pliku. Jak z nich korzystać na co dzień i kiedy celowo
milczą, opisuje [CONTRIBUTING.md](../CONTRIBUTING.md).

## Co jest

| Plik | Co robi |
|---|---|
| `claude-review-pr.yml` | Ocena PR-a przez Claude'a przy otwarciu i przy każdym wyjściu z wersji roboczej, do każdej bazy — także PR-a w stosie (zasada 17); wynik nowym komentarzem i pingiem autora; nowa ocena zwija starsze do samego werdyktu. Ocena jest przyrostowa: zaczyna od tego, co w zmianach PR-a doszło od commitu poprzedniej oceny, a Claude sam decyduje, czy przejrzeć cały PR. Po ocenie workflow rozstrzyga o zatwierdzeniach ludzi — zostają albo są cofane (zasada 13), a na koniec stawia na ocenianym commicie wymagany status „Ocena Claude'a” (zasada 14). Kształt oceny: `.claude/commands/review-pr.md`, reguły zatwierdzeń: `.github/scripts/approvals.sh`. |
| `claude-issue.yml` | Solver: `@claude` pod zgłoszeniem, praca na gałęzi `claude/issue-<numer>`. |
| `sprzatanie.yml` | Co tydzień, w nocy z niedzieli na poniedziałek (i ręcznie, z wyborem obszaru albo „na sucho”): sprzątanie jednego obszaru z `.github/sprzatanie-obszary.json` (#531). Obszar z kolejki po numerze tygodnia, z pominięciem wstrzymanych i tych, których plik otwarty PR usuwa, przenosi albo mocno przepisuje. Claude usuwa martwy kod, scala duble i usuwa nieaktualne testy według `.claude/commands/sprzatanie.md` (z `main`) i wspólnych zasad z `.claude/rules/porzadek.md`; nie wypycha i nie ma `gh`. Potem bramka bez Claude'a: tylko pliki obszaru, nic z zakazanych ścieżek, najwyżej 200 zmienionych linii z wyraźną przewagą usuniętych, każdy test zielony na `main` dalej zielony (czerwonych nie wolno usuwać) i żadnej nowej kolizji z otwartym PR-em — ani konfliktu, ani usuniętej nazwy, której PR używa. Każdy bieg, w każdym wyniku, zakłada otwarte zgłoszenie tygodnia przypisane do opiekuna (typ Task i etykieta `claude`; gdy GitHub któregoś nie przyjmie, zgłoszenie i tak powstaje, a log biegu o tym mówi), z wynikiem w tytule i źródłem („z #531”) w treści, oraz pinguje opiekuna na Discordzie z linkiem do tego zgłoszenia. Zmiana przeszła bramkę: „Sprzątanie: <obszar> (tydzień NN)”, gałąź `sprzatanie/<obszar>-<data>`, w zgłoszeniu co usunięte i dlaczego, wynik testów i link, który zakłada gotowy PR z `Closes #<zgłoszenie tygodnia>`; PR zakłada opiekun i dalej to zwykły PR, a merge zamyka zgłoszenie. Odrzucona przez bramkę („… — odrzucone przez bramkę”): które warunki nie przeszły, z liczbami, skrót zmiany Claude'a i bieg, z którego zmianę da się pobrać przez 7 dni. Nic do sprzątania („… — nic do sprzątania”): uzasadnienie Claude'a. Brak wolnego obszaru („Sprzątanie (tydzień NN) — brak wolnego obszaru”): które obszary odpadły i przez który otwarty PR. Opiekunowie to stała kolejka w `config.sh`, co tydzień następny, licząc od tygodnia z poniedziałkiem 30.11.2026. Bieg na sucho wybiera obszar i opiekuna, a zgłoszenie, które by założył, tylko wypisuje w logu (`DRY_RUN=1`). Claude i testy biegną z tokenem do odczytu, wypchnięcie i zgłoszenie w osobnym jobie. Progi, kolejka opiekunów, typ i etykieta w `config.sh`, logika w `.github/scripts/sprzatanie.sh`. |
| `issue-labels.yml` | Etykiety stanu na zgłoszeniach wskazanych przez PR i zapasowe zamykanie po merge'u. Które zapisy (`Closes`, `Refs`, gałąź `claude/issue-N`…) liczą się jako wskazanie, rozstrzyga `.github/scripts/refs.sh`, wspólny z `pr-syntax.yml`. |
| `pr-syntax.yml` | „PR-y: składnia” (nazwy nie zmieniaj — można jej słuchać przez `workflow_run`). PR do `main` albo piętrowy (wydania do `stable` i PR-y botów pomija) musi wskazywać zgłoszenie tak, jak rozpoznaje to `issue-labels.yml`, a każdy wskazany numer musi być zgłoszeniem z autorem PR-a wśród assignees; etykieta `No Issue` zwalnia ze sprawdzenia. Inaczej: etykieta `wrong syntax`, komentarz z regułą, która nie przeszła, ping autora na Discordzie, a gotowy PR wraca do wersji roboczej. Komentarz tylko przy wejściu w błąd, zmianie powodu albo cofnięciu do wersji roboczej. Po poprawce etykieta schodzi, komentarz się zwija. Słucha też przypisań w zgłoszeniach. Potrzebuje `contents: write` (przestawienie na wersję roboczą, #417) — bezpieczne, bo kodu z PR-a nie pobiera. Znany wyścig: ocena Claude'a przy otwarciu i „Ready for review” rusza równolegle, więc PR cofnięty tu do wersji roboczej może jeszcze dostać ocenę. Logika w `.github/scripts/syntax.sh` (z `DRY_RUN=1`), szablon opisu w `.github/pull_request_template.md`. |
| `issue-triage.yml` | Etykieta `external` dla autorów spoza zespołu. |
| `stale-issues.yml` | Ciszę w zgłoszeniu mierzy liczbą zgłoszeń zamkniętych jako ukończone od jego ostatniej aktywności (`CLOSED_QUIET`). Ponad 25 → `stale` i komentarz (ping przypisanych, bez nich autora) z liczbą zamkniętych i tym, co zrobić; ponad 50, ale najwcześniej 7 dni (`DAYS_GRACE`) po komentarzu → zamknięcie jako „not planned” z wyjaśnieniem. Zablokowanym, z otwartym PR-em (`PR in progress`) i przypiętym do otwartego kamienia milowego (sprintu) zdejmuje `stale` zamiast przypominać (po zdjęciu `PR in progress` albo zamknięciu sprintu licznik liczy od ostatniej aktywności). Samo wspomnienie zgłoszenia w innym PR-ze nie zeruje licznika — aktywnością jest PR z `Closes` albo `Refs` (nadanie `PR in progress` przez bota) albo podpięty w „Development” (`connected`) i nadanie `merged - is it ok?`. |
| `stale-prs.yml` | Cisza w PR-ze według etykiety stanu z `pr-state.yml`. `waiting for author`: przypomnienie po 14 dniach ciszy (`DAYS_QUIET`) (komentarz, `stale`, ping autora i przypisanych), zamknięcie bez merge'a po kolejnych 7 (`DAYS_GRACE`). `waiting for human review`: po 3 dniach ciszy (`DAYS_REVIEW`) etykieta `stale`, jednorazowy komentarz z @-oznaczeniem poproszonych o recenzję (znacznik `<!-- stale-review-ping -->`, odrębny od przypomnienia dla autora) i potem codzienny ping tych osób na Discordzie, dopóki cisza trwa; PR nigdy nie jest zamykany, a `stale` znika po ruchu, który przerwie ciszę, albo gdy PR przestanie czekać na recenzję. Inne stany, `external blocked` i otwarty kamień milowy pomija, zdejmując im `stale`. Aktywność to też recenzja, komentarz w kodzie, commit, force push, „Ready for review” i prośba o recenzję. |
| `stale-unlabel.yml` | Zdejmuje `stale` od razu po komentarzu człowieka, ponownym otwarciu, zamknięciu zgłoszenia jako ukończone (`completed`; zamknięte jako `not planned` zostaje ze `stale`), ręcznym nadaniu `external blocked` / `PR in progress` / `merged - is it ok?` albo podpięciu pod otwarty kamień milowy, a w PR-ze także po pushu, „Ready for review”, prośbie o recenzję i recenzji (przez przekaźnik) — PR-owi, który nie czeka ani na autora, ani na spóźnioną (od 3 dni) recenzję, zawsze — tą samą decyzją co biegi dzienne (`.github/scripts/stale.sh`). Etykietę `PR in progress` nadaną przez workflow obsługuje `issue-labels.yml`. Ręczny bieg (`workflow_dispatch`) jednorazowo zdejmuje `stale` ze zgłoszeń już zamkniętych jako ukończone. |
| `discord.yml` | Kanał repo na Discordzie z prawdziwymi pingami. |
| `pr-conflicts.yml` | Po pushu do `main`, pushu do niższego piętra stosu (`synchronize` jego PR-a) albo zmianie bazy PR-a (`edited` z `changes.base.ref.from`, m.in. gdy GitHub sam przestawi bazę wyższego piętra stosu na `main` po scaleniu niższego — wszystko na `pull_request_target`, żeby workflow zawsze szedł z `main`): autor otwartego PR-a z tą bazą (także wersji roboczej), którego ten ruch wpędził w konflikt z bazą, dostaje ping na Discordzie i komentarz pod PR-em z tym, co ma zrobić — raz na konflikt, nie po każdym kolejnym merge'u. Czekające prośby o recenzję takiego PR-a są zdejmowane, a gotowy PR wraca do wersji roboczej. Logika w `.github/scripts/conflicts.sh`. Token z `contents: write` — kodu z PR-a nie uruchamia (zasada 9). |
| `pr-drafts.yml` | Gotowy PR (do każdej bazy poza `stable`, także w stosie) nie dostaje zmian: push, który zmienia jego zmiany względem bazy, albo konflikt z bazą przy otwarciu i przy „Ready for review” przestawia go na wersję roboczą, z komentarzem o powodzie, pingiem autora na Discordzie i zdjęciem próśb o recenzję. Push, który tylko dociąga bazę (diff PR-a bez zmian, a w stosie także „Rebase stack” — te same commity PR-a), zostawia go gotowym. Wyjście z wersji roboczej uruchamia ponowną ocenę Claude'a. Logika w `.github/scripts/drafts.sh`. Token z `contents: write` — kodu z PR-a nie uruchamia (zasada 9). |
| `daily-digest.yml` | Co rano na Discordzie: postęp z wczoraj po karcie na osobę, potem karta „Ogólnie” z tym, co do zrobienia, i liczbami. |
| `pr-state.yml` | Stan każdego otwartego PR-a liczony od zera z API: wymagany status „Recenzenci konieczni” — zielony, gdy każdy login z `.github/REQUIRED_REVIEWERS` na `main` (poza autorem) ma stojące zatwierdzenie — i dokładnie jedna z etykiet `waiting for author` / `waiting for claude review` / `waiting for human review` / `waiting for other PR` (czyj ruch; „claude review” od startu oceny — przy `@claude` i ręcznym biegu daje ją job `state` w `claude-review-pr.yml` — do jej końca, potem autor decyduje, czy prosi o recenzję człowieka; gotowy PR ze stosu czeka na resztę stosu, a zmiana jednego PR-a przelicza cały stos, przy zmianie bazy także PR pod starą bazą), zakładanych na żądanie i zdejmowanych z zamkniętych PR-ów (dawne `waiting for review` też tylko zdejmujemy). Biegnie po zdarzeniach PR-a (`pull_request_target`, ten PR), po recenzjach (przez przekaźnik) i po biegach naszych workflow, których akcje nie tworzą zdarzeń (`workflow_run`, wszystkie otwarte PR-y). Logika w `.github/scripts/pr-state.sh`. |
| `pr-review-relay.yml` | Przekaźnik bez uprawnień: po recenzji PR-a tylko kończy bieg, żeby obudzić `pr-state.yml` przez `workflow_run`. `pull_request_review` bierze workflow z PR-a, więc niczego tu nie liczymy. |
| `tests.yml` | Testy, odpalane wyłącznie ręcznie. |

Progi stale, nazwy etykiet, wołanie
`@claude`, przedrostek gałęzi solvera i słowa wskazujące zgłoszenie
(`Closes`, `Refs`…) stoją w jednym miejscu: `.github/scripts/config.sh`.
Działają po merge'u do `main`. Godziny biegów (`cron:`) i kopia literału we
wstępnym sicie `if:` zostają w workflowach — tę drugą pilnuje
`tests/test_konfiguracja_automatow.py`.

## Discord

1. Kanał zasila `discord.yml`. We wbudowanym webhooku GitHuba (Settings →
   Webhooks) są odznaczone Issues, Issue comments, Pull requests, Pull request
   reviews i Pull request review comments — te zdarzenia wysyłamy sami. Resztę
   (wydania, gwiazdki, forki…) dalej ogłasza wbudowany.
2. **Komentarze i akcje botów nie trafiają na Discorda same.** `discord.yml`
   pomija wpisy botów, a o tym, co workflow zrobi swoim tokenem
   (`GITHUB_TOKEN`), GitHub innym workflow w ogóle nie mówi. Każdy nowy ważny
   komentarz albo akcja bota musi więc sama wysłać wiadomość przez
   `.github/scripts/discord.sh` — tak jak robią to dziś ocena Claude'a, solver,
   stale, zapasowe zamykanie, ping o nowy konflikt z bazą, ping o powrocie
   PR-a do wersji roboczej i ping o błędnej składni PR-a. Działa to w obie
   strony: każda instrukcja dla autora (co ma poprawić, co zrobić dalej) idzie
   i komentarzem pod PR-em albo zgłoszeniem, i pingiem na Discordzie — jedno
   bez drugiego nie wystarcza. Zasługa
   za zgłoszenie zamknięte naszym tokenem nie idzie na bota: od wyłączenia
   automatycznego zamykania w ustawieniach repo (#228) zamyka je zapasowy
   krok, a GitHub nie zapisuje wtedy PR-a jako zamykającego. Wiadomość
   z zapasowego kroku podpisuje ten, kto zmergował PR, a podsumowanie dnia —
   autor zmergowanego PR-a powiązanego ze zgłoszeniem.
3. Skrypt pobieramy zawsze z `main` (sparse checkout `.github/scripts` do
   `.discord`), nigdy z drzewa PR-a ani pracy Claude'a: dostaje w env sekret
   webhooka.
4. Sprawdzanie, kto może zawołać Claude'a (cytat, prawo zapisu), zwijanie zapowiedzi i zwijanie starszych ocen siedzą w jednym miejscu: `.github/scripts/guard.sh`. Workflow pobierają go z `main` tak samo jak skrypt Discorda; nie kopiuj tej logiki do workflow. Starsze oceny nie są zwijane przez GitHuba, tylko edytowane (werdykt na wierzchu, reszta pod „rozwiń”), a informacja o zmienionym workflow oceny i instrukcja „zatwierdzenie nadal obowiązuje” zwijają się w całości jak zapowiedź; edycja nie wysyła powiadomień ani nie trafia na Discorda, bo żaden workflow nie słucha edycji komentarzy. Pod udaną oceną, obok `<!-- claude-review -->`, stoi `<!-- claude-review-sha: … -->` z ocenianym commitem — po nim następna ocena poznaje, od czego liczyć zmiany (`last_review`). Informacja o porażce go nie niesie.
5. W treści `@login` znaczy ping (dla osób z mapy), `**login**` — samo
   wymienienie bez pingu.
6. Konfiguracja: sekret `DISCORD_WEBHOOK`, zmienna repo `DISCORD_IDS` (JSON
   login GitHuba → ID z Discorda). Nowa osoba w zespole = nowy wpis w zmiennej.
   Podsumowanie dnia idzie osobnym sekretem `DISCORD_WEBHOOK_DIGEST` na kanał
   #metal-statystyki, żeby nie przykrywało zdarzeń, na które ktoś czeka.

## Zasady przy pisaniu workflow

7. Komentarze po polsku i tylko o tym, *dlaczego*; logika w bashu z `gh` i `jq`.
8. Wszystko, co piszą ludzie (tytuły, opisy, komentarze), wchodzi do skryptu
   przez `env`, nigdy przez `${{ }}` wklejone w bash.
9. `pull_request_target` tylko bez checkoutu kodu z PR-a. Kod z PR-a nigdy
   się nie wykonuje: skrypty idą z `main` (sparse checkout,
   `persist-credentials: false`), a czubek PR-a co najwyżej pobieramy jako
   obiekty gita do odczytu (`merge-tree`, `diff`, `patch-id`). Szczególnie
   pilnuj tego w `pr-drafts.yml` i `pr-conflicts.yml`: mają `contents: write`,
   bo bez niego GraphQL `convertPullRequestToDraft` odmawia przestawienia
   PR-a na wersję roboczą (#417), a z takim tokenem kod z PR-a mógłby
   pushować do gałęzi PR-ów (`main` chroni ruleset).
10. `claude-review-pr.yml` ma kopię na `stable`, która wjeżdża tam z każdym
   wydaniem — nie edytuj jej osobno.
11. Akcja Claude'a uruchamia się tylko z workflow identycznym jak na `main`.
    PR, który zmienia `claude-review-pr.yml`, nie dostaje więc oceny przy
    otwarciu (zamiast niej idzie informacja); ocenia go `@claude`, a samą
    zmianę workflow widać w działaniu dopiero po merge'u. Tak samo PR
    w stosie, którego baza ma ten plik inny niż `main` — `pull_request`
    bierze go z commitu scalenia, czyli z niższego piętra.
12. Wersja robocza to zwykły etap PR-a, nie powód do milczenia: gotowy PR wraca do niej przy każdej zmianie (`pr-drafts.yml`, `pr-conflicts.yml`) i przy błędnej składni (`pr-syntax.yml`, który sprawdza też wersje robocze). Nowy workflow, który pomija wersje robocze, musi mieć ku temu powód — dziś pomijają je tylko ocena Claude'a (przychodzi po „Ready for review”), etykiety stanu zgłoszeń i pingi w podsumowaniu dnia. Przestawienie robione naszym tokenem nie wywołuje `converted_to_draft` w innych workflow.
13. Zatwierdzeń ludzi nie zdejmuje GitHub, tylko `claude-review-pr.yml`: w regułach `main` „Dismiss stale pull request approvals when new commits are pushed” jest wyłączone, bo zdejmowało zatwierdzenie także przy samym dociągnięciu bazy albo rozwiązaniu konfliktu. Po każdej ocenie (i po nieudanej ocenie) workflow bierze zatwierdzenia, które stoją — ostatnia recenzja zmieniająca stan danej osoby to zatwierdzenie, boty się nie liczą — i:
    - zostawia je, gdy Claude ocenił zmiany od najnowszego z nich jako małe, werdykt jest 🟢 i nikt nie ma czekającej prośby o zmiany (prośbę znosi tylko późniejsze zatwierdzenie tej samej osoby albo jej cofnięcie); autor dostaje wtedy osobny komentarz z trzema wyjściami: wersja robocza, merge, prośba o ponowne review,
    - w każdym innym razie cofa wszystkie, z powodem w wiadomości cofnięcia. Brak odpowiedzi Claude'a o wielkości zmian, commit zatwierdzenia nie do pobrania i nieudana ocena liczą się jak duże zmiany; zatwierdzenie na ocenianym commicie nie ma zmian do oceny.

    Wynik dopisuje się do pingu z oceną na Discordzie. Cofanie wymaga, żeby `github-actions` mógł cofać recenzje (bez ograniczeń „kto może cofać” w regułach `main`); nieudane cofnięcie czerwieni bieg. Logika i jej opis: `.github/scripts/approvals.sh`, pobierany z `main`.
14. Merge do `main` czeka na wymagane statusy commitów (reguły `main` → „Require status checks to pass”), które stawiają nasze workflow swoim tokenem — stąd `statuses: write` w ich uprawnieniach. Nazwy i wspólne funkcje (`set_status`, `get_status`) siedzą w `.github/scripts/statuses.sh`, pobieranym z `main`; zmiana nazwy statusu wymaga zmiany w regułach, inaczej zablokuje wszystkie PR-y.
    - **„Ocena Claude'a”** stawia `claude-review-pr.yml`: `pending` od startu oceny, `success` dopiero po wstawieniu oceny i udanym kroku o zatwierdzeniach, `failure`/`error` z „napisz @claude” w opisie przy każdej porażce. PR zmieniający workflow oceny dostaje `pending` z prośbą o `@claude`. Status jest przypięty do commita: nowy push zostawia commit bez statusu (merge zablokowany do ponownej oceny), a `pr-drafts.yml` przenosi zielony status tylko po pushu, który tylko dociągnął bazę.
    - **„Recenzenci konieczni”** stawia `pr-state.yml`: `success`, gdy każdy recenzent konieczny poza autorem ma stojące zatwierdzenie (albo nikt się nie zadeklarował), inaczej `pending` z „Czeka na: …”. Recenzentów bierze z `.github/REQUIRED_REVIEWERS` na `main` (przez API, nie z PR-a); brak pliku to pusta lista, a każdy inny błąd odczytu wywraca bieg, zamiast przepuścić PR. Wbudowane „Require review from Code Owners” jest w regułach wyłączone — zadowala się zatwierdzeniem jednego ownera ścieżki, a my wymagamy każdego; lista jest osobno, żeby CODEOWNERS dalej tylko wyznaczał ownerów plików.
    - Status może postawić każdy z prawem zapisu, także workflow dopisany w PR-ze z gałęzi tego repo. To ta sama granica zaufania co reszta zespołu — status chroni przed pomyłką i oknem między „Ready for review” a cofnięciem zatwierdzeń, nie przed kimś z zapisem, kto chce go obejść. PR-y z forków dostają przy `pull_request` token tylko do odczytu, więc statusu sobie nie postawią.
15. Workflow, który ma reagować na recenzje, nie słucha `pull_request_review` sam: to zdarzenie bierze workflow z commitu scalenia PR-a (PR może go podmienić), a PR-om z forków daje token tylko do odczytu. Słucha przekaźnika `pr-review-relay.yml` przez `workflow_run`, które biegnie z `main` i z pełnym tokenem, i nie bierze od przekaźnika żadnych danych — stan liczy sam z API. Tak samo przez `workflow_run` dowiaduje się o akcjach naszych workflow (zasada 2: token nie budzi innych workflow). Po `workflow_run` przelicza wszystkie otwarte PR-y, bo przy `pull_request_target`, `issue_comment` i ręcznym biegu GitHub nie wiąże biegu z PR-em.
16. Etykiety stanu PR-ów (`pr-state.yml`) i etykiety stanu zgłoszeń (`issue-labels.yml`) to osobne zestawy i osobne workflow; żaden nie rusza etykiet drugiego ani cudzych. Etykiety PR-ów idą przez API zgłoszeń, dlatego `pr-state.yml` ma zapis i do PR-ów, i do zgłoszeń. Nasza zmiana etykiety nie budzi `labeled`/`unlabeled` (zasada 2), więc nie ma pętli; etykietę zmienioną ręcznie następne przeliczenie ustawia z powrotem. Reguła „ocena Claude'a czeka na autora” czyta opis statusu „Ocena Claude'a”: `@claude` w opisie znaczy ruch autora — zmieniając opisy statusu w `claude-review-pr.yml`, zachowaj tę umowę.
17. Stos PR-ów (#418) to natywny stos GitHuba: każde piętro celuje w gałąź piętra pod nim, a wymagania merge'a (reguły, wymagane statusy) każde bierze z reguł `main`. Workflow PR-ów nie filtrują więc baz — piętro bez statusu „Ocena Claude'a” czy „Recenzenci konieczni” nie zmergowałoby się wcale. Jedyny wyjątek to `stable` w `pr-drafts.yml` i `pr-conflicts.yml`: PR wydaniowy to gotowy `main`, nie praca w toku. Zmiany i konflikty liczymy względem faktycznej bazy PR-a. Instrukcję oceny (`.claude/`, `CLAUDE.md`) PR w stosie bierze z `main`, nie z bazy: niższe piętro to też PR bez recenzji. Scalanie stosu robi sam GitHub — merge albo auto-merge na najwyższym PR-ze scala cały stos od dołu i przestawia bazy — więc nie mamy do tego własnej maszynerii; etykieta `waiting for other PR` tylko podpowiada.
