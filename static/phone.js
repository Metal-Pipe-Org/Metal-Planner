/* Telefon - to, co na wąskim ekranie DZIAŁA inaczej. Wygląd siedzi obok,
   w phone.css; granica "co jest telefonem" w <link id="phone-css">
   (templates/index.html), czytana stąd, żeby arkusz i skrypt nie mogły się
   rozjechać.

   Ładowany przed app.js: app.js pyta tutaj, czy to telefon i ile mapy
   zasłaniają nakładki - nie liczy tego sam. */

// Strona się nie przybliża, tylko mapa (patrz viewport w templates/index.html).
// Safari na iPhonie ignoruje user-scalable=no przy geście dwóch palców, więc
// ten gest jest gaszony tutaj - poza mapą, bo mapa przybliża się sama.
// Niezależnie od szerokości: iPhone obrócony poziomo to już szeroki układ,
// a przybliżona strona rozjeżdża się z mapą tak samo.
{
    const outsideMap = target => !(target instanceof Element) || !target.closest('#map');
    document.addEventListener('touchmove', event => {
        if (event.touches.length > 1 && outsideMap(event.target)) event.preventDefault();
    }, {passive: false});
    document.addEventListener('gesturestart', event => {
        if (outsideMap(event.target)) event.preventDefault();
    });
}

// Odrzucone wcześniej ukrywa zasłonę już przed pierwszym rysowaniem (skrypt
// w <head>), więc tu zostaje tylko zapamiętanie nowego odrzucenia.
{
    const cover = document.getElementById('rotate-cover');
    document.getElementById('rotate-cover-dismiss').addEventListener('click', () => {
        cover.remove();
        try {
            localStorage.setItem('metal-planner:rotate-cover-dismissed', '1');
        } catch (error) {
            // localStorage niedostępny - zasłona pokaże się znowu przy następnej wizycie
        }
    });
}

