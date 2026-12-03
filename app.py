import mimetypes
import os

from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

# Przed resztą importów aplikacji: data/.env ma być wczytany, zanim
# którykolwiek moduł sięgnie po os.environ.
import config  # noqa: F401
import update_gtfs
import update_pkp
import warmup
from mcp_server import init_mcp
from nowosci import init_nowosci
from routes import init_routes
from settings_registry import obsolete_since_start

# Python nie zna tego rozszerzenia, a manifest podany jako octet-stream bywa
# przez przeglądarki ignorowany.
mimetypes.add_type("application/manifest+json", ".webmanifest")
# Baza Pythona odpowiada na .m4a "audio/mp4a-latm" - to typ dla surowego
# strumienia LATM, nie dla pliku MP4, i Safari potrafi go odrzucić. A .m4a
# jest właśnie dla Safari (nie umie Ogg Opus, patrz PIPE_SOURCES w app.js),
# więc zły typ zabiłby jedyny format, jaki mu zostaje.
mimetypes.add_type("audio/mp4", ".m4a")

app = Flask(__name__)
# Produkcja stoi za jednym nginxem (bez CDN), więc prawdziwy adres klienta to
# ostatni wpis X-Forwarded-For dopisany przez proxy. ProxyFix(x_for=1) ustawia
# request.remote_addr w jednym miejscu dla całej aplikacji - podrobione wpisy
# doklejone przez klienta na początku nagłówka są ignorowane.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1)

init_routes(app)
# Endpoint MCP pod /mcp - te same dane co /api/*, dla Claude'a (mcp_server.py).
init_mcp(app)
init_nowosci(app)
# Miesiąc przestarzałych ustawień liczy się od startu, nie od pierwszego wejścia na stronę.
obsolete_since_start()

if __name__ == "__main__":
    # Odświeżenie rozkładu przy starcie - tylko dla uruchomienia lokalnego.
    # W kontenerze ten plik nie jest punktem wejścia (startuje gunicorn),
    # a aktualizację odpala wcześniej docker/entrypoint.sh.
    #
    # Warunek na WERKZEUG_RUN_MAIN: w trybie debug reloader trzyma dwa procesy
    # (nadzorca + właściwy serwer) i oba wykonują ten blok. Bez tego dwie
    # przebudowy pisałyby równolegle do jednego gtfs_new.sqlite.
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        update_gtfs.refresh_on_start()
        # Codzienna aktualizacja o GTFS_AUTO_UPDATE_HOUR. Lokalnie ta zmienna
        # zwykle nie jest ustawiona i wtedy to nic nie robi - jest tu po to,
        # żeby zachowanie obu sposobów uruchomienia było jedno, a harmonogram
        # dało się sprawdzić bez kontenera.
        update_gtfs.start_daily_scheduler()
        # To samo dla rozkładu kolejowego (patrz update_pkp.py) - bez
        # PKP_API_KEY obie funkcje są no-opami, więc bezpiecznie wołać je
        # zawsze, tak samo jak update_gtfs powyżej.
        update_pkp.refresh_on_start()
        update_pkp.start_daily_scheduler()
        # Rozkład dnia i dane na żywo gotowe, zanim ktoś zapyta (patrz
        # warmup.py) - w kontenerze to samo robi gunicorn.conf.py.
        warmup.start()

    # Domyślnie 5001, bo 5000 na macOS zajmuje AirPlay Receiver.
    app.run(debug=True, port=int(os.environ.get("PORT", 5001)))
