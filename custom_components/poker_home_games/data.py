"""Datenhaltung und Statistik für Poker Home Games."""

from __future__ import annotations

import copy
import csv
import logging
from datetime import date, datetime, time, timedelta
from typing import Any
import uuid

from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util, slugify

from .bild import erzeuge_bild, erzeuge_spiele_bild
from .const import (
    BILD_DATEI,
    BILD_ORDNER,
    CSV_EXPORT,
    SPIELE_DATEI,
    CSV_EXPORT_SESSIONS,
    DOMAIN,
    EVENT_SPIELTAG_GEAENDERT,
    EVENT_SPIELTAG_GESPEICHERT,
    SIGNAL_UPDATE,
    STORAGE_VERSION,
)


def _r(wert: float) -> float:
    return round(wert + 0.0, 2)


def fmt_eur(wert: float) -> str:
    """Betrag im deutschen Format, z. B. +12,50."""
    text = f"{abs(wert):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("+" if wert > 0 else "−" if wert < 0 else "") + text


def dauer_stunden(spieltag: dict[str, Any]) -> float | None:
    """Spieldauer in Stunden.

    Mit Tagesergebnissen: Summe der Tageszeiten. Mit Enddatum: echte Zeitspanne
    (nur bis 36 h, sonst unbestimmt). Ohne Enddatum: Ende vor Beginn = Folgetag.
    """
    tage = spieltag.get("tage") or []
    if tage:
        werte = [w for w in (dauer_stunden(t) for t in tage) if w]
        return round(sum(werte), 2) if werte else None
    beginn, ende = spieltag.get("beginn"), spieltag.get("ende")
    if not beginn or not ende:
        return None
    start_tag = date.fromisoformat(spieltag["datum"]) if spieltag.get("datum") else date.min
    b = datetime.combine(start_tag, time.fromisoformat(beginn))
    if spieltag.get("ende_datum") and spieltag.get("datum"):
        e = datetime.combine(date.fromisoformat(spieltag["ende_datum"]), time.fromisoformat(ende))
        stunden = (e - b).total_seconds() / 3600
        return round(stunden, 2) if 0 < stunden <= 36 else None
    e = datetime.combine(start_tag, time.fromisoformat(ende))
    if e <= b:
        e += timedelta(days=1)
    return round((e - b).total_seconds() / 3600, 2)


_LOGGER = logging.getLogger(__name__)


