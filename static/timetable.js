/* Rozkłady jazdy - drugi tryb panelu, obok wyszukiwarki połączeń.

   Odpowiada na dwa pytania, na które wyszukiwarka nie odpowiada wcale:

   - LINIA ("co robi 17-tka") - kierunki, godziny każdego kursu i cały
     przebieg na mapie;
   - PRZYSTANEK ("co odjeżdża z Katedry") - tablica odjazdów wszystkich linii,
     z zaznaczaniem, KTÓRE z nich mają być w tej tablicy złączone; trasy
     zaznaczonych linii - od tego przystanku dalej - rysują się na mapie.
     Nazwa przystanku to zwykle kilka słupków, a z każdego jedzie się w inną
     stronę - tablicę można zawęzić do jednego z nich.

   Jedno pole na jedno i drugie. Rodzaj rozkładu wynika z tego, co się wpisało,
   a nie z przełącznika ustawianego wcześniej: "17" to linia, "Katedra" to
   przystanek, a na liście podpowiedzi widać, co jest czym.

   Oba tryby jeżdżą po TEJ SAMEJ mapie Leafleta co wyszukiwarka, więc wejście
   w rozkłady chowa wachlarz połączeń (plannerBridge.suspendPlanner), a wyjście
   odtwarza go bez ponownego zapytania. Poza tym mostem (patrz koniec app.js)
   ten plik nie sięga do wnętrza wyszukiwarki. */

