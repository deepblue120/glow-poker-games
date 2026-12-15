"""Ergebnisbild im Glow-Stil (PNG) für WhatsApp & Co."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

SCHRIFTEN = Path(__file__).parent / "fonts"
BREITE = 1080          # Endbreite in Pixeln
S = 2                  # intern doppelt so groß zeichnen, danach verkleinern
RAND = 44

BG = (14, 16, 21)
KARTE = (22, 25, 32)
KARTE_RAND = (38, 42, 51)
ZEILE_LINIE = (36, 40, 49)
TEXT = (242, 244, 248)
GRAU = (138, 144, 160)
HELLGRAU = (185, 191, 203)
GOLD = (245, 184, 61)
GRUEN = (47, 209, 160)
ROT = (255, 107, 107)
CYAN = (79, 195, 247)

WT = ["Mo.", "Di.", "Mi.", "Do.", "Fr.", "Sa.", "So."]


def _font(name: str, groesse: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(SCHRIFTEN / name), int(groesse * S))


class _F:
    """Schriften einmal laden."""

    def __init__(self) -> None:
        self.titel = _font("Inter-Bold.otf", 50)
        self.h = _font("Inter-SemiBold.otf", 19)
        self.sub = _font("Inter-Regular.otf", 22)
        self.zeile = _font("Inter-SemiBold.otf", 27)
        self.zahl = _font("Inter-Regular.otf", 25)
        self.zahl_b = _font("Inter-Bold.otf", 27)
        self.klein = _font("Inter-Regular.otf", 19)
        self.klein_b = _font("Inter-Bold.otf", 18)
        self.sym = _font("DejaVuSans-Symbole.ttf", 34)
        self.krone = _font("DejaVuSans-Symbole.ttf", 22)


def _eur(wert: float, vorzeichen: bool = True) -> str:
    text = f"{abs(wert):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if not vorzeichen:
        return text
    return ("+" if wert > 0.004 else "−" if wert < -0.004 else "±") + text


def _farbe(wert: float) -> tuple[int, int, int]:
    return GRUEN if wert > 0.004 else ROT if wert < -0.004 else GRAU


def _datum(iso: str | None, mit_tag: bool = True) -> str:
    if not iso:
        return ""
    d = date.fromisoformat(iso)
    return (f"{WT[d.weekday()]} " if mit_tag else "") + d.strftime("%d.%m.%Y")


def _px(v: float) -> int:
    return int(round(v * S))


class _Zeichner:
    def __init__(self, hoehe: int) -> None:
        self.img = Image.new("RGB", (_px(BREITE), _px(hoehe)), BG)
        self._glow()
        self.d = ImageDraw.Draw(self.img)
        self.f = _F()

    def _glow(self) -> None:
        """Zwei weiche Lichtflecken wie im Dashboard (auf Viertelgröße geblurrt)."""
        w, h = self.img.size
        kw, kh = w // 4, h // 4
        klein = Image.new("RGB", (kw, kh), BG)
        dk = ImageDraw.Draw(klein)
        # oben links warm (Gold), unten rechts kühl (Grün) – Maße auf die Breite bezogen
        dk.ellipse((-kw * 0.35, -kw * 0.30, kw * 0.55, kw * 0.30), fill=(46, 39, 17))
        dk.ellipse((kw * 0.55, kh - kw * 0.35, kw * 1.35, kh + kw * 0.30), fill=(15, 42, 34))
        klein = klein.filter(ImageFilter.GaussianBlur(kw // 7))
        self.img = klein.resize((w, h), Image.BILINEAR)

    # -- Grundformen (Koordinaten in Endpixeln)
    def text(self, x, y, t, font, fill=TEXT, anker="la"):
        self.d.text((_px(x), _px(y)), t, font=font, fill=fill, anchor=anker)

    def breite(self, t, font) -> float:
        return self.d.textlength(t, font=font) / S

    def rect(self, x0, y0, x1, y1, r, fill=None, outline=None, width=1):
        self.d.rounded_rectangle((_px(x0), _px(y0), _px(x1), _px(y1)), radius=_px(r),
                                 fill=fill, outline=outline, width=_px(width) if outline else 0)

    def linie(self, x0, y, x1, fill=ZEILE_LINIE):
        self.d.line((_px(x0), _px(y), _px(x1), _px(y)), fill=fill, width=_px(1))

    def dreieck(self, cx, cy, gr, hoch, fill):
        if hoch:
            pts = [(cx, cy - gr), (cx + gr, cy + gr * 0.75), (cx - gr, cy + gr * 0.75)]
        else:
            pts = [(cx, cy + gr), (cx + gr, cy - gr * 0.75), (cx - gr, cy - gr * 0.75)]
        self.d.polygon([(_px(a), _px(b)) for a, b in pts], fill=fill)

    def punkt(self, cx, cy, r, fill):
        self.d.ellipse((_px(cx - r), _px(cy - r), _px(cx + r), _px(cy + r)), fill=fill)

    def ergebnis(self) -> Image.Image:
        return self.img.resize((BREITE, self.img.size[1] // S), Image.LANCZOS)


# Höhen der Bausteine
KOPF_H = 128
KARTE_KOPF = 64
ZEILE_H = 56
TAB_ZEILE_H = 54
META_H = 52
KARTE_ABSTAND = 26
FUSS_H = 60


def _karte_hoehe(zeilen: int, zeilen_h: float, mit_kopfzeile: bool, mit_meta: bool) -> float:
    return KARTE_KOPF + (38 if mit_kopfzeile else 0) + zeilen * zeilen_h + (META_H if mit_meta else 0) + 18


def _karte(z: _Zeichner, y: float, h: float, titel: str, rechts: str = "") -> None:
    z.rect(RAND, y, BREITE - RAND, y + h, 26, fill=KARTE, outline=KARTE_RAND)
    z.text(RAND + 28, y + 30, titel.upper(), z.f.h, GRAU, "lm")
    if rechts:
        z.text(BREITE - RAND - 28, y + 30, rechts, z.f.klein, GRAU, "rm")


def _letzter(z: _Zeichner, y: float, l: dict[str, Any]) -> float:
    erg = l["ergebnisse"]
    h = _karte_hoehe(len(erg), ZEILE_H, True, True)
    ende = l.get("ende_datum")
    wann = f"{_datum(l['datum'])[:9]}–{_datum(ende, False)}" if ende else _datum(l["datum"])
    teile = [wann, l.get("ort") or "", l.get("bezeichnung") or ""]
    _karte(z, y, h, "Letzter Spieltag", " · ".join(t for t in teile if t))
    x_name, x_e, x_s, x_g = RAND + 28, BREITE - RAND - 430, BREITE - RAND - 250, BREITE - RAND - 28
    ky = y + KARTE_KOPF + 10
    for t, x, a in (("SPIELER", x_name, "lm"), ("EINSATZ", x_e, "rm"), ("ENDSTAND", x_s, "rm"), ("GEWINN", x_g, "rm")):
        z.text(x, ky, t, z.f.klein_b, GRAU, a)
    zy = ky + 28
    max_g = max(e["gewinn"] for e in erg)
    for e in erg:
        z.linie(RAND + 20, zy, BREITE - RAND - 20)
        mitte = zy + ZEILE_H / 2
        if e["gewinn"] == max_g and max_g > 0:
            z.rect(RAND + 16, zy + 4, BREITE - RAND - 16, zy + ZEILE_H - 4, 12, fill=(52, 44, 22))
            z.rect(RAND + 16, zy + 4, RAND + 21, zy + ZEILE_H - 4, 2, fill=GOLD)
            nb = z.breite(e["name"], z.f.zeile)
            z.text(x_name + nb + 10, mitte + 1, "♛", z.f.krone, GOLD, "lm")
        z.text(x_name, mitte, e["name"], z.f.zeile, TEXT, "lm")
        z.text(x_e, mitte, _eur(e["einsatz"], False), z.f.zahl, HELLGRAU, "rm")
        z.text(x_s, mitte, _eur(e["endstand"], False), z.f.zahl, HELLGRAU, "rm")
        z.text(x_g, mitte, _eur(e["gewinn"]), z.f.zahl_b, _farbe(e["gewinn"]), "rm")
        zy += ZEILE_H
    meta = [f"Topf {_eur(l['topf'], False)} €", f"{len(erg)} Spieler"]
    if l.get("dauer_h"):
        meta.append(f"{str(l['dauer_h']).replace('.', ',')} h")
    if l.get("blinds"):
        meta.append(f"Blinds {l['blinds']}")
    z.linie(RAND + 20, zy, BREITE - RAND - 20)
    z.text(x_name, zy + META_H / 2 + 2, " · ".join(meta), z.f.sub, GRAU, "lm")
    return y + h


def _tabelle(z: _Zeichner, y: float, titel: str, rechts: str, liste: list[dict[str, Any]]) -> float:
    h = _karte_hoehe(len(liste), TAB_ZEILE_H, True, False)
    _karte(z, y, h, titel, rechts)
    x_platz, x_tend, x_name = RAND + 46, RAND + 92, RAND + 136
    x_sp, x_g = BREITE - RAND - 250, BREITE - RAND - 28
    ky = y + KARTE_KOPF + 10
    for t, x, a in (("#", x_platz, "mm"), ("SPIELER", x_name, "lm"), ("SPIELE", x_sp, "rm"), ("BILANZ", x_g, "rm")):
        z.text(x, ky, t, z.f.klein_b, GRAU, a)
    zy = ky + 28
    for e in liste:
        z.linie(RAND + 20, zy, BREITE - RAND - 20)
        mitte = zy + TAB_ZEILE_H / 2
        platz_farbe = {1: GOLD, 2: (207, 214, 224), 3: (208, 138, 85)}.get(e["platz"], GRAU)
        z.text(x_platz, mitte, str(e["platz"]), z.f.zahl_b, platz_farbe, "mm")
        tend, neu = e.get("tendenz"), e.get("neu")
        if neu:
            z.text(x_tend, mitte, "neu", z.f.klein_b, CYAN, "mm")
        elif tend is not None and tend > 0:
            z.dreieck(x_tend - 9, mitte, 7, True, GRUEN)
            z.text(x_tend + 1, mitte, str(tend), z.f.klein_b, GRUEN, "lm")
        elif tend is not None and tend < 0:
            z.dreieck(x_tend - 9, mitte, 7, False, ROT)
            z.text(x_tend + 1, mitte, str(-tend), z.f.klein_b, ROT, "lm")
        elif tend == 0:
            z.punkt(x_tend, mitte, 4, GRAU)
        z.text(x_name, mitte, e["name"], z.f.zeile, TEXT, "lm")
        z.text(x_sp, mitte, str(e["spiele"]), z.f.zahl, HELLGRAU, "rm")
        z.text(x_g, mitte, f"{_eur(e['gewinn'])} €", z.f.zahl_b, _farbe(e["gewinn"]), "rm")
        zy += TAB_ZEILE_H
    return y + h


def erzeuge_bild(stat: dict[str, Any], titel: str, ziel: str | Path) -> bool:
    """Ergebnisbild schreiben. Gibt False zurück, wenn es noch nichts zu zeigen gibt."""
    letzter = stat.get("letzter_spieltag")
    gesamt = stat.get("rangliste") or []
    if not letzter or not gesamt:
        return False
    jahr = letzter["datum"][:4]
    jahr_daten = (stat.get("nach_jahr") or {}).get(jahr) or {}
    jahr_liste = jahr_daten.get("rangliste") or []

    hoehe = RAND + KOPF_H
    hoehe += _karte_hoehe(len(letzter["ergebnisse"]), ZEILE_H, True, True) + KARTE_ABSTAND
    if jahr_liste:
        hoehe += _karte_hoehe(len(jahr_liste), TAB_ZEILE_H, True, False) + KARTE_ABSTAND
    hoehe += _karte_hoehe(len(gesamt), TAB_ZEILE_H, True, False) + FUSS_H + RAND / 2

    z = _Zeichner(int(hoehe))
    # Kopf
    z.text(RAND + 6, RAND + 44, titel, z.f.titel, TEXT, "lm")
    tb = z.breite(titel, z.f.titel)
    z.text(RAND + 6 + tb + 22, RAND + 46, "♠♥♦♣", z.f.sym, GOLD, "lm")
    z.text(RAND + 6, RAND + 96, f"Stand nach dem Spieltag vom {_datum(letzter['datum'])}", z.f.sub, GRAU, "lm")

    y = RAND + KOPF_H
    y = _letzter(z, y, letzter) + KARTE_ABSTAND
    if jahr_liste:
        y = _tabelle(z, y, f"Tabelle {jahr}", f"{jahr_daten.get('spieltage', 0)} Spieltage", jahr_liste) + KARTE_ABSTAND
    y = _tabelle(z, y, "Ewige Tabelle", f"{stat.get('anzahl_spieltage', 0)} Spieltage", gesamt)

    z.text(BREITE / 2, y + FUSS_H / 2 + 4,
           f"Erstellt am {datetime.now().strftime('%d.%m.%Y, %H:%M')} Uhr · Pfeile: Jahr gegenüber Vorjahr, ewig letzte 3 Spieltage",
           z.f.klein, GRAU, "mm")

    ziel = Path(ziel)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    tmp = ziel.with_suffix(".tmp.png")
    z.ergebnis().save(tmp, "PNG")
    tmp.replace(ziel)
    return True
