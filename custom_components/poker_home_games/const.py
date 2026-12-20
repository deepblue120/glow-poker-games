"""Konstanten für Poker Home Games."""

DOMAIN = "poker_home_games"
STORAGE_VERSION = 1

SIGNAL_UPDATE = f"{DOMAIN}_update"
EVENT_SPIELTAG_GESPEICHERT = f"{DOMAIN}_spieltag_gespeichert"
EVENT_SPIELTAG_GEAENDERT = f"{DOMAIN}_spieltag_geaendert"

CSV_EXPORT = "poker_spieltage.csv"
CSV_EXPORT_SESSIONS = "poker_eigene_sessions.csv"

SESSION_ARTEN = ["casino", "home_game", "online", "sonstiges"]
SPIELARTEN = ["cash", "turnier"]

CONF_IMPORT_PFAD = "import_pfad"
CONF_SPIELER = "spieler"
CONF_TERMINE = "termine"
CONF_BILD = "ergebnisbild"

BILD_ORDNER = "poker_home_games"        # unter /config
BILD_DATEI = "ergebnis.png"
SPIELE_DATEI = "spiele.png"
BILD_URL = "/poker_home_games/bild"     # ohne Anmeldung erreichbar (wie /local)
TEILEN_URL = "/poker_home_games/teilen"  # kleine Seite mit „Bild teilen“-Knopf
BILD_STANDARD = {"titel": "Pokerrunde", "ziele": [], "nach_aenderung": False}

TERMINE_STANDARD = {
    "aktiv": True,
    "kalender": [],
    "titel_runde": "Pokern",
    "titel_home": "Pokern UT",
    "anzahl": 3,
    "tage": 120,
}

SERVICE_SPIELTAG_EINTRAGEN = "spieltag_eintragen"
SERVICE_LETZTEN_LOESCHEN = "letzten_spieltag_loeschen"
SERVICE_SPIELTAGE_ABRUFEN = "spieltage_abrufen"
SERVICE_SPIELTAG_BEARBEITEN = "spieltag_bearbeiten"
SERVICE_SPIELTAG_LOESCHEN = "spieltag_loeschen"
SERVICE_SESSION_EINTRAGEN = "session_eintragen"
SERVICE_SESSION_BEARBEITEN = "session_bearbeiten"
SERVICE_SESSION_LOESCHEN = "session_loeschen"
SERVICE_SESSIONS_ABRUFEN = "sessions_abrufen"
SERVICE_SESSIONS_IMPORTIEREN = "sessions_importieren"
SERVICE_ZEITEN_SETZEN = "zeiten_setzen"
SERVICE_BILD_ERSTELLEN = "ergebnisbild_erstellen"
SERVICE_BILD_SENDEN = "ergebnisbild_senden"