(function () {
'use strict';

const B = window.plannerBridge;
if (!B) return;         // brak bazy rozkładów - panel pokazuje sam komunikat

const {map, esc, escClass, fitTo, MODE_LABEL, ROUTE_ICON, lineColor, lineStyle} = B;
const $ = id => document.getElementById(id);

const queryInput = $('tt-query');
// Godzina i data to te same dwa pola co w wyszukiwarce, a wybiera się je tą
// samą pastylką (#when), przenoszoną między panelami (patrz setMode).
const dateInput = $('date');
const timeInput = $('time');
const clearButton = $('tt-clear');
const resultsBox = $('tt-results');
if (!queryInput || !resultsBox) return;

// Numery linii do podpowiedzi - wstawione w stronę razem z nazwami
// przystanków, więc pole działa od pierwszego wpisanego znaku, bez zapytania.
const LINES = JSON.parse($('line-names').textContent);
const LINE_NUMS = LINES.map(line => line.num);
const MODE_OF_NUM = new Map(LINES.map(line => [line.num, line.mode]));
// Po numerze I rodzaju, a nie po samym numerze: to jest odpowiedź na "czy
// rozkład w ogóle zna tę linię" dla przycisku "trasa" w wyszukiwarce, a ta
// sama trójka bywa autobusem i tramwajem naraz. Pociągi PKP nie są w tej
// bazie wcale (patrz timetables.all_lines), więc ich wiersze przycisku nie
// dostają - zamiast prowadzić w komunikat o nieznanej linii.
const LINE_KEYS = new Set(LINES.map(line => `${line.mode}|${line.num}`));

// Ile linii naraz ma sens na mapie. Powyżej tego progu z węzła przesiadkowego
// robi się kłębek, w którym nie widać już żadnej pojedynczej trasy - wtedy
// tablica zostaje, a mapa czeka na zawężenie wyboru.
const MAX_ROUTES_ON_MAP = 8;
// Ile kierunków jednej linii rysujemy. Linia ma dwa podstawowe, a poza nimi
// garść kursów skróconych - te leżą na trasie podstawowej i nic nie wnoszą.
const MAX_DIRS_PER_LINE = 2;
// Ile słupków widać bez rozwijania. Duży węzeł ma ich kilkanaście, a lista
// wszystkich zepchnęłaby tablicę odjazdów poza ekran - reszta jest o jeden
// klik dalej, tak samo jak kursy skrócone przy rozkładzie linii.
const POINTS_HEAD = 5;
// Ile odjazdów pokazujemy od razu. Doba na dużym węźle to ~2000 wierszy.
const BOARD_PAGE = 40;
// Przybliżenie tablicy bez tras: sam przystanek to punkt, a punkt kadruje się
// na maksymalne zbliżenie - z którego nie widać nawet, w którym jest mieście.
const BOARD_ZOOM = 15;
// Wariant "poboczny" linii: tyle razy mniej kursów niż jej wariant główny.
// Kursy zjazdowe do zajezdni mają ich pojedyncze sztuki i nie mają prawa
// stać w jednym rzędzie z kierunkiem, którym linia jeździ cały dzień.
const SIDE_VARIANT_RATIO = 0.25;

// ------------------------------------------------------------- stan ----

let kind = null;          // 'line' albo 'stop' - wynika z tego, co znaleziono
let data = null;          // ostatnia odpowiedź serwera
let token = 0;            // odsiewa odpowiedzi na nieaktualne zapytania

let variantIndex = 0;     // wybrany kierunek linii
let sideOpen = false;     // rozwinięte warianty skrócone

let picked = new Set();   // zaznaczone linie tablicy ("bus|8")
let pickedPoint = null;   // wybrany słupek miejsca (null = wszystkie)
let pointsOpen = false;   // rozwinięta reszta słupków
let boardMode = 'time';   // 'time' - odjazdy od podanej godziny; 'full' - cała doba siatką
let pickedBeforeFull = null;   // zaznaczenie linii sprzed wejścia w pełny rozkład
let boardLimit = BOARD_PAGE;
let openDep = null;       // rozwinięty odjazd (indeks) - jego kurs jest na mapie
let viewBeforeTrip = null;   // widok mapy sprzed rozwinięcia kursu, do odtworzenia
let tripCache = new Map();
let pendingBoard = null;  // wybór przyniesiony z rozkładu linii: {point, num, mode}
let pendingLine = null;   // to samo w drugą stronę: {mode, headsign, trip} spoza rozkładów

// ------------------------------------------------------ warstwy mapy ----

let routeLayer = null;    // przebiegi linii
let markerLayer = null;   // przystanki tego rozkładu
let focusLayer = null;    // wskazany przystanek albo wybrany kurs

function dropLayer(layer) {
    if (layer) map.removeLayer(layer);
    return null;
}

function clearMap() {
    routeLayer = dropLayer(routeLayer);
    markerLayer = dropLayer(markerLayer);
    focusLayer = dropLayer(focusLayer);
}

/* Trzy siły rysowania trasy - kolorowa nitka w białej otoczce, tak samo jak
   wybrana trasa w wyszukiwarce, tylko w trzech natężeniach:
   - 'full'  - to, o co pytamy (przebieg linii, kurs od wsiadania dalej);
   - 'soft'  - kilka tras naraz, każda równie ważna (zaznaczone linie tablicy);
   - 'ghost' - kontekst, nie odpowiedź (część kursu przejechana przed nami). */
const ROUTE_LOOK = {
    full: {casing: [9, 0.95], line: [5, 1]},
    soft: {casing: [7, 0.9], line: [4, 0.9]},
    ghost: {casing: [6, 0.5], line: [3, 0.4]},
};

/** `interactive` - trasa przyjmuje klik. Łapie go sama otoczka: jest szersza
    od kolorowej nitki, a nitka, nieinteraktywna, przepuszcza klik pod spód. */
function routeLines(path, mode, num, level = 'full', interactive = false) {
    const look = ROUTE_LOOK[level];
    const latlngs = path.map(p => L.latLng(p));
    const stroke = (color, [weight, opacity], clickable) => L.polyline(latlngs, {
        color, weight, opacity,
        lineCap: 'round', lineJoin: 'round', interactive: clickable,
    });
    return [stroke('#fff', look.casing, interactive),
            stroke(lineColor(mode, num), look.line, false)];
}

/** Klik w kropkę na mapie - przeskok do innego rozkładu (#155). Zdarzenie
    zatrzymujemy, żeby nie dobiło do kliku w samą mapę. */
const onPick = (layer, pick) => layer.on('click', event => {
    L.DomEvent.stop(event);
    pick();
});

/** `pick(stop, i)` - co robi klik w przystanek; bez niego kropka ma sam dymek. */
function stopDots(stops, mode, num, times, pick) {
    return stops.map((stop, i) => {
        const marker = L.circleMarker([stop.lat, stop.lon], {
            radius: 5, weight: 2, color: lineColor(mode, num),
            fillColor: '#fff', fillOpacity: 1,
        });
        const time = times && times[i];
        marker.bindTooltip(time ? `${time} · ${stop.name}` : stop.name);
        if (pick) onPick(marker, () => pick(stop, i));
        return marker;
    });
}

function terminusDots(stops, mode, num) {
    return [stops[0], stops[stops.length - 1]].filter(Boolean).map(stop =>
        L.circleMarker([stop.lat, stop.lon], {
            radius: 8, weight: 3, color: '#263238',
            fillColor: lineColor(mode, num), fillOpacity: 1, interactive: false,
        }));
}

function showRoutes(layers, markers, refit, points) {
    routeLayer = dropLayer(routeLayer);
    markerLayer = dropLayer(markerLayer);
    if (layers.length) routeLayer = L.layerGroup(layers).addTo(map);
    if (markers.length) markerLayer = L.layerGroup(markers).addTo(map);
    if (refit && points && points.length) fitTo(points);
}

/** Wszystkie słupki miasta naraz to tło, na którym nie widać narysowanej
    trasy - dokładnie ten sam problem, co przy mapie przepływów, więc i to samo
    rozwiązanie. Przygaszamy je dopiero, gdy jest co przygaszać. */
const dimBase = dim => B.setBaseDim(dim);

/** Trasa dociągnięta asynchronicznie - dokładamy ją do warstwy, która już
    stoi na mapie, zamiast przerysowywać całość: odpowiedzi wracają jedna po
    drugiej i każde przerysowanie mrugałoby resztą.

    Klik w trasę otwiera rozkład jej linii (#155) - to samo, co przycisk
    "cała trasa" pod rozwiniętym odjazdem. Linia, której rozkład nie zna
    (pociągi PKP), klikalna nie jest: prowadziłaby donikąd. */
function addRoute(path, line) {
    if (!routeLayer) routeLayer = L.layerGroup().addTo(map);
    const opens = LINE_KEYS.has(lineKey(line));
    const layers = routeLines(path, line.mode, line.num, 'soft', opens);
    if (opens) {
        const [casing] = layers;
        casing.bindTooltip(`${MODE_LABEL[line.mode] || 'Linia'} ${line.num} → `
            + `${line.headsign} · kliknij, żeby otworzyć rozkład linii`, {sticky: true});
        onPick(casing, () => window.timetableMode.openLine(
            {num: line.num, mode: line.mode, headsign: line.headsign}));
    }
    for (const layer of layers) routeLayer.addLayer(layer);
}

/** Przystanki na trasie zaznaczonej linii, od tego przystanku dalej (#155).
    Przystanek, przez który jedzie kilka zaznaczonych linii, to JEDNA kropka
    z numerami ich wszystkich - przy ośmiu trasach przez jeden węzeł inaczej
    robi się z niego kłębek. Klik robi z niego przystanek tablicy - tak samo,
    jak klik w słupek na mapie (patrz pickStop): całe miejsce, wszystkie linie.

    Własnych słupków tablicy tu nie ma: te rysuje boardDots, i to one zostają
    na wierzchu - są wyborem słupka, a nie przeskokiem gdzie indziej. */
function addRouteStops(trip, line, seen, mainDots) {
    if (!markerLayer) markerLayer = L.layerGroup().addTo(map);
    const own = new Set((data.points || []).map(point => point.id));
    for (const stop of trip.stops.slice(trip.board_index + 1)) {
        if (own.has(stop.id)) continue;
        let entry = seen.get(stop.id);
        if (!entry) {
            const marker = L.circleMarker([stop.lat, stop.lon], {
                radius: 5, weight: 2, color: lineColor(line.mode, line.num),
                fillColor: '#fff', fillOpacity: 1,
            });
            onPick(marker, () => window.timetableMode.pickStop(stop.name));
            entry = {marker, nums: []};
            seen.set(stop.id, entry);
            markerLayer.addLayer(marker);
        }
        if (!entry.nums.includes(line.num)) entry.nums.push(line.num);
        const tip = `${stop.name} · ${entry.nums.join(', ')}`
            + ' · kliknij, żeby pokazać odjazdy stąd';
        if (entry.marker.getTooltip()) entry.marker.setTooltipContent(tip);
        else entry.marker.bindTooltip(tip);
    }
    // Trasy dochodzą jedna po drugiej i każda ląduje nad tym, co już stoi -
    // kropki mają leżeć na liniach, a słupki tablicy na wszystkim.
    for (const entry of seen.values()) entry.marker.bringToFront();
    for (const dot of mainDots) dot.bringToFront();
}

// ------------------------------------------------------ przełącznik ----

// Na telefonie tryb przełącza zakładka "Rozkład" (patrz #view-tabs), tu
// zostaje samo pływające ◷ z szerokiego ekranu.
const modeButtons = [$('mode-toggle')].filter(Boolean);

const active = () => document.body.classList.contains('mode-timetable');

/** Wejście w rozkłady chowa wachlarz połączeń i odsłania panel (przy schowanym
    panelu przełącznik nie miałby czego pokazać); wyjście odtwarza dokładnie to,
    co wyszukiwarka miała na ekranie - z pamięci, bez zapytania. */
function setMode(on) {
    if (on === active()) return;
    document.body.classList.toggle('mode-timetable', on);
    for (const button of modeButtons) {
        button.classList.toggle('active', on);
        button.setAttribute('aria-pressed', String(on));
    }
    B.syncTabs();

    if (on) {
        $('tt-time-field').prepend($('when'));
        B.whenEnterTimetable();
        document.body.classList.remove('panel-hidden');
        B.suspendPlanner();
        // Godzina mogła się zmienić w Trasach, gdy rozkład stał schowany.
        if (data && data.date !== currentDate()) load(kind);
        else { render(); draw(true); }
        // Wpisany już przystanek czy linia nie potrzebuje podpowiedzi: fokus
        // otworzyłby listę na pastylce godziny. Pustemu polu kursor się należy.
        if (!queryInput.value.trim()) queryInput.focus();
    } else {
        suggestions.close();
        $('when-fields').before($('when'));
        B.paintWhen();
        clearMap();
        dimBase(false);
        B.resumePlanner();
    }
}

for (const button of modeButtons) {
    button.addEventListener('click', () => setMode(!active()));
}

// "Zamknij rozkład" z karty (telefon, widok mapy): wyjście z trybu BEZ zmiany
// widoku - zostajemy na mapie, tyle że wraca na nią wachlarz połączeń.
const closeButton = $('tt-close');
if (closeButton) closeButton.addEventListener('click', () => setMode(false));

// Klik w słupek na mapie: w tym trybie znaczy "pokaż rozkład tego przystanku".
window.timetableMode = {
    /** Wejście i wyjście dla paska zakładek - tam "Rozkład" stoi obok "Tras"
        jako trzeci widok, a nie jako przełącznik czegoś już wybranego. */
    setMode,

    /** Czy w rozkładzie coś wybrano - pusty rozkład zakładka "Mapa" zamyka
        od razu (patrz #view-tabs w app.js). */
    hasContent() {
        return data !== null;
    },

    /** Stan otwartego rozkładu do formularza uwag (zgłoszenie #581). */
    snapshot() {
        if (!active()) return null;
        if (!data) return {kind: 'empty', query: queryInput.value.trim()};
        if (kind === 'line') {
            const variant = variantOf();
            return {
                kind: 'line',
                line: data.num || '',
                mode: data.mode || '',
                variant: variant ? variant.headsign : '',
            };
        }
        const point = pickedPoint !== null
            ? stopPoints().find(p => p.id === pickedPoint) : null;
        const allLines = data.lines || [];
        const pickedNums = picked.size < allLines.length
            ? [...new Set(allLines.filter(l => picked.has(lineKey(l))).map(l => l.num))]
            : null;
        const dep = openDep !== null && data.departures ? data.departures[openDep] : null;
        const depLine = dep && data.lines ? data.lines[dep.line] : null;
        return {
            kind: 'stop',
            stop: data.stop || queryInput.value.trim(),
            point: point ? pointDirs(point) : '',
            board_mode: boardMode,
            lines: pickedNums,
            open_departure: dep && depLine
                ? `${depLine.num} → ${depLine.headsign} (${dep.t})` : '',
        };
    },

    pickStop(name) {
        if (!active() || !name) return false;
        queryInput.value = name;
        load('stop');
        return true;
    },

    /** Linie, o których mówi to, co stoi teraz na ekranie - do nich zawęża
        się warstwa żywych pojazdów (patrz vehiclesFilter w app.js). Rozkład
        linii to ta jedna linia w OBU kierunkach: pojazd w danych nie mówi,
        dokąd jedzie, a linia na ekranie jest jedna. Tablica przystanku -
        zaznaczone linie tablicy, czyli dokładnie to, co widać na liście.
        null = rozkłady są zamknięte, warstwa rządzi się mapą. */
    vehicleLines() {
        if (!active() || !data) return null;
        if (kind === 'line') return new Set([`${data.mode} ${data.num}`]);
        return new Set([...picked].map(key => key.replace('|', ' ')));
    },

    /** Przerysowanie po zmianie kolorów linii (patrz repaintLineColors w app.js). */
    repaint() {
        render();
        draw(false);
    },

    /** Czy tę linię da się w ogóle otworzyć. Wyszukiwarka pyta PRZED
        narysowaniem przycisku "trasa": przycisk, który prowadzi do "nie znam
        takiej linii", jest gorszy niż brak przycisku. */
    hasLine(num, mode) {
        return LINE_KEYS.has(`${mode}|${num}`);
    },

    /** "Cała trasa tej linii" - wejście z zewnątrz rozkładów: z propozycji,
        z tablicy pod słupkiem na mapie, z rozwiniętego kursu. Lustro
        boardFor(), które prowadzi w drugą stronę - z rozkładu linii do
        tablicy przystanku.

        Powrót jest darmowy: setMode woła suspendPlanner/resumePlanner, więc
        wyjście z rozkładów przywraca wachlarz i wybraną propozycję bez
        ponownego szukania. */
    openLine(line) {
        if (!line || !this.hasLine(line.num, line.mode)) return false;
        pendingLine = {mode: line.mode, headsign: line.headsign, trip: line.trip};
        setMode(true);
        queryInput.value = line.num;
        load('line');
        // setMode ustawia kursor w polu, bo tak wchodzi się w rozkłady RĘCZNIE.
        // Tu nikt nic nie wpisuje - a na telefonie klawiatura zasłoniłaby
        // dokładnie tę listę przystanków, po którą się przyszło.
        queryInput.blur();
        return true;
    },
};

// ------------------------------------------- jedno pole, dwa rodzaje ----

/** Podpowiedzi: najpierw pasujące linie, potem przystanki. Numer wpisuje się
    krótko i trafia w kilkanaście linii naraz, więc ich pula jest ograniczona -
    inaczej "1" wypełniłoby całą listę numerami i nie zostałoby miejsca na
    przystanek, którego nazwa zaczyna się od cyfry ("8 Maja"). */
const LINE_LIMIT = 5, STOP_LIMIT = 6;

function suggest(query) {
    const lines = B.suggestionsFor(query, LINE_NUMS, null, LINE_LIMIT)
        .map(item => ({...item, kind: 'line', mode: MODE_OF_NUM.get(item.name)}));
    const stops = B.suggestionsFor(query, B.STOP_NAMES, null, STOP_LIMIT)
        .map(item => ({...item, kind: 'stop'}));
    return [...lines, ...stops];
}

function suggestionRow(item) {
    // Numer linii bez podświetlania trafienia: plakietka JEST tym numerem,
    // więc pasuje cała, a kolorowy fragment w kolorowym prostokącie tylko
    // zabiera kontrast.
    if (item.kind === 'line') {
        return `<span class="badge ${escClass(item.mode)}"${lineStyle(item.mode, item.name)}>${esc(item.name)}</span>`
             + `<span class="ac-kind">${esc(MODE_LABEL[item.mode] || 'Linia')}</span>`;
    }
    return `<span class="ac-pin" aria-hidden="true"></span>`
         + `<span class="ac-name">${B.suggestionHtml(item)}</span>`
         + `<span class="ac-kind">przystanek</span>`;
}

const suggestions = B.attachAutocomplete(queryInput, item => load(item.kind), {
    suggest,
    render: suggestionRow,
    onEnter: () => load(),
});

/** Czego szuka wpisany tekst, gdy nikt nie wybrał podpowiedzi. Numer linii
    jest rozstrzygający - żaden przystanek we Wrocławiu nie nazywa się samą
    liczbą - a wszystko inne jedzie do przystanków. */
function kindOf(query) {
    return MODE_OF_NUM.has(query.trim()) ? 'line' : 'stop';
}

const currentDate = () => (dateInput && dateInput.value) || '';

// ------------------------------------------------------ zapytania ----

function setBusy(on) {
    document.body.classList.toggle('tt-searching', on);
    resultsBox.setAttribute('aria-busy', String(on));
}

function reset() {
    ++token;
    setBusy(false);
    kind = null;
    data = null;
    variantIndex = 0;
    sideOpen = false;
    picked = new Set();
    pickedPoint = null;
    pointsOpen = false;
    boardMode = 'time';
    pickedBeforeFull = null;
    boardLimit = BOARD_PAGE;
    openDep = null;
    viewBeforeTrip = null;
    tripCache = new Map();
    pendingBoard = null;
    pendingLine = null;
    resultsBox.innerHTML = '';
    clearMap();
    dimBase(false);
    syncField();
}

function syncField() {
    clearButton.hidden = !queryInput.value.trim();
}

function fail(message, suggestions) {
    let html = `<div class="notice error"><p>${esc(message)}</p>`;
    if (suggestions && suggestions.length) {
        html += '<p>Czy chodziło o:</p><ul>'
             + suggestions.map(name =>
                   `<li><a href="#" data-suggest="${esc(name)}">${esc(name)}</a></li>`
               ).join('') + '</ul>';
    }
    resultsBox.innerHTML = html + '</div>';
}

function load(forced) {
    const query = queryInput.value.trim();
    if (!query) { reset(); return; }
    const wanted = forced || kindOf(query);
    // Oczekujący wybór zużywa PIERWSZE zapytanie i tylko ono - inaczej
    // przeżyłby porzucone szukanie i wskoczył do zupełnie innej tablicy.
    const pending = pendingBoard;
    const pendingDir = pendingLine;
    pendingBoard = null;
    pendingLine = null;
    const mine = ++token;
    clearMap();
    setBusy(true);
    resultsBox.innerHTML =
        '<div class="notice loading"><span class="spinner" aria-hidden="true"></span>'
        + 'Czytam rozkład…</div>';

    const params = new URLSearchParams({date: currentDate()});
    let url;
    if (wanted === 'line') {
        params.set('num', query);
        // Rodzaj przyniesiony przez przycisk jest ważniejszy od zgadniętego
        // z numeru: MODE_OF_NUM zna jedną odpowiedź na numer, a "3" bywa i
        // tramwajem, i autobusem - wtedy klik w plakietkę autobusu otwierałby
        // tramwaj o tym samym numerze.
        const mode = (pendingDir && pendingDir.mode) || MODE_OF_NUM.get(query);
        if (mode) params.set('mode', mode);
        if (pendingDir && pendingDir.trip) params.set('trip', pendingDir.trip);
        url = '/api/line?' + params;
    } else {
        params.set('stop', query);
        if (!B.trainsOn()) params.set('trains', '0');
        url = '/api/stop_board?' + params;
    }

    fetch(url).then(r => r.json()).then(payload => {
        if (mine !== token) return;
        if (payload.error) {
            kind = null;
            data = null;
            clearMap();
            dimBase(false);
            fail(payload.error, payload.suggestions);
            return;
        }
        kind = wanted;
        data = payload;
        variantIndex = 0;
        sideOpen = false;
        openDep = null;
        boardLimit = BOARD_PAGE;
        if (kind === 'line') {
            // Otwieramy na wariancie, którym linia jeździ cały dzień - a nie
            // na pierwszym z brzegu zjeździe do zajezdni. Wyjątek: wejście
            // przyciskiem "trasa" zna kierunek konkretnego kursu i ma prawo
            // wskazać wariant dokładniej (patrz variantForHeadsign). Spod
            // rozwiniętego kursu znany jest sam kurs - a ten sam napis na
            // czole noszą zjazdy z obu pętli, więc kurs wygrywa (#270).
            const wanted = payload.trip_variant ?? (pendingDir
                ? variantForHeadsign(pendingDir.headsign) : -1);
            variantIndex = wanted >= 0 ? wanted
                : payload.variants.indexOf(mainVariants()[0] || payload.variants[0]);
            sideOpen = wanted >= 0 && !mainVariants().includes(payload.variants[wanted]);
        } else {
            picked = new Set(payload.lines.map(lineKey));
            pickedPoint = null;
            pointsOpen = false;
            boardMode = 'time';
            pickedBeforeFull = null;
            applyPending(pending);
        }
        // Widok PRZED treścią: na telefonie zakładka "Mapa" trzyma listę
        // wyników w display:none, a wtedy pasek godzin ma zerową wysokość
        // i nie da się go przewinąć do wybranego kursu.
        B.setView('list');
        render();
        draw(true);
    }).catch(() => {
        if (mine === token) fail('Nie udało się połączyć z serwerem.');
    }).finally(() => {
        if (mine === token) { setBusy(false); syncField(); }
    });
}

queryInput.addEventListener('input', syncField);
// Pola stoją też w wyszukiwarce, gdzie rozkład schowany nie ma co przeliczać:
// dociąga się przy wejściu (patrz setMode).
dateInput.addEventListener('change', () => { if (active() && data) load(kind); });
timeInput.addEventListener('input', () => { if (active()) retime(); });
// Wybór z pastylki: zmiana dnia to nowy rozkład, sama godzina tylko przesuwa
// tablicę (patrz retime).
document.addEventListener('planner:when', () => {
    if (!active()) return;
    if (data && data.date !== currentDate()) load(kind);
    else retime();
});

/** Zmiana godziny nie odpytuje serwera - dobę mamy w całości, więc tablica
    po prostu zaczyna się gdzie indziej. Rozkładu linii to nie dotyczy: nie
    ma tam żadnej godziny, na którą godzina odniesienia mogłaby wskazać. */
function retime() {
    if (!data || kind !== 'stop') return;
    boardLimit = BOARD_PAGE;
    render();
    draw(false);
}
clearButton.addEventListener('click', () => {
    queryInput.value = '';
    reset();
    queryInput.focus();
});

// --------------------------------------------------------- rysowanie ----

function draw(refit) {
    if (!active()) return;
    // Zmiana tego, co na mapie, zmienia też to, które żywe pojazdy jej
    // dotyczą (patrz vehicleLines niżej). Przy zgaszonej warstwie ◉ to nic
    // nie kosztuje.
    B.renderVehicles();
    if (!data) { clearMap(); return; }
    if (kind === 'line') drawLine(refit);
    else drawBoard(refit);
}

function render() {
    syncField();
    if (!data) return;
    if (kind === 'line') renderLine();
    else renderBoard();
}

function isoToday() {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
         + `-${String(now.getDate()).padStart(2, '0')}`;
}

/** Godzina odniesienia obu rozkładów - ta z pola, nie ta z zegara. Serwer
    daje całą dobę, więc jej zmiana niczego nie dociąga: przesuwa tylko to,
    od czego zaczyna się tablica i który kurs linii jest "ten najbliższy".
    Puste albo połamane pole = od początku doby. */
function referenceSec() {
    const match = /^\s*(\d{1,2})[:.]?(\d{2})\s*$/.exec(timeInput ? timeInput.value : '');
    if (!match) return null;
    const hours = Number(match[1]), minutes = Number(match[2]);
    if (hours > 23 || minutes > 59) return null;
    return hours * 3600 + minutes * 60;
}

const DAY_NAMES = ['niedziela', 'poniedziałek', 'wtorek', 'środa',
                   'czwartek', 'piątek', 'sobota'];

function dayLabel() {
    const [y, m, d] = data.date.split('-').map(Number);
    const date = new Date(y, m - 1, d);
    const name = DAY_NAMES[date.getDay()];
    return data.date === isoToday()
        ? `dziś, ${name}` : `${name} ${d}.${String(m).padStart(2, '0')}`;
}

function plural(n, one, few, many) {
    if (n === 1) return one;
    const rest = n % 10, hundreds = n % 100;
    return rest >= 2 && rest <= 4 && (hundreds < 12 || hundreds > 14) ? few : many;
}

// ------------------------------------------------- rozkład jednej linii ----

const variantOf = () => (data && data.variants ? data.variants[variantIndex] : null);

/** Kierunki podstawowe kontra kursy skrócone. Linia ma dwa kierunki, a poza
    nimi zjazdy do zajezdni i wjazdy z pętli w połowie trasy - pokazane
    równorzędnie zamieniają wybór kierunku w listę kilkunastu pozycji, w
    której trzeba szukać tej właściwej. */
function mainVariants() {
    if (!data.variants.length) return [];
    const top = data.variants[0].trips;
    return data.variants.filter(v => v.trips >= top * SIDE_VARIANT_RATIO);
}

const sideVariants = () => data.variants.filter(v => !mainVariants().includes(v));

/** Wariant jadący w TĘ stronę, o którą pytał przycisk "trasa".

    Kierunek jest znany po drodze - propozycja i tablica odjazdów niosą
    headsign kursu - więc rozkład nie ma prawa otwierać się na wariancie
    przeciwnym tylko dlatego, że tamten ma więcej kursów. Kierunki podstawowe
    mają pierwszeństwo przed skróconymi: ten sam napis na czole nosi też
    kurs do zajezdni, a pytanie brzmiało "którędy jedzie linia", nie "którędy
    jedzie ten jeden zjazd". -1 = nie ma czym trafić, wybiera load(). */
function variantForHeadsign(headsign) {
    const want = (headsign || '').trim().toLowerCase();
    if (!want) return -1;
    const match = v => v.headsign.trim().toLowerCase() === want;
    return data.variants.indexOf(mainVariants().find(match)
        || data.variants.find(match) || null);
}

function drawLine(refit) {
    const variant = variantOf();
    focusLayer = dropLayer(focusLayer);
    if (!variant) { clearMap(); return; }
    dimBase(true);
    showRoutes(
        routeLines(variant.path, data.mode, data.num),
        // Klik w przystanek linii na mapie = "odjazdy" z listy (#155) - a że
        // pętle końcowe nie przyjmują kliku, trafia w kropkę pod nimi.
        [...stopDots(variant.stops, data.mode, data.num, null, (stop, i) => boardFor(i)),
         ...terminusDots(variant.stops, data.mode, data.num)],
        refit,
        variant.path,
    );
}

function renderLine() {
    if (!data.variants.length) {
        fail(data.note || 'Tego dnia ta linia nie kursuje.');
        return;
    }
    const variant = variantOf();

    const directionButton = v => {
        const i = data.variants.indexOf(v);
        return `<button type="button" class="tt-dir${i === variantIndex ? ' active' : ''}"
                        data-variant="${i}" aria-pressed="${i === variantIndex}">
                    <span class="tt-dir-to">${esc(v.headsign)}</span>
                    <span class="tt-dir-sub">z ${esc(v.from)} ·
                        ${v.trips} ${plural(v.trips, 'kurs', 'kursy', 'kursów')}</span>
                </button>`;
    };
    const side = sideVariants();

    // Na ostatnim przystanku wariantu przycisku nie ma: kurs się tam kończy,
    // więc żaden odjazd TEJ linii stamtąd nie wychodzi.
    const last = variant.stops.length - 1;
    const stops = variant.stops.map((stop, i) => `
        <li class="tt-stop" data-stop="${i}">
            <span class="tt-dot"></span>
            <span class="tt-name">${esc(stop.name)}</span>
            ${i < last && stop.id ? `
                <button type="button" class="tt-stop-board" data-board-stop="${i}"
                        title="Odjazdy linii ${esc(data.num)} z przystanku ${esc(stop.name)}"
                        >odjazdy</button>` : ''}
        </li>`).join('');

    resultsBox.innerHTML = `
        <div class="tt-title">
            <span class="badge ${escClass(data.mode)}"${lineStyle(data.mode, data.num)}>${esc(data.num)}</span>
            <span class="tt-title-main">${esc(MODE_LABEL[data.mode] || 'Linia')}
                ${esc(data.num)}</span>
            <span class="tt-title-sub">${esc(dayLabel())}</span>
        </div>

        <div class="card tt-card">
            <div class="tt-dirs">${mainVariants().map(directionButton).join('')}</div>
            ${side.length ? `
                <details class="tt-side"${sideOpen ? ' open' : ''}>
                    <summary>${side.length}
                        ${plural(side.length, 'kurs skrócony', 'kursy skrócone', 'kursów skróconych')}
                        — do zajezdni i z pętli po drodze</summary>
                    <div class="tt-dirs">${side.map(directionButton).join('')}</div>
                </details>` : ''}
        </div>

        <div class="card tt-card">
            <div class="tt-card-head">
                <h3 class="tt-h3">Przystanki</h3>
                <span class="tt-count">${variant.stops.length}</span>
            </div>
            <ol class="tt-stops ${escClass(data.mode)}"${lineStyle(data.mode, data.num)}>${stops}</ol>
        </div>`;
}

// ------------------------------------------------ tablica przystanku ----

const lineKey = line => `${line.mode}|${line.num}`;

/** "Odjazdy tej linii z tego przystanku" - to samo, co wpisanie przystanku
    ręcznie, wybranie właściwego słupka i odznaczenie reszty linii, tylko bez
    tych trzech kroków. Słupek bierze się z rozkładu linii (wariant zna swój
    stop_id), więc trafia w tę krawędź, którą linia faktycznie jedzie, a nie
    w przeciwną. */
function boardFor(index) {
    const variant = variantOf();
    const stop = variant && variant.stops[index];
    if (!stop || !stop.id) return;
    pendingBoard = {point: stop.id, num: data.num, mode: data.mode};
    queryInput.value = stop.name;
    load('stop');
}

/** Wybór przyniesiony z rozkładu linii nakłada się PO odpowiedzi: dopiero ona
    mówi, czy ten słupek i ta linia są na tablicy. Gdy któregoś nie ma (rozkład
    z innego dnia, kurs wycofany), zostaje zwykła tablica całego przystanku -
    to wciąż odpowiedź na pytanie, które padło. */
function applyPending(want) {
    if (!want) return;
    if ((data.points || []).some(point => point.id === want.point)) {
        pickedPoint = want.point;
        pointsOpen = stopPoints().slice(POINTS_HEAD)
            .some(point => point.id === pickedPoint);
    }
    const key = `${want.mode}|${want.num}`;
    if (data.lines.some(line => lineKey(line) === key)) picked = new Set([key]);
}

/** Ile kursów każdej pary (linia, kierunek) odjeżdża z WYBRANEGO słupka.
    Bez wyboru to gotowy licznik z serwera; z wyborem trzeba przeliczyć, bo
    linia spod przeciwnej krawędzi nie ma tu ani jednego odjazdu - i nie ma
    czego zaznaczać. */
function countsPerLine() {
    if (pickedPoint === null) return data.lines.map(line => line.count);
    const counts = data.lines.map(() => 0);
    for (const dep of data.departures) {
        if (dep.stop === pickedPoint) counts[dep.line]++;
    }
    return counts;
}

/** Linie tablicy pogrupowane po numerze - kierunki tej samej linii są jednym
    przełącznikiem. Zaznaczanie ma odpowiadać na "chcę widzieć 8, 9 i 17",
    a nie kazać odhaczać osobno każdego headsigna. */
function lineGroups() {
    const counts = countsPerLine();
    const groups = new Map();
    data.lines.forEach((line, i) => {
        if (!counts[i]) return;
        const key = lineKey(line);
        if (!groups.has(key)) {
            groups.set(key, {key, num: line.num, mode: line.mode, count: 0, indexes: []});
        }
        const group = groups.get(key);
        group.count += counts[i];
        group.indexes.push(i);
    });
    return [...groups.values()];
}

/** Słupki miejsca z tym, co z każdego widać: ile stąd odjeżdża, dokąd i czym.
    Serwer daje same nazwy i współrzędne (patrz timetables.stop_board) - resztę
    liczymy z tablicy, którą front i tak trzyma w całości. */
function stopPoints() {
    const points = (data.points || []).map(point => ({
        ...point, count: 0, heads: new Map(), keys: new Set(),
    }));
    const byId = new Map(points.map(point => [point.id, point]));
    for (const dep of data.departures) {
        const point = byId.get(dep.stop);
        if (!point) continue;
        const line = data.lines[dep.line];
        point.count++;
        point.heads.set(line.headsign, (point.heads.get(line.headsign) || 0) + 1);
        point.keys.add(lineKey(line));
    }
    return points.map(point => ({
        ...point,
        // Kierunki od najczęstszego: pierwszy mówi o słupku najwięcej, a ogon
        // to pojedyncze kursy skrócone i zjazdy do zajezdni.
        dirs: [...point.heads].sort((a, b) => b[1] - a[1]).map(([head]) => head),
        nums: [...new Set(data.lines
            .filter(line => point.keys.has(lineKey(line)))
            .map(line => line.num))],
    })).sort((a, b) => b.count - a.count);
}

/** Krótki opis słupka: dokąd się z niego jedzie. Dwa kierunki plus licznik
    reszty - pełna lista dużego węzła nie zmieściłaby się w jednej linijce
    i tak. */
const pointDirs = point => point.dirs.slice(0, 2).join(' · ')
    + (point.dirs.length > 2 ? ` +${point.dirs.length - 2}` : '');

/** Przełączenie na pełny rozkład zawęża zaznaczenie do JEDNEJ linii - siatka
    godzin ma sens tylko dla jednej, bo inaczej pod ciągiem minut nie wiadomo,
    co podjedzie. Wybór sprzed przełączenia wraca przy powrocie do listy:
    zajrzenie w rozkład nie ma kasować tego, co było poodhaczane. */
function setBoardMode(mode) {
    if (mode === boardMode) return;
    if (mode === 'full') {
        pickedBeforeFull = new Set(picked);
        const groups = lineGroups();
        const one = groups.find(group => picked.has(group.key)) || groups[0];
        picked = one ? new Set([one.key]) : new Set();
    } else if (pickedBeforeFull) {
        picked = pickedBeforeFull;
        pickedBeforeFull = null;
    }
    boardMode = mode;
    openDep = null;
    boardLimit = BOARD_PAGE;
    render();
    draw(true);
}

function pickPoint(id) {
    pickedPoint = pickedPoint === id ? null : (id || null);
    // Wybór z mapy albo z rozwiniętego ogona ma zostać widoczny na liście.
    pointsOpen = stopPoints().slice(POINTS_HEAD)
        .some(point => point.id === pickedPoint);
    boardLimit = BOARD_PAGE;
    openDep = null;         // rozwinięty kurs mógł odjeżdżać z innego słupka
    render();
    draw(true);
}

const isPicked = line => picked.has(lineKey(line));

/** Indeksy odjazdów do pokazania - indeksy, nie obiekty, bo rozwinięty kurs
    jest zapamiętany pozycją w PEŁNEJ liście (ta się nie zmienia przy filtrach). */
function visibleDepartures() {
    // Pełny rozkład to cała doba z definicji - próg godziny obowiązuje tylko
    // listę odjazdów "od podanej godziny".
    const from = boardMode === 'full' ? null : referenceSec();
    const out = [];
    data.departures.forEach((dep, i) => {
        if (pickedPoint !== null && dep.stop !== pickedPoint) return;
        if (isPicked(data.lines[dep.line]) && (from === null || dep.sec >= from)) {
            out.push(i);
        }
    });
    return out;
}

// Trasy tablicy dociągają się jedna po drugiej, a zaznaczenie linii można
// zmienić w trakcie - numer rysowania odsiewa odpowiedzi na poprzedni wybór.
let boardDraw = 0;

/** Przystanek na mapie. Jeden słupek to jeden punkt; kilka - każdy osobno,
    bo to one są wyborem. Słupek poza tablicą zostaje przygaszony (widać, że
    jest i że da się na niego przełączyć), a klik w niego zawęża tablicę tak
    samo, jak klik w pozycję na liście. */
function boardDots() {
    const points = stopPoints();
    if (points.length < 2) {
        return [L.circleMarker(data.center, {
            radius: 9, weight: 3, color: '#263238',
            fillColor: '#ffd54f', fillOpacity: 1,
        }).bindTooltip(data.stop)];
    }
    return points.map(point => {
        const on = pickedPoint === null || pickedPoint === point.id;
        return L.circleMarker([point.lat, point.lon], {
            radius: on ? 9 : 6, weight: on ? 3 : 2,
            color: on ? '#263238' : '#546e7a',
            fillColor: on ? '#ffd54f' : '#fff', fillOpacity: 1,
        }).bindTooltip(`${data.stop} → ${pointDirs(point)}`)
          .on('click', () => pickPoint(point.id));
    });
}

/** Środek widoku tablicy: wybrany słupek, a bez wyboru środek całego miejsca. */
function boardCenter() {
    const point = (data.points || []).find(point => point.id === pickedPoint);
    return point ? [point.lat, point.lon] : data.center;
}

function drawBoard(refit) {
    const mine = ++boardDraw;
    focusLayer = dropLayer(focusLayer);

    // Trasy zaznaczonych linii - po jednej na kierunek, liczone z kursu
    // najbliższego wybranej godzinie: to on odpowiada na pytanie "dokąd
    // pojedzie to, co za chwilę tu podjedzie".
    const groups = lineGroups().filter(group => picked.has(group.key));
    const chosen = [];
    for (const group of groups) {
        const main = [...group.indexes]
            .sort((a, b) => data.lines[b].count - data.lines[a].count)
            .slice(0, MAX_DIRS_PER_LINE);
        for (const i of main) chosen.push({line: data.lines[i], i});
    }

    const mainDots = boardDots();
    showRoutes([], mainDots, false, null);

    if (!chosen.length || groups.length > MAX_ROUTES_ON_MAP) {
        // Bez tras na mapie zostaje sam przystanek - a wtedy reszta słupków
        // jest tym, po czym się do niego trafia, więc ma być widoczna.
        dimBase(openDep !== null);
        if (refit) map.setView(boardCenter(), BOARD_ZOOM);
        if (openDep !== null) drawOpenDeparture();
        return;
    }
    dimBase(true);

    // Każda trasa dokłada się do mapy sama, gdy tylko dojdzie - kadrujemy
    // dopiero po wszystkich, żeby widok nie skakał przy każdej odpowiedzi.
    const points = [boardCenter()];
    const routeStops = new Map();      // słupek -> {marker, nums} (addRouteStops)
    Promise.all(chosen.map(({line, i}) => {
        const dep = representative(i);
        if (!dep) return null;
        return fetchTrip(dep).then(trip => {
            if (!trip || mine !== boardDraw || !active() || kind !== 'stop') return;
            addRoute(trip.tail, line);
            addRouteStops(trip, line, routeStops, mainDots);
            points.push(...trip.tail);
        });
    })).then(() => {
        if (mine === boardDraw && refit && openDep === null) fitTo(points);
    });
    if (openDep !== null) drawOpenDeparture();
}

function representative(lineIndex) {
    const list = data.departures.filter(dep => dep.line === lineIndex
        && (pickedPoint === null || dep.stop === pickedPoint));
    if (!list.length) return null;
    const from = referenceSec();
    if (from === null) return list[0];
    return list.find(dep => dep.sec >= from) || list[list.length - 1];
}

const tripKey = dep => `${currentDate()}|${dep.trip}|${dep.stop}|${dep.sec}`;

function fetchTrip(dep) {
    const key = tripKey(dep);
    if (tripCache.has(key)) return Promise.resolve(tripCache.get(key));
    const params = new URLSearchParams({
        trip: dep.trip, stop: dep.stop, dep: dep.sec, date: currentDate(),
    });
    return fetch('/api/trip?' + params).then(r => r.json()).then(trip => {
        if (trip.error) return null;
        tripCache.set(key, trip);
        return trip;
    }).catch(() => null);
}

function drawOpenDeparture() {
    const dep = data.departures[openDep];
    if (!dep) return;
    dimBase(true);          // rysujemy konkretny kurs - reszta słupków to tło
    fetchTrip(dep).then(trip => {
        if (!trip || !active() || kind !== 'stop' || openDep === null) return;
        focusLayer = dropLayer(focusLayer);
        const onward = trip.stops.slice(trip.board_index);
        focusLayer = L.layerGroup([
            ...routeLines(trip.path, trip.mode, trip.num, 'ghost'),
            ...routeLines(trip.tail, trip.mode, trip.num, 'full'),
            // Kolejne przystanki kursu przeskakują tak samo jak te na
            // trasach tablicy (addRouteStops). Pierwszy to ten, na którego
            // tablicy już jesteśmy - klik w niego nie ma dokąd prowadzić.
            ...stopDots(onward, trip.mode, trip.num, onward.map(s => s.t), (stop, i) => {
                if (i > 0) window.timetableMode.pickStop(stop.name);
            }),
        ]).addTo(map);
        fitTo(trip.tail);
    });
}

/** Wybór słupka - karta pojawia się tylko tam, gdzie jest z czego wybierać.
    Etykietą jest ciąg kierunków, a nie nazwa: słupki jednego miejsca nazywają
    się zwykle tak samo (albo prawie), a różnią się właśnie tym, dokąd stąd
    jedzie. Nazwa dochodzi do podpisu dopiero tam, gdzie faktycznie rozróżnia
    (nazwane perony kierunkowe dużego węzła). */
function pointsCard(points) {
    if (points.length < 2) return '';
    const named = new Set(points.map(point => point.name)).size > 1;
    const departures = n => `${n} ${plural(n, 'odjazd', 'odjazdy', 'odjazdów')}`;
    const option = (id, title, sub, on) => `
        <button type="button" class="tt-dir tt-point${on ? ' active' : ''}"
                data-point="${esc(id)}" aria-pressed="${on}">
            <span class="${id ? 'tt-dir-to' : 'tt-point-all'}">${esc(title)}</span>
            <span class="tt-dir-sub">${esc(sub)}</span>
        </button>`;

    const row = point => option(
        point.id,
        pointDirs(point),
        (named ? `${point.name} · ` : '')
            + `${departures(point.count)} · ${point.nums.join(' ')}`,
        pickedPoint === point.id,
    );
    const tail = points.slice(POINTS_HEAD);

    return `
        <div class="card tt-card">
            <div class="tt-card-head">
                <h3 class="tt-h3">Słupki</h3>
                <span class="tt-count">${points.length}</span>
                <span class="info" tabindex="0" role="button"
                      data-tip="Jedna nazwa to kilka słupków — z każdego jedzie się w inną stronę. Wybrany widać na mapie.">i</span>
            </div>
            <div class="tt-points">
                ${option('', 'Wszystkie', departures(data.departures.length),
                         pickedPoint === null)}
                ${points.slice(0, POINTS_HEAD).map(row).join('')}
            </div>
            ${tail.length ? `
                <details class="tt-side"${pointsOpen ? ' open' : ''}>
                    <summary>jeszcze ${tail.length}
                        ${plural(tail.length, 'słupek', 'słupki', 'słupków')}
                        — z mniejszą liczbą odjazdów</summary>
                    <div class="tt-points">${tail.map(row).join('')}</div>
                </details>` : ''}
        </div>`;
}

/** Pełny rozkład - ten sam zapis, co na słupku: wiersz na godzinę, w wierszu
    minuty kolejnych kursów. Doba mieści się wtedy na jednym ekranie, ale ma to
    sens tylko dla JEDNEJ linii: dwie zlane w tę samą siatkę dałyby ciąg minut,
    pod którym nie wiadomo, co podjedzie.

    Kierunek odróżniają odnośniki, tak samo jak na papierze: kurs jadący tam,
    gdzie większość, jest bez znaczka, a każdy inny kierunek dostaje swój -
    rozwinięty w legendzie pod siatką. */
function fullTable(shown) {
    // Kierunek wiodący bez odnośnika, reszta po kolejności malejącej.
    const counts = new Map();
    for (const index of shown) {
        const headsign = data.lines[data.departures[index].line].headsign;
        counts.set(headsign, (counts.get(headsign) || 0) + 1);
    }
    const order = [...counts].sort((a, b) => b[1] - a[1]).map(([headsign]) => headsign);
    const mark = new Map(order.map((headsign, i) => [headsign, '*'.repeat(i)]));

    // Tablica trzyma się jednej doby zegarowej (patrz timetables.stop_board),
    // więc godzina to po prostu początek "GG:MM" - kolejne wiersze wychodzą
    // z kolejności odjazdów, bez sortowania.
    const hours = [];
    for (const index of shown) {
        const dep = data.departures[index];
        const hour = dep.t.slice(0, 2);
        if (!hours.length || hours[hours.length - 1].hour !== hour) {
            hours.push({hour, cells: []});
        }
        hours[hours.length - 1].cells.push({index, dep});
    }

    const rows = hours.map(row => {
        const cells = row.cells.map(({index, dep}) => {
            const suffix = mark.get(data.lines[dep.line].headsign);
            return `<button type="button" class="tt-min${index === openDep ? ' open' : ''}"
                            data-dep="${index}" aria-expanded="${index === openDep}">
                        <span>${esc(dep.t.slice(3))}</span>${suffix
                            ? `<sup>${esc(suffix)}</sup>` : ''}
                    </button>`;
        }).join('');
        return `<tr><th scope="row">${esc(row.hour)}</th><td>${cells}</td></tr>`;
    }).join('');

    const legend = order.slice(1).map(headsign =>
        `<li><span class="tt-legend-mark">${esc(mark.get(headsign))}</span>
             ${esc(headsign)}</li>`).join('');

    return `
        <table class="tt-grid"><tbody>${rows}</tbody></table>
        ${openDep !== null && shown.includes(openDep)
            ? `<div class="tt-trip">${tripStopsHtml(data.departures[openDep])}</div>` : ''}
        ${order.length ? `<p class="field-hint tt-legend">${legend
            ? `Kursy bez znaczka jadą → ${esc(order[0])}.`
            : `Wszystkie kursy → ${esc(order[0])}.`}</p>` : ''}
        ${legend ? `<ul class="tt-legend">${legend}</ul>` : ''}`;
}

function renderBoard() {
    const full = boardMode === 'full';
    const points = stopPoints();
    const groups = lineGroups();
    const shown = visibleDepartures();
    const page = full ? shown : shown.slice(0, boardLimit);
    const pickedLines = groups.filter(group => picked.has(group.key)).length;
    const all = pickedLines === groups.length;

    const chips = groups.map(group => `
        <button type="button" class="tt-line badge ${escClass(group.mode)}${picked.has(group.key) ? '' : ' off'}"${lineStyle(group.mode, group.num)}
                data-line="${esc(group.key)}" aria-pressed="${picked.has(group.key)}"
                title="${esc(MODE_LABEL[group.mode] || 'Linia')} ${esc(group.num)} · ${group.count} ${plural(group.count, 'kurs', 'kursy', 'kursów')}"
                >${esc(group.num)}</button>`
    ).join('');

    const rows = (full ? [] : page).map(index => {
        const dep = data.departures[index];
        const line = data.lines[dep.line];
        const open = index === openDep;
        return `
        <li class="tt-dep${open ? ' open' : ''}" data-dep="${index}" tabindex="0"
            role="button" aria-expanded="${open}">
            <span class="tt-t">${esc(dep.t)}</span>
            <span class="badge ${escClass(line.mode)}"${lineStyle(line.mode, line.num)}>${esc(line.num)}</span>
            <span class="tt-head">${esc(line.headsign)}</span>
            ${dep.platform ? `<span class="tt-platform">${esc(dep.platform)}</span>` : ''}
        </li>${open ? tripHtml(dep) : ''}`;
    }).join('');

    const mapNote = full ? ''
        : pickedLines === 0
            ? 'Nic nie zaznaczone — tablica jest pusta.'
            : groups.length > MAX_ROUTES_ON_MAP && pickedLines > MAX_ROUTES_ON_MAP
                ? `Zostaw najwyżej ${MAX_ROUTES_ON_MAP} linii, a ich trasy pokażą się na mapie.`
                : '';

    resultsBox.innerHTML = `
        <div class="tt-title">
            <span class="ac-pin big" aria-hidden="true"></span>
            <span class="tt-title-main">${esc(data.stop)}</span>
            <span class="tt-title-sub">${esc(dayLabel())}</span>
        </div>

        ${pointsCard(points)}

        <div class="card tt-card">
            <div class="tt-card-head">
                <h3 class="tt-h3">Linie</h3>
                ${full ? '' : `
                    <button type="button" class="tt-mini" data-pick="${all ? 'none' : 'all'}">
                        ${all ? 'odznacz wszystkie' : 'zaznacz wszystkie'}
                    </button>`}
            </div>
            <div class="tt-chips">${chips}</div>
            ${mapNote ? `<p class="field-hint">${esc(mapNote)}</p>` : ''}
        </div>

        <div class="card tt-card">
            <div class="tt-card-head">
                <h3 class="tt-h3">Odjazdy</h3>
                <span class="tt-count">${shown.length}</span>
                <div class="tt-switch">
                    <button type="button" class="tt-mini${full ? '' : ' active'}"
                            data-board="time">podana godzina</button>
                    <button type="button" class="tt-mini${full ? ' active' : ''}"
                            data-board="full">pełny rozkład</button>
                </div>
            </div>
            ${full ? fullTable(shown) : `<ol class="tt-board">${rows}</ol>`}
            ${!full && shown.length > page.length ? `
                <button type="button" class="button tt-more" data-more="1">
                    Pokaż kolejne ${Math.min(BOARD_PAGE, shown.length - page.length)}
                    z ${shown.length - page.length}
                </button>` : ''}
            ${shown.length ? '' : '<p class="field-hint">Nic tu nie odjeżdża w tym oknie.</p>'}
            ${data.repeats ? `<p class="field-hint tt-legend">Ten rozkład obowiązuje ${esc(data.repeats)}.</p>` : ''}
        </div>`;
}

const tripHtml = dep => `<li class="tt-trip">${tripStopsHtml(dep)}</li>`;

function tripStopsHtml(dep) {
    const trip = tripCache.get(tripKey(dep));
    if (!trip) return '<span class="field-hint">Czytam kurs…</span>';
    const stops = trip.stops.slice(trip.board_index).map((stop, i) => `
        <li class="tt-stop${i === 0 ? ' first' : ''}">
            <span class="tt-t">${esc(stop.t)}</span>
            <span class="tt-dot"></span>
            <span class="tt-name">${esc(stop.name)}</span>
        </li>`).join('');
    // Kurs pokazuje drogę OD TEGO SŁUPKA dalej - a "którędy ta linia jedzie
    // w ogóle" to pytanie, które pada właśnie tutaj, bo widać połowę odpowiedzi.
    return `
        <ol class="tt-stops ${escClass(trip.mode)}"${lineStyle(trip.mode, trip.num)}>${stops}</ol>
        <p class="field-hint tt-trip-foot">
            ${routeButton(data.lines[dep.line], 'cała trasa', dep.trip)}
        </p>`;
}

/** Przycisk "trasa" - ten sam, co "odjazdy" w rozkładzie linii, tylko wiedzie
    w drugą stronę. Pusty napis tam, gdzie rozkład tej linii nie zna (pociągi
    PKP), bo przycisk prowadzący donikąd jest gorszy niż jego brak. */
function routeButton(line, label, trip) {
    if (!line || !LINE_KEYS.has(`${line.mode}|${line.num}`)) return '';
    return `<button type="button" class="tt-route"
                    data-route-num="${esc(line.num)}"
                    data-route-mode="${esc(line.mode)}"
                    data-route-headsign="${esc(line.headsign || '')}"
                    data-route-trip="${esc(trip || '')}"
                    title="Cała trasa: ${esc(MODE_LABEL[line.mode] || 'linia')} ${esc(line.num)}"
                    >${ROUTE_ICON}${esc(label)}</button>`;
}

// --------------------------------------------------------- zdarzenia ----

resultsBox.addEventListener('click', event => {
    const suggestion = event.target.closest('[data-suggest]');
    if (suggestion) {
        event.preventDefault();
        queryInput.value = suggestion.dataset.suggest;
        load();
        return;
    }

    const variant = event.target.closest('[data-variant]');
    if (variant) {
        const index = Number(variant.dataset.variant);
        sideOpen = !mainVariants().includes(data.variants[index]);
        variantIndex = index;
        render();
        draw(true);
        return;
    }

    const route = event.target.closest('[data-route-num]');
    if (route) {
        event.stopPropagation();
        window.timetableMode.openLine({
            num: route.dataset.routeNum,
            mode: route.dataset.routeMode,
            headsign: route.dataset.routeHeadsign,
            trip: route.dataset.routeTrip,
        });
        return;
    }

    const line = event.target.closest('[data-line]');
    if (line) {
        const key = line.dataset.line;
        if (boardMode === 'full') {
            picked = new Set([key]);
            openDep = null;     // rozwinięty kurs należał do poprzedniej linii
        } else if (picked.has(key)) picked.delete(key);
        else picked.add(key);
        boardLimit = BOARD_PAGE;
        render();
        draw(true);
        return;
    }

    const point = event.target.closest('[data-point]');
    if (point) {
        pickPoint(point.dataset.point);
        return;
    }

    const pick = event.target.closest('[data-pick]');
    if (pick) {
        picked = pick.dataset.pick === 'all'
            ? new Set(data.lines.map(lineKey)) : new Set();
        boardLimit = BOARD_PAGE;
        render();
        draw(true);
        return;
    }

    const board = event.target.closest('[data-board]');
    if (board) {
        setBoardMode(board.dataset.board);
        return;
    }

    if (event.target.closest('[data-more]')) {
        boardLimit += BOARD_PAGE;
        render();
        return;
    }

    const dep = event.target.closest('[data-dep]');
    if (dep) {
        const index = Number(dep.dataset.dep);
        // Widok zapamiętujemy w chwili ROZWIJANIA i tylko wtedy, gdy nic nie
        // było rozwinięte: przeskok z kursu na kurs ma pamiętać tablicę,
        // a nie poprzedni kurs.
        if (openDep === null) {
            viewBeforeTrip = {center: map.getCenter(), zoom: map.getZoom()};
        }
        openDep = openDep === index ? null : index;
        render();
        if (openDep === null) {
            // Kurs zawiózł mapę tam, dokąd jedzie - a pociąg jedzie o sto
            // kilometrów dalej niż autobus. Po zwinięciu wraca pytanie
            // sprzed kliknięcia ("co odjeżdża z tego przystanku"), więc ma
            // wrócić i jego widok - DOKŁADNIE ten, a nie policzony na nowo:
            // przybliżenie jest jego częścią tak samo jak środek, a kadr
            // liczony od zera zna tylko jedno, stałe (BOARD_ZOOM) i gubi to,
            // które ktoś sobie ustawił sam.
            focusLayer = dropLayer(focusLayer);
            const back = viewBeforeTrip;
            viewBeforeTrip = null;
            draw(!back);                 // bez zapamiętanego widoku zostaje kadr tablicy
            if (back) map.setView(back.center, back.zoom);
        } else {
            // Kurs bywa jeszcze w drodze - rysujemy i przerysowujemy listę,
            // gdy odpowiedź dojdzie (tripHtml czyta z tego samego cache).
            drawOpenDeparture();
            fetchTrip(data.departures[index]).then(() => {
                if (openDep === index) render();
            });
        }
        return;
    }

    const boardStop = event.target.closest('[data-board-stop]');
    if (boardStop) {
        boardFor(Number(boardStop.dataset.boardStop));
        return;
    }

    const stop = event.target.closest('[data-stop]');
    if (stop) {
        const variantNow = variantOf();
        const point = variantNow && variantNow.stops[Number(stop.dataset.stop)];
        if (point) map.setView([point.lat, point.lon], Math.max(map.getZoom(), 15));
    }
});

resultsBox.addEventListener('keydown', event => {
    const row = event.target.closest('.tt-dep');
    if (row && (event.key === 'Enter' || event.key === ' ')) {
        event.preventDefault();
        row.click();
    }
});

})();
