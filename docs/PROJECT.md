# Metal-Planner — dokumentacja projektu

Mini-wiki: co to jest, jak jest zbudowane i jak działają algorytmy; historią
zmian jest lista commitów. Instrukcja uruchomienia, konfiguracja i wdrożenie są w
[README.md](../README.md); testy mapy przepływów — w
[FLOW_MAP_NOTES.md](FLOW_MAP_NOTES.md).

## O projekcie

Webowa wyszukiwarka połączeń komunikacji miejskiej Wrocławia (MPK: autobusy
i tramwaje, do tego kolej PKP, rower miejski i auta Traficara). Zamiast
pokazywać jedną wyliczoną trasę, aplikacja pokazuje **mapę przepływów**
(„symulację mrówek"): cały wachlarz podróży, które są w czymś najlepsze —
o której jest się w celu albo o której trzeba wyjść — i tych najwyżej o kilka
minut dłuższych. Ile tych minut, mapa dobiera sama, żeby pozostała czytelna.
Użytkownik widzi możliwości i sam wybiera.

## Architektura

Trzy warstwy:

### 1. Pipeline danych — `update_gtfs.py`

Uruchamiany ręcznie albo z crona (nie przez Flaska). Kolejno:

1. Odpytuje [portal Otwartych Danych Wrocławia](https://open-data.cui.wroclaw.pl/hdb/metadane/13/)
   o listę paczek GTFS i wybiera najnowszą, która **już obowiązuje**
   (portal wystawia też paczki z przyszłą datą startu — te pomijamy).
2. Pobiera zip (~12 MB), parsuje pliki CSV (`stops`, `routes`, `trips`,
   `stop_times`, `calendar`, `shapes` — geometria tras po ulicach/torach…)
   i buduje `data/gtfs_new.sqlite`.
3. Dokleja do niej rozkład gminy Siechnice (`siechnice.py`) ze statycznej kopii, jeśli ktoś ją wgrał — patrz niżej.
4. Atomowo podmienia bazę (`os.replace`) na `data/gtfs.sqlite` — działająca
   aplikacja nigdy nie widzi wpół zapisanego pliku, a gdy pobieranie padnie,
   wczorajsza baza zostaje nietknięta.

#### Drugie źródło — `siechnice.py`

Autobusów gminy Siechnice nie ma w żadnym otwartym zbiorze: ani we
wrocławskim GTFS, ani na dane.gov.pl, ani w Krajowym Punkcie Dostępowym.
Jedyne strukturalne źródło to niedokumentowane API systemu kiedyPrzyjedzie,
z którego `siechnice.py` składa kompletne kursy: odjazdy o tym samym
`trip_id`, ułożone po `index`, to jeden przejazd — czyli dokładnie `trip`
+ `stop_times`. Numer linii wychodzi z przecięcia zbiorów linii obsługujących
kolejne słupki kursu.

Słupki wspólne z Wrocławiem (Bardzka, Sucha, Iwiny — tamtędy jadą 800/810)
sklejają się z istniejącymi po **zgodnej nazwie i bliskości** albo — bez
względu na nazwę — gdy stoją **w tym samym punkcie** (do 10 m; gmina
podpisuje wrocławskie słupki po swojemu, np. „Park Wschodni NŻ”; dalsze
pary wskazuje ręcznie `SAME_STOP_BY_HAND`), więc kurs
z Siechnic wjeżdża na ten sam `stop_id` co tramwaj i nosi jego nazwę:
przesiadka bez kary za przejście i jeden marker na mapie zamiast dwóch.

Serwer **nie odpytuje** tego API (`robots.txt` to `Disallow: /`, nie ma regulaminu ani zgody na ponowne wykorzystanie), a w repo nie ma ani danych, ani kodu pobierania. Statyczną kopię jednego pełnego tygodnia wgrywa się w trybie deweloperskim (⚙ → „Wgraj rozkład Siechnic”): serwer sprawdza format, zapisuje plik w folderze `siechnice` obok `docker-compose.yml` (w kontenerze ścieżka z `SIECHNICE_ROZKLAD`) i od razu przebudowuje bazę w tle. Aktualizacja bazy dokleja kopię też co noc: każdy dzień tygodnia dostaje własny `service_id` z regułą w `calendar` (kursy z poniedziałku jeżdżą w każdy poniedziałek), w oknie dat bieżącej paczki Wrocławia. Święta jeżdżą wg dnia tygodnia. Bez pliku baza ma same dane Wrocławia, a awaria tego kroku nie przerywa aktualizacji. Wszystkie przebudowy (start, noc, wgranie) dzielą jedną blokadę plikową (`data/gtfs_update.lock`), więc nigdy nie biegną dwie naraz. Format pliku, rozpoznanie źródeł, powody i wzór pisma do gminy o eksport GTFS: [SIECHNICE_DANE.md](SIECHNICE_DANE.md).

Ma trzy punkty wejścia: wywołanie ręczne (albo z crona), start serwera
i codzienny harmonogram. Ten ostatni to `start_daily_scheduler()` — wątek
uruchamiany z hooka `on_starting` w `gunicorn.conf.py` (proces master, przed
forkiem workerów, więc jeden na kontener) i z `app.py` przy starcie lokalnym.
O godzinie z `GTFS_AUTO_UPDATE_HOUR` odpala `update_gtfs.py` jako podproces —
`fork+exec` zamiast wątku, bo budowa SQLite w wątku procesu, który forkuje
workery, to prosta droga do zakleszczenia świeżo zforkowanego dziecka.
Bez harmonogramu kontener stojący dłużej niż okno ważności paczki (~3 tygodnie)
przestałby znajdować jakiekolwiek kursy.

Odpala się też sam przy starcie serwera — bez bazy blokująco (nie ma czego
serwować), z bazą w tle, więc serwer wstaje od razu na starych danych,
a atomowa podmiana + mtime w kluczu cache'a w `gtfs.py` sprawiają, że świeży
rozkład wchodzi bez restartu. Dwie ścieżki, bo dwa punkty wejścia:
`docker/entrypoint.sh` (kontener, przed gunicornem) i `refresh_on_start()`
wywołane z `app.py` (uruchomienie lokalne). Lokalna dodatkowo pomija bazę
młodszą niż `GTFS_MAX_AGE_HOURS` (12 h) — reloader Flaska restartuje serwer
po każdym zapisie pliku. Wyłącznik obu: `GTFS_UPDATE_ON_START=off`.

#### Trzecie źródło — `polinka.py` (wpisane ręcznie)

Polinki — kolei gondolowej Politechniki Wrocławskiej nad Odrą (zgłoszenie #165) — nie ma w żadnym rozkładzie, a PWr publikuje tylko godziny otwarcia (pwr.edu.pl/polinka). Moduł trzyma je ręcznie, z datą sprawdzenia (`UPDATED`): pn–pt 7:00–18:00, przerwa 13:30–14:00, weekendy i święta nieczynna (święta ruchome liczone z daty Wielkanocy). `gtfs.load_day` dokleja tylko stacje, tuż po kolei, przed budowaniem miejsc, więc przejścia piesze do przystanków obok powstają same; stacje stoją na mapie (`/api/stops`, `kind: "cable"`) i w podpowiedziach nazw.

Od zgłoszenia #364 Polinka nie jest kursem: w wyszukiwaniu jej nie ma, więc nie pojawia się na liście propozycji, w pasku z najszybszą trasą ani w tablicach odjazdów. Jako kurs z wymyślonym rozkładem wygrywała o minutę i zostawała na mapie jedyną trasą, a staje z powodu pogody i jeździ na osobny bilet. Jest przeprawą — przejściem o innym tempie, jak rower: kabiny jeżdżą w kółko, więc nie czeka się na odjazd, a przeprawa trwa 3 min w godzinach otwarcia (przed otwarciem i w przerwie czeka się na otwarcie, `polinka.boarding_at`). Dokłada się na gotową mapę tą samą regułą sensu co rower (`polinka.map_crossings`, na `_drawn_arrivals`/`_drawn_onward` i funkcjach z `bikes.py`): kierunek zostaje, gdy mapa dowozi w pobliże stacji, a po drugiej stronie zdąży się wsiąść w coś, co mapa rysuje, albo dojść do celu. Bez przełącznika — zawsze. Liczy się razem z mapą (etap `map`), bo nie zależy od danych na żywo. Każdy kierunek, który przeszedł regułę, trafia do `segments` jako zwykły narysowany kawałek (plakietka „Polinka”, rodzaj `cable`, godziny wsiadania i wysiadania w `stops_t`, przyjazd do celu w `arrive`), więc front rysuje go tak samo jak każdą linię. Dymek ma jednak własny (pole `tip`, `segTipHtml` w app.js), zbudowany jak dymek auta Traficara: nagłówek „Polinka”, przy każdym pokazanym kierunku godzina przy stacji z dojściem („jesteś przy niej”, jak przy aucie) oraz przyjazd do celu i czas przeprawy (bez godzin samej przeprawy), a pod tym godziny otwarcia, osobny bilet i data sprawdzenia danych (`polinka.NOTES`) — nigdzie indziej pasażer ich nie zobaczy.

### 2. Backend — Flask

- **`gtfs.py`** — dostęp do SQLite. Przy pierwszym zapytaniu danego dnia
  wyznacza kursujące tego dnia kursy (logika `calendar.txt`), buduje w RAM
  tablicę ~1 mln „połączeń" (pojedynczych przejazdów między sąsiednimi
  przystankami, posortowanych po odjeździe) i cache'uje ją. Klucz cache
  zawiera mtime pliku bazy, więc po nocnej podmianie dane przeładują się
  same — bez restartu Flaska.
- **`planner.py`** — dwa algorytmy na tej samej tablicy połączeń:
  `plan_route` (jedna najszybsza trasa, CSA) i `plan_flow` (mapa przepływów
  — zwraca teraz w jednej odpowiedzi i segmenty do rysowania, i listę
  gotowych propozycji, czytaną wprost z tego samego grafu) — opis niżej.
- **`timetables.py`** — drugi tryb aplikacji: rozkład linii i tablica
  odjazdów z przystanku. Rozkład linii idzie wprost z SQLite (kursy doby
  rozkładowej, grupowane po ciągu przystanków), tablica przystanku — z tej
  samej tablicy połączeń dnia co planer, bo odjazd z przystanku to po
  prostu połączenie, które się w nim zaczyna.
- **`bikes.py`** — trzecie źródło danych: stacje Wrocławskiego Roweru
  Miejskiego oraz rowery stojące poza stojakami, z kanału GBFS operatora
  (`nextbike_pl`, licencja CC0-1.0), razem z modelem czasu tego środka
  transportu (dojście, odblokowanie, przejazd, zwrot) — osobnym dla
  propozycji i dla mapy, patrz `map_places`. W przeciwieństwie do GTFS i PKP nie trafia do żadnej
  bazy — to stan sprzed minuty, nie rozkład — więc żyje wyłącznie w pamięci
  procesu, z krótkim cache, tak jak `vehicles.py`. Opis niżej.
- **`onboard.py`** — start podróży Z POKŁADU pojazdu („jestem w 145,
  następny przystanek Sucha"). Rozpoznaje z trójki linia + kierunek +
  następny przystanek jeden konkretny KURS rozkładu i sprowadza cały tryb do
  zwykłego wyszukiwania: podróż zaczyna się na tym przystanku, w sekundzie,
  o której pojazd z niego rusza. Dokłada też do gotowych propozycji to, czego
  ten pasażer naprawdę potrzebuje — gdzie wysiąść i za ile to przystanków.
  Tu jest też wyszukiwarka pojazdu jednym polem (`search_vehicles`). Opis niżej.
- **`vehicles.py`** — pozycje autobusów i tramwajów na żywo z kanału MPK
  (`mpk.wroc.pl`), pod warstwę ◉. Tak jak rowery: tylko w pamięci, z krótkim
  cache. Pojazd dostaje kierunek z kursu rozkładu dopasowanego po
  kluczu z kanału albo z własnego ruchu, a z nim cel, następny przystanek
  i dalszą trasę; gdy ruch przeczy rozkładowi, z dopasowania nic nie zostaje.
- **`routes.py`** — endpointy: `/` (strona), `/sw.js`, `/healthz`,
  `/api/stops`, `/api/plan`, `/api/flow`, `/api/timetable`, `/api/line`,
  `/api/onboard`, `/api/onboard/search`, `/api/onboard/trip`, `/api/stop_board`, `/api/trip`, `/api/vehicles`,
  `/api/cars`, `/api/traficar-zone`, `/api/bikes`, `/api/feedback` (szczegóły w `routes.py`).
- **`mcp_server.py`** + **`mcp_tools.py`** — `/mcp`, serwer MCP dla Claude'a.
  Transport Streamable HTTP w wersji bezstanowej (każda wiadomość to jeden
  POST z JSON-RPC, odpowiedź to zwykły JSON), mówiony wprost, bez pakietu
  `mcp` (ten chce serwera ASGI), więc chodzi na tych samych workerach co
  reszta. Publiczny i bez tokena, bo pokazuje tylko to, co i tak leży pod
  `/api/*`. Narzędzia pokrywają to, co pasażer może zrobić na stronie:
  wyszukiwanie (`plan_trip`, też z pokładu pojazdu i z ustawieniami spod ⚙),
  tablice i pełne rozkłady przystanków (`departures`, `stop_schedule`),
  linie, kursy i pociągi z opóźnieniami (`line`, `trip`, `train`), dane na
  żywo (`vehicles`, `bikes_near`, `cars_near`) i `find_stop`. Wołają te same
  funkcje co endpointy i tylko czytają; `_plain` wycina z odpowiedzi
  geometrię, sekundy i id słupków (narzędzia na żywo oddają położenie, bo
  ono jest treścią, i najbliższy przystanek obok). Start z pojazdu przyjmuje
  nazwę następnego przystanku, a słupek wyszukuje sam, w kierunkach linii.
  Błędna data, godzina czy opcja jest odmową, a nie cichym „teraz” jak
  w `/api/*`.

### 3. Frontend — `templates/index.html` + `static/app.js` + `static/style.css`

Jedna strona: pełnoekranowa mapa Leaflet (kafelki OpenStreetMap — wymaga
internetu), wszystkie słupki jako markery na canvasie, panel boczny z lewej
(chowany przyciskiem ☰). Klik 1 = start (zielony), klik 2 = cel (czerwony)
i wyszukiwanie odpala się samo; można też wpisać nazwy ręcznie. Klikanie
uzupełnia tylko brakujący koniec relacji — **gotowego wyszukiwania nie
kasuje żaden klik w mapę, tylko przycisk ✕**, żeby przypadkowe kliknięcie
nie zabrało wyników sprzed chwili.

Nad polami stoi przełącznik **Stoję tutaj / Jestem w pojeździe**. Drugi tryb
zamienia „skąd" na pole „W jakim pojeździe jesteś?" z listą pasujących
pojazdów, bo pasażer w jadącym autobusie nie stoi w żadnym miejscu, które
dałoby się wpisać w „skąd" (patrz sekcja „Start z pokładu pojazdu"
i `onboard.py`). Pod „Wybierz ręcznie" zostają trzy pola — linia, kierunek
i najbliższy przystanek. Każde z nich ma PODPIS nad sobą, nie tylko
placeholder: ten znika razem z wpisaniem wartości, a wtedy „113 / KRZYKI / Wojszyce" to trzy nazwy, o których nie
wiadomo, która jest którą. Podpis dostaje też pole celu — w zwykłym trybie
mówi to szyna z kropkami, a z pokładu jej nie ma. Znika wtedy
szyna z kropką startu i ⇅ (nie da się zamienić miejscami pojazdu z celem),
a klik w mapę ustawia sam cel. Komplet zwija się do JEDNEJ linijki
(„113 · Wojszyce · w stronę GALERIA DOMINIKAŃSKA · zmień") — trzy pola są
potrzebne, dopóki się wybiera, a potem niosą jedno zdanie i zabierają trzy
rzędy panelu, przez które nie widać propozycji; klik rozwija je z zachowanym
wyborem. W zwiniętej linijce rolę podpisów grają plakietka linii, znaczek
słupka (ten sam, co przy przystankach na liście podpowiedzi) i słowa
„w stronę". Zwijamy wyłącznie wybór KOMPLETNY, więc zmiana linii pokazuje pola
z powrotem sama. Pojazd wybrany z listy wyszukiwarki to od razu komplet.
Wybór pojazdu nie przeżywa odświeżenia strony — sam przełącznik owszem.

W polu „skąd" siedzi przycisk **◎ — moja lokalizacja** (Geolocation API
przeglądarki). Pozycja z GPS-a wchodzi tam jako zwykły punkt mapy, nie nazwa
przystanku, więc backend sam znajdzie wokół niej słupki (ten sam zasięg
z panelu ⚙, co przy kliknięciu w pustą przestrzeń). W odróżnieniu od klikania
przycisk **nadpisuje** start, który już był — o to się prosi, klikając go —
ale celu nie rusza: gdy „dokąd" jest wypełnione, od razu szuka, a gdy nie,
przesuwa mapę na lokalizację, żeby wybrać cel z okolicy. Odmowa zgody, brak
sygnału i timeout (10 s) mówią, co się stało, w linijce pod polami — świadomie
nie w panelu wyników, bo te komunikaty nie mogą kasować gotowej listy tras,
i nie jako `.hint`, bo te na telefonie znikają w widoku mapy, a to właśnie tam
pyta się o lokalizację. Każde kliknięcie prosi o **świeżą** pozycję, nie
o zapamiętaną przez przeglądarkę (#236). Przeglądarki dają pozycję **tylko po HTTPS** (wyjątek:
`localhost`) — bez tego `navigator.geolocation` nie istnieje i przycisk się
chowa.

◎ (i zapisane miejsce, i odświeżanie poniżej) nie dotyka godziny ani daty.
Godzina, której pasażer nie wpisał sam, jest „teraz" przy każdym szukaniu, więc
trasa z pozycji liczy się od chwili szukania (#267); wpisana ręcznie zostaje,
jaka była. Odświeżanie co 30 s jest ukrytą funkcją (#379): działa tylko z `DEV_MODE` i włączonym
przełącznikiem „Odświeżanie lokalizacji co 30 s" w ⚙ → „Eksperymenty" (domyślnie
wyłączony, pamiętany w localStorage). Bez niego ◎ za każdym razem tylko ustawia start na
moją pozycję, a drugiego ◎ w zwiniętej karcie nie ma. Z przełącznikiem: drugie kliknięcie ◎, gdy start już jest
moją pozycją, nie pyta o start, tylko przełącza **odświeżanie co 30 s**:
włączone zapala ◎ (styl aktywnych przycisków, podpis „Wyłącz odświeżanie"),
wyłączone wraca do zwykłego wyglądu („Odświeżaj co 30 s"). Włączenie odświeża
od razu. Na telefonie, gdy po wyszukaniu karta jest zwinięta do jednej linijki,
a start pochodzi z ◎, drugi ◎ stoi w tej linijce, na prawo od godziny (karta
nie rośnie): ten sam stan świecenia i ten sam podpis, bez rozwijania formularza.
Przy innym starcie zwinięta karta wygląda jak dawniej, a na komputerze tego
przycisku nie ma. Stan nie jest pamiętany — po odświeżeniu strony nie ma pozycji, więc
nie ma czego odświeżać. Co 30 s aplikacja czyta pozycję od nowa, ustawia „teraz" (przy włączonej opcji z ⚙)
i przelicza tą samą drogą co suwaki w ⚙ — bez kadrowania, bez dźwięku, bez
zwijania formularza i bez kółka wyszukiwania. Wybrana propozycja zostaje, jeśli
nowy wynik wciąż ją zawiera (te same godziny i linie). Odświeżanie gaśnie, gdy
start przestaje być „moją pozycją" (klik w mapę, wpisanie, zamiana, ✕), a
zegar pauzuje, gdy karta jest ukryta (wznawia się po powrocie); tick pomija
się też w trakcie ręcznego szukania i edycji pola godziny. Brak sygnału w tle
jest cichy: zostaje poprzedni wynik.

Cel wybrany przy **pustym** „skąd” znaczy „jadę stąd” (#275): aplikacja sama robi to samo co ◎ — pyta o pozycję, w razie czego „Stoisz na przystanku…?”, i od razu szuka. Gdy lokalizacji nie ma (odmowa, brak sygnału, brak API), zostaje zwykły komunikat ◎, a kursor przechodzi do „skąd”. Gotowego startu nic nie nadpisuje, a w trybie z pokładu pojazdu tego nie ma.

**Wyszukiwanie w adresie (#283).** `?from=Katedra&to=Wojszyce&time=8:00&date=2026-10-21` wypełnia formularz i od razu szuka, jakby pasażer to wpisał; `from` i `to` to nazwa przystanku albo punkt z mapy jako `lat,lon`. Godzina i data działają jak ręcznie ustawione w formularzu (patrz „teraz” wyżej): link bez `time` i `date` znaczy „teraz” u odbiorcy, a link z samą datą zamraża też godzinę z pola. Do adresu godzina i data trafiają tylko wtedy, gdy są ręczne (date jako RRRR-MM-DD, pomijana, gdy to dziś; time jako G:MM albo GG:MM). Brakujące `from` albo `to` zostaje puste: link wypełnia to jedno pole, ustawia kursor w pustym i nie szuka (nic nie sięga po lokalizację samo). Jedyny wyjątek to `from=gps` — „moja lokalizacja” odbiorcy: pyta o pozycję i szuka, gdy jest cel; `to=gps` zostawia cel pusty. Po każdym wyszukaniu ten sam adres ląduje w pasku przeglądarki (`history.replaceState`), a ✕ go czyści. Start z ◎ (także z przycisku zapisanego miejsca) to `from=gps` — pozycja nadawcy nie trafia do adresu. Zapisane miejsce nie jest niczym szczególnym: jako punkt idzie do adresu jak każdy inny punkt z mapy (`lat,lon`). Ustawienia z ⚙ w adresie nie występują. Start z pokładu pojazdu idzie do adresu jako kurs z rozkładu, którym się jedzie (#522): `?trip=3_16904163&date=2026-12-04&to=Wojszyce` — identyfikator kursu i jego dzień (zawsze, także dziś), bez przystanku i bez godziny, bo przystanek, przy którym pojazd zaraz stanie, za minutę jest już inny. Otwarcie takiego linku włącza „Jestem w pojeździe” i wybiera ten kurs tak, jakby pasażer kliknął go na liście wyszukiwarki pojazdu: serwer (`/api/onboard/trip`, `onboard.ride_now`) mówi, gdzie kurs jest w chwili otwarcia, tą samą drogą co wyszukiwarka (pojazd na żywo przy swoim następnym przystanku, bez niego przystanek z rozkładu), a z celem od razu szuka. Kurs z innego dnia, już skończony albo nieznany w obecnym rozkładzie to żółty komunikat „Ten kurs już nie jedzie.” nad polem celu — bez zgadywania innego kursu. Trasa otwarta z linku (także ta z `from=gps`) nie nadpisuje zapamiętanej ostatniej trasy (z jej ręczną godziną) ani podpowiedzi „ostatnich miejsc”, a pytanie „Wrócić do ostatniej trasy?” się nie pokazuje, bo formularz jest już wypełniony. Przycisk ⤴ w pasku aplikacji (obok ⚙) udostępnia ten adres: `navigator.share` z tytułem i adresem, a bez niego kopiuje go do schowka i na chwilę zmienia ikonę w ✓ (podpis „Skopiowano”); jest widoczny zawsze, a bez wyszukania udostępnia sam adres aplikacji. Serwer składa z `from`/`to`/`time`/`date` także podgląd linku w komunikatorach (`routes.link_preview`: `<title>`, `og:title`, `og:description`, `twitter:card`), bez liczenia trasy: tytuł „Katedra → Wojszyce” (przy `from=gps` „Z Twojej lokalizacji → Wojszyce”), opis „22.10 · 8:00”, data zawsze bezwzględna (podgląd jest cache'owany), a bez godziny i daty (czyli „teraz”) nie ma opisu wcale. Bez `from`/`to` strona nie ma tych znaczników.

Druga strona tego samego (#319): ◎ jest takim samym wyborem startu jak podpowiedź, więc przy pustym „dokąd” też przenosi tam kursor (nie czekając na „Stoisz na przystanku…?”); przy wpisanym celu od razu szuka i kursora nie rusza. Klik w mapę kursora nie przenosi — zostawia mapę do wskazania celu. Przycisk „Moje miejsce” ma cel już ustawiony, więc kursor zostaje, gdzie był.

Wynik ma **dwie warstwy tej samej odpowiedzi**:

- na mapie — przepływy, czyli cały wachlarz sensownych dojazdów naraz;
- w panelu — lista **propozycji tras** w stylu klasycznej wyszukiwarki:
  godziny odjazd–przyjazd, czas przejazdu, plakietki linii, liczba
  przesiadek. Kliknięcie propozycji rozwija oś czasu etapów (przystanki,
  kierunki, przejścia między stanowiskami), rysuje ją grubo na mapie
  i przygasza resztę przepływu; ponowne kliknięcie — albo klik w mapę obok
  trasy — wraca do całego wachlarza. Najechanie na propozycję pokazuje ją
  na mapie w podglądzie.

  **Przystanki po drodze** (zgłoszenie #169): liczba przystanków przy
  przejeździe („7 przystanków · 12 min”) rozwija w osi mijane przystanki
  z godzinami — domyślnie zwinięte, a opcja „Zawsze pokazuj przystanki po
  drodze” w Wyglądzie aplikacji rozwija je od razu. Rozwinięcie przełącza
  schowane wiersze w miejscu (`toggleVia`), bez przerysowania listy, które
  przewinęłoby ją do początku karty. Na mapie wybrana trasa ma na każdym
  z nich obwódkę w kolorze linii (`viaDot`) z nazwą i godziną w dymku —
  zawsze, niezależnie od opcji; podgląd spod kursora ich nie ma.

Działa to też w drugą stronę: **kliknięcie linii na mapie otwiera
propozycję**, która nią jedzie (spośród kilku — tę najbliższą klikniętemu
miejscu, przy remisie najlepszą z listy). Karta rozwija się i przewija do
widoku, a kadr zostaje na miejscu, o ile trasa się w nim mieści — klik
w mapę nie ma wyrywać widoku spod kursora. Linia, do której nie ma
propozycji, nie przechwytuje kliknięcia: leci ono dalej do zwykłej obsługi
kliknięcia w mapę (podpowiedź pod kursorem mówi, która linia jest klikalna).

Nazwy przystanków podpowiada **własna lista** (`attachAutocomplete`), nie
`<datalist>`: natywnej nie da się ostylować, wygląda inaczej w każdej
przeglądarce i wymaga dokładnych ogonków. Własna szuka po nazwie złożonej
(bez ogonków i wielkości liter, ale znak w znak — dzięki temu pozycja
trafienia wskazuje ten sam fragment oryginału i da się go podświetlić),
trafienia od początku nazwy pokazuje przed trafieniami w środku, obsługuje
↑/↓/Enter/Esc i po wyborze od razu szuka, jeśli druga strona relacji jest
już wypełniona. Lista nazw jedzie w stronie jako JSON (`#stop-names`) —
to ta sama lista, którą wcześniej dostawał `<datalist>`, bez dodatkowego
zapytania.

Na końcu dochodzi **drugie złożenie**: bez kropek i z rozwiniętymi skrótami
(`pl.` → `plac`), żeby „Plac Grunwaldzki" podpowiadało `PL. GRUNWALDZKI`.
Osobny przebieg, nie zamiennik pierwszego — rozwinięcie zmienia długość
napisu, więc trafienie nie ma jak wskazać fragmentu do podświetlenia. Tabelę
skrótów front dostaje z serwera (`#stop-abbrev`, `naming.ABBREVIATIONS`),
żeby ta sama reguła nie istniała w dwóch kopiach: tej samej używa
wyszukiwarka po stronie serwera (`gtfs._alias_key`).

**Telefon (≤ 760 px) dostaje zakładki** zamiast panelu nachodzącego na mapę:
dolny pasek „Mapa / Trasy (n) / Rozkład" przełącza to, co pod kartą
wyszukiwania — albo lista propozycji na cały ekran, albo sama mapa (wtedy z panelu zostaje
tylko karta „skąd/dokąd", bez nagłówka i podpowiedzi, żeby nie zjadały
ekranu). Lista leży na własnym, jednolitym tle — mapa **zostaje pod spodem
w DOM**, bo Leaflet musi znać rozmiar swojego kontenera, żeby poprawnie
kadrować także wtedy, gdy patrzymy na listę (przy `display: none` dostałby
zerowy kontener i policzył bezsensowny kadr); po prostu jej nie widać. Po znalezieniu połączeń widok przeskakuje na listę, a ✕ wraca na
mapę, bo tam wybiera się nową relację. Zakładki zastępują ☰ (dwa mechanizmy
chowania panelu naraz tylko by myliły).

**Mapa pod palcem (#274).** Na dotyku stuknięcia nie rozstrzyga Leaflet (on daje klik temu, co leży dokładnie pod punktem i jest narysowane na wierzchu), tylko `tapMap` w app.js: zbiera wszystko w zasięgu palca — kropki z celem 44 px, znaki DOM (pojazdy, numery w grupkach) powiększone do 44 px, linie z marginesem `FLOW_TAP_SLACK_PX` — i wybiera według `TAP_RANK` (start i cel, przesiadki, auta/rowery/Traficar, przystanki, pojazdy na żywo, numery, linie; przygaszone słupki miasta są tłem za liniami, bez powiększenia), a przy równej randze bliższe. Zwycięzca dostaje to samo co od Leafleta — najechanie i klik (`map._fireDOMEvent`) — więc robi to, co robił. Rangę niesie warstwa (`tapRank`, przy słupkach miasta liczona ze stylu, `tapVia` przy nieinteraktywnej kropce celu). Czy wskazuje palec, rozstrzyga ostatnie `pointerdown`, a nie szerokość ekranu; udawane zdarzenia myszy po stuknięciu nie dochodzą wtedy do Leafleta wcale. Mysz idzie dalej starą drogą. `#map` ma wyłączone zaznaczanie tekstu i menu przytrzymania (`-webkit-touch-callout`), żeby przytrzymanie nie wyciągało „Kopiuj / Przetłumacz".

Trzecia zakładka, „Rozkład", to ta sama lista w **drugim trybie panelu**
(rozkłady jazdy — patrz niżej) — na telefonie jedyne wejście w ten tryb, bo
pływające ◷ jest tam schowane razem z ☰. Zakładek jest więc trzy, a stanu
dwa wymiary: widok (`view-map`/`view-list`) i tryb (`mode-timetable`).
Podświetlenie liczy się z obu klas na `<body>` (`syncTabs` w `app.js`),
a nie z ostatniego kliknięcia — w rozkłady wchodzi się także spoza paska
(przycisk „trasa" przy propozycji) i zakładki mają za tym nadążyć.
„Mapa" trybu nie rusza: w rozkładach mapa to sposób wybrania przystanku
(klik w słupek), a nie wyjście z nich; wychodzi się dopiero „Trasami",
które przywracają wachlarz propozycji bez ponownego szukania. A że „Trasy"
przy okazji zabierają z mapy na listę, karta rozkładu dostaje w tym jednym
widoku (telefon + mapa) mały niebieski przycisk **✕ „Zamknij rozkład"** na prawym końcu wiersza z czasem — to samo wyjście
z trybu, tyle że zostawia na ekranie mapę, na którą się właśnie patrzyło. Klasy `view-map`/`view-list` na
`<body>` na szerokim ekranie nie robią nic — tam widać oba widoki naraz.
Kadr mapy liczy się zawsze pod widok mapy, także gdy patrzymy na listę: to
ten kadr zobaczymy po przełączeniu zakładki.

Na czas szukania (dwa zapytania naraz: przepływy + lista) leci **kółko
ładowania** w dwóch miejscach, bo w każdym widoku widać co innego: w
komunikacie „Szukam połączeń…" i na przycisku „Szukaj" — na telefonie w
widoku mapy panel wyników jest schowany, więc samo pierwsze byłoby niewidoczne
akurat tam, gdzie wyszukiwanie odpala się samo po drugim kliknięciu w mapę.
Gasi je tylko odpowiedź na aktualne zapytanie (`requestToken`), a ✕ w trakcie
szukania podbija token — porzucone zapytanie nie dorysuje już wyników relacji,
której nie ma na ekranie.

W nagłówku stoi **pasek warstw** — same ikonki, z pełnym zdaniem
w podpowiedzi: ◉ pojazdy na żywo, 🚗 wolne auta Traficara, 🚲 rowery zwykłe
i ⚡ elektryczne. Strefę oddawania aut (zgłoszenie #157) pokazuje najechanie
na auto; przycisk 🅿 trzymający ją na stałe i jeden wspólny przycisk rowerów
zamiast dwóch włącza się w sekcji „Layout" pod ⚙. Bez wyszukiwania warstwy pokazują wszystko,
co jest w mieście (`/api/vehicles`, `/api/cars`, `/api/bikes`); przy
narysowanej mapie zawężają się do niej — pojazdy do linii z tej mapy, auta
i rowery do tych, do których mapa dowozi (punkty 15 i 16 kontraktu). Rower to
wybór PASAŻERA („mam konto w WRM" albo nie), a nie strojenie algorytmu,
dlatego stoi tu, a nie pod ⚙: włączony 🚲 albo ⚡ dokłada też do listy
propozycje z rowerem (`bikes=1` w `/api/flow`), a wsiada się w nich tylko
tam, gdzie stoi rower włączonego rodzaju. Lista mówi o tym samym, co mapa
(zgłoszenie #163), więc zgaszony 🚗 zdejmuje z niej propozycje kończące się
Traficarem (`traficar=0`). Stan przycisków przeżywa
odświeżenie strony (`localStorage`), a ich zmiana przelicza gotowy wynik bez
ruszania kadru — relacja się nie zmieniła.

Gdy rower jest włączony, a propozycji z rowerem nie ma, pod listą staje
kartka mówiąca dlaczego (`bikeNoteHtml`) — brak wyniku i zepsuta funkcja
wyglądają inaczej tylko wtedy, gdy ktoś to powie.

Ustawienia Developerskie są schowane za przyciskiem ⚙. Czysty JS bez frameworka, cała logika w `static/app.js`. Panel to jedna lista wszystkich ustawień z polem wyszukiwania na górze, które filtruje po widocznej nazwie wiersza albo po jego etykiecie (bez względu na wielkość liter i polskie ogonki); wyniki idą płaską listą, każde ustawienie raz. Każdy wiersz `.set-row` niesie w `data-labels` tagi opisujące wyłącznie to, czego ustawienie dotyczy z punktu widzenia pasażera (np. „Rower, Czas”); wstawia je serwer z rejestru `settings.json` (patrz niżej). Nagłówki grup `app.js` składa z nich sam, z wierszy widocznych w danej chwili: każda etykieta z co najmniej trzema wierszami dostaje nagłówek, a wiersz stoi pod każdą swoją etykietą (kontrolka jest jedna, pod pozostałymi nagłówkami stoją kopie przekazujące zmianę oryginałowi, więc zmiana liczy się raz); wiersz bez nagłówka trafia do „Inne”. Kolejność układa się z dziennika 100 ostatnich zmian (nagłówki wg sumy zmian ich wierszy, potem liczby wierszy, potem kolejności w pliku; wiersze w grupie wg liczby zmian) i jest liczona tylko przy starcie i otwarciu panelu, żeby nic nie przeskakiwało; dev-owe ustawienie „Przeliczanie kolejności ustawień najczęściej co” (domyślnie wyłączone) dodatkowo ogranicza to do jednego przeliczenia na wybrany odstęp, a w międzyczasie używa zapisanej kolejności (`metal-planner:settings-order`; nowe ustawienia stają na końcu swojej grupy). Na samej górze stoi rozwinięta sekcja „Proponowane” (3 ostatnio zmienione i do 5 najczęściej zmienianych, bez powtórzeń, max 8; bez danych jej nie ma), a zaraz pod nią zwinięta „Inne niż domyślne” z kopiami wszystkich ustawień (przełączniki, suwaki i listy wyboru) różnych od domyślnych, w kolejności pliku — to jedyny nagłówek z liczbą zmienionych opcji, nie podlega limitowi przeliczania i odświeża się na żywo (nie ma jej, gdy nic nie odbiega od domyślnych). Nagłówki są składane (domyślnie zwinięte, stan per etykieta w `fold:<etykieta>`). Ustawienia tylko dla dewelopera mają we wpisie rejestru pole `"dev": true` (serwer zamienia je na klasę `dev-only`; brak pola znaczy „dla każdego”, więc `false` się nie wpisuje) i znaczek DEV — bez `DEV_MODE` ich nie widać i nie liczą się do nagłówków. Nazwy, opisy (ikonka „i”), tagi, „tylko DEV” i „obsolete” wszystkich ustawień stoją w jednym edytowalnym pliku `settings.json` (korzeń to obiekt z polem `$schema`, które wskazuje `settings.schema.json` i które serwer pomija, oraz listą `settings`; Rider/IntelliJ sam podchwytuje schemę i podpowiada pola z opisami, a test sprawdza plik względem niej; czyta go `settings_registry.py`, `routes.py` przekazuje szablonowi jako `settings`; kolejność wpisów to kolejność na liście). Wpis to `id`, `name`, opcjonalny `description` (tekst ikonki „i”, brak = brak ikonki) `tags` (zwykłe napisy; nowy tag, np. „rare”, działa bez zmian w kodzie: staje się etykietą i szuka się go w wyszukiwarce; grupa z nagłówkiem w ⚙ powstaje dopiero od 3 ustawień z tym samym tagiem, rzadsze tagi działają tylko w wyszukiwarce), opcjonalne `dev` i opcjonalne `obsolete`. Rejestr trzyma tylko to, co da się zmienić bez ruszania kodu (nazwa, opis, tagi, dev, obsolete); typ kontrolki, wartość domyślna i zakres zostają w szablonie, bo kod aplikacji musi z nimi współgrać, a zmiana któregoś z nich samym wpisem w rejestrze rozjechałaby się z kodem i psuła aplikację. Nowe ustawienie to wpis w `settings.json` plus wiersz `.set-row` w `index.html`, który stawia samą kontrolkę i wywołuje makra z rejestru (`dev('id')`, `attrs('id')`, `name('id')`, `info('id')`): rodzaj (przełącznik, suwak, lista wyboru) wynika z kontrolki, wartość domyślna z jej `checked`/`value`/`selected`, a `data-setting` musi być równe `id` kontrolki i `id` wpisu (test `tests/test_rejestr_ustawien.py` pilnuje, że wiersze i wpisy się pokrywają, w tej samej kolejności, że każde `setting('id')`, `SETTING_EFFECTS` i podobne miejsca w kodzie wskazują id z rejestru, i ostrzega o wpisach, których id nie pada nigdzie w kodzie poza własnym wierszem). Przestarzałe ustawienie oznacza się polem `"obsolete": "RRRR-MM-DD"` we wpisie (brak pola = nie jest przestarzałe): ignoruje ono zwykłe tagi (ale nie `dev`: ustawienie deweloperskie widać nadal tylko w trybie deweloperskim), ląduje w grupie „Obsolete” na dole listy ze znaczkiem „obsolete” (żółtym), który sam jest odnośnikiem z podpowiedzią „Korzystasz z tego? Kliknij…” i po kliknięciu otwiera w nowej karcie gotowy formularz nowego zgłoszenia z tytułem `"<nazwa>" nie powinno być obsolete`, opisem „<Wpisz dlaczego ważne>” plus id ustawienia i datą obsolete oraz etykietą `to discuss`. Miesiąc po tej dacie ustawienie znika z menu (wiersz zostaje w DOM jako `data-expired`) i wraca do wartości domyślnej: zapamiętana wartość przestaje działać (nie jest kasowana z pamięci przeglądarki); do tego czasu działa normalnie. Przykład wpisu: `{"id": "tt-past", "name": "Szare godziny w tablicy", "tags": ["Rozkład", "Czas"], "obsolete": "2026-11-15"}`; `data-tuning` oznacza strojenie chowane stałą w `app.js`. Zapamiętywanie, przywracanie, „Przywróć domyślne”, pasek „zmienione”, kopie pod nagłówkami, „Proponowane”, „Inne niż domyślne” i statystyki dostaje każde takie ustawienie samo, tym samym mechanizmem (blok „USTAWIENIA” w `app.js`). Aplikacja czyta wartość przez `setting('id')` w chwili użycia; jeśli zmiana ma coś od razu zrobić (przemalować, przeliczyć), dopisuje się wpis w `SETTING_EFFECTS` (`paint` – też na starcie, `react` – po ruchu). Wartości lądują w `localStorage` pod jednym kluczem `metal-planner:settings` (`{id: wartość}`, razem ze stanem zwinięcia nagłówków `fold:<etykieta>`); dawne klucze (`dev-prefs`, `time-prefs`, `dot-prefs`, `look-prefs`, `sound-prefs`) są przenoszone jednorazowo przy pierwszym wczytaniu. Poza `DEV_MODE` wartości wierszy `dev-only` są pomijane, nie kasowane. Wspólne testy (`tests/test_ustawienia_wspolne.py`) przechodzą po wszystkich wierszach: opis, zapamiętanie, „Przywróć domyślne”, pasek, kopie, liczenie zmian raz; te, od których zależy odpowiedź serwera, idą w query stringu `/api/flow`. Jeden przycisk „Przywróć domyślne” kasuje wszystkie zapamiętane ustawienia i przeładowuje stronę.
Ustawienie „Schemat obok mapy” (`scheme-on`, domyślnie wyłączone) dokłada obok mapy zwijany panel „Schemat” (#367): tę samą mapę zdjętą z geografii jako schemat blokowy — start na górze, cel na dole, węzły to jasnoniebieskie zaokrąglone pudełka z kropek przesiadek z mapy (z ich tablicą odjazdów po najechaniu), a linie jadące tym samym odcinkiem (te same dwa węzły) to jedna kreska z jednym napisem z wszystkimi numerami; grupa z tramwajów i autobusów jest w czerwono-niebieskie paski. Kreski i napisy rysuje sam front (`renderScheme`): linia, z której się wysiada, kończy się strzałką na górnej krawędzi pudełka, a grupa, która węzeł tylko mija w całości (serwer oznacza linie `chain` po obu stronach węzła), idzie przez pudełko jedną ciągłą pionową kreską bez strzałki; grupa, która się w węźle dzieli, kończy się przy pudełku (strzałką tylko, gdy ktoś z niej wysiada), a dalsze kreski ruszają z jego dołu osobno. Linie jadą jedną kreską tylko z tymi, z którymi mają ten sam los przy następnym i poprzednim pudełku (wysiadająca 18 i jadąca dalej 145 to osobne kreski), a kreski tych samych dwóch węzłów zbiegają się w połowie odcinka w jedną z plakietką wszystkich numerów. Kreski omijają pudełka, przez które nie przejeżdżają. Serwer składa graf jako lustro mapy (`_scheme`): pudełka to kropki mapy, start i cel, plus miejsce, w którym narysowana linia się urywa, choć kropki tam nie ma (pole `bare`); każda linia, którą mapa rysuje, idzie od kropki do kropki tak, jak ją mapa rysuje (kawałki tej samej linii na szwie to jedna jazda), a kropki, które mija, to `chain` po obu stronach. Schemat nie ocenia, czy linia dokądś prowadzi, nie odcina ślepych gałęzi i nie ma własnych przesiadek ani ukrytych przejść pieszych; Polinka zostaje ukryta. Godzin na schemacie na razie nie ma (decyzja użytkownika); serwer wciąż liczy je w `_scheme_times` (`arrive_sec`, `fast`), front ich nie używa. Panel da się przybliżać i przesuwać (pole `scheme` w etapie „map”). W ⚙ stoją też ustawienia z #367 (zwykłe wiersze wspólnego mechanizmu, skutki w `SETTING_EFFECTS`): „Chodzenie pieszo” i „Pokaż zakres mapy na pasku” (domyślnie wyłączone; zmiana przerysowuje pasek); etykieta „Chodzenie” zbiera też tempo marszu.
Wiersz DEV „Statystyki ustawień" na liście ustawień prowadzi do strony `/statystyki` (tylko z `DEV_MODE`, inaczej 404). Zgłoszenie #404: `app.js` liczy lokalnie, w `localStorage` (`metal-planner:settings-stats`), ile razy i kiedy zmieniono każde ustawienie oraz użyto „Przywróć domyślne" (to ostatnie nie kasuje statystyk), i zapisuje tam też nazwy ustawień, bo strona `statystyki.js` nie ma panelu; nic nie idzie na serwer.

Z `DEV_MODE` pod nazwą aplikacji stoi data i godzina deployu (#446, `config.deployed_at`): w kontenerze czas budowy obrazu, który `Dockerfile` zapisuje po `COPY` do pliku `DEPLOYED_AT` (nowy commit go odświeża, restart kontenera nie), a lokalnie, bez Dockera, pliku nie ma i pod tym samym napisem „Deployed” stoi godzina uruchomienia serwera.

#### Rozkłady jazdy — drugi tryb panelu (`static/timetable.js`)

Obok wyszukiwarki połączeń panel ma drugi tryb, przełączany przyciskiem
**◷ Rozkłady** tuż obok ← (chowania panelu); na telefonie jest to trzecia
zakładka na dole, „Rozkład", obok „Mapy" i „Tras". W widoku mapy karta
rozkładu ma mały niebieski przycisk **✕ „Zamknij rozkład"** przy czasie — wychodzi z trybu bez
schodzenia z mapy. Oba tryby zajmują to samo miejsce — wejście w rozkłady
chowa okienko wyszukiwania, wyjście przywraca je razem z tym, co było
narysowane na mapie, bez ponownego szukania.

Jest **jedno pole** na jedno i drugie: „17" to linia, „Katedra" to
przystanek. Rodzaj widać na liście podpowiedzi — linie mają plakietkę
w kolorze pojazdu, przystanki znaczek słupka — czyli tam, gdzie faktycznie
jest potrzebny, a nie w przełączniku ustawianym przed wpisaniem czegokolwiek.

Pod polem stoi **czas** — ta sama ramka co w wyszukiwarce, na całą szerokość karty: „Odjazd", godzina i „teraz", a obok nich — bez rozwijania — data. Godzina nic nie dociąga — odpowiedź niesie całą dobę, więc jej zmiana tylko przesuwa to, od czego zaczyna się tablica przystanku, i kurs rysowany na mapie. Godzina i data są **jedne dla całej aplikacji**: to dosłownie te same dwa pola, które przy zmianie widoku przenoszą się między panelem wyszukiwarki a kartą rozkładów (jedno miejsce, w którym godzina żyje, więc kod ustawiający ją wprost, np. link do wyszukiwania, nie musi nic wiedzieć o rozkładach), więc zmiana w jednym widoku jest widoczna w drugim, z tą samą zasadą co w wyszukiwarce — nieruszana to „teraz" (odświeża się po powrocie z tła w obu polach naraz), wpisana ręcznie zostaje, a „teraz" w któregokolwiek widoku wraca oba. Rozkład już otwarty nie przelicza się po cichu, gdy godzina zmieni się w tle; dopasowuje się przy ponownym wejściu w Rozkłady (inna data = nowe zapytanie, sama godzina przesuwa tablicę). Rozkład linii godziny nie używa, więc po wczytaniu linii w ramce zostaje sama **data**, bez godziny i „teraz"; pusty wpis albo przystanek przywracają pełne pole.

**Linia** odpowiada na „którędy jedzie": wybór wariantu i lista jego
przystanków, z przebiegiem na mapie. Kierunki podstawowe stoją obok siebie,
a kursy skrócone (do zajezdni, z pętli w połowie trasy) chowają się pod
rozwijaniem — jest ich zwykle więcej niż samych kierunków i równorzędnie
pokazane zamieniają wybór kierunku w szukanie w liście. Przy każdym
kierunku widać, ile kursów nim jedzie — to po tym poznaje się ten, którym
linia jeździ cały dzień.

Godzin tu nie ma i to jest wybór, nie brak: rozkład wisi na słupku, a nie
na trasie, więc „o której to jedzie" ma sens dopiero razem z „skąd" — i tam
się o nie pyta, przyciskiem opisanym niżej.

Kursy są grupowane po ciągu przystanków, nie po samym napisie na czole:
zlanie ich w jedną listę dałoby trasę, przez połowę której połowa tych
kursów nie przejeżdża.

Kliknięcie przystanku na liście przybliża go na mapie, a przycisk
**„odjazdy"** z prawej strony wiersza przeskakuje na tablicę tego
przystanku — od razu z właściwym słupkiem i samą tą linią, bez odhaczania
reszty ręcznie. Krawędź bierze się z rozkładu, więc trafia w tę stronę,
którą linia faktycznie jedzie.

W drugą stronę wiedzie przycisk **„trasa"**, stojący tam, gdzie widać sam
numer linii: przy przejeździe w rozwiniętej propozycji, w tablicy odjazdów
pod kropką przystanku na mapie i pod rozwiniętym kursem tablicy. Otwiera
rozkład tej linii — i od razu na kierunku, którym jedzie ten konkretny kurs,
a nie na tym, który ma więcej kursów w ciągu dnia. Powrót przyciskiem ←
przywraca wachlarz połączeń i wybraną propozycję bez ponownego szukania,
więc zajrzenie w trasę nic nie kosztuje. Linie, których nie ma w rozkładzie
(pociągi PKP), przycisku nie dostają.

**Przystanek** — po nazwie albo kliknięciem słupka na mapie. Tablica
odjazdów wszystkich linii, z plakietkami do odhaczania: zostaje rozkład
złożony dokładnie z tych linii, które zaznaczysz — od jednej do wszystkich
naraz. Trasy zaznaczonych linii, **od tego przystanku dalej**, rysują się
na mapie (do ośmiu linii, wyżej z węzła robi się kłębek); kliknięcie
konkretnego odjazdu pokazuje ten jeden kurs z godzinami na każdym
przystanku.

Jedna nazwa to zwykle kilka **słupków**, a z każdego jedzie się w inną
stronę — karta „Słupki" wypisuje je kierunkami (nazywają się przecież tak
samo) i zawęża do jednego tablicę, listę linii i trasy na mapie. Słupki są
też punktami na mapie: klik w przygaszony przełącza tablicę na niego.

Tablicę czyta się na dwa sposoby: **„podana godzina"** to lista najbliższych
odjazdów, a **„pełny rozkład"** to zapis ze słupka — wiersz na godzinę,
w wierszu minuty kursów, cała doba na jednym ekranie. Ten drugi dotyczy
jednej linii naraz (pod zlanym ciągiem minut nie wiadomo, co podjedzie),
a kierunek odróżniają odnośniki, tak jak na papierze.

### 4. PWA — `static/manifest.webmanifest` + `static/sw.js` + `static/pwa.js`

Aplikacja instaluje się na telefonie i na pulpicie (ikona, własne okno bez
paska adresu, ekran startowy). Manifest opisuje nazwę, kolory i ikony;
service worker odpowiada za start bez sieci; `pwa.js` spina to z UI —
rejestruje workera, pokazuje przycisk ⤓ (tylko wtedy, gdy przeglądarka
faktycznie proponuje instalację) i podmienia front na nowy.

O nowej wersji nie pytamy. Worker robi `skipWaiting()` przy instalacji, więc
przejmuje stronę od razu, a `pwa.js` łapie `controllerchange` i przeładowuje
kartę — kod na ekranie jest w tym momencie i tak już stary. Robimy to tylko
wtedy, gdy nie ma czego zgubić: dopóki użytkownik niczego nie kliknął ani nie
wpisał. Przeglądarka sprawdza workera właśnie przy wejściu na stronę, więc
przeładowanie wypada ułamek sekundy po odświeżeniu i wygląda jak jego część.
Jeśli ktoś zdążył już czegoś szukać, zostawiamy go w spokoju — nowa wersja
wjedzie przy następnym wejściu, a wywalony w pół drogi formularz jest gorszy
niż jedno wyszukiwanie na starym froncie. Wymusić sprawdzenie można z panelu
⚙, który porównuje wersję działającą z tą wydawaną przez serwer.

Service worker jedzie z **`/sw.js`**, a nie ze `/static/` — zasięg workera
to jego katalog, więc z `/static/sw.js` nie objąłby strony głównej. Stąd
osobny endpoint w `routes.py`. Strategie są dobrane per rodzaj zasobu:

| Zasób | Strategia | Dlaczego |
|---|---|---|
| strona `/` | sieć, offline ostatnia znana kopia | rozkład ma być świeży, ale bez sieci lepiej pokazać powłokę niż dinozaura |
| `/api/*` | tylko sieć | odpowiedź zależy od godziny; offline zwracamy `{error: …}`, które UI pokazuje jak każdy inny błąd |
| statyki i Leaflet | cache od razu, odświeżenie w tle | start bez czekania na sieć |
| kafelki mapy | cache od razu, limit 400 | raz obejrzana okolica działa offline |

Kafelki pobieramy z `crossOrigin` (`static/app.js`), żeby worker dostawał
normalną odpowiedź zamiast nieprzejrzystej — przeglądarka rozlicza te drugie
z limitu miejsca po ~7 MB za sztukę niezależnie od tego, że kafelek waży
kilkanaście kilobajtów.

**Wersji cache'ów nie podbija się ręcznie.** `VERSION` w `sw.js` to
placeholder, w który Flask przy serwowaniu `/sw.js` wstawia skrót SHA-256
z zawartości `static/` i szablonu (`_frontend_digest` w `routes.py`).
Zmiana dowolnego pliku frontu zmienia treść workera, więc przeglądarka
widzi nową wersję, a ta przy aktywacji kasuje cache'e po poprzedniej.
To odpowiednik hashowanych nazw plików z bundlerów (Vite, Workbox), tylko
liczony w locie — bez build stepu, którego ten projekt poza tym nie ma.
Skrót liczymy z zawartości, nie z dat: w kontenerze po każdym buildzie daty
są nowe, a pliki te same. Koszt to ~0,3 ms na żądanie `/sw.js`.

Panel ⚙ pokazuje wersję działającą w przeglądarce i pozwala **wymusić
sprawdzenie aktualizacji** (`registration.update()`). Przycisk odpowiada
w jednym z trzech stanów: wszystko aktualne, jest nowa wersja (instaluje
się, wejdzie po odświeżeniu strony) albo — i po to głównie powstał —
**awaria**: serwer wydaje inną wersję, niż ta, na której chodzi aplikacja,
a przeglądarka mimo wymuszenia nie widzi aktualizacji. To sygnał, że
`/sw.js` jest gdzieś po drodze cache'owany (proxy, CDN, nagłówki) i
użytkownicy zostają na starym froncie. Bez tej diagnostyki taka awaria jest
niewidoczna: wszystko działa, tylko nikt nie dostaje poprawek. Sam `/sw.js`
jest z tego powodu wyłączony z cache'owania w workerze — pytanie o wersję
musi trafiać do serwera.

Wyjątkiem jest cache kafelków
(`planer-tiles-1`): jest poza wersjonowaniem, bo mapa nie zmienia się razem
z aplikacją i szkoda ściągać jej po każdej poprawce w CSS.

Bez sieci **i** bez zapamiętanej powłoki (np. pierwsze wejście offline)
zostaje `static/offline.html` — strona bez żadnych zależności.

## Algorytmy

### CSA — Connection Scan Algorithm (`plan_route`)

Nie budujemy grafu. „Połączenie" to jeden przejazd między dwoma sąsiednimi
przystankami konkretnego kursu. Wszystkie połączenia dnia leżą w tablicy
posortowanej po czasie odjazdu; jeden liniowy skan od godziny odjazdu
wystarczy, by policzyć najwcześniejszy przyjazd wszędzie:

- do połączenia można „wsiąść", jeśli już siedzimy w tym kursie, albo jesteśmy
  na jego przystanku odpowiednio wcześnie (bufor przesiadki 1 min, do
  2026-09-24 były to 2; start
  i dojście piesze bez bufora — trzyminutowa podłoga przejścia jest od bufora
  większa, więc go w sobie mieści);
- między słupkami leżącymi blisko siebie przechodzi się PIESZO, bez względu na
  nazwę i na to, czyja to sieć (`gtfs._nearby_bridges`, promień
  `WALK_M` = 600 m — ten sam na starcie, w przesiadce, u celu i przy punkcie
  klikniętym na mapie). Czas przejścia liczy się z samej odległości w linii
  prostej (0,7 m/s, w górę do pełnych minut, nie mniej niż 3) i krawędź niesie
  go ze sobą — stałej czasu przejścia nie ma. Tempo pytający może zmienić pod
  zębatką na jedno z trzech (`gtfs.WALK_PACES`: 0,55 / 0,7 / 0,9 m/s); każde
  inne niż domyślne to osobna kopia dnia z przeliczonymi krawędziami
  (`gtfs.with_pace`), liczona raz i trzymana razem z dniem. Tą samą drogą łączą się kolej
  i MPK: dworzec i stojące pod nim przystanki nazywają się inaczej, a i tak
  dzieli je kilka minut marszu. Przejście relaksuje się po wysiadaniu
  z pojazdu albo z samego startu relacji, zawsze o JEDEN krok — nie da się iść
  pieszo dwa razy pod rząd. Do kursu, który i tak zatrzymuje się tam, gdzie
  stoimy, nie wolno dojść pieszo wcześniej (`_cheaper_boarding`): marsz ma
  otwierać nowy kurs, a nie dosiadać nas do własnego;
- kursy po północy mają w GTFS godziny 24:xx+ i liczą się do doby, w której
  wyruszyły, więc rozkład dnia D obejmuje też ogon dnia D-1 przesunięty
  o -24 h — to on obsługuje godziny 00:00-06:00 (patrz `gtfs.PREV_DAY_SEC`);
- punkt wsiadania w kurs zapisuje się przy pierwszym jego przystanku, na
  który zdążymy, ale jest przesuwany dalej, jeśli po drodze mijamy przystanek
  osiągalny MNIEJSZĄ liczbą przejazdów (w skrajnym przypadku sam start).
  Godziny to ten sam pojazd, więc przyjazd się nie zmienia — znika za to
  etap "dojedź pod początek trasy tego autobusu, który i tak zaraz Cię
  minie" (patrz `planner._cheaper_boarding`; odpowiednik reguły postępu,
  którą mapa przepływów ma u siebie od 2026-07-18);
- przy REMISIE na godzinie przyjazdu wygrywa droga z mniejszą liczbą
  przejazdów. Bez tego o wyniku decyduje kolejność skanowania i potrafi
  wyjść "wysiądź i przesiądź się do sąsiedniego autobusu, który dowozi
  o tej samej minucie". Lista propozycji z mapy sortuje tak od dawna
  (`_enumerate_journeys`), skan dostał to samo;
- gdy pojazd, którym już jedziemy, sam dowozi do celu, obok trasy ze skanu
  staje jej wariant **bez tej przesiadki** (`_seated_legs`; na celu relacji
  liczy się też inny słupek tego samego przystanku — nocne linie zjeżdżają
  na różne perony jednego dworca). Obie opcje idą na listę propozycji;
  `TRANSFER_GAIN_SEC` (domyślnie 10 min, suwak w panelu ⚙) rozstrzyga
  wyłącznie, która jest **proponowana jako najlepsza** — przesiadka musi
  tyle oszczędzić, żeby wyprzedzić jazdę bez niej. Nic nie znika: przy
  progu 0 kolejność wraca do samego przyjazdu. Okno czasowe mapy jest
  nietknięte, `best_arr` zostaje najwcześniejszym możliwym przyjazdem;
- trasę odtwarzamy wstecz po zapisanych wskaźnikach (które połączenie
  poprawiło który przystanek).

Pierwsze zapytanie dnia kosztuje ~1 s (ładowanie tablicy do RAM),
kolejne są natychmiastowe (~30 ms).

### Lista propozycji tras (część `plan_flow`, nie osobny algorytm)

Mapa przepływów pokazuje, **czym w ogóle da się dojechać**; lista nazywa
z tego kilka gotowych wariantów z godzinami. To już NIE jest osobny skan —
lista to po prostu ścieżki przeczytane wprost z tego samego grafu segmentów,
który mapa właśnie narysowała (`_extract_transfer_graph` +
`_enumerate_journeys`, wołane na końcu `plan_flow`, po `_select_and_anchor`).
Efekt: lista nigdy nie pokaże przesiadki, której nie ma na mapie, i reaguje
na to samo, co mapa rysuje — dawniej to nie było prawdą
(lista miała własne, niezależne od mapy okno).

1. **Graf przesiadek** (`_extract_transfer_graph`): węzły to już narysowane,
   przycięte segmenty mapy; krawędzie to miejsca, gdzie z wyjścia jednego
   segmentu da się zdążalnie wskoczyć w drugi — dokładnie ten sam warunek
   porównywalnej jasności, którego `_select_and_anchor` już użył, żeby
   uznać koniec segmentu za zakotwiczony. Punkty startowe to segmenty
   zaczynające się na starcie relacji.
2. **Przeszukiwanie** (`_enumerate_journeys`): w przód od startu, najpierw
   najjaśniejsze gałęzie, z sufitami kosztu (limit etapów na propozycję,
   limit zebranych wariantów, limit odwiedzonych węzłów) — duże miasto przy
   gęstej mapie mogłoby inaczej dać kombinatoryczną eksplozję.
3. Odpada powtórzony układ (te same linie wsiadane na tych samych
   przystankach); ranking po przyjeździe, potem liczbie przesiadek, potem
   czasie oczekiwania — tak jak dawniej.

Etapy dostają geometrię wprost z segmentu (ten sam `gtfs.shape_slice`, jedno
połączenie do bazy na całe zapytanie - i mapę, i listę), więc wybrana
propozycja rysuje się po realnych ulicach i torach.

#### Ostatni etap Traficarem (`traficar.py`)

Do tej samej listy dokładają się **propozycje kończące się wynajętym autem**:
komunikacja dowozi w okolicę celu, a ostatni kawałek — ten, na który nie ma
już sensownej linii — jedzie się Traficarem. Propozycja ma cztery części po
kolei: przejazd(y) komunikacją → dojście z przystanku do auta → pięć minut na
odbiór i start → jazda do celu.

Skąd auta: `fioletowe.live` (open source, GPLv3, `divadsn/traficar-map`)
republikuje wewnętrzne API Traficara jako REST/JSON bez klucza; Wrocław to
`zoneId=3`. To **strona trzecia**, nie sam operator, więc feed może zniknąć
bez ostrzeżenia — stąd wyłącznik `TRAFICAR=0` i zasada, że każdy błąd tego
źródła jest brakiem propozycji z autem, nigdy błędem wyszukiwania.

Skąd kandydaci: NIE z grafu segmentów mapy (ten prowadzi do celu, a tu trzeba
czegoś innego — dojazdu w okolicę auta), tylko wprost ze śladu skanu CSA,
który `plan_flow` i tak już ma policzony na potrzeby deadline'u
(`_reached_times` czyta z niego godziny bez drugiego skanu). Dla każdej pary
„przystanek wysiadania + auto" liczy się godzina dotarcia do celu; zostają
najwyżej dwie, po jednej na miejsce i na auto, i tylko te mieszczące się
w tym samym oknie czasowym co reszta listy. Odpada auto dalej niż 600 m od
przystanku oraz takie, którego zasięg nie pokrywa przejazdu z zapasem.
Długość samej jazdy nie ma progów (do 2026-09-15: 1,5–25 km) — o tym, czy
auto się opłaca, rozstrzyga godzina przyjazdu.

**Czas jazdy jest szacowany i jest to powiedziane wprost.** Auto nie ma
rozkładu, a routingu samochodowego w projekcie nie ma — czas i dystans
wychodzą z odległości w linii prostej: krętość ×1,30, 34 km/h. Obie stałe są
**zmierzone**, nie wzięte z głowy: 30 losowych par przystanków przepuszczonych
jednorazowo (poza aplikacją, w runtime nic takiego nie jest wołane) przez
prawdziwy routing samochodowy OSRM. Mediana krętości wyszła 1,30, mediana
prędkości 36 km/h; bierzemy 34, bo profil OSRM liczy jazdę swobodną, bez
korków, a plan ma bywać pesymistyczny (punkt 12 kontraktu).

Ile to warte: błąd czasu 19% (mediana), 34% (90. centyl), zakres −23%…+54%,
zawyżenie w 21 z 30 przypadków — czyli najczęściej w bezpieczną stronę. Błąd
dystansu 10% / 22%. Stałe sprzed pomiaru (1,35 i 27 km/h) myliły się co do
czasu o 47% mediany i zawyżały w 30 z 30 przypadków, w skrajnym dwukrotnie.

Ten rozrzut dyktuje sposób pokazywania: dystans w **pełnych kilometrach**
(przy 22% rozrzutu „7,7 km" udawałoby odczyt z licznika), wszystko z „ok.",
czas podróży na karcie też z „ok." i przygaszony, a rozwinięta karta mówi
wprost „czas i dystans szacowane z odległości — auto nie ma rozkładu".
Szacunki idą w górę do pełnej minuty.

**Czego ten szacunek nie dotyka: mapy przepływów.** Mapa rysuje wyłącznie
godziny odczytane z rozkładu (punkt 10 kontraktu), a ta jedna odczytana nie
jest. Propozycja z autem rysuje się więc dopiero po jej wybraniu, tak jak
każda inna trasa z listy: kreskowaną linią bez otoczki, bo odcinek auto → cel
jest prostą, a nie przebiegiem ulicami.

#### Auto jako miejsce na mapie (`traficar.map_cars`)

Auto jest na mapie od 2026-09-12 (punkt 15 kontraktu). Mapa traktuje je
tak, jak traktuje przystanek: to **miejsce, do którego da się dojść**. Wolne
auto oddalone o jedno dojście (`gtfs.WALK_M`, czas z `gtfs.walk_time_sec` —
ta sama reguła co wszędzie, punkt 14) od czegoś, co mapa NARYSOWAŁA
(`planner._drawn_reach`) albo od samego startu, jest kandydatem i mówi,
o której da się przy nim być.

Które auta stają na mapie, rozstrzygają trzy liczby — trzy powody, dla
których bierze się auto (zgłoszenie #150): o której się przy nim jest, ile
daje za nie program „Ogarniam" i o której **mniej więcej** dowiezie do celu.
Ta ostatnia to szacunek prostszy niż w propozycjach: jedna prędkość w linii
prostej do celu (domyślnie 22 km/h — pomiar OSRM bez korków, pomniejszony
o jedną piątą) plus stały narzut na ruszenie i parkowanie (domyślnie 8 min);
oba pasażer ustawia pod ⚙. Zostaje zbiór Pareto, a suwak „ile aut" dokłada
kolejne poziomy w całości (`traficar.map_skyband`). Dostawczaki to osobny
wybór, domyślnie wyłączony. W dymku domyślnie stoi odległość do celu w linii
prostej; szacowaną godzinę dopisuje przełącznik „Godzina dojazdu autem".

Znaczniki pojawiają się tylko wtedy, gdy wyszukiwana godzina leży nie dalej
od teraz niż zasięg z ustawienia „Pokazuj auta Traficara do" (3 h / 24 h /
bez limitu, domyślnie 3 h; liczone tak samo w przód i wstecz, zgłoszenie
#490) — auta stoją tam, gdzie stoją teraz. Poza zasięgiem pasek komunikatów
mapy mówi o tym wprost, a milczący feed albo `TRAFICAR=0` po prostu zabiera
znaczniki.

#### Rower jako miejsce na mapie (`bikes.map_places`, punkt 16 kontraktu)

Od 2026-09-12. Wzorzec ten sam, co przy aucie — kropka, do której mapa
dowozi jednym dojściem — z jedną różnicą: **z roweru się JEDZIE**, więc mapa
mówi też, dokąd i ile to trwa. Rower jest przejściem o innym tempie i wolno
go liczyć z tego samego powodu, z którego wolno liczyć marsz (punkt 10: zakaz
szacowania dotyczy pojazdów, które mają rozkład).

**Reguła sensu: przejazd zostaje, jeżeli po zsiadaniu zdąży się jeszcze
wsiąść w coś, co mapa RYSUJE** (albo dojechać pod sam cel). Nie musi być
szybszy niż tramwaj — ktoś może chcieć jechać rowerem właśnie dlatego, że woli
rower — ale musi prowadzić do czegoś widocznego. Technicznie: `planner` podaje
`_drawn_boardings` (najpóźniejsza godzina, o której mapa pozwala na danym
słupku wsiąść w kawałek jadący DALEJ) plus krańce relacji liczone do
deadline'u, a przejazd przeżywa, gdy dla najbliższego słupka przy stacji
docelowej `przyjazd + dojście ≤ board[słupek]`.

Pierwsza wersja brała tu `latest` ze skanu wstecz i to był błąd tej samej
klasy, co kiedyś przy autach: skan zna pół miasta, więc rower proponował
przejazd „pod przystanek, z którego mapa nie rysuje ani jednego odjazdu".
Efekt był drastyczny — na Kozanowie o 21:07 kropek było kilkadziesiąt, po
poprawce jest dwanaście.

Model czasu jest tu JEDNĄ prędkością liczoną po linii prostej
(`MAP_RIDE_MPS`, 10 km/h — to 14 km/h realnej jazdy podzielone przez 1,35
krętości miasta, zaokrąglone w dół) plus stały narzut na wypożyczenie
i oddanie (`MAP_OVERHEAD_SEC`, 2 min). Rozbicie na prędkość × krętość ma sens
tylko tam, gdzie zna się przebieg trasy — mapa zna wyłącznie odległość
w linii prostej, więc dwie liczby udawałyby wiedzę, której nie ma. Propozycje
tras liczą tym samym modelem, a dojście do stacji zwykłym marszem
(`gtfs.WALK_M`, `gtfs.walk_time_sec`) — od zgłoszenia #151 nie ma już osobnego
modelu propozycji.

Przejazd zaczyna się na stacji **albo przy rowerze stojącym luzem**
(`free_bike_status` — we Wrocławiu jest ich ponad sto naraz), a kończy zawsze
na stacji: za zostawienie roweru poza stojakiem operator liczy osobno i dużo.
Przy pytaniu o inną dobę kropki zostają, znika tylko stan stojaka i rowery
luzem.

Wielkości z pomiaru (2026-09-12, 17:30): Kozanów → pl. Grunwaldzki 95 kropek
i 807 przejazdów, Osobowice → Biskupin 68 i 567, Katedra → Leśnica 53 i 198,
Wojszyce → Dworzec Główny zero. To ostatnie **nie** dlatego, że na południu nie
ma stacji WRM — są, 31 poniżej Wojszyc, aż po Siechnice i Bielany. Powód jest
inny: przy samych Wojszycach żadna stacja nie leży w promieniu dojścia od
narysowanych przystanków, a te 16 stacji, do których ta mapa dociera, stoi
dopiero przy samym celu — tam okno jest już wyczerpane i żaden przejazd się
w nim nie mieści.

Stąd decyzja, że mapa rysuje same kropki, a kreski przejazdów pokazuje pod
kursorem — kilkaset kresek naraz zasłania mapę, a dwie kropki i tak mówią to
samo, co kreska między nimi. Przy drugim końcu przejazdu widać domyślnie SAMĄ
odległość: godzina jest policzona, nie odczytana, a odległość mówi to samo,
nie udając rozkładu. Oba zachowania da się zmienić pod ⚙, w sekcji
„Przystanki, rowery i Traficary": „Godziny przejazdu rowerem" i „Przejazdy
rowerem zawsze widoczne" (obie domyślnie wyłączone).

Ile kropek stoi na mapie, rozstrzyga reguła z punktu 16 kontraktu: najpierw
stacje (o której jest się przy rowerze, o której w celu, ile przesiadek —
zbiór Pareto i kolejne poziomy, osobny suwak „Ile stacji z rowerem"), potem
przejazdy na każdej stacji osobno. Rodzaj roweru (zwykły, elektryczny) to
odsiew miejsc, nie zmiana wyceny — ten sam na mapie i przy stacji wsiadania
w propozycjach (`bikes.ma_rodzaj`).

### Rower miejski w trasie (`bikes.py` + sekcja ROWER MIEJSKI w `planner.py`)

Włączany przyciskami 🚲 i ⚡ w pasku warstw (`bikes=1` w `/api/flow`); bez
nich odpowiedź jest co do pola taka sama jak przed dodaniem tej warstwy.
Rower jest wyborem pasażera, nie ustawieniem serwera — bez konta w WRM
propozycja z rowerem jest bezużyteczna.

Dane: kanał **GBFS** operatora (nextbike, `system_id` `nextbike_pl`) — ten
sam, który widnieje w oficjalnym rejestrze systemów MobilityData; licencja
podana w kanale to **CC0-1.0**, więc inaczej niż przy Siechnicach nie ma
powodu trzymać źródła wyłączonego. Bierzemy `station_information` (gdzie
stoją stacje, cache na godzinę), `station_status` (ile rowerów i wolnych
miejsc, cache 60 s — tyle deklaruje sam kanał), `free_bike_status` (rowery
luzem) i `vehicle_types` (który rower jest elektryczny). Nic z tego nie
trafia do bazy rozkładów: to stan sprzed minuty, nie rozkład. Wyłącznik:
`WRM_ENABLED=off`; `WRM_GBFS_URL` podmienia adres kanału.

Rower jeździ **między stacjami**, bo tak działa ten system: wypożyczenie
zaczyna się i kończy w stojaku. Wolno mu przy tym stać w **dowolnym miejscu
trasy** — i to bez czterech osobnych algorytmów, bo `plan_flow` ma już
policzone obie połówki odpowiedzi:

- `earliest[słupek]` — o której najwcześniej da się tu być, startując
  z relacji (skan w przód, `_forward`);
- `profile(słupek, t)` — stojąc tu o godzinie `t`, o której jest się w celu
  (profilowy skan wstecz, `_target_profile`).

Wstawienie roweru to złożenie tych dwóch funkcji przez parę stacji (A, B):

```
earliest[X] → dojście X→A → ODBLOKOWANIE → przejazd A→B → zwrot
            → dojście B→Y → profile(Y, …)
```

Skrajne przypadki wychodzą z tego samego wzoru, nie z osobnego kodu: X bywa
samym punktem startu (rower na POCZĄTKU), Y samym celem (na KOŃCU), obie
naraz (sam rower), obie w środku sieci (rower w ŚRODKU — skrót między dwiema
liniami). Pętla po parach stacji (`_bike_candidates`) zostawia po jednym,
najlepszym przedstawicielu każdego z tych czterech **kształtów** — bez tego
lista dostałaby kilka niemal identycznych propozycji z sąsiednich stacji tej
samej okolicy. Odsiewanie par jest geometryczne i robi się przed dotknięciem
rozkładu (dolne ograniczenia: minimalny sensowny przejazd, dojście od stacji
B, odległość B od celu w linii prostej ÷ prędkość najszybszego pojazdu
w sieci), więc 273 × 273 pary kosztują kilka milisekund.

Wybrane pary są dopiero **odtwarzane** etap po etapie dwoma zwykłymi skanami
CSA (`_scan` + `_reconstruct`) — po jednym na każdą połowę trasy. Godziny na
karcie liczone są przy tym od nowa, do przodu, z faktycznie odtworzonych
etapów, a nie przepisane z pętli po parach: tamte są dobre do WYBORU pary,
ale kartę ogląda się minuta po minucie, więc musi się zgadzać sama ze sobą.

Czas etapu rowerowego to dwie rzeczy, widoczne na karcie osobno: **jazda**
i **narzut** na wypożyczenie ze zwrotem — ten sam model co na mapie
(`bikes.ride_time_sec`: jedna prędkość w linii prostej, domyślnie 10 km/h,
plus stały narzut, domyślnie 2 min; oba pasażer ustawia pod ⚙, zgłoszenie
#151). Narzut jest osobno, bo to jedyny moment podróży, w którym stoi się
przed maszyną, a nie czeka na rozkład. Dojście do stacji i od stacji to
zwykłe przejścia piesze (`gtfs.WALK_M`, `gtfs.walk_time_sec`), jak każde
inne. Wszystkie te czasy zaokrągla się **w górę do pełnych minut**
(`bikes._whole_minutes`): karta pokazuje godziny z dokładnością do minuty,
więc przy sekundach „13:03 przyjazd, 1 min dojścia, 13:03 odjazd", a suma
części przejazdu nie równa się jego długości. W górę, bo każde z tych
zaokrągleń jest marginesem.

**Żadnego osobnego progu.** Rower podlega dokładnie tej samej regule co
wszystko inne na liście: mieści się w oknie czasowym mapy (`_deadline`) —
wchodzi, i staje tam, gdzie mu wypada wg wspólnego klucza (`_journey_key`).
Gorsza opcja ląduje na dole, a nie znika.

Kuszące jest dołożyć drugi próg („rower wchodzi tylko wtedy, gdy **wygrywa**
z najlepszym dojazdem bez niego"), bo rower kosztuje osobno: konto, dojście
do stojaka, wypożyczenie, pedałowanie. Odpada z dwóch powodów. Zgoda na ten
koszt **już padła** — włączenie 🚲 albo ⚡ jest właśnie nią. A przede wszystkim taki
próg sprawdzano by na danych zmieniających się **co minutę** (stan stojaków),
podczas gdy kandydaci potrafią stać dokładnie na jego styku: dwa wyszukania
tej samej relacji w odstępie minuty dawałyby raz propozycję z rowerem, raz
żadną. Z zewnątrz jest to nieodróżnialne od zepsutej funkcji (zmierzone na
relacji Wojszyce → pl. Grunwaldzki: `bikes = 0` i `bikes = 1` w odstępie
dwóch sekund).

**Gdy roweru nie ma, front mówi dlaczego** (`bikeNoteHtml` w `app.js`).
Trzy zera wyglądają identycznie, a znaczą co innego: „policzone, nic się nie
mieści w oknie", „kanał operatora milczy" i „pytasz o inny dzień". Pole
`bikes` w odpowiedzi rozróżnia je (`journeys`/`stations`/`live`), więc
wystarczy je wypisać — bez tego brak propozycji jest nieodróżnialny od
zepsutej funkcji.

**Na mapie przepływów** rower jest od 2026-09-12 jako miejsce, nie jako
kurs — patrz „Rower jako miejsce na mapie" wyżej. Wybrana propozycja
z rowerem rysuje się w całości, tak jak każda inna; sam przejazd kreską
**przerywaną**, bo znamy obie stacje, ale nie przebieg ulicami, a ciągła
linia obiecywałaby geometrię, której nikt nie policzył.

Awaria kanału operatora ma jeden skutek: propozycji z rowerem po prostu nie
ma (`bikes.stations_quiet` oddaje pustą listę zamiast rzucać), a reszta
wyszukiwarki działa bez zmian. Odpowiedź niesie wtedy `bikes.stations == 0`,
żeby front miał po czym odróżnić „policzone, rower nic tu nie daje" od „nie
było czego liczyć".

### Start z pokładu pojazdu (`onboard.py`)

Pytanie „skąd" zakłada, że pasażer gdzieś STOI. Siedzący w autobusie nie stoi
nigdzie — jedzie — i pyta o co innego: nie „czym dojechać", tylko **„gdzie
wysiąść"**. Przycisk **Jestem w pojeździe** nad polami zamienia więc „skąd" na
wybór pojazdu (opis niżej, „Wybór pojazdu jednym polem"). Wybór ręczny to trzy
pola: linia, kierunek z czoła pojazdu i przystanek, który ma się przed sobą
(kierunek i przystanek z list — treść jest skończona i znana, a wpisywanie
nazwy w jadącym autobusie to proszenie się o literówkę).

Cała sztuczka jest w jednym zdaniu: **z pokładu podróż zaczyna się na NASTĘPNYM
przystanku, w chwili, gdy pojazd z niego rusza**. Wszystko, co pasażer może
zrobić, zaczyna się właśnie tam i wtedy — zostać w pojeździe (dla skanu:
wsiadanie w ten sam kurs na tym przystanku, z zerowym czekaniem),
wysiąść i przesiąść się (wsiadanie w inny kurs stamtąd), wysiąść i pójść
pieszo, po rower albo do auta (zwykłe przejście stamtąd). `plan_flow` dostaje
słupek i sekundę jak przy każdym innym wyszukiwaniu, więc WRM, Traficar, kolej
i mapa przepływów działają tu tak samo jak wszędzie indziej.

Jedna różnica wobec stania na przystanku (zgłoszenie #67): na ten przystanek
się PRZYJEŻDŻA. Dalsza jazda naszym kursem nie wymaga zapasu, ale każdy inny
pojazd to już przesiadka — dostaje minutę bufora (`TRANSFER_SEC`, reguła
w `planner._board_buffer`, ta sama w skanie, w mapie i przy wyborze miejsca
wsiadania), a w liście propozycji liczy się jako przesiadka, więc musi się
opłacić (`TRANSFER_GAIN_SEC`), żeby wyprzedzić jazdę dalej.

Mapa przepływów jest tu tą samą mapą z ruchów co wszędzie: dalsza jazda tym samym pojazdem i przesiadki po drodze. Dwie rzeczy liczą się inaczej: pojazd, w którym się
siedzi, jest jednym z pojazdów podróży (wysiadka i przesiadka to dwa), a
godzina wyjścia nie jest wartością — pasażer już jedzie, więc każda podróż
wychodzi o tej samej sekundzie i rozstrzyga sam przyjazd.

Zostają więc trzy rzeczy do zrobienia:

1. **Rozpoznanie kursu** (`find_ride`) — z trójki linia + kierunek + przystanek
   ten kurs, który z tego słupka rusza najbliżej godziny pytania — w przód
   ALBO WSTECZ (zgłoszenie #231): kurs, który według rozkładu minął przystanek
   5 min temu, gdy następny jest za pół godziny, to najpewniej spóźniony
   pojazd, w którym pasażer siedzi. Idzie
   indeksem odjazdów dnia (`gtfs.departures_between`), więc kosztuje
   przeszukanie binarne; kurs KOŃCZĄCY bieg na wskazanym przystanku odjazdu nie
   ma wcale, więc „jadę na pętlę, co dalej" znajduje się osobną, wolniejszą
   drogą — po przyjeździe, w oknie połączeń. Nierozpoznany kurs to komunikat
   („linia X nie przejeżdża już dziś przez Y"), a nie pusta lista: pomyłka
   w którymś z trzech pól ma wyglądać jak pomyłka.
2. **Tryb względny** (zgłoszenie #231). Pasażer jest w pojeździe TERAZ, więc
   gdy rozkładowa godzina kursu przy wskazanym przystanku odjeżdża od godziny
   pytania o więcej niż 3 min (`OFF_SCHEDULE_SLACK_SEC`, ten sam zapas w obie
   strony; suwak w ⚙, sekcja „Jestem w pojeździe"), pojazd jedzie od teraz:
   cały jego dalszy kurs przesuwa się o różnicę (`late_sec`), z tymi samymi
   odstępami między przystankami, a wszystkie inne pojazdy zostają przy
   rozkładzie. Plan dostaje na to kopię dnia z tym jednym kursem przesuniętym
   (`gtfs.with_shifted_trip`). Rozkładowy egzemplarz kursu z niej znika: to
   ten sam pojazd, a przesiadka w niego „o czasie" dalej na trasie byłaby
   przesiadką w pojazd, którego tam wtedy nie będzie. Indeksów dnia kopia nie
   buduje od nowa (`gtfs._ShiftedTripIndex`), więc kosztuje pojedyncze
   milisekundy. Nad polem celu staje wtedy żółty komunikat z dwóch krótkich
   linijek z ikonami — fakt i co z nim zrobić: przy spóźnieniu „🕒 134
   prawdopodobnie spóźniony ~12 min (rozkład 15:48) / ⏩ Godziny pojazdu przesunięte", przy
   kursie, który według rozkładu dopiero przyjedzie, „⚠️ 134 na Karwińska
   dopiero o 16:28 (za 28 min) / 🔎 Sprawdź linię i przystanek". Pełne zdanie
   jest w dymku i dla czytnika ekranu. To nie pytanie: mały „×" w rogu tylko
   je chowa, znika też samo przy zmianie linii, kierunku albo przystanku,
   a wybór pojazdu poprawia się przez „zmień".
3. **Opis wysiadki** (`mark_journeys`) — każda propozycja zaczyna się na tym
   samym słupku, więc przypadki są dokładnie dwa: pierwszy etap jedzie NASZYM
   kursem (siedzimy dalej, wysiadka `stops` przystanków dalej) albo czymkolwiek
   innym (wysiadka na najbliższym przystanku, `stops` = 0). „Nasz kurs"
   poznajemy po tym, że pierwszy przejazd rusza z naszego słupka, naszą linią,
   o naszej sekundzie — ta sama linia nie odjeżdża stamtąd dwa razy w tej samej
   chwili.

Na ekranie wysiadka jest pierwszą rzeczą na karcie propozycji (nad plakietkami
linii — z listy siedmiu wariantów czyta się najpierw ją, a dopiero potem
godziny), a na osi trasy etap, w którym się już siedzi, ma plakietkę „jedziesz
tym pojazdem" i wyróżniony przystanek wysiadania. Nad listą stoi nagłówek „145
w stronę BARTOSZOWICE — najbliższy przystanek Świeradowska o 13:29": pomyłka
w kierunku albo przystanku daje przecież wyniki wyglądające równie sensownie,
tylko dla kogoś innego, więc musi być gdzie sprawdzić, co serwer rozpoznał.

**Wybór pojazdu jednym polem** (zgłoszenie #477, `/api/onboard/search`,
`onboard.search_vehicles`). Jedno pole przyjmuje linię, kierunek i przystanek
w dowolnej kolejności, bez polskich znaków i z literówkami („16 tarnogaj,
most"). Wpis czyta się raz (`_read_query`): najpierw linia, potem słowa kierunku,
z reszty przystanek; słowa nierozpoznane nie zawężają listy. Z tego jednego
odczytu korzysta lista, opcje fikcyjne i linijka pod polem („linia 16 ·
kierunek TARNOGAJ · przy: Most Grunwaldzki · w pobliżu Ciebie"), więc linijka
mówi dokładnie to, czego użyła lista. Lista to kursy jadące teraz według
rozkładu (w trasie albo ruszające w ciągu 5 min), połączone z pozycjami na
żywo (`vehicles.py`; potwierdzony kurs ma zieloną kropkę i stoi wyżej).
Kolejność daje odległość od wpisanego przystanku, a bez niego od pasażera;
puste pole z lokalizacją to pojazdy w pobliżu. Zawsze liczy się TERAZ, nie
godzina z formularza, i pozycje na żywo nie są czekane: pierwsze wyszukanie
bywa samym rozkładem, a lista odświeża się co 15 s. Gdy trafnych wyników jest
mniej niż dwa, dochodzą wyszarzone **opcje fikcyjne**: wpisana linia w swoim
kierunku przy jej przystanku najbliższym wpisanemu przystankowi albo
pasażerowi — wybór takiej opcji to zwykły tryb względny. Dopóki lista wisi
pod polem, każdy wynik stoi na mapie tym samym kółkiem co w warstwie ◉ (na
żywo w swojej pozycji, reszta przy przystanku z listy, ze strzałką w stronę
następnego), a zwykła warstwa pojazdów chowa się na ten czas. Najechanie albo
strzałki podświetlają kółko, dotknięcie kółka wybiera pojazd. Mapa sama nie
przesuwa się na wyniki. Wyszukiwarka zna na razie tylko tramwaje i autobusy;
pociąg wybiera się ręcznie.

**Pociągi** (zgłoszenie #167) wybiera się ręcznie, w tym samym polu co
linię — po numerze, bo tylko on stoi na bilecie i tablicy. Podpowiedzi idą z serwera
(`/api/onboard/trains`, `onboard.trains`): wszystkie pociągi wybranego dnia,
których numer zaczyna się od wpisanych cyfr (od dwóch) — pełna lista to ok.
7 tys. pozycji, za dużo, żeby jechała w stronie jak lista linii. O rodzaju
rozstrzyga wybrany wiersz podpowiedzi („113" bywa i autobusem), a bez wyboru
— linia z rozkładu albo, gdy jej nie ma, same cyfry (co najmniej trzy).
Kierunek to stacja docelowa, a lista stacji to przebieg pociągu z dnia
(`onboard._train_directions`, tylko stacje ze współrzędnymi). `find_ride`
porównuje u pociągu same cyfry numeru, więc „64402" i „KD 64402" trafiają
w ten sam kurs; tryb względny działa tak samo jak dla autobusu. Numer bywa
w ciągu doby wspólny dla dwóch przewoźników (IC 1130 i WKD 1130) — wtedy kurs
rozstrzyga wybrany kierunek, a wpisany przewoźnik („KD 602") zawęża tylko
listę podpowiedzi, w rozpoznaniu kursu go nie ma.

Czego ten tryb świadomie NIE robi: nie szuka w kolejnych dobach (pytanie
dotyczy tego przejazdu, a on kończy się dzisiaj) i nie zapamiętuje się między
wizytami (kurs sprzed odświeżenia strony dawno odjechał — wraca sam
przełącznik, nie wybór pojazdu). Wyjątkiem jest kurs w adresie (#522, patrz
„Wyszukiwanie w adresie”): odświeżenie strony to otwarcie tego linku, więc
kurs, który jeszcze jedzie, wraca w miejscu, w którym jest teraz.

### Mapa przepływów (`plan_flow`, ruchy z `moves.py`)

Mapa rysuje kilka sensownych **ruchów** od startu do celu (`planner._moves_map`, sam wybór w `moves.py`), także przy starcie z pokładu pojazdu. Pasażer nie wybiera między liniami ani odjazdami, tylko między ruchami „stąd wsiadam i dojeżdżam tam”: pięć autobusów tą samą drogą to jeden ruch, a dwa przystanki obok siebie to dwa ruchy. Podróże przychodzą z wyszukiwania z wartości podróży (`_value_journeys` z wariantami numerów linii), od dwóch minut przed pytaną godziną (pojazd sprzed chwili mógł się spóźnić) i z dojściem ze startu i do celu do 1,5 km (`MOVES_WALK_M`), bo o tym, czy marsz się opłaca, rozstrzygają jego minuty w koszcie podróży. Ruch to wszystkie podróże o tym samym ciągu par (miejsce wsiadania, miejsce wysiadania). `moves.choose` przesiewa je kolejnymi krokami z listy `moves.STEPS` (jeden krok = jedna heurystyka użytkownika; koszt podróży = przyjazd plus `TRANSFER_GAIN_SEC` za każdą przesiadkę): tylko podróże najwyżej 20 minut droższe od najlepszej, na którą da się zdążyć; te same pojazdy z innym miejscem przesiadki to jedna podróż; jeden egzemplarz na odjazd pierwszego pojazdu; ruch zostaje, gdy żaden inny nie bije go wyraźnie (o 5 minut albo o przesiadkę), nie będąc gorszym w przyjeździe, wyjściu ani liczbie pojazdów; przesiadka na styk dostaje obok wariant z tym samym pojazdem jadącym dalej; a gdy wszystko jest na styk, dochodzi najlepszy ruch z zapasem. Gdy żaden pokazany ruch nie ma zapasu, wyszukiwanie idzie jeszcze raz w dwa razy szerszym oknie. Pierwszy widok (`moves.readable`) to najszybsza podróż z paska nad mapą i najwyżej dwa kolejne, naprawdę różne ruchy (`READABLE_MOVES` = 3): żaden pojazd nie mija miejsca przesiadki innego pokazanego ruchu i dwa ruchy nie przesiadają się w tym samym miejscu; ostatnie miejsce dostaje ruch, który pozwala wyjść wyraźnie później niż pozostałe, jeśli taki jest. Ruchy z dojściem 15 minut albo dłuższym na którymś końcu nie są rysowane (chyba że wszystkie je mają); reszta jest pod kliknięciem w przystanek (tablica odjazdów). Każdy ruch rysuje się jako pierwszy egzemplarz plus gałęzie, czyli inne dojścia do tego samego ostatniego pojazdu (`moves.add_branches`), a dalej idzie wspólna maszyneria: kawałki, prawdziwa geometria ulic, grupki numerów, kropki przesiadek (`_finalize_segments` i dalej). Mapa nie ma progu gęstości ani „Pokaż więcej”. Rower miejski i Traficar ocenia się na tych samych zasadach, jako osobne opcje obok komunikacji: rower tam, gdzie zastępuje czekanie albo przesiadkę (`_bike_moves`), auto tylko wtedy, gdy jest związane z pokazaną podróżą. Schemat obok mapy (ustawienie „Schemat obok mapy”) rysuje się z tych samych ruchów. Szczegóły: [ROUTING_ALGORITHM.md](ROUTING_ALGORITHM.md).

Gdy ruchy nie znajdą niczego, wyszukiwanie odpowiada zwykłym błędem „Nie znaleziono połączenia” — zapasowej mapy już nie ma (dawna mapa z wartości podróży, `_value_map`, została usunięta). „Dowolna stacja w mieście” (np. „WROCŁAW -” ze słownika PKP) celowo nie jest obsługiwana: podpowiedzi jej nie proponują, a wpisana jest nieznaną nazwą jak każda inna.

**Tablica przystanku docelowego** (zgłoszenie #266). Czerwona kropka celu jest zwykłą kropką przystanku mapy (`nodeDot` w app.js, węzeł z flagą `end` z `planner._transfer_nodes`): najechanie albo dotknięcie pokazuje tę samą tablicę co na każdej przesiadce — linie z mapy z ikonką „tu wysiadasz" i godziną przyjazdu, a obok to, co stąd dalej odjeżdża. Kropkę dostaje też każdy przystanek, na którym narysowana podróż kończy ostatni przejazd i dalej idzie pieszo do celu (`planner._last_alights`) — wcześniej miejsca, w których da się tylko wysiąść, kropek nie miały. Cel z punktu na mapie ma tylko swój znacznik, bez tablicy; kropki stoją na przystankach, z których się do niego dochodzi. Gdy żadna podróż nie dojeżdża do samego celu, węzła celu nie ma i czerwona kropka jest samym znacznikiem, bez tablicy — tak jak cel z punktu na mapie. Znana, przyjęta niedogodność: ikonka z lewej strony tablicy kropki (⇥ przyjazd, ↦ odjazd) stoi tylko przy liniach, którymi jedzie któraś podróż z bieżącej mapy; pozostałe linie przejeżdżające przez przystanek są na liście bez ikonki.

## Znane ograniczenia

- Auta i rowery na mapie biorą zasięg z tego, co mapa RYSUJE. Mapa z ruchów
  jest rzadka, więc dojazd do auta „po drodze" (autobus o jeden przystanek do
  Traficara) ma tu nie większe szanse niż wcześniej — do decyzji, czy dojazd
  do aut i rowerów ma iść po całej sieci (patrz [FLOW_MAP_NOTES.md](FLOW_MAP_NOTES.md#otwarte-pytania)).
- Bufor przesiadki w skanie wstecz jest stosowany jednolicie (1 min),
  nieco ostrożniej niż w skanie w przód.
- Chodzenie ma zasięg JEDNEGO kroku w promieniu 600 m — z przystanku
  startowego (`_origin_walk`), po wysiadaniu z pojazdu albo z punktu
  klikniętego na mapie. Nie ma więc łańcucha dwóch przejść pod rząd (nie
  dojdziesz „przez" przystanek pośredni do trzeciego).
- Nie ma prawdziwego routingu po chodnikach: znamy współrzędne słupków, nie
  ulice, więc czas marszu bierze się z odległości w LINII PROSTEJ, a cały
  zapas (obejście kwartału, światła, przejście podziemne) siedzi w jednej,
  hojnej prędkości 0,7 m/s. Gdzieniegdzie będzie to wyraźnie za dużo (prosty
  chodnik wzdłuż ulicy), i tak ma być — plan woli nie pokazać przesiadki, niż
  pokazać taką, na którą się nie zdąży. Uczciwie byłoby policzyć te czasy raz,
  prawdziwym routerem po OpenStreetMap, i wstawić gotowe (17 tys. par słupków
  przy 600 m).
- Samo dojście pieszo NIGDY nie jest propozycją trasy: wyszukiwarka planuje
  przejazdy, a trasa bez ani jednego przejazdu nie ma godziny wyjazdu, na
  której opiera się okno mapy (`_journey_start`).
- Mapa przepływów pozwala wsiąść w segment WYŁĄCZNIE w jego zakotwiczonym
  początku (`_extract_transfer_graph`), a kotwica to najwcześniejsze
  zdążalne dołączenie. Gęstsza siatka przejść pieszych przesuwa te kotwice
  wstecz i zabiera ze sobą punkty przesiadki, więc na części relacji lista
  propozycji bywa krótsza, niż mogłaby być. Próba dopuszczenia wsiadania
  w KAŻDYM narysowanym punkcie segmentu (2026-09-10) skończyła się
  wycofaniem: graf puchnie do zera propozycji, a wsiadanie w środku segmentu
  wywraca `arr_times` — jeden punkt wsiadania jest nośny dla kilku struktur
  naraz. Sama mapa i `plan_route` tego nie mają — to ograniczenie wyłącznie
  listy propozycji.
- Scalanie stacji PKP z przystankiem MPK o INNEJ nazwie w jedno miejsce
  (`naming.PLACE_MERGES`) to ręczna tabela sześciu wrocławskich par —
  pozostałe takie pary czekają na dopisanie. Przesiadki to nie blokuje
  (most pieszy bierze się z odległości, nie z nazwy), dotyczy wyłącznie
  tego, co wyszukiwarka rozwija jako jedno miejsce.
- Przejazd rowerem nie ma geometrii: znamy obie stacje, długość trasy jest
  szacowana (odległość w linii prostej × 1,35), a na mapie rysuje się
  odcinek między stacjami, kreską przerywaną. Prawdziwy przebieg wymagałby
  routera rowerowego, którego projekt nie ma.
- Stan stojaków jest sprzed najwyżej minuty, ale nie jest przewidywaniem:
  stacja z jednym rowerem może być pusta, zanim się do niej dojdzie. Karta
  pokazuje więc liczbę rowerów i wolnych miejsc wprost, zamiast udawać, że
  to gwarancja.
- Kafelki mapy i biblioteka Leaflet ładowane z internetu (CDN).
- Połączenia kolejowe (`pkp.py`) obejmują przesiadki - między pociągami też,
  bo CSA widzi jedną tablicę połączeń (patrz historia commitów `pkp.py`) - ale liczone
  z rozkładu planowego (`/schedules`). Opóźnienia na żywo (zgłoszenie #71,
  `pkp_live.py`) tylko dopisują się na osi trasy, PO narysowaniu wyniku:
  pytamy `/operations/train/…` pociąg po pociągu (cały kraj to 6 stron po
  ~4,8 MB, za dużo na limit API 500/h), z buforem 60 s na pociąg i własnymi
  sufitami 400 zapytań/h i 4000/dobę; po ich wyczerpaniu opóźnień nie ma.
  Trasy przez opóźnienie się nie przeliczają — oś ostrzega tylko, gdy
  przepada przesiadka. Z rozkładu planowego idą też peron i tor
  (zgłoszenie #271): na osi trasy przy stacji wsiadania i wysiadania i w
  tablicy odjazdów stacji — planowe, bez dzisiejszych zmian; „BUS" (według
  PLK komunikacja zastępcza) idzie dosłownie. Wymaga skonfigurowanego `PKP_API_KEY` —
  bez klucza ta część wyników po prostu nie dochodzi. Stacje mają markery na
  mapie (geokodowanie DWOMA źródłami - wyłącznie mapa PLK i portal
  pasażera, oba oficjalne/PKP-owe, na wyraźną prośbę użytkownika - patrz
  historia commitów i nagłówek `update_pkp.py`), ale sama trasa przejazdu
  (`legs[].path`) nie ma geometrii — słownik stacji PKP nie ma współrzędnych
  torów, tylko nazwy, więc geokodowanie daje punkt stacji, nie kształt
  trasy. Pokrycie ok. 98% (3202/3266 na 2026-08-30); stacja ZA GRANICĄ
  (żadne z dwóch źródeł nie obejmuje zagranicy) albo stacja, której żadne
  z dwóch źródeł nie ma (lub znajdzie coś, co automatyczna walidacja
  odrzuci jako niespójne z sąsiadami na trasie - patrz
  `find_suspect_coords`), po prostu nie ma markera, zamiast dostać
  zgadniętą, złą pozycję.
