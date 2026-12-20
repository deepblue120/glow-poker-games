"""Poker Home Games – Ergebnisse von Pokerabenden in Home Assistant."""

from __future__ import annotations

import logging

import voluptuous as vol

from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import (
    Event,
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.util import dt as dt_util
from homeassistant.helpers.typing import ConfigType

from .const import (
    BILD_DATEI,
    BILD_ORDNER,
    BILD_STANDARD,
    BILD_URL,
    CONF_BILD,
    TEILEN_URL,
    EVENT_SPIELTAG_GEAENDERT,
    EVENT_SPIELTAG_GESPEICHERT,
    SERVICE_BILD_ERSTELLEN,
    SERVICE_BILD_SENDEN,
    CONF_IMPORT_PFAD,
    CONF_SPIELER,
    DOMAIN,
    SERVICE_LETZTEN_LOESCHEN,
    SERVICE_SESSION_BEARBEITEN,
    SERVICE_SESSION_EINTRAGEN,
    SERVICE_SESSION_LOESCHEN,
    SERVICE_SESSIONS_ABRUFEN,
    SERVICE_SESSIONS_IMPORTIEREN,
    SERVICE_ZEITEN_SETZEN,
    SIGNAL_UPDATE,
    SESSION_ARTEN,
    SPIELARTEN,
    SERVICE_SPIELTAG_BEARBEITEN,
    SERVICE_SPIELTAG_EINTRAGEN,
    SERVICE_SPIELTAG_LOESCHEN,
    SERVICE_SPIELTAGE_ABRUFEN,
)
from .data import PokerData, fmt_eur

KARTE_URL = "/poker_home_games/mg-poker-dashboard.js"
KARTE_DATEI = Path(__file__).parent / "www" / "mg-poker-dashboard.js"
KARTE_VERSION = "1.18.0"

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type PokerConfigEntry = ConfigEntry[PokerData]

SPIELTAG_SCHEMA = vol.Schema(
    {
        vol.Required("datum"): cv.date,
        vol.Optional("beginn"): cv.time,
        vol.Optional("ende"): cv.time,
        vol.Optional("bezeichnung", default=""): cv.string,
        vol.Optional("ort", default=""): cv.string,
        vol.Optional("blinds", default=""): cv.string,
        vol.Optional("ende_datum"): cv.date,
        vol.Optional("tage"): vol.All(cv.ensure_list, [vol.Schema({
            vol.Required("datum"): cv.date,
            vol.Optional("beginn"): vol.Any(None, cv.time),
            vol.Optional("ende"): vol.Any(None, cv.time),
            vol.Required("ergebnisse"): vol.All(cv.ensure_list, [vol.Schema({
                vol.Required("spieler"): cv.string,
                vol.Required("einsatz"): vol.All(vol.Coerce(float), vol.Range(min=0.01)),
                vol.Required("gewinn"): vol.Coerce(float),
            })]),
        })]),
        vol.Optional("ergebnisse"): vol.All(
            cv.ensure_list,
            [
                vol.Schema(
                    {
                        vol.Required("spieler"): cv.string,
                        vol.Required("einsatz"): vol.All(
                            vol.Coerce(float), vol.Range(min=0.01)
                        ),
                        vol.Required("gewinn"): vol.Coerce(float),
                    }
                )
            ],
        ),
        vol.Optional("summe_ignorieren", default=False): cv.boolean,
    }
)
BEARBEITEN_SCHEMA = SPIELTAG_SCHEMA.extend({vol.Required("id"): cv.string})
LOESCHEN_SCHEMA = vol.Schema({vol.Required("id"): cv.string})

SESSION_SCHEMA = vol.Schema(
    {
        vol.Required("datum"): cv.date,
        vol.Optional("ende_datum"): cv.date,
        vol.Optional("beginn"): cv.time,
        vol.Optional("ende"): cv.time,
        vol.Optional("art", default="casino"): vol.In(SESSION_ARTEN),
        vol.Optional("spielart", default="cash"): vol.In(SPIELARTEN),
        vol.Optional("blinds", default=""): cv.string,
        vol.Optional("ort", default=""): cv.string,
        vol.Required("einsatz"): vol.All(vol.Coerce(float), vol.Range(min=0)),
        vol.Required("gewinn"): vol.Coerce(float),
        vol.Optional("notiz", default=""): cv.string,
    }
)
SESSION_BEARBEITEN_SCHEMA = SESSION_SCHEMA.extend({vol.Required("id"): cv.string})


def _pruefe_session(daten: dict) -> None:
    if daten.get("ende_datum") and daten["ende_datum"] < daten["datum"]:
        raise ServiceValidationError("Das Enddatum liegt vor dem Startdatum")
    if daten["gewinn"] < -daten["einsatz"]:
        raise ServiceValidationError("Verlust größer als Einsatz")


def _pruefe_liste(
    data: PokerData, liste: list[dict], tag: str = ""
) -> list[tuple[str, float, float]]:
    vor = f"{tag}: " if tag else ""
    ergebnisse: list[tuple[str, float, float]] = []
    for erg in liste:
        pid = data.spieler_id(erg["spieler"])
        if pid is None:
            raise ServiceValidationError(f"{vor}Unbekannter Spieler: {erg['spieler']}")
        if any(pid == e[0] for e in ergebnisse):
            raise ServiceValidationError(f"{vor}Spieler doppelt: {erg['spieler']}")
        if erg["gewinn"] < -erg["einsatz"]:
            raise ServiceValidationError(f"{vor}{erg['spieler']}: Verlust größer als Einsatz")
        ergebnisse.append((pid, erg["einsatz"], erg["gewinn"]))
    return ergebnisse


def _pruefe_spieltag(data: PokerData, call_data: dict) -> tuple[list, list | None]:
    """Gesamt- oder Tagesergebnisse prüfen; liefert (ergebnisse, tage)."""
    datum, ende_datum = call_data["datum"], call_data.get("ende_datum")
    if ende_datum and ende_datum < datum:
        raise ServiceValidationError("Das Enddatum liegt vor dem Startdatum")
    tage = None
    if call_data.get("tage"):
        tage = []
        gesehen = set()
        for t in call_data["tage"]:
            if t["datum"] < datum or (ende_datum and t["datum"] > ende_datum):
                raise ServiceValidationError(f"{t['datum']}: liegt außerhalb des Zeitraums")
            if t["datum"] in gesehen:
                raise ServiceValidationError(f"{t['datum']}: Tag doppelt")
            gesehen.add(t["datum"])
            if not t["ergebnisse"]:
                continue
            tage.append({"datum": t["datum"], "beginn": t.get("beginn"), "ende": t.get("ende"),
                         "ergebnisse": _pruefe_liste(data, t["ergebnisse"], t["datum"].strftime("%d.%m."))})
        if not tage:
            raise ServiceValidationError("Kein Tag enthält Ergebnisse")
        summen: dict[str, float] = {}
        for t in tage:
            for pid, _e, g in t["ergebnisse"]:
                summen[pid] = summen.get(pid, 0.0) + g
        summe = round(sum(summen.values()), 2)
        ergebnisse: list = []
    elif call_data.get("ergebnisse"):
        ergebnisse = _pruefe_liste(data, call_data["ergebnisse"])
        summe = round(sum(e[2] for e in ergebnisse), 2)
    else:
        raise ServiceValidationError("Bitte ergebnisse oder tage angeben")
    if abs(summe) > 0.009 and not call_data["summe_ignorieren"]:
        raise ServiceValidationError(
            f"Die Gewinne ergeben {fmt_eur(summe)} € statt 0 € "
            "(mit summe_ignorieren: true trotzdem speichern)"
        )
    return ergebnisse, tage


def _pruefe_ergebnisse(
    data: PokerData, call_data: dict
) -> list[tuple[str, float, float]]:
    """Ergebnisse aus einem Aktionsaufruf prüfen und in IDs übersetzen."""
    ergebnisse: list[tuple[str, float, float]] = []
    for erg in call_data["ergebnisse"]:
        pid = data.spieler_id(erg["spieler"])
        if pid is None:
            raise ServiceValidationError(f"Unbekannter Spieler: {erg['spieler']}")
        if any(pid == e[0] for e in ergebnisse):
            raise ServiceValidationError(f"Spieler doppelt: {erg['spieler']}")
        if erg["gewinn"] < -erg["einsatz"]:
            raise ServiceValidationError(f"{erg['spieler']}: Verlust größer als Einsatz")
        ergebnisse.append((pid, erg["einsatz"], erg["gewinn"]))
    summe = round(sum(e[2] for e in ergebnisse), 2)
    if abs(summe) > 0.009 and not call_data["summe_ignorieren"]:
        raise ServiceValidationError(
            f"Die Gewinne ergeben {fmt_eur(summe)} € statt 0 € "
            "(mit summe_ignorieren: true trotzdem speichern)"
        )
    return ergebnisse


def _poker_data(hass: HomeAssistant) -> PokerData:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data
    raise ServiceValidationError("Poker Home Games ist nicht eingerichtet")


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Karte bereitstellen und Aktionen registrieren."""
    # Dashboard-Karte mitliefern: kein manueller Ressourcen-Eintrag nötig
    if getattr(hass, "http", None) is not None:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(KARTE_URL, str(KARTE_DATEI), True)]
        )
        add_extra_js_url(hass, f"{KARTE_URL}?v={KARTE_VERSION}")
        # Ergebnisbild: eigener Ordner unter /config, ohne Anmeldung abrufbar
        ordner = hass.config.path(BILD_ORDNER)
        await hass.async_add_executor_job(lambda: Path(ordner).mkdir(exist_ok=True))
        await hass.http.async_register_static_paths(
            [
                StaticPathConfig(BILD_URL, ordner, False),
                StaticPathConfig(TEILEN_URL, str(Path(__file__).parent / "www" / "teilen.html"), False),
            ]
        )

    async def spieltag_eintragen(call: ServiceCall) -> ServiceResponse:
        data = _poker_data(hass)
        ergebnisse, tage = _pruefe_spieltag(data, call.data)
        info = await data.async_spieltag_speichern(
            call.data["datum"], call.data.get("beginn"), call.data.get("ende"),
            call.data["bezeichnung"], ergebnisse, call.data["ort"],
            call.data["blinds"], call.data.get("ende_datum"), tage,
        )
        return info if call.return_response else None

    async def spieltag_bearbeiten(call: ServiceCall) -> ServiceResponse:
        data = _poker_data(hass)
        ergebnisse, tage = _pruefe_spieltag(data, call.data)
        try:
            info = await data.async_spieltag_aendern(
                call.data["id"], call.data["datum"], call.data.get("beginn"),
                call.data.get("ende"), call.data["bezeichnung"], ergebnisse,
                call.data["ort"], call.data["blinds"], call.data.get("ende_datum"), tage,
            )
        except KeyError as err:
            raise ServiceValidationError("Spieltag nicht gefunden") from err
        return info if call.return_response else None

    async def spieltag_loeschen(call: ServiceCall) -> ServiceResponse:
        try:
            info = await _poker_data(hass).async_spieltag_loeschen(call.data["id"])
        except KeyError as err:
            raise ServiceValidationError("Spieltag nicht gefunden") from err
        return info if call.return_response else None

    async def session_eintragen(call: ServiceCall) -> ServiceResponse:
        _pruefe_session(call.data)
        info = await _poker_data(hass).async_session_speichern(dict(call.data))
        return info if call.return_response else None

    async def session_bearbeiten(call: ServiceCall) -> ServiceResponse:
        _pruefe_session(call.data)
        try:
            info = await _poker_data(hass).async_session_aendern(
                call.data["id"], dict(call.data)
            )
        except KeyError as err:
            raise ServiceValidationError("Session nicht gefunden") from err
        return info if call.return_response else None

    async def session_loeschen(call: ServiceCall) -> ServiceResponse:
        try:
            info = await _poker_data(hass).async_session_loeschen(call.data["id"])
        except KeyError as err:
            raise ServiceValidationError("Session nicht gefunden") from err
        return info if call.return_response else None

    async def zeiten_setzen(call: ServiceCall) -> ServiceResponse:
        data = _poker_data(hass)
        try:
            n = await data.async_zeiten_setzen(
                [(z["id"], z.get("beginn"), z.get("ende")) for z in call.data["zeiten"]]
            )
        except KeyError as err:
            raise ServiceValidationError(f"Spieltag nicht gefunden: {err}") from err
        return {"geaendert": n} if call.return_response else None

    async def bild_erstellen(call: ServiceCall) -> ServiceResponse:
        data = _poker_data(hass)
        if not await data.async_bild_erstellen():
            raise ServiceValidationError("Noch kein Spieltag gespeichert")
        async_dispatcher_send(hass, SIGNAL_UPDATE)
        info = {
            "url": _bild_url(hass, data, absolut=False),
            "pfad": data.bild_pfad,
            "spiele_pfad": data.spiele_pfad,
        }
        return info if call.return_response else None

    async def bild_senden(call: ServiceCall) -> ServiceResponse:
        data = _poker_data(hass)
        if not await data.async_bild_erstellen():
            raise ServiceValidationError("Noch kein Spieltag gespeichert")
        ziele = call.data.get("ziele") or _bild_optionen(hass)["ziele"]
        if not ziele:
            raise ServiceValidationError(
                "Kein Empfänger: unter Konfigurieren → Ergebnisbild ein Handy auswählen"
            )
        await _bild_verschicken(hass, data, ziele)
        return {"gesendet_an": ziele} if call.return_response else None

    async def sessions_importieren(call: ServiceCall) -> ServiceResponse:
        try:
            res = await _poker_data(hass).async_sessions_importieren(call.data["text"])
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        return res if call.return_response else None

    async def sessions_abrufen(call: ServiceCall) -> ServiceResponse:
        data = _poker_data(hass)
        return {"sessions": [data.session_info(x) for x in data.sessions_sortiert()]}

    for name, handler, schema, antwort in (
        (SERVICE_SESSION_EINTRAGEN, session_eintragen, SESSION_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_SESSION_BEARBEITEN, session_bearbeiten, SESSION_BEARBEITEN_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_SESSION_LOESCHEN, session_loeschen, LOESCHEN_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_SESSIONS_ABRUFEN, sessions_abrufen, None, SupportsResponse.ONLY),
        (SERVICE_ZEITEN_SETZEN, zeiten_setzen,
         vol.Schema({vol.Required("zeiten"): vol.All(cv.ensure_list, [vol.Schema({
             vol.Required("id"): cv.string,
             vol.Optional("beginn"): vol.Any(None, cv.time),
             vol.Optional("ende"): vol.Any(None, cv.time),
         })])}), SupportsResponse.OPTIONAL),
        (SERVICE_BILD_ERSTELLEN, bild_erstellen, None, SupportsResponse.OPTIONAL),
        (SERVICE_BILD_SENDEN, bild_senden,
         vol.Schema({vol.Optional("ziele"): vol.All(cv.ensure_list, [cv.string])}),
         SupportsResponse.OPTIONAL),
        (SERVICE_SESSIONS_IMPORTIEREN, sessions_importieren,
         vol.Schema({vol.Required("text"): cv.string}), SupportsResponse.OPTIONAL),
    ):
        hass.services.async_register(
            DOMAIN, name, handler, schema=schema, supports_response=antwort
        )

    async def letzten_loeschen(call: ServiceCall) -> ServiceResponse:
        info = await _poker_data(hass).async_letzten_loeschen()
        if info is None:
            raise ServiceValidationError("Es sind keine Spieltage gespeichert")
        return info if call.return_response else None

    async def spieltage_abrufen(call: ServiceCall) -> ServiceResponse:
        data = _poker_data(hass)
        return {"spieltage": [data.spieltag_info(t) for t in data.sortiert()]}

    hass.services.async_register(
        DOMAIN,
        SERVICE_SPIELTAGE_ABRUFEN,
        spieltage_abrufen,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SPIELTAG_EINTRAGEN,
        spieltag_eintragen,
        schema=SPIELTAG_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SPIELTAG_BEARBEITEN,
        spieltag_bearbeiten,
        schema=BEARBEITEN_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SPIELTAG_LOESCHEN,
        spieltag_loeschen,
        schema=LOESCHEN_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LETZTEN_LOESCHEN,
        letzten_loeschen,
        supports_response=SupportsResponse.OPTIONAL,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: PokerConfigEntry) -> bool:
    data = PokerData(hass, entry.entry_id)
    await data.async_load()

    # Beim allerersten Start: Historie importieren bzw. Spieler anlegen
    if not data.spieler and not data.spieltage:
        if pfad := entry.data.get(CONF_IMPORT_PFAD):
            try:
                tage = await hass.async_add_executor_job(PokerData.lese_csv, pfad)
            except (OSError, ValueError) as err:
                _LOGGER.error("Import aus %s fehlgeschlagen: %s", pfad, err)
            else:
                data.uebernehme_import(tage)
                _LOGGER.info("%s Spieltage aus %s importiert", len(tage), pfad)
        for name in entry.data.get(CONF_SPIELER, []):
            try:
                data.spieler_hinzufuegen(name)
            except ValueError:
                pass
        await data.async_save()

    data.bild_titel = _bild_optionen(hass, entry)["titel"] or "Pokerrunde"
    entry.runtime_data = data
    await data.async_bild_erstellen()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def optionen_geaendert(hass_: HomeAssistant, _entry: ConfigEntry) -> None:
        # Bildtitel übernehmen, Bild neu zeichnen und Sensoren neu schreiben
        neu = _bild_optionen(hass_, _entry)["titel"] or "Pokerrunde"
        if neu != data.bild_titel:
            data.bild_titel = neu
            await data.async_bild_erstellen()
        async_dispatcher_send(hass_, SIGNAL_UPDATE)

    entry.async_on_unload(entry.add_update_listener(optionen_geaendert))

    async def nach_spieltag(event: Event) -> None:
        opt = _bild_optionen(hass, entry)
        if not opt["ziele"]:
            return
        if event.event_type == EVENT_SPIELTAG_GEAENDERT and not opt["nach_aenderung"]:
            return
        # nur verschicken, wenn es (nach dem Datum) der neueste Spieltag ist
        letzter = data.letzter_spieltag()
        if letzter is None or letzter["id"] != event.data.get("id"):
            return
        await _bild_verschicken(hass, data, opt["ziele"])

    for typ in (EVENT_SPIELTAG_GESPEICHERT, EVENT_SPIELTAG_GEAENDERT):
        entry.async_on_unload(hass.bus.async_listen(typ, nach_spieltag))
    return True


def _bild_optionen(hass: HomeAssistant, entry: ConfigEntry | None = None) -> dict:
    if entry is None:
        entries = hass.config_entries.async_entries(DOMAIN)
        entry = entries[0] if entries else None
    opt = entry.options.get(CONF_BILD, {}) if entry else {}
    return {**BILD_STANDARD, **opt}


def _bild_url(hass: HomeAssistant, data: PokerData, absolut: bool, seite: bool = False) -> str:
    stand = (data.bild_stand or "").replace(":", "").replace("-", "")[:15]
    pfad = f"{TEILEN_URL}?v={stand}" if seite else f"{BILD_URL}/{BILD_DATEI}?v={stand}"
    if not absolut:
        return pfad
    try:
        return get_url(hass, prefer_external=True) + pfad
    except NoURLAvailableError:
        return pfad


async def _bild_verschicken(hass: HomeAssistant, data: PokerData, ziele: list[str]) -> None:
    """Ergebnisbild als Benachrichtigung der Companion-App verschicken (iOS und Android)."""
    letzter = data.letzter_spieltag()
    if letzter is None:
        return
    info = data.spieltag_info(letzter)
    sieger = info["ergebnisse"][0] if info["ergebnisse"] else None
    datum = dt_util.parse_date(info["datum"])
    text = f"Spieltag vom {datum.strftime('%d.%m.%Y')}" if datum else "Neuer Spieltag"
    if sieger and sieger["gewinn"] > 0:
        text += f" · Sieger: {sieger['name']} {fmt_eur(sieger['gewinn'])} €"
    text += ". Antippen und „Bild teilen“ wählen."
    url = _bild_url(hass, data, absolut=True)
    seite = _bild_url(hass, data, absolut=True, seite=True)
    nutzdaten = {
        "title": f"{data.bild_titel}: neues Ergebnis",
        "message": text,
        "data": {
            # Android
            "image": url,
            "clickAction": seite,
            # iOS
            "attachment": {"url": url, "content-type": "png", "hide-thumbnail": False},
            "url": seite,
            "group": "poker_home_games",
            "tag": "poker_ergebnis",
        },
    }
    for ziel in ziele:
        dienst = ziel.split(".", 1)[-1]
        if not hass.services.has_service("notify", dienst):
            _LOGGER.warning("Benachrichtigungsdienst notify.%s gibt es nicht", dienst)
            continue
        try:
            await hass.services.async_call("notify", dienst, nutzdaten, blocking=True)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Ergebnisbild an notify.%s fehlgeschlagen", dienst)


async def async_unload_entry(hass: HomeAssistant, entry: PokerConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