const phoneLayout = (() => {
    const query = window.matchMedia(document.getElementById('phone-css').media);
    const sidebar = document.getElementById('sidebar');
    const appBar = document.querySelector('.app-bar');
    const tabs = document.getElementById('view-tabs');
    const viewPill = document.getElementById('view-pill');
    const dock = document.getElementById('map-dock');
    const flowPanel = document.getElementById('flow-panel');
    const card = document.querySelector('.search-card');
    const ttCard = document.getElementById('timetable-card');
    const layerBar = document.querySelector('.layer-bar');
    const layersMenu = document.getElementById('layers-menu');
    const layersCount = document.getElementById('layers-count');
    const layerList = document.getElementById('layer-list');
    const layerNotes = document.getElementById('layer-notes');
    const placesBar = document.querySelector('.places-bar');
    const morePage = document.getElementById('more-page');

    // Na szerokim ekranie komunikaty o warstwach (#layer-notes) stoją w panelu
    // pod paskiem aplikacji. Na telefonie paska nie ma, a karta formularza ma
    // zaczynać się tuż pod paskiem statusu - komunikaty przechodzą więc do
    // rozwijanej listy warstw pod przyciskiem 🗂.
    function placeLayerNotes() {
        if (!layerNotes || !layerList || !appBar) return;
        if (query.matches) layerList.append(layerNotes);
        else appBar.after(layerNotes);
    }
    placeLayerNotes();
    query.addEventListener('change', placeLayerNotes);

    // Przycisk warstw i moje miejsca stoją tuż pod panelem, a pigułka widoków
    // w prawym dolnym rogu nad zakładkami (podnosi się tylko nad otwarte okienko
    // tablicy #flow-panel; pasek najszybszej trasy #time-headline stoi u góry
    // pod zwiniętą kartą). Z układu (offset*), nie z getBoundingClientRect:
    // iOS po otwarciu klawiatury przesuwa widok i rect liczy od przesuniętego
    // brzegu, a po zamknięciu nikt już nie woła przeliczenia (#326).
    function placeLayers() {
        const panelBottom = sidebar.offsetTop + sidebar.offsetHeight;
        document.documentElement.style.setProperty('--panel-bottom', panelBottom + 'px');

        const flowBox = flowPanel && !flowPanel.hidden ? flowPanel.getBoundingClientRect() : null;
        // W widoku listy albo schematu #map-dock ma display: none (height 0) —
        // nie zerujemy wtedy --dock-offset, żeby po powrocie na mapę pigułka od
        // pierwszej klatki stała nad otwartą tablicą #flow-panel.
        if (document.body.classList.contains('view-map')) {
            const dockOffset = flowBox && flowBox.height ? Math.ceil(flowBox.height) + 8 : 0;
            document.documentElement.style.setProperty('--dock-offset', dockOffset + 'px');
        }

        const pillHeight = viewPill && viewPill.offsetHeight ? viewPill.offsetHeight : 0;
        if (pillHeight) {
            document.documentElement.style.setProperty('--pill-h', pillHeight + 'px');
        }

        const pillTop = viewPill && viewPill.offsetHeight ? viewPill.offsetTop : Infinity;
        const flowTop = flowBox && flowBox.height ? flowBox.top : Infinity;
        const tabsTop = tabs && tabs.offsetHeight ? tabs.offsetTop : window.innerHeight;
        const rightFloor = Math.min(pillTop, flowTop, tabsTop);
        const leftFloor = Math.min(flowTop, tabsTop);

        document.body.classList.remove('layers-off', 'places-off');
        if (layersMenu && rightFloor - panelBottom - 16 < layersMenu.offsetHeight) {
            document.body.classList.add('layers-off');
        }
        if (placesBar && placesBar.offsetHeight) {
            const freeLeft = leftFloor - panelBottom - 16;
            const places = placesBar.getBoundingClientRect();
            const layers = layerBar ? layerBar.getBoundingClientRect() : {height: 0, left: Infinity};
            const clash = layers.height && places.right + 8 > layers.left;
            if (freeLeft < places.height || clash) document.body.classList.add('places-off');
        }
    }
    const watch = new ResizeObserver(placeLayers);
    watch.observe(sidebar);
    if (dock) watch.observe(dock);
    if (flowPanel) watch.observe(flowPanel);
    if (viewPill) watch.observe(viewPill);
    window.addEventListener('resize', placeLayers);

    // iOS po zamknięciu klawiatury potrafi zostawić stronę przesuniętą o to,
    // co przewinął dla pola (#329, #326).
    const resetScroll = () => {
        if (!query.matches) return;
        if (window.scrollX || window.scrollY) window.scrollTo(0, 0);
        placeLayers();
    };
    document.addEventListener('focusout', () => setTimeout(resetScroll, 100));
    if (window.visualViewport) window.visualViewport.addEventListener('resize', resetScroll);

    // --- Warstwy mapy: jeden przycisk z liczbą włączonych, żółty przy problemie ---
    function closeLayersMenu() {
        if (!layerBar || !layersMenu) return;
        layerBar.classList.remove('open');
        layersMenu.setAttribute('aria-expanded', 'false');
    }

    if (layersMenu && layerList && layersCount) {
        const syncLayersMenu = () => {
            const buttons = [...layerList.querySelectorAll('.layer-button:not([hidden])')];
            const activeCount = buttons.filter(b => b.classList.contains('active')).length;
            const hasWarn = buttons.some(b => b.classList.contains('warn'));
            layersCount.textContent = String(activeCount);
            layersCount.hidden = activeCount === 0;
            layersMenu.classList.toggle('warn', hasWarn);
        };
        new MutationObserver(syncLayersMenu).observe(layerList, {
            subtree: true,
            attributes: true,
            attributeFilter: ['class', 'hidden'],
        });
        syncLayersMenu();

        layersMenu.addEventListener('click', () => {
            const open = layerBar.classList.toggle('open');
            layersMenu.setAttribute('aria-expanded', String(open));
        });
        document.addEventListener('click', event => {
            if (!layerBar.classList.contains('open')) return;
            if (event.target instanceof Element && layerBar.contains(event.target)) {
                if (event.target.closest('.layer-note[data-setting]')) closeLayersMenu();
                return;
            }
            closeLayersMenu();
        });
        document.addEventListener('planner:map-tap', closeLayersMenu);
    }

    // --- Zakładka Więcej: wiersze klikają te same przyciski, co pasek na komputerze ---
    if (morePage) {
        morePage.addEventListener('click', event => {
            const row = event.target.closest('[data-click]');
            if (!row) return;
            const target = document.getElementById(row.dataset.click);
            if (target) target.click();
        });
    }

    // --- Zwijanie formularza Podróży do jednej linijki ---
    if (card) {   // brak karty = brak bazy rozkładów (panel pokazuje błąd)
        const summary = card.querySelector('.search-summary');
        const openBtn = card.querySelector('.search-summary-open');
        const collapse = on => {
            document.body.classList.toggle('search-collapsed', on);
            closeLayersMenu();
        };
        let hasResult = false;

        const busy = document.createElement('span');
        busy.className = 'spinner search-summary-busy';
        busy.setAttribute('aria-hidden', 'true');

        const part = (cls, text) => {
            const span = document.createElement('span');
            span.className = cls;
            span.textContent = text;
            return span;
        };

        // Zwija się przy pierwszym wyniku, nie przy samym kliknięciu
        // „Szukaj": przy błędzie formularz zostaje do poprawki.
        document.addEventListener('planner:found', event => {
            const onboard = document.body.classList.contains('start-onboard');
            const endText = document.getElementById('end').value;
            const timeText = document.getElementById('time').value;
            let fromEl;
            if (onboard) {
                const num = document.getElementById('ob-line').value.trim();
                const knownBadge = document.querySelector('#ob-summary .badge');
                const badge = knownBadge ? knownBadge.cloneNode(true) : document.createElement('span');
                if (!knownBadge) {
                    badge.className = 'badge bus';
                    badge.textContent = num;
                }
                fromEl = document.createElement('span');
                fromEl.className = 'search-summary-onboard';
                fromEl.append('W ', badge);
            } else {
                fromEl = part('search-summary-from', document.getElementById('start').value);
            }
            const time = part('search-summary-time',
                (event.detail.arrive ? 'na ' : '') + timeText
                + (event.detail.day ? ', ' + event.detail.day : ''));
            summary.replaceChildren(
                fromEl,
                part('search-summary-arrow', '→'),
                part('search-summary-to', endText),
                time,
                busy,
            );

            if (card.contains(document.activeElement)) document.activeElement.blur();
            hasResult = true;
            collapse(true);
        });
        summary.addEventListener('click', () => collapse(false));
        if (openBtn) openBtn.addEventListener('click', () => collapse(false));
        document.getElementById('clear').addEventListener('click', () => {
            hasResult = false;
            collapse(false);
        });
        document.addEventListener('planner:map-tap', () => {
            if (!query.matches || document.body.classList.contains('mode-timetable') || !hasResult) return;
            if (card.contains(document.activeElement)) document.activeElement.blur();
            collapse(true);
        });
        // Po powrocie z tła wynik jest stary, a godzina znów „teraz" (app.js):
        // rozwinięty formularz pozwala odświeżyć trasę jednym „Szukaj".
        document.addEventListener('visibilitychange', () => {
            if (!document.hidden && query.matches && hasResult) collapse(false);
        });
    }

    // --- Zwijanie formularza Rozkładów do jednej linijki ---
    if (ttCard) {
        const ttSummary = ttCard.querySelector('.tt-summary');
        const ttOpenBtn = ttCard.querySelector('.tt-summary-open');
        const collapseTt = on => {
            document.body.classList.toggle('tt-collapsed', on);
            closeLayersMenu();
        };
        let hasTtResult = false;

        document.addEventListener('timetable:change', event => {
            const {kind, data, time, collapse} = event.detail || {};
            if (!data) {
                hasTtResult = false;
                collapseTt(false);
                return;
            }
            const B = window.plannerBridge;
            const main = document.createElement('span');
            main.className = 'tt-summary-main';
            const sub = document.createElement('small');
            sub.className = 'tt-summary-sub';
            if (kind === 'line') {
                const badge = document.createElement('span');
                const mode = data.mode || 'bus';
                badge.className = 'badge ' + (B ? B.escClass(mode) : mode);
                if (B && B.lineColor) {
                    const style = B.lineStyle(mode, data.num);
                    const match = /style="([^"]*)"/.exec(style);
                    if (match) badge.setAttribute('style', match[1]);
                }
                badge.textContent = data.num;
                main.append(badge);
                sub.textContent = ' · trasa linii';
            } else {
                main.textContent = data.stop;
                sub.textContent = ' · odjazdy od ' + time;
            }
            ttSummary.replaceChildren(main, sub);
            hasTtResult = true;
            if (collapse) {
                if (ttCard.contains(document.activeElement)) document.activeElement.blur();
                collapseTt(true);
            }
        });
        ttSummary.addEventListener('click', () => collapseTt(false));
        if (ttOpenBtn) ttOpenBtn.addEventListener('click', () => collapseTt(false));
        document.addEventListener('planner:map-tap', () => {
            if (!query.matches || !document.body.classList.contains('mode-timetable') || !hasTtResult) return;
            if (ttCard.contains(document.activeElement)) document.activeElement.blur();
            collapseTt(true);
        });
    }

    // Klucz dawnych ustawień tylko dla telefonu - zostaje, żeby reset ustawień
    // sprzątał to, co mogło zostać w przeglądarce.
    const PREFS_KEY = 'metal-planner:phone-prefs';

    /** Ile mapy od góry i od dołu zasłaniają nakładki - kadr trasy ma się
        zmieścić między nimi. Kadrujemy zawsze pod widok mapy, także wtedy,
        gdy akurat patrzymy na listę albo schemat, bo to ten kadr zobaczymy po
        przełączeniu pigułki. */
    function mapInsets() {
        const timetable = document.body.classList.contains('mode-timetable');
        const activeCard = timetable ? ttCard : card;
        const headline = !timetable ? document.getElementById('time-headline') : null;
        const cardBottom = activeCard ? activeCard.getBoundingClientRect().bottom : 28;
        const headlineBottom = headline && !headline.hidden ? headline.getBoundingClientRect().bottom : 0;
        const top = Math.min(Math.max(cardBottom, headlineBottom) + 12, window.innerHeight * 0.35);
        const docked = timetable
            ? 0
            : Math.max(flowPanel && !flowPanel.hidden ? flowPanel.getBoundingClientRect().height : 0,
                       window.innerHeight * 0.22);
        return {top, bottom: (tabs ? tabs.offsetHeight : 0) + 12 + docked};
    }

    return {active: () => query.matches, mapInsets, PREFS_KEY};
})();