class PokerData:
    """Spieler und Spieltage, gespeichert in .storage."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}"
        )
        self.spieler: dict[str, dict[str, Any]] = {}
        self.spieltage: list[dict[str, Any]] = []
        self.sessions: list[dict[str, Any]] = []
        self._statistik: dict[str, Any] | None = None
        self._stand: str = dt_util.utcnow().isoformat()
        self.bild_titel: str = "Pokerrunde"
        self.bild_stand: str | None = None

    # ------------------------------------------------------------ Ergebnisbild
    @property
    def bild_pfad(self) -> str:
        return self.hass.config.path(BILD_ORDNER, BILD_DATEI)

    @property
    def spiele_pfad(self) -> str:
        return self.hass.config.path(BILD_ORDNER, SPIELE_DATEI)

    def _bilder_zeichnen(self, stat: dict[str, Any], tage: list[dict[str, Any]]) -> bool:
        ok = erzeuge_bild(stat, self.bild_titel, self.bild_pfad)
        if ok:
            erzeuge_spiele_bild(tage, self.bild_titel, self.spiele_pfad)
        return ok

    async def async_bild_erstellen(self) -> bool:
        """Ergebnisbild und Gesamtübersicht neu zeichnen (im Hintergrund-Thread)."""
        stat = copy.deepcopy(self.statistik())
        tage = [self.spieltag_info(t) for t in self.sortiert()]
        try:
            ok = await self.hass.async_add_executor_job(self._bilder_zeichnen, stat, tage)
        except Exception:  # noqa: BLE001 – ein Bildfehler darf das Speichern nie verhindern
            _LOGGER.exception("Ergebnisbild konnte nicht erstellt werden")
            return False
        if ok:
            self.bild_stand = dt_util.utcnow().isoformat()
        return ok

    # ------------------------------------------------------------ Speicher
    async def async_load(self) -> None:
        daten = await self._store.async_load() or {}
        self.spieler = daten.get("spieler", {})
        self.spieltage = daten.get("spieltage", [])
        self.sessions = daten.get("sessions", [])
        self._statistik = None

    async def async_save(self) -> None:
        self._statistik = None
        self._stand = dt_util.utcnow().isoformat()
        await self._store.async_save(
            {"spieler": self.spieler, "spieltage": self.spieltage,
             "sessions": self.sessions}
        )
        snapshot = (copy.deepcopy(self.spieler), self.sortiert(), self.sessions_sortiert())
        await self.hass.async_add_executor_job(self._schreibe_csv, *snapshot)
        await self.async_bild_erstellen()
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    def _schreibe_csv(self, spieler: dict, spieltage: list, sessions: list) -> None:
        """Excel-taugliche Kopie aller Spieltage und Sessions (Semikolon, Dezimalkomma)."""

        def zahl(wert: float | None) -> str:
            return "" if wert is None else f"{wert:.2f}".replace(".", ",")

        with open(
            self.hass.config.path(CSV_EXPORT), "w", encoding="utf-8-sig", newline=""
        ) as datei:
            writer = csv.writer(datei, delimiter=";")
            writer.writerow(
                ["Datum", "Beginn", "Ende", "Dauer (h)", "Bezeichnung", "Ort", "Blinds",
                 "Spieler", "Einsatz", "Endstand", "Gewinn"]
            )
            for tag in spieltage:
                dauer = dauer_stunden(tag)
                for erg in tag["ergebnisse"]:
                    name = spieler.get(erg["spieler"], {}).get("name", erg["spieler"])
                    writer.writerow(
                        [
                            tag["datum"], tag.get("beginn") or "", tag.get("ende") or "",
                            zahl(dauer), tag.get("bezeichnung") or "",
                            tag.get("ort") or "", tag.get("blinds") or "", name,
                            zahl(erg["einsatz"]), zahl(erg["einsatz"] + erg["gewinn"]),
                            zahl(erg["gewinn"]),
                        ]
                    )
        with open(
            self.hass.config.path(CSV_EXPORT_SESSIONS), "w", encoding="utf-8-sig", newline=""
        ) as datei:
            writer = csv.writer(datei, delimiter=";")
            writer.writerow(
                ["Datum", "Beginn", "Ende", "Dauer (h)", "Art", "Spielart", "Blinds",
                 "Ort", "Einsatz", "Endstand", "Gewinn", "Notiz"]
            )
            for s in sessions:
                writer.writerow(
                    [
                        s["datum"], s.get("beginn") or "", s.get("ende") or "",
                        zahl(dauer_stunden(s)), s["art"], s["spielart"], s["blinds"],
                        s["ort"], zahl(s["einsatz"]), zahl(s["einsatz"] + s["gewinn"]),
                        zahl(s["gewinn"]), s["notiz"],
                    ]
                )

    # ------------------------------------------------------------ Spieler
    def spieler_id(self, name_oder_id: str) -> str | None:
        """Spieler über ID oder Namen (ohne Groß-/Kleinschreibung) finden."""
        if name_oder_id in self.spieler:
            return name_oder_id
        gesucht = name_oder_id.strip().casefold()
        for pid, sp in self.spieler.items():
            if sp["name"].casefold() == gesucht:
                return pid
        slug = slugify(name_oder_id)
        return slug if slug in self.spieler else None

    def spieler_hinzufuegen(self, name: str) -> str:
        name = name.strip()
        if not name:
            raise ValueError("name_leer")
        if self.spieler_id(name):
            raise ValueError("name_vorhanden")
        pid = slugify(name)
        self.spieler[pid] = {"name": name, "aktiv": True}
        return pid

    def aktive_spieler(self) -> dict[str, str]:
        return {
            pid: sp["name"]
            for pid, sp in sorted(self.spieler.items(), key=lambda x: x[1]["name"])
            if sp.get("aktiv", True)
        }

    # ------------------------------------------------------------ Spieltage
    def sortiert(self) -> list[dict[str, Any]]:
        return sorted(
            copy.deepcopy(self.spieltage),
            key=lambda t: (t["datum"], t.get("beginn") or ""),
        )

    async def async_spieltag_speichern(
        self,
        datum: date,
        beginn: time | None,
        ende: time | None,
        bezeichnung: str,
        ergebnisse: list[tuple[str, float, float]],
        ort: str = "",
        blinds: str = "",
        ende_datum: date | None = None,
        tage: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Spieltag anlegen, speichern und Event auslösen."""
        spieltag = {"id": uuid.uuid4().hex}
        spieltag.update(
            self._felder(datum, beginn, ende, bezeichnung, ort, ergebnisse, blinds,
                         ende_datum, tage)
        )
        self.spieltage.append(spieltag)
        await self.async_save()
        info = self.spieltag_info(spieltag)
        self.hass.bus.async_fire(EVENT_SPIELTAG_GESPEICHERT, info)
        return info

    @staticmethod
    def _felder(
        datum: date,
        beginn: time | None,
        ende: time | None,
        bezeichnung: str,
        ort: str,
        ergebnisse: list[tuple[str, float, float]],
        blinds: str = "",
        ende_datum: date | None = None,
        tage: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        def zeit(t: time | None) -> str | None:
            return t.strftime("%H:%M") if t else None

        def liste(erg: list[tuple[str, float, float]]) -> list[dict[str, Any]]:
            return [
                {"spieler": pid, "einsatz": _r(einsatz), "gewinn": _r(gewinn)}
                for pid, einsatz, gewinn in erg
            ]

        tage_daten = [
            {"datum": t["datum"].isoformat(), "beginn": zeit(t.get("beginn")),
             "ende": zeit(t.get("ende")), "ergebnisse": liste(t["ergebnisse"])}
            for t in sorted(tage or [], key=lambda t: t["datum"])
        ]
        if tage_daten:
            # Gesamtergebnis aus den Tagen zusammenrechnen
            summen: dict[str, list[float]] = {}
            for t in tage_daten:
                for e in t["ergebnisse"]:
                    s = summen.setdefault(e["spieler"], [0.0, 0.0])
                    s[0] += e["einsatz"]
                    s[1] += e["gewinn"]
            ergebnisse = [(pid, s[0], s[1]) for pid, s in summen.items()]
            if ende_datum is None:
                ende_datum = date.fromisoformat(tage_daten[-1]["datum"])
        if ende_datum is not None and ende_datum <= datum:
            ende_datum = None
        return {
            "blinds": (blinds or "").strip(),
            "datum": datum.isoformat(),
            "ende_datum": ende_datum.isoformat() if ende_datum else None,
            "beginn": zeit(beginn),
            "ende": zeit(ende),
            "bezeichnung": (bezeichnung or "").strip(),
            "ort": (ort or "").strip(),
            "ergebnisse": liste(ergebnisse),
            "tage": tage_daten,
        }

    def _finde(self, spieltag_id: str) -> dict[str, Any]:
        for tag in self.spieltage:
            if tag["id"] == spieltag_id:
                return tag
        raise KeyError(spieltag_id)

    async def async_spieltag_aendern(
        self,
        spieltag_id: str,
        datum: date,
        beginn: time | None,
        ende: time | None,
        bezeichnung: str,
        ergebnisse: list[tuple[str, float, float]],
        ort: str = "",
        blinds: str = "",
        ende_datum: date | None = None,
        tage: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Vorhandenen Spieltag komplett ersetzen (ID bleibt)."""
        tag = self._finde(spieltag_id)
        tag.update(
            self._felder(datum, beginn, ende, bezeichnung, ort, ergebnisse, blinds,
                         ende_datum, tage)
        )
        await self.async_save()
        info = self.spieltag_info(tag)
        self.hass.bus.async_fire(EVENT_SPIELTAG_GEAENDERT, info)
        return info

    async def async_zeiten_setzen(
        self, zeiten: list[tuple[str, time | None, time | None]]
    ) -> int:
        """Beginn/Ende für mehrere Spieltage auf einmal setzen (ein Speichervorgang)."""
        geaendert = 0
        for spieltag_id, beginn, ende in zeiten:
            tag = self._finde(spieltag_id)
            tag["beginn"] = beginn.strftime("%H:%M") if beginn else None
            tag["ende"] = ende.strftime("%H:%M") if ende else None
            geaendert += 1
        if geaendert:
            await self.async_save()
        return geaendert

    async def async_spieltag_loeschen(self, spieltag_id: str) -> dict[str, Any]:
        tag = self._finde(spieltag_id)
        info = self.spieltag_info(tag)
        self.spieltage = [t for t in self.spieltage if t["id"] != spieltag_id]
        await self.async_save()
        return info

    def letzter_spieltag(self) -> dict[str, Any] | None:
        tage = self.sortiert()
        return tage[-1] if tage else None

    async def async_letzten_loeschen(self) -> dict[str, Any] | None:
        letzter = self.letzter_spieltag()
        if letzter is None:
            return None
        self.spieltage = [t for t in self.spieltage if t["id"] != letzter["id"]]
        await self.async_save()
        return self.spieltag_info(letzter)

    def _erg_info(self, liste: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(
            (
                {
                    "spieler": e["spieler"],
                    "name": self.spieler.get(e["spieler"], {}).get("name", e["spieler"]),
                    "einsatz": e["einsatz"],
                    "endstand": _r(e["einsatz"] + e["gewinn"]),
                    "gewinn": e["gewinn"],
                }
                for e in liste
            ),
            key=lambda e: -e["gewinn"],
        )

    def spieltag_info(self, tag: dict[str, Any]) -> dict[str, Any]:
        ergebnisse = self._erg_info(tag["ergebnisse"])
        return {
            "id": tag["id"],
            "datum": tag["datum"],
            "ende_datum": tag.get("ende_datum"),
            "tage": [
                {"datum": t["datum"], "beginn": t.get("beginn"), "ende": t.get("ende"),
                 "dauer_h": dauer_stunden(t),
                 "topf": _r(sum(e["einsatz"] for e in t["ergebnisse"])),
                 "ergebnisse": self._erg_info(t["ergebnisse"])}
                for t in tag.get("tage") or []
            ],
            "beginn": tag.get("beginn"),
            "ende": tag.get("ende"),
            "dauer_h": dauer_stunden(tag),
            "bezeichnung": tag.get("bezeichnung") or "",
            "ort": tag.get("ort") or "",
            "blinds": tag.get("blinds") or "",
            "topf": _r(sum(e["einsatz"] for e in tag["ergebnisse"])),
            "ergebnisse": ergebnisse,
        }

    # ------------------------------------------------------------ Statistik
    def statistik(self) -> dict[str, Any]:
        if self._statistik is not None:
            return self._statistik

        werte: dict[str, dict[str, Any]] = {
            pid: {
                "id": pid, "name": sp["name"], "aktiv": sp.get("aktiv", True),
                "einsatz": 0.0, "endstand": 0.0, "gewinn": 0.0, "spiele": 0,
                "plus": 0, "minus": 0, "stunden": 0.0, "_gewinn_mit_zeit": 0.0,
                "bester_spieltag": None, "schlechtester_spieltag": None,
                "bester_spieltag_datum": None, "bester_spieltag_ort": "",
                "schlechtester_spieltag_datum": None, "schlechtester_spieltag_ort": "",
            }
            for pid, sp in self.spieler.items()
        }
        stunden_gesamt = 0.0
        groesster_topf: dict[str, Any] | None = None
        laengster: dict[str, Any] | None = None

        def wo(tag: dict[str, Any]) -> str:
            return (tag.get("ort") or tag.get("bezeichnung") or "").strip()

        tage = self.sortiert()
        verlauf: list[dict[str, Any]] = []
        kumuliert: dict[str, float] = {}
        for tag in tage:
            dauer = dauer_stunden(tag)
            if dauer:
                stunden_gesamt += dauer
                if laengster is None or dauer > laengster["wert"]:
                    laengster = {"wert": dauer, "datum": tag["datum"], "ort": wo(tag),
                                 "beginn": tag.get("beginn"), "ende": tag.get("ende")}
            topf = _r(sum(e["einsatz"] for e in tag["ergebnisse"]))
            if groesster_topf is None or topf > groesster_topf["wert"]:
                groesster_topf = {"wert": topf, "datum": tag["datum"], "ort": wo(tag),
                                  "spieler": len(tag["ergebnisse"])}
            for erg in tag["ergebnisse"]:
                w = werte.get(erg["spieler"])
                if w is None:
                    continue
                g = erg["gewinn"]
                w["einsatz"] += erg["einsatz"]
                w["endstand"] += erg["einsatz"] + g
                w["gewinn"] += g
                w["spiele"] += 1
                w["plus"] += g > 0
                w["minus"] += g < 0
                if dauer:
                    w["stunden"] += dauer
                    w["_gewinn_mit_zeit"] += g
                if w["bester_spieltag"] is None or g > w["bester_spieltag"]:
                    w["bester_spieltag"] = g
                    w["bester_spieltag_datum"] = tag["datum"]
                    w["bester_spieltag_ort"] = wo(tag)
                if w["schlechtester_spieltag"] is None or g < w["schlechtester_spieltag"]:
                    w["schlechtester_spieltag"] = g
                    w["schlechtester_spieltag_datum"] = tag["datum"]
                    w["schlechtester_spieltag_ort"] = wo(tag)
                kumuliert[erg["spieler"]] = _r(kumuliert.get(erg["spieler"], 0.0) + g)
            verlauf.append(
                {"datum": tag["datum"], "bezeichnung": tag.get("bezeichnung") or "",
                 "werte": dict(kumuliert)}
            )

        for w in werte.values():
            sp, entschieden = w["spiele"], w["plus"] + w["minus"]
            w["gewinn_avg"] = _r(w["gewinn"] / sp) if sp else 0.0
            w["roi"] = round(w["endstand"] / w["einsatz"] * 100, 1) if w["einsatz"] else 0.0
            w["quote"] = round(w["plus"] / entschieden * 100, 1) if entschieden else 0.0
            w["gewinn_pro_stunde"] = (
                _r(w["_gewinn_mit_zeit"] / w["stunden"]) if w["stunden"] else None
            )
            del w["_gewinn_mit_zeit"]
            for key in ("einsatz", "endstand", "gewinn", "stunden"):
                w[key] = _r(w[key])

        rangliste = sorted(
            (w for w in werte.values() if w["spiele"]), key=lambda w: (-w["gewinn"], w["name"])
        )
        for platz, w in enumerate(rangliste, 1):
            w["platz"] = platz
        self._setze_tendenz(rangliste, tage)

        self._statistik = {
            "spieler": werte,
            "rangliste": rangliste,
            "anzahl_spieltage": len(tage),
            "teilnahmen": sum(w["spiele"] for w in werte.values()),
            "einsatz_gesamt": _r(sum(w["einsatz"] for w in werte.values())),
            "stunden_gesamt": _r(stunden_gesamt),
            "letzter_spieltag": self.spieltag_info(tage[-1]) if tage else None,
            "verlauf": verlauf,
            "orte": self._orte(tage),
            "nach_ort": self._nach_ort(tage),
            "rekorde": {"groesster_topf": groesster_topf, "laengster_abend": laengster},
            "nach_jahr": self._nach_jahr(tage),
            "aktualisiert": self._stand,
            "anzahl_sessions": len(self.sessions),
            "spieler_liste": [
                {"id": pid, "name": sp["name"], "aktiv": sp.get("aktiv", True)}
                for pid, sp in sorted(self.spieler.items(), key=lambda x: x[1]["name"])
            ],
        }
        return self._statistik

    # ------------------------------------------------------------ Eigene Sessions
    def sessions_sortiert(self) -> list[dict[str, Any]]:
        return sorted(
            copy.deepcopy(self.sessions),
            key=lambda s: (s["datum"], s.get("beginn") or ""),
        )

    @staticmethod
    def _session_felder(daten: dict[str, Any]) -> dict[str, Any]:
        beginn, ende = daten.get("beginn"), daten.get("ende")
        ende_datum = daten.get("ende_datum")
        if ende_datum is not None and ende_datum <= daten["datum"]:
            ende_datum = None
        return {
            "datum": daten["datum"].isoformat(),
            "ende_datum": ende_datum.isoformat() if ende_datum else None,
            "beginn": beginn.strftime("%H:%M") if beginn else None,
            "ende": ende.strftime("%H:%M") if ende else None,
            "art": daten.get("art") or "casino",
            "spielart": daten.get("spielart") or "cash",
            "blinds": (daten.get("blinds") or "").strip(),
            "ort": (daten.get("ort") or "").strip(),
            "einsatz": _r(daten["einsatz"]),
            "gewinn": _r(daten["gewinn"]),
            "notiz": (daten.get("notiz") or "").strip(),
        }

    def session_info(self, s: dict[str, Any]) -> dict[str, Any]:
        return {**s, "endstand": _r(s["einsatz"] + s["gewinn"]), "dauer_h": dauer_stunden(s)}

    def _finde_session(self, session_id: str) -> dict[str, Any]:
        for s in self.sessions:
            if s["id"] == session_id:
                return s
        raise KeyError(session_id)

    async def async_session_speichern(self, daten: dict[str, Any]) -> dict[str, Any]:
        session = {"id": uuid.uuid4().hex, **self._session_felder(daten)}
        self.sessions.append(session)
        await self.async_save()
        return self.session_info(session)

    async def async_session_aendern(
        self, session_id: str, daten: dict[str, Any]
    ) -> dict[str, Any]:
        session = self._finde_session(session_id)
        session.update(self._session_felder(daten))
        await self.async_save()
        return self.session_info(session)

    async def async_session_loeschen(self, session_id: str) -> dict[str, Any]:
        session = self._finde_session(session_id)
        self.sessions = [s for s in self.sessions if s["id"] != session_id]
        await self.async_save()
        return self.session_info(session)

    # ------------------------------------------------------------ Import aus Tracking-App
    @staticmethod
    def lese_tracker_export(text: str) -> tuple[list[dict[str, Any]], list[str]]:
        """Export einer Poker-Tracking-App lesen (Tabulator, Semikolon oder Komma).

        Erwartete Spalten: id, starttime, endtime, variant, location, type,
        buyin, cashout, totalprofit (weitere werden ignoriert).
        Einsatz = cashout − totalprofit (enthält damit auch Rebuys).
        """
        zeilen = [z for z in text.replace("\r", "").split("\n") if z.strip()]
        if not zeilen:
            raise ValueError("Kein Text eingefügt")
        kopf = zeilen[0]
        trenner = "\t" if "\t" in kopf else ";" if ";" in kopf else ","
        reader = csv.DictReader(zeilen, delimiter=trenner)
        felder = {f.strip().lower(): f for f in (reader.fieldnames or [])}
        pflicht = {"starttime", "cashout", "totalprofit"}
        if not pflicht <= set(felder):
            raise ValueError("Spalten starttime, cashout und totalprofit nicht gefunden")

        def wert(zeile: dict, name: str) -> str:
            key = felder.get(name)
            return (zeile.get(key) or "").strip() if key else ""

        def zahl(text_: str) -> float:
            t = text_.replace("€", "").replace(" ", "")
            if "," in t:
                t = t.replace(".", "").replace(",", ".")
            return float(t) if t else 0.0

        def zeitpunkt(text_: str) -> datetime | None:
            for fmt in ("%d.%m.%Y %H:%M", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y"):
                try:
                    return datetime.strptime(text_, fmt)
                except ValueError:
                    continue
            return None

        art_map = {"home game": "home_game", "homegame": "home_game", "casino": "casino",
                   "online": "online"}
        ergebnis: list[dict[str, Any]] = []
        fehler: list[str] = []
        for nr, zeile in enumerate(reader, start=2):
            start = zeitpunkt(wert(zeile, "starttime"))
            if start is None:
                fehler.append(f"Zeile {nr}: Startzeit '{wert(zeile, 'starttime')}' nicht lesbar")
                continue
            ende = zeitpunkt(wert(zeile, "endtime"))
            try:
                cashout = zahl(wert(zeile, "cashout"))
                profit = zahl(wert(zeile, "totalprofit"))
            except ValueError:
                fehler.append(f"Zeile {nr}: Beträge nicht lesbar")
                continue
            variante = wert(zeile, "variant").lower()
            spiel = " ".join(x for x in (wert(zeile, "limit"), wert(zeile, "game")) if x)
            ergebnis.append(
                {
                    "extern_id": wert(zeile, "id") or None,
                    "datum": start.date(),
                    "beginn": start.time() if " " in wert(zeile, "starttime") else None,
                    "ende": ende.time() if ende and " " in wert(zeile, "endtime") else None,
                    "art": art_map.get(wert(zeile, "type").lower(), "sonstiges"),
                    "spielart": "turnier" if ("tour" in variante or "turnier" in variante or "sng" in variante) else "cash",
                    "blinds": wert(zeile, "blinds") or wert(zeile, "stakes"),
                    "ort": wert(zeile, "location"),
                    "einsatz": max(0.0, cashout - profit),
                    "gewinn": profit,
                    "notiz": spiel,
                }
            )
        return ergebnis, fehler

    async def async_sessions_importieren(self, text: str) -> dict[str, Any]:
        neue, fehler = self.lese_tracker_export(text)
        vorhanden = {s.get("extern_id") for s in self.sessions if s.get("extern_id")}
        importiert = uebersprungen = 0
        for daten in neue:
            ext = daten.pop("extern_id")
            if ext and ext in vorhanden:
                uebersprungen += 1
                continue
            session = {"id": uuid.uuid4().hex, **self._session_felder(daten)}
            if ext:
                session["extern_id"] = ext
                vorhanden.add(ext)
            self.sessions.append(session)
            importiert += 1
        if importiert:
            await self.async_save()
        return {"importiert": importiert, "uebersprungen": uebersprungen, "fehler": fehler}

    # ------------------------------------------------------------ Tabellen je Zeitraum
    TENDENZ_SPIELE = 3

    def _tabelle_aus(self, tage: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Kompakte Rangliste für eine Auswahl an Spieltagen."""
        werte: dict[str, dict[str, Any]] = {}
        for tag in tage:
            dauer = dauer_stunden(tag)
            for erg in tag["ergebnisse"]:
                pid = erg["spieler"]
                w = werte.setdefault(pid, {
                    "id": pid, "name": self.spieler.get(pid, {}).get("name", pid),
                    "aktiv": self.spieler.get(pid, {}).get("aktiv", True),
                    "einsatz": 0.0, "endstand": 0.0, "gewinn": 0.0, "spiele": 0,
                    "plus": 0, "minus": 0, "stunden": 0.0, "_gz": 0.0,
                })
                g = erg["gewinn"]
                w["einsatz"] += erg["einsatz"]
                w["endstand"] += erg["einsatz"] + g
                w["gewinn"] += g
                w["spiele"] += 1
                w["plus"] += g > 0
                w["minus"] += g < 0
                if dauer:
                    w["stunden"] += dauer
                    w["_gz"] += g
        liste = []
        for w in werte.values():
            sp, ent = w["spiele"], w["plus"] + w["minus"]
            w["gewinn_avg"] = _r(w["gewinn"] / sp) if sp else 0.0
            w["roi"] = round(w["endstand"] / w["einsatz"] * 100, 1) if w["einsatz"] else 0.0
            w["quote"] = round(w["plus"] / ent * 100, 1) if ent else 0.0
            w["gewinn_pro_stunde"] = _r(w["_gz"] / w["stunden"]) if w["stunden"] else None
            del w["_gz"]
            for k in ("einsatz", "endstand", "gewinn", "stunden"):
                w[k] = _r(w[k])
            liste.append(w)
        liste.sort(key=lambda w: (-w["gewinn"], w["name"]))
        for platz, w in enumerate(liste, 1):
            w["platz"] = platz
        return liste

    def _setze_tendenz(
        self, liste: list[dict[str, Any]], tage: list[dict[str, Any]], seit_erstem: bool = False
    ) -> None:
        """Positionswechsel gegenüber einem früheren Stand.

        Standard (ewige Tabelle): Stand vor den letzten drei Spieltagen.
        seit_erstem (Jahrestabelle): Stand nach dem ersten Spieltag des Zeitraums.
        tendenz > 0: Plätze gewonnen, < 0: verloren, 0: unverändert,
        None mit neu=True: im Vergleichsstand noch nicht in der Tabelle.
        Ohne Vergleichsstand gibt es keine Tendenz (None, neu=False).
        """
        basis = tage[:1] if seit_erstem else tage[: -self.TENDENZ_SPIELE]
        if not basis or len(basis) == len(tage):
            for w in liste:
                w["tendenz"], w["neu"] = None, False
            return
        vorher = {w["id"]: w["platz"] for w in self._tabelle_aus(basis)}
        for w in liste:
            alt = vorher.get(w["id"])
            w["tendenz"] = None if alt is None else alt - w["platz"]
            w["neu"] = alt is None

    def _nach_jahr(self, tage: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        jahre: dict[str, list[dict[str, Any]]] = {}
        for tag in tage:
            jahre.setdefault(tag["datum"][:4], []).append(tag)
        # Tendenz je Jahr: Platz gegenüber dem Endplatz im Vorjahr
        # (Vorjahr = letztes Jahr davor, in dem gespielt wurde)
        ergebnis: dict[str, Any] = {}
        vorjahr: str | None = None
        vorjahr_plaetze: dict[str, int] | None = None
        for jahr, liste_tage in sorted(jahre.items()):
            tabelle = self._tabelle_aus(liste_tage)
            for w in tabelle:
                if vorjahr_plaetze is None:
                    w["tendenz"], w["neu"] = None, False
                else:
                    alt = vorjahr_plaetze.get(w["id"])
                    w["tendenz"] = None if alt is None else alt - w["platz"]
                    w["neu"] = alt is None
            ergebnis[jahr] = {
                "spieltage": len(liste_tage),
                "erster_spieltag": liste_tage[0]["datum"],
                "vorjahr": vorjahr,
                "rangliste": tabelle,
            }
            vorjahr, vorjahr_plaetze = jahr, {w["id"]: w["platz"] for w in tabelle}
        return dict(sorted(ergebnis.items(), reverse=True))

    def _nach_ort(self, tage: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        """Gewinn und Spiele je Spieler, getrennt nach Spielort."""
        orte: dict[str, dict[str, dict[str, Any]]] = {}
        for tag in tage:
            ort = (tag.get("ort") or "").strip()
            if not ort:
                continue
            for erg in tag["ergebnisse"]:
                pid = erg["spieler"]
                w = orte.setdefault(ort, {}).setdefault(
                    pid,
                    {"id": pid, "name": self.spieler.get(pid, {}).get("name", pid),
                     "gewinn": 0.0, "spiele": 0},
                )
                w["gewinn"] = _r(w["gewinn"] + erg["gewinn"])
                w["spiele"] += 1
        return {
            ort: sorted(werte.values(), key=lambda w: -w["gewinn"])
            for ort, werte in orte.items()
        }

    @staticmethod
    def _orte(tage: list[dict[str, Any]]) -> list[str]:
        """Bisher verwendete Orte, häufigste zuerst."""
        zaehler: dict[str, int] = {}
        for tag in tage:
            if ort := (tag.get("ort") or "").strip():
                zaehler[ort] = zaehler.get(ort, 0) + 1
        return sorted(zaehler, key=lambda o: (-zaehler[o], o.casefold()))

    # ------------------------------------------------------------ Import
    @staticmethod
    def lese_csv(pfad: str) -> list[dict[str, Any]]:
        """CSV lesen (datum;bezeichnung;spieler;einsatz;endstand;gewinn).

        Optional: beginn, ende, name. Aufeinanderfolgende Zeilen mit gleichem
        Datum und gleicher Bezeichnung bilden einen Spieltag.
        """

        def zahl(text: str | None) -> float:
            text = (text or "").strip().replace(",", ".")
            return float(text) if text else 0.0

        tage: list[dict[str, Any]] = []
        with open(pfad, encoding="utf-8-sig") as datei:
            reader = csv.DictReader(datei, delimiter=";")
            pflicht = {"datum", "spieler", "einsatz"}
            if not reader.fieldnames or not pflicht <= set(reader.fieldnames):
                raise ValueError("Spalten datum, spieler und einsatz fehlen")
            for nr, zeile in enumerate(reader, start=2):
                datum_text = (zeile.get("datum") or "").strip()
                try:
                    datum = date.fromisoformat(datum_text)
                except ValueError as err:
                    raise ValueError(f"Zeile {nr}: ungültiges Datum '{datum_text}'") from err
                spieler = (zeile.get("spieler") or "").strip()
                if not spieler:
                    raise ValueError(f"Zeile {nr}: Spieler fehlt")
                einsatz = zahl(zeile.get("einsatz"))
                if zeile.get("gewinn", "").strip():
                    gewinn = zahl(zeile["gewinn"])
                else:
                    gewinn = zahl(zeile.get("endstand")) - einsatz
                bez = (zeile.get("bezeichnung") or "").strip()
                schluessel = (datum.isoformat(), bez)
                if not tage or tage[-1]["_key"] != schluessel:
                    tage.append(
                        {
                            "_key": schluessel, "datum": datum.isoformat(),
                            "bezeichnung": bez,
                            "ort": (zeile.get("ort") or "").strip(),
                            "blinds": (zeile.get("blinds") or "").strip(),
                            "beginn": (zeile.get("beginn") or "").strip()[:5] or None,
                            "ende": (zeile.get("ende") or "").strip()[:5] or None,
                            "ergebnisse": [],
                        }
                    )
                name = (zeile.get("name") or "").strip() or spieler[:1].upper() + spieler[1:]
                tage[-1]["ergebnisse"].append((spieler, name, einsatz, gewinn))
        if not tage:
            raise ValueError("Keine Daten gefunden")
        return tage

    def uebernehme_import(self, tage: list[dict[str, Any]]) -> None:
        for tag in tage:
            ergebnisse = []
            for spieler, name, einsatz, gewinn in tag["ergebnisse"]:
                pid = self.spieler_id(spieler) or self.spieler_id(name)
                if pid is None:
                    pid = slugify(spieler)
                    self.spieler[pid] = {"name": name, "aktiv": True}
                ergebnisse.append(
                    {"spieler": pid, "einsatz": _r(einsatz), "gewinn": _r(gewinn)}
                )
            self.spieltage.append(
                {
                    "id": uuid.uuid4().hex, "datum": tag["datum"],
                    "beginn": tag["beginn"], "ende": tag["ende"],
                    "bezeichnung": tag["bezeichnung"], "ort": tag.get("ort", ""),
                    "blinds": tag.get("blinds", ""),
                    "ergebnisse": ergebnisse,
                }
            )
