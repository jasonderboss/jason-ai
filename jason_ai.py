"""
Jason AI  -  Brawl-Stars-Bot für BlueStacks
-----------------------------------------------------
Neu in 1.1:
- Menüleiste: Bot / Modus / Status / Updates / Hilfe
- Tab "Status": Verbindung, Zustand, Matches, Laufzeit, letzte Aktion ...
- "Bereit machen": prüft ADB, Auflösung, startet Brawl Stars, wählt den Modus
- Moduswahl mit eigenen Profilen (Distanz, Aggressivität, Super)
- Updates: prüft eine version.json (Quelle einstellbar) und installiert Updates

Alle Positionen sind Bruchteile der Bildschirmgröße (Querformat, z. B. 1920x1080).
"""
import collections
import json
import math
import os
import calendar
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import urllib.error
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog

import cv2
import numpy as np

VERSION = "1.46.2"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0   # keine flackernden Konsolenfenster

# ----------------------------------------------------------------------------
# Einstellungen
# ----------------------------------------------------------------------------
def find_adb():
    """Sucht ADB: lokaler Ordner, BlueStacks (Registry + übliche Orte), PATH."""
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.path.join(here, "platform-tools", "adb.exe")]
    try:
        import winreg
        views = (0, winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY)
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for key in (r"SOFTWARE\BlueStacks_nxt", r"SOFTWARE\BlueStacks",
                        r"SOFTWARE\BlueStacks_msi5", r"SOFTWARE\BlueStacks_bgp64"):
                for view in views:
                    try:
                        with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view) as k:
                            d, _ = winreg.QueryValueEx(k, "InstallDir")
                            cands.append(os.path.join(d, "HD-Adb.exe"))
                    except OSError:
                        pass
    except ImportError:
        pass
    for drive in "CDEFG":
        for pf in ("Program Files", "Program Files (x86)"):
            for name in ("BlueStacks_nxt", "BlueStacks", "BlueStacks_msi5", "BlueStacks_bgp64"):
                cands.append(f"{drive}:\\{pf}\\{name}\\HD-Adb.exe")
    for c in cands:
        if os.path.exists(c):
            return c
    return shutil.which("adb")


ADB_PATH = find_adb()


def set_adb_path(path):
    global ADB_PATH
    if path and os.path.exists(path):
        ADB_PATH = path
        return True
    return False


def ensure_adb(log=print):
    """Lädt ADB (Android platform-tools von Google) einmalig direkt in den Speicher und entpackt es."""
    global ADB_PATH
    if ADB_PATH:
        return True
    import io
    import zipfile
    here = os.path.dirname(os.path.abspath(__file__))
    url = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
    log("ADB nicht gefunden - lade es einmalig herunter (ca. 10-30 Sekunden) ...")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=90) as r:
        data = r.read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(here)
    p = os.path.join(here, "platform-tools", "adb.exe")
    if os.path.exists(p):
        ADB_PATH = p
        return True
    return False


def adb_bin():
    hint = " Wähle ADB im Menü Status > ADB-Programm auswählen ... (HD-Adb.exe im BlueStacks-Ordner)."
    try:
        ok = ensure_adb()
    except Exception as e:
        raise RuntimeError(f"ADB nicht gefunden und Download fehlgeschlagen ({e})." + hint)
    if not ok:
        raise RuntimeError("ADB konnte nicht eingerichtet werden." + hint)
    return ADB_PATH


DEFAULT_SERIAL = "127.0.0.1:5555"  # BlueStacks: Einstellungen > Erweitert > ADB
BRAWL_PKG = "com.supercell.brawlstars"

JOYSTICK = (0.14, 0.74)
ATTACK = (0.88, 0.80)
SUPER = (0.80, 0.68)
PLAY_BUTTON = (0.86, 0.92)
MENU_TAPS = [(0.50, 0.92), (0.86, 0.92), (0.50, 0.80)]  # "Weiter", "Nochmal" ...
MODE_BUTTON = (0.70, 0.92)         # Button "Spielmodus wählen" in der Lobby

GADGET = (0.735, 0.80)             # geschätzte Position des Gadget-Buttons (grün)
JOY_RADIUS = 0.07
AIM_RADIUS = 0.05

# Modus-Profile.  range = Kampfdistanz, aggr = Wahrscheinlichkeit, nachzusetzen
# (0..1), super = Super automatisch, tap = Position der Modus-Karte in der
# Modusauswahl (GESCHÄTZT - bei Bedarf anpassen).
DEFAULT_MODE = "Aktueller Modus (nicht wechseln)"
MODES = {
    DEFAULT_MODE:        dict(range=0.22, aggr=0.5, super=True,  tap=None),
    "Showdown (Solo)":    dict(range=0.24, aggr=0.35, super=True, tap=(0.20, 0.35)),
    "Showdown (Duo)":     dict(range=0.24, aggr=0.35, super=True, tap=(0.40, 0.35)),
    "Edelsteinjagd":      dict(range=0.22, aggr=0.60, super=True, tap=(0.60, 0.35)),
    "Brawlball":          dict(range=0.18, aggr=0.80, super=True, tap=(0.80, 0.35)),
    "Kopfgeld":           dict(range=0.26, aggr=0.40, super=True, tap=(0.20, 0.65)),
    "Heist":              dict(range=0.20, aggr=0.80, super=True, tap=(0.40, 0.65)),
    "Ausschalten":        dict(range=0.22, aggr=0.60, super=True, tap=(0.60, 0.65)),
    # Ranked: wechselnde 3-gegen-3-Modi. Die Position in der Modus-Auswahl ist nicht festgelegt,
    # deshalb wählst du Ranked selbst im Spiel (tap=None), der Bot spielt dann los.
    "Ranked":             dict(range=0.22, aggr=0.50, super=True, tap=None),
}

# Brawler-Klassen -> (Kampfdistanz, Aggressivität).  Nur Richtwerte.
CLASS_PROFILES = {
    "Damage Dealer": (0.22, 0.50),
    "Tank":          (0.14, 0.85),
    "Assassin":      (0.12, 0.90),
    "Sniper":        (0.34, 0.30),
    "Marksman":      (0.30, 0.35),
    "Artillery":     (0.32, 0.30),
    "Thrower":       (0.30, 0.35),
    "Controller":    (0.26, 0.45),
    "Support":       (0.24, 0.40),
}


# Feinabstimmung pro Brawler (geschätzt aus Spielwissen, keine Messwerte):
#   rng  = Faktor auf die Kampfdistanz der Klasse      aggr = Zuschlag auf die Aggressivität
#   sup  = wann die Super eingesetzt wird: enemy (Gegner in Reichweite), heal (wenn verletzt),
#          dash (zum Rankommen/Angreifen), defense (wenn bedrängt)
#   spd  = Lauftempo slow/normal/fast        proj = Geschossart fast/mid/slow/lob
TWEAKS = {
    "shelly": dict(rng=0.80, aggr=0.15), "colt": dict(proj="fast"),
    "bull": dict(rng=0.70, aggr=0.20, sup="dash"), "elprimo": dict(rng=0.65, aggr=0.20, sup="dash"),
    "mortis": dict(rng=0.60, aggr=0.20, sup="dash", spd="fast"),
    "piper": dict(rng=1.25, aggr=-0.15, sup="defense", proj="fast"),
    "brock": dict(rng=1.10, aggr=-0.10), "dynamike": dict(rng=1.10, aggr=-0.10, proj="lob"),
    "barley": dict(rng=1.05, aggr=-0.10, proj="lob"), "tick": dict(rng=1.00, aggr=-0.10, proj="lob"),
    "poco": dict(rng=0.95, sup="heal"), "pam": dict(rng=0.95, sup="heal"),
    "byron": dict(rng=1.10, aggr=-0.05, sup="heal"), "max": dict(rng=0.95, aggr=0.05, sup="dash", spd="fast"),
    "edgar": dict(rng=0.60, aggr=0.25, sup="dash", spd="fast"), "fang": dict(rng=0.65, aggr=0.20, sup="dash", spd="fast"),
    "leon": dict(rng=0.75, aggr=0.10, sup="dash", spd="fast"), "crow": dict(rng=0.95, aggr=0.05, spd="fast", proj="fast"),
    "spike": dict(rng=1.00), "gale": dict(rng=0.90), "surge": dict(rng=0.85, aggr=0.10),
    "jacky": dict(rng=0.60, aggr=0.15), "frank": dict(rng=0.75, aggr=0.10, spd="slow"),
    "darryl": dict(rng=0.65, aggr=0.20, sup="dash"), "rosa": dict(rng=0.60, aggr=0.20, sup="defense"),
    "stu": dict(rng=0.75, aggr=0.15, sup="dash", spd="fast"), "squeak": dict(rng=1.00, aggr=-0.05, proj="lob"),
    "mandy": dict(rng=1.20, aggr=-0.15, proj="fast"), "belle": dict(rng=1.15, aggr=-0.10, proj="fast"),
    "angelo": dict(rng=1.15, aggr=-0.10), "maisie": dict(rng=1.10, aggr=-0.10),
    "rico": dict(rng=1.05, proj="fast"), "nita": dict(rng=0.85, aggr=0.05),
    "carl": dict(rng=0.90, aggr=0.05), "amber": dict(rng=0.95), "colette": dict(rng=0.90, aggr=0.05),
    "bo": dict(rng=1.00), "jessie": dict(rng=1.00), "gene": dict(rng=1.00),
}
SPEED_FRAC = {"slow": 0.085, "normal": 0.105, "fast": 0.125}     # Laufweg in Bildbreiten pro Sekunde
PROJ_TILES = {"fast": 12.0, "mid": 9.0, "slow": 6.0}                # Geschossgeschwindigkeit in Feldern/s
TILES_ON_SCREEN = 24.0                                              # ungefähr so viele Felder passen quer ins Bild
LATENCY = 0.35                                                      # Verzögerung Screenshot -> Befehl
LOB_TIME = 0.9                                                      # Flugzeit von Wurfgeschossen
CLASS_PROJ = {"Sniper": "fast", "Marksman": "fast", "Artillery": "lob", "Thrower": "lob"}


def tweak_for(name):
    return TWEAKS.get(re.sub(r"[^a-z0-9]", "", str(name or "").lower()), {})


def profile_for(mode_name, brawler_class, brawler_name=""):
    """Kampfdistanz und Aggressivität aus Modus, Brawler-Klasse und (optional) Brawler."""
    p = MODES.get(mode_name, MODES[DEFAULT_MODE])
    cp = CLASS_PROFILES.get(brawler_class or "")
    rng, aggr = (cp[0], (p["aggr"] + cp[1]) / 2) if cp else (p["range"], p["aggr"])
    t = tweak_for(brawler_name)
    rng = round(min(0.40, max(0.10, rng * t.get("rng", 1.0))), 2)
    aggr = min(1.0, max(0.0, aggr + t.get("aggr", 0.0)))
    return rng, aggr


def gadget_kind(text):
    t = str(text or "").lower()
    if any(k in t for k in ("heal", "regenerat", "restor", "recover")):
        return "heal"
    if any(k in t for k in ("shield", "immun", "invincib", "damage reduc", "protect")):
        return "shield"
    if any(k in t for k in ("speed", "dash", "jump", "teleport", "boost", "faster", "leap")):
        return "speed"
    return "damage"


# ======================================================================================
#  WISSEN: alles, was die KI über Brawl Stars "weiß". Teile davon wirken direkt im Verhalten
#  (Taktik-Vorwissen, Reichweiten- und Super-Regeln pro Brawler), der Rest ist Nachschlagewerk
#  im Tab "Wissen". Zahlen sind Richtwerte aus Spielwissen, keine Messwerte; Balance-Updates
#  können sie ändern.
# ======================================================================================
WISSEN_MECHANIK = [
    ("Grundlagen", [
        "Ein Match besteht aus Brawlern, die per Joystick laufen und mit dem Angriffs-Button schießen. Jeder Brawler hat Leben (HP), einen Angriff mit 3 Munitionsschüssen, eine Super, oft ein Gadget, Sternkräfte und Ausrüstung.",
        "Büsche verstecken Brawler. Wer im Gebüsch steht, ist von weitem nicht zu sehen, verrät sich aber durch Angreifen oder Treffer.",
        "Mauern und Felsen blockieren die meisten Geschosse. Wurfgeschosse (Artillerie, Werfer) fliegen darüber. Manche Super und Angriffe zerstören Mauern.",
        "Wasser blockiert Laufen, aber nicht die meisten Geschosse. Wer am Wasser steht, kann nur von bestimmten Seiten angegriffen werden.",
        "Bewegung ist die wichtigste Verteidigung: Wer ständig seitlich ausweicht (Strafen), wird von langsamen Geschossen kaum getroffen.",
    ]),
    ("Munition und Nachladen", [
        "Der Angriff hat meist 3 Munitionsbalken. Jeder Schuss verbraucht einen, jeder Balken lädt einzeln nach. Wer leer ist, kann nicht kämpfen.",
        "Faustregel: Die letzte Munition aufsparen, wenn kein Treffer sicher ist. Nachladen läuft immer weiter, auch beim Laufen.",
        "Dauerfeuer ohne Treffer ist der häufigste Anfängerfehler: leer sein, wenn der Gegner kommt.",
        "Automatisches Zielen trifft das nächste Ziel in Reichweite; manuelles Zielen (Joystick ziehen) ist genauer, besonders bei langsamen oder gebogenen Geschossen.",
    ]),
    ("Leben und Heilen", [
        "Leben regeneriert nach ein paar Sekunden ohne Schaden und ohne eigenen Angriff (grob 3 Sekunden). Wer nach einem Gefecht kurz die Deckung sucht, kommt mit viel Leben zurück.",
        "Zu früh nachzusetzen mit wenig Leben verliert Duelle. Gegner mit wenig Leben dagegen sofort unter Druck zu setzen gewinnt sie.",
        "Heil-Brawler (Poco, Pam, Byron, Gus und andere) heilen Verbündete, im Solo-Showdown vor allem sich selbst.",
    ]),
    ("Super, Gadget, Hypercharge, Sternkraft, Ausrüstung", [
        "Die Super lädt durch Treffer auf und ist meist die stärkste Fähigkeit. Sie sollte nicht verschwendet werden, sondern treffen, einen Kampf drehen oder die Flucht ermöglichen.",
        "Ein Gadget hat nur wenige Ladungen pro Match. Es sollte im richtigen Moment eingesetzt werden (Heilung bei wenig Leben, Tempo zur Flucht, Schaden im Duell).",
        "Hypercharge ist eine verstärkte Super: nach Aufladen der eigenen Leiste aktivierbar, gibt Tempo, Schaden und Schild. Am besten zu Beginn eines wichtigen Kampfes aktivieren.",
        "Sternkräfte sind dauerhafte Verbesserungen. Ausrüstung (Gears) gibt kleine feste Boni, z. B. mehr Tempo, Schild, Schaden bei wenig Leben.",
        "Typische Super-Arten: Schaden (auf Gegner in Reichweite), Dash (zum Heran- oder Wegkommen), Heilung, Verteidigung (Schild/Unverwundbarkeit), Kontrolle (Betäubung, Verlangsamung).",
    ]),
    ("Showdown (Solo und Duo)", [
        "Ziel: als letzter überleben. Zehn Brawler (Solo) oder fünf Teams (Duo). Gift zieht von den Rändern zur Mitte zusammen und zwingt zur Bewegung.",
        "Kisten (Power-Boxen) enthalten Power-Würfel. Jeder Würfel macht den Brawler stärker (mehr Leben und Schaden). Wer früh viele Würfel sammelt, gewinnt später die meisten Duelle.",
        "Besiegte Brawler lassen ihre Würfel fallen. Ein Kampf lohnt sich, wenn danach Würfel winken, aber nicht mit wenig Leben.",
        "Im Gift verliert man schnell Leben. Früh Richtung Mitte laufen, nicht in der Ecke warten. Nahe am Gift keine Kämpfe suchen.",
        "Gebüsche sind perfekt für Hinterhalte: abwarten, bis der Gegner nah ist, dann angreifen. Ein Brawler im Gebüsch sieht den Gegner meist früher.",
        "Im Duell: nicht alleine verfolgen, wenn dabei ein dritter Spieler zuschaut. Wer einen Kampf gewinnt, sollte sich zuerst heilen.",
        "Am Ende (letzte 3-4 Brawler) wird der Raum klein. Abstand halten, die Gegner sich gegenseitig schwächen lassen, dann zuschlagen.",
    ]),
    ("Edelsteinjagd", [
        "Zwei Teams à drei, 10 Edelsteine halten und 15 Sekunden verteidigen gewinnt. Edelsteine erscheinen in der Mitte.",
        "Der Edelsteinträger ist das wichtigste Ziel: töten lässt alle Edelsteine fallen. Wer die meisten trägt, sollte hinten bleiben.",
        "Teamplay vor Solo-Aktionen: Die Mitte kontrollieren, Gegner nicht durch die Mitte laufen lassen.",
    ]),
    ("Brawlball", [
        "Zwei Tore gewinnen. Der Ball wird durch Schießen oder Anlaufen gespielt. Ein Brawler mit Ball ist langsamer und angreifbar.",
        "Tore verteidigen ist wichtiger als Alleingänge. Starke Super öffnen Mauern oder drücken Gegner weg.",
        "Nach einem Tor ist die kurze Zeit bis zum Anstoß ideal, um sich zu positionieren.",
    ]),
    ("Kopfgeld", [
        "Zwei Teams à drei: Jeder Abschuss gibt dem eigenen Team einen Stern, aber der besiegte Brawler gibt dem Gegner eigene Sterne. Wer mehr Sterne hat, gewinnt.",
        "Wer viele Sterne trägt, ist ein großes Ziel. Lieber lange auf Abstand überleben als riskante Duelle suchen.",
        "Fernkämpfer und Scharfschützen sind in dem Modus besonders stark, da die Karte offen ist.",
    ]),
    ("Heist", [
        "Ein Team verteidigt einen Safe, das andere greift an. Der Safe hat viel Leben, hält aber nur begrenzt aus.",
        "Als Angreifer: Mauern öffnen, Schaden auf den Safe bündeln. Als Verteidiger: Angreifer früh abfangen.",
    ]),
    ("Ranked", [
        "Ranked besteht aus wechselnden 3-gegen-3-Modi (zum Beispiel Edelsteinjagd, Brawlball, Heist, Hot Zone, Ausschalten, Kopfgeld). Vor dem Match gibt es eine Auswahlphase, in der Brawler gebannt und gewählt werden.",
        "Gewonnen oder verloren wird der Rang (Ranglisten-Punkte), nicht die Trophäen des Brawlers. Deshalb zählt die App Ranked-Matches über die Bilderkennung (Sieg/Niederlage-Bildschirm).",
        "In Ranked gilt: Teamplay vor Heldentaten. Nicht alleine gegen mehrere Gegner laufen, Leben und Super mit dem Team abstimmen, Fehler kosten Rang.",
        "Banne und wähle nach Karte und Modus: Brawler, die auf dieser Karte oft stark sind, und solche, die zu den Teamkameraden passen. Der Bot kann diese Auswahl nicht bedienen, das machst du selbst.",
        "Das Gehirn lernt Ranked-Matches wie alle anderen Matches des Brawlers mit. Wer Ranked ernst spielt, lässt den Bot besser vorher in normalen Modi üben.",
    ]),
    ("Ausschalten", [
        "Zwei Runden, jeder Brawler hat ein Leben. Wer das gegnerische Team komplett besiegt, gewinnt die Runde.",
        "Munition, Position und Super zählen mehr als reine Aggression. Wer sich opfert, fehlt dem Team.",
    ]),
    ("Taktische Grundregeln", [
        "Nie in zwei Gegner gleichzeitig laufen. Wenn zwei dicht dran sind und das eigene Leben nicht hoch ist: zurückziehen und heilen.",
        "Abstand zur eigenen Reichweite halten: Fernkämpfer wollen Abstand, Tanks wollen ran, Assassinen wollen aus dem Gebüsch heraus zuschlagen.",
        "Nach einem Treffer die Richtung wechseln. Wer nach einem Schuss weiter geradeaus läuft, wird wieder getroffen.",
        "Nie leer in einen Kampf. Munition und Super vor dem Kampf prüfen.",
        "Das Gift, die Kisten und die Mitte immer im Kopf behalten: Position schlägt Reflexe.",
        "Wenn der Gegner schwach ist (unter etwa 35 % Leben) und man selbst nicht, sofort nachsetzen. Wenn man selbst schwach ist, aufhören, auch wenn der Gegner fast tot ist.",
    ]),
]

WISSEN_MECHANIK.extend([
    ("Karten-Elemente", [
        "Büsche (hohes Gras) verstecken Brawler. Gegner sehen dich erst, wenn sie sehr nah sind oder du angreifst. Fässer und ähnliche Verstecke wirken oft wie Büsche.",
        "Mauern und Felsen blockieren Bewegung und die meisten Geschosse. Manche Mauern sind zerstörbar, dann zählt, wer sie zuerst für sich nutzt.",
        "Zäune und Wasser blockieren die Bewegung, aber nicht die Geschosse. Dort kann man schießen, ohne dass der Gegner herüberkommt.",
        "Wurfgeschosse und manche Super fliegen über Mauern. Wer hinter einer Mauer steht, ist gegen sie nicht sicher.",
        "Auf einigen Karten gibt es Teleporter und Sprungbretter. Sie sind schnelle Wege, aber man ist beim Benutzen kurz berechenbar.",
        "In Engstellen und Ecken kann man sich nur schlecht ausweichend bewegen. Offene Flächen sind gut zum Ausweichen, aber schlecht gegen Fernkämpfer.",
    ]),
    ("Kampf-Rechnung", [
        "Wer mehr Leben hat und gleich viel Schaden macht, gewinnt ein Duell. Schon 20 % mehr Leben entscheidet knappe Duelle.",
        "Wer zuerst trifft, hat oft den Vorteil. Nicht blind losschießen, sondern auf die Reichweite warten.",
        "Treffen ist wichtiger als schießen: Ein Schuss, der trifft, ist mehr wert als drei, die daneben gehen.",
        "Schüsse sind nicht sofort da. Bei langsamen Geschossen muss man dorthin zielen, wo der Gegner sein wird (Vorhalten). Läuft der Gegner geradeaus, trifft Vorhalten. Wechselt er oft die Richtung, wird das unzuverlässig.",
        "Gegen Gegner, die nur geradeaus laufen, lohnt sich Vorhalten. Gegen Gegner, die ständig die Richtung wechseln, lohnt sich ein Schuss in die Mitte ihrer Bewegung oder Abwarten.",
        "Eine Lücke im Gegnerfeuer ist der beste Moment, um anzugreifen: Wenn der Gegner nachlädt, ist er verwundbar.",
        "Nach einem Kampf sofort die Lage prüfen: Leben, Munition, Gegner in der Nähe. Dann entscheiden, ob heilen, weiterkämpfen oder fliehen.",
    ]),
    ("Ausweichen", [
        "Seitlich zur Schussrichtung laufen (Strafen) ist die wirksamste Verteidigung. Geradeaus auf den Gegner zu oder von ihm weg zu laufen macht dich leicht zu treffen.",
        "Unregelmäßig laufen: Wer in festem Rhythmus links-rechts läuft, wird vorhergesagt. Gelegentlich stehenbleiben oder die Richtung früher wechseln.",
        "Gegen schnelle Geschosse hilft nur Deckung oder Abstand. Gegen langsame Geschosse und Wurfgeschosse hilft Bewegung.",
        "Gegen Wurfgeschosse zeigt ein Kreis auf dem Boden, wohin sie fallen. Den Kreis verlassen, bevor das Geschoss landet.",
        "Wegwahl der KI: Aus 16 Richtungen nimmt sie die, die zur Absicht passt, aber nicht in andere Gegner, nicht in Gegnergruppen und nicht in Wände läuft, die sie sich gemerkt hat. Die bisherige Richtung wird bevorzugt, damit sie nicht zittert.",
        "Ausweichen zur sicheren Seite: Beim Seitwärtslaufen wählt sie meist die Seite, auf der weniger Gegner und Wände sind.",
        "Super-Geschosse und Dashs der Gegner sind meist gut zu erkennen. Dagegen nicht in einer Reihe laufen, sondern seitlich ausweichen.",
    ]),
    ("Super klug einsetzen", [
        "Eine Super ist am meisten wert, wenn sie mehrere Gegner trifft, einen Kampf beendet oder das eigene Überleben sichert.",
        "Super-Ladung nicht verschwenden, wenn der Gegner mit seiner Super gerade bereit ist. Wer zuerst seine Super einsetzt, wird oft vom Gegner ausgekontert.",
        "Dash-Supers sind zum Heranbringen und zum Fliehen da. Als Fluchtmittel sind sie besser als zum Angriff mit wenig Leben.",
        "Heil-Supers sind am besten, wenn Verbündete zusammenstehen und verletzt sind. Im Solo-Showdown heilen sie vor allem einen selbst.",
        "Hypercharge zu Kampfbeginn zünden, wenn mindestens ein Gegner in Reichweite ist. Eine Hypercharge allein zu zünden und dann ohne Ziel zu stehen, ist verschwendet.",
        "Gadgets nicht aufsparen, bis das Match vorbei ist. Besser früh einsetzen, wo sie Wirkung haben, solange noch Ladungen da sind.",
    ]),
    ("Klassen-Konter", [
        "Fernkämpfer und Scharfschützen sind stark gegen langsame Tanks, solange sie Abstand halten. Gegen Assassinen und schnelle Brawler sind sie anfällig.",
        "Assassinen jagen Fernkämpfer, Werfer und Scharfschützen. Gegen Tanks und Gegner mit viel Leben haben sie es schwer.",
        "Tanks gewinnen im Nahkampf und gegen Assassinen, wenn sie sie erwischen. Gegen Werfer und Scharfschützen verlieren sie ohne Deckung.",
        "Werfer (Wurfgeschosse) sind gut gegen Gegner hinter Mauern und gegen langsame Tanks. Sie sind schwach gegen schnelle Brawler, die ihnen nahekommen.",
        "Unterstützer heilen und stärken das Team. Sie sind allein schwach, im Team sehr wertvoll. Gegen sie hilft, sie zuerst auszuschalten.",
        "Kontrolleure halten Gebiete mit Fallen und Wänden. Gegen sie hilft Abstand und Schaden aus großer Entfernung.",
        "Faustregel: Wer schneller ist, entscheidet die Distanz. Wer langsamer ist, braucht Deckung oder Mauern.",
    ]),
    ("Duo und Teamspiel", [
        "Im Duo und in 3-gegen-3 den Verbündeten nicht aus den Augen verlieren. Wer alleine ist, wird zuerst angegriffen.",
        "Zusammen den gleichen Gegner angreifen. Zwei Angreifer auf einen Gegner gewinnen fast immer.",
        "Wenn ein Teammitglied unter Druck ist, hilft man am besten, indem man den Gegner von der Seite angreift.",
        "Nicht gleichzeitig zurückziehen und angreifen: Einer deckt, einer heilt. Zusammen abgestimmt handeln.",
        "Wer als Letzter im Team übrig ist, spielt vorsichtig: Position und Rückzug, nicht Heldentaten.",
    ]),
    ("Showdown-Verlauf", [
        "Früh (erste Minute): Kisten aufbrechen und Power-Würfel sammeln, Kämpfe vermeiden, außer sie sind sicher zu gewinnen.",
        "Mitte: Gift im Blick halten, mit den gesammelten Würfeln Gegner jagen, die auch viele Würfel haben, und Beute einsammeln.",
        "Spät: Die Mitte halten, Gegner sich gegenseitig schwächen lassen. Wer ausgeruht und mit viel Leben dasteht, gewinnt.",
        "Nach jedem Kampf kurz heilen, bevor der nächste Gegner kommt. Viele Siege entstehen, weil man als Zweiter in den Kampf geht.",
        "Wenn zwei Gegner kämpfen, ist der Moment danach der beste: Der Sieger ist angeschlagen.",
        "Auf Würfel am Boden achten: Wer sie holt, ohne Gegner in der Nähe, wird stärker, ohne zu kämpfen.",
    ]),
    ("Hot Zone", [
        "Zwei Teams kämpfen um Zonen auf der Karte. Wer eine Zone allein besetzt, sammelt Punkte. Stehen beide Teams drin, bekommt keiner Punkte.",
        "Zone halten ist wichtiger als Abschüsse. Ein Verteidiger in der Zone ist mehr wert als ein Angreifer, der Gegner hinterherjagt.",
        "Wer die Zone verlässt, um zu jagen, schenkt dem Gegner Punkte. Nur herausgehen, wenn es einen sicheren Abschuss gibt.",
        "Wurfgeschosse und Kontrolle sind stark, weil man Gegner in der Zone nicht stehen lassen muss.",
    ]),
    ("Heist im Detail", [
        "Angreifer sollten Schaden auf den Safe bündeln. Wer den Safe aus der Entfernung beschießt, ohne gesehen zu werden, ist stark.",
        "Verteidiger sollten nicht am Safe kleben, sondern Angreifer früh abfangen. Wer mitten im Kampf ist, hält den Safe länger.",
        "Der Safe regeneriert nicht von allein. Jeder Schaden bleibt. Deshalb ist früher Druck wichtig.",
        "Super zum Mauern-Öffnen oder zum direkten Schaden auf den Safe sind in Heist besonders wertvoll.",
    ]),
    ("Fehler und was sie bedeuten", [
        "Im Gift gestorben (gift): Früher zur Mitte laufen und die Giftgrenze im Auge behalten.",
        "Von mehreren Gegnern besiegt (mehrere): In Gruppen nicht alleine laufen. Früher zurückziehen, wenn zwei Gegner nah sind.",
        "Munition leer (munition): Munition vor dem Kampf prüfen. Nicht ohne Ziel schießen.",
        "Leichtsinn (leichtsinn): Mit wenig Leben nicht nachsetzen. Nach einem Treffer erst heilen.",
        "Zu spät zurückgezogen (rueckzug): Rückzug früher ansetzen, bevor das Leben unter 35 % fällt.",
        "Zu wenig Schaden gemacht (wenig_schaden): Reichweite halten, Treffer sicherstellen, Munition nicht verschwenden.",
        "Nahkampf verloren (nahkampf): Gegen starke Nahkämpfer Abstand halten oder Deckung suchen.",
        "Das Gehirn merkt sich diese Fehler pro Brawler und passt Reichweite, Aggressivität, Rückzug und Munitionsdisziplin an.",
    ]),
    ("Wie die KI lernt", [
        "Nach jedem Match vergleicht die KI Schaden, Treffer, Tode, Munition und Sieg, und probiert danach leicht abgewandelte Einstellungen aus. Bessere Werte bleiben, schlechtere werden verworfen.",
        "Während des Kampfes wählt sie alle 1,4 Sekunden eine Haltung (normal, nachsetzen, Abstand halten, Rückzug). Wie gut die Haltung war, zählt sie an Schaden, erlittenem Schaden und Toden.",
        "Ihr Taktik-Gedächtnis ist dreistufig: Erfahrung mit dem Brawler, Erfahrung im aktuellen Spielmodus und Erfahrung mit allen Brawlern. Wenig Erfahrung wird aus den allgemeineren Stufen aufgefüllt.",
        "Vorwissen (Klasse, Lebenslage, Gegnerleben) gibt der Taktik Startwerte. Eigene Erfahrung überstimmt das Vorwissen nach wenigen Matches.",
        "Je mehr Matches sie spielt, desto weniger probiert sie zufällig aus und desto stärker nutzt sie das, was funktioniert.",
        "Sie setzt sich selbst ein Lernziel: das häufigste Problem der letzten 12 Matches. Sobald es nur noch halb so oft vorkommt, gilt es als erreicht und sie sucht sich das nächste. Bis dahin lenkt das Ziel ihre Versuche.",
        "Sie steuert ihr Lernen selbst: Wird sie besser, hält sie fest, was funktioniert. Bei Stillstand oder Rückschritt probiert sie mutiger neue Einstellungen und Haltungen aus.",
        "Der Profi-Beobachter misst bei guten Spielern, wie oft sie die Seite wechseln. Sobald genug Messwerte da sind (ab etwa 40 Seitenwechseln), übernimmt die KI diesen Rhythmus beim Ausweichen. Das lässt sich in Wissen, Profi-Beobachter ein- und ausschalten.",
        "Sie lernt nur, solange „KI lernt mit“ in den Einstellungen an ist. Das Gehirn liegt in der Datei gehirn.json neben der App.",
    ]),
])


WISSEN_KLASSEN = {
    "Damage Dealer": ("Allrounder mit hohem Schaden auf mittlere Distanz.",
        "Stark im Duell auf mittlerer Distanz, flexibel.", "Wenig Leben, schwach gegen Tanks, die ran kommen.",
        "Auf mittlerer Distanz bleiben, Munition klug einsetzen, Gebüsch nutzen.",
        "Auf Abstand kämpfen oder mit Tank/Assassine direkt unter Druck setzen."),
    "Tank": ("Viel Leben, kurze Reichweite, muss nah ran.",
        "Gewinnt Nahkämpfe, hält viel aus, schützt das Team.", "Wird von Fernkämpfern kleingeschossen, wenn er nicht rankommt.",
        "Mit Gebüsch/Mauern nah ran, Super zum Überbrücken nutzen, Nachsetzen belohnt.",
        "Auf Abstand halten, Wurfgeschosse nutzen, nicht im Nahkampf kämpfen."),
    "Assassin": ("Sehr schnell, hoher Schaden aus der Nähe, wenig Leben.",
        "Gewinnt gegen Fernkämpfer, wenn sie rankommt. Jagt Schwache.", "Stirbt schnell, wenn sie entdeckt wird oder Zeit verliert.",
        "Aus Gebüschen zuschlagen, schwache Ziele jagen, danach sofort zurück.",
        "Nicht in der Ecke stehen, Abstand und Strafen, Verbündete nahe halten."),
    "Sniper": ("Sehr große Reichweite, wenig Leben.",
        "Bestraft jeden, der Abstand nicht schließen kann.", "Hilflos, wenn Gegner nah sind.",
        "Abstand halten, hinter Mauern bleiben, Rückzug früh einplanen.",
        "Schnell ran und im Nahkampf zwingen; Büsche zum Annähern nutzen."),
    "Marksman": ("Große Reichweite, schnelle Geschosse, präzises Zielen.",
        "Starke Einzelziel-Schaden auf Distanz.", "Verliert gegen schnellen Druck aus der Nähe.",
        "Gute Positionen suchen, Ziele priorisieren, bei Nähe zurückweichen.",
        "Deckung nutzen, schnell überbrücken."),
    "Artillery": ("Wurfgeschosse über Mauern, Flächenschaden.",
        "Schlägt Gegner hinter Mauern und in Büschen.", "Langsame Geschosse, leicht auszuweichen, schwach im Nahkampf.",
        "Vorausschauend zielen (Gegnerbewegung), Büsche mit Fläche abdecken.",
        "In Bewegung bleiben, nah ran gehen."),
    "Thrower": ("Wurfgeschosse, oft mit Flächeneffekt.",
        "Beherrscht Gebiete hinter Deckung.", "Kann ausgetrickst werden, wenn man nicht stehen bleibt.",
        "Gebiete sperren, Gegner aus Büschen treiben.",
        "Strafen und nah ran."),
    "Controller": ("Schränkt Gegner ein: Verlangsamung, Betäubung, Bereichssperre.",
        "Gewinnt Teamkämpfe, wenn der Gegner in die Falle läuft.", "Wenig Einzelschaden.",
        "Engstellen sperren, Gegner in Reichweite halten.",
        "Nicht in die Fallen laufen, Reichweite meiden."),
    "Support": ("Hilft dem Team mit Heilung, Schild oder Boosts.",
        "Hält Verbündete im Kampf, stark im Team.", "Alleine oft schwächer.",
        "Nahe beim Team bleiben, Heilung und Super zum Retten einsetzen.",
        "Zuerst die Heiler ausschalten."),
}

# Brawler-Steckbriefe: (Stil, Hinweis). Schlüssel = Name klein, ohne Sonderzeichen.
WISSEN_BRAWLER = {
    "shelly": ("Schrotflinte, stark auf kurze Distanz.", "Super bricht Mauern und schleudert zurück. Nah ran, nicht auf Abstand kämpfen."),
    "colt": ("Schnelle Salven, große Reichweite.", "Dauerhaft auf die Gegnerbewegung vorhalten, die Super reißt Mauern ein."),
    "bull": ("Tank mit Schrot auf kurzer Distanz.", "Super ist ein Sturmlauf, zum Nachsetzen und Wegreißen von Deckung nutzen."),
    "elprimo": ("Nahkampf-Tank mit sehr viel Leben.", "Super springt auf Gegner. Nicht auf Distanz kämpfen, gegen Wurfgeschosse schwach."),
    "poco": ("Heilwelle, stark im Team.", "Super heilt Verbündete (und sich selbst). Bei vollem Leben nicht verschwenden."),
    "rosa": ("Nahkampf-Tank mit Schild.", "Super gibt Schadensreduktion. Am besten kurz vor dem Nahkampf aktivieren."),
    "jessie": ("Dauerschaden mit Geschützturm.", "Turm sichert Gebiete, die Geschosse springen auf nahe Gegner über."),
    "dynamike": ("Wirft Dynamit über Mauern.", "Gegner in Büschen und hinter Deckung bestrafen. Nah ran lassen ist gefährlich."),
    "barley": ("Wirft Flaschen mit Flächenschaden.", "Zone sperren, Gegner im Gebüsch beschießen. In Bewegung bleiben."),
    "brock": ("Raketen, hohe Reichweite.", "Explosionen zerstören Deckung. Abstand halten, früh zurückziehen."),
    "nita": ("Bärenbegleiter für Nahkampfdruck.", "Bär hilft beim Zurückdrängen; auf mittlerer Distanz kämpfen."),
    "bo": ("Pfeile, Minen und Adlerauge.", "Minen vor sich legen, Gegner in die Falle locken."),
    "tick": ("Minenkopf, wirft Minen über Mauern.", "Gegner hinter Deckung treffen, Kopf als Sprengstoff-Super einsetzen."),
    "8bit": ("Dauerfeuer, Turm verstärkt Schaden.", "Turm erhöht Schaden aller Verbündeter in der Nähe. Mittlere Distanz."),
    "emz": ("Giftwolken, Flächenkontrolle.", "Nahe Gegner verlangsamen und zerstören, dann entkommen."),
    "rico": ("Abprallende Geschosse.", "An Mauern anfeuern, Engstellen sperren."),
    "penny": ("Kanone mit Flächenschaden, Geschütz.", "Über Mauern schießen, Gebiete kontrollieren."),
    "darryl": ("Fass-Tank mit Rollangriff.", "Super rollt in Gegner. Gut im Nahkampf, Büsche zum Überraschen."),
    "carl": ("Spitzhacke als Bumerang.", "Auf mittlerer Distanz treffen, Super zum Verfolgen nutzen."),
    "piper": ("Scharfschützin, hohe Reichweite.", "Auf Abstand bleiben, Super lässt sie wegspringen. Nahkampf vermeiden."),
    "pam": ("Heilgeschütz und Streuschrot.", "Heilturm zum Halten von Positionen, Super heilt das Team."),
    "frank": ("Langsamer Hammer-Tank.", "Super betäubt in großer Fläche. Muss die Gegner treffen, nicht hinterherlaufen."),
    "bibi": ("Baseballschläger, Rückstoß-Nahkampf.", "Nahkampf-Duelle, Rückstoß-Super zum Wegdrücken."),
    "bea": ("Scharfschützin mit aufgeladenem Treffer.", "Erster Schuss nach einer Pause trifft stärker. Auf Abstand bleiben."),
    "nani": ("Scharfschützin mit Peep.", "Präzise Schüsse, Super lenkt Peep zu den Gegnern."),
    "edgar": ("Springender Nahkämpfer, heilt beim Angriff.", "Aus dem Gebüsch heraus springen, Schwache jagen."),
    "mortis": ("Schneller Springer.", "Mit Dashes Distanz schließen und Schwache jagen. Wenig Leben, nicht im offenen Feld kämpfen."),
    "tara": ("Karten mit Durchschlag.", "Alle Gegner in einer Linie treffen, Super zieht Gegner zusammen."),
    "gene": ("Magische Geschosse, Hand zieht Gegner.", "Super zieht einzelne Gegner heran, gute Kontrolle."),
    "max": ("Schnell, hohe Tempo-Super.", "Super beschleunigt das Team. Ausweichen mit viel Bewegung."),
    "mrp": ("Koffer zurück, Gepäckträger.", "Mittlerer Abstand, Gepäckdiener sperren Gebiete."),
    "sprout": ("Wirft Samen, wachsende Hecke.", "Hecke sperrt Wege. Mauern als Deckung bauen."),
    "spike": ("Kaktus, Stacheln in alle Richtungen.", "Aus mittlerer Distanz Dauerschaden, Super verlangsamt Gegner."),
    "crow": ("Gift, schnell, wenig Leben.", "Gift verhindert Heilung. Hit-and-run, nicht im Nahkampf stehen bleiben."),
    "leon": ("Unsichtbarer Assassine.", "Super macht unsichtbar: Gegner anschleichen und schnell erledigen."),
    "sandy": ("Sandsturm versteckt das Team.", "Super gibt Deckung in der Fläche; Gegner in den Sturm locken."),
    "amber": ("Feuerstrahl, brennende Flächen.", "Feuerzone sperren Gegner, Super legt brennende Spur."),
    "gale": ("Schneebälle mit Rückstoß.", "Gegner wegdrücken, Super bläst Gegner zurück."),
    "colette": ("Prozentschaden, stark gegen Tanks.", "Super trifft mehrfach, besonders gegen Gegner mit viel Leben."),
    "lou": ("Eisbälle, verlangsamt.", "Gegner verlangsamen, im Kampf Kälte-Fläche nutzen."),
    "ruffs": ("Befehle, Luftlieferung.", "Boosts für Verbündete, Super bringt Verstärkung."),
    "belle": ("Elektro-Scharfschützin.", "Abstand halten, Gegner markieren, Treffer springen weiter."),
    "squeak": ("Klebrige Bomben, Flächenkontrolle.", "Gegner in Gebiete treiben, Wurfgeschosse über Mauern."),
    "buzz": ("Schneller Sprinter mit Betäubung.", "Super stürmt auf Gegner. Nah ran, nicht zu lange kämpfen."),
    "griff": ("Münzen, Streuschuss.", "Auf mittlerer Distanz Streuschaden, Super trifft mehrfach."),
    "ash": ("Wut-Tank, schneller bei wenig Leben.", "Je weniger Leben, desto stärker, aber riskant. Super ruft Ratten."),
    "meg": ("Wird zum Roboter.", "Super gibt starken Nahkampf-Roboter. Vorher defensiv bleiben."),
    "lola": ("Doppelgänger-Super.", "Super erzeugt Doppelgänger, nutzt Ablenkung."),
    "fang": ("Fußkicks, schneller Nahkämpfer.", "Super springt vor und kickt Gegner. Nah ran."),
    "eve": ("Schwebt, Schlüpflinge.", "Schlüpflinge als Druck, Eve überfliegt Wasser."),
    "janet": ("Fliegt, große Reichweite.", "Super fliegt über die Karte. Vorsicht, wenn sie landet."),
    "bonnie": ("Wechselt zwischen Kanone und Nahkampf.", "Auf Distanz schießen, bei Nähe zur Kanone wechseln."),
    "otis": ("Tintenstrahl, Schweigen.", "Super blockiert Super der Gegner."),
    "sam": ("Fäuste, Nahkampf.", "Bumerang-Fäuste, nah ran und kämpfen."),
    "gus": ("Geist mit Schild.", "Super heilt oder schützt Verbündete."),
    "buster": ("Schild, Videokamera.", "Schild blockiert Geschosse von vorn. Gegner in Reichweite halten."),
    "chester": ("Zufällige Super, Snack.", "Super hat wechselnde Effekte. Vielseitig, Lage prüfen."),
    "gray": ("Bastler mit Portal.", "Super zieht Gegner und Verbündete an. Portale für Positionswechsel."),
    "mandy": ("Scharfschützin, Bonbon-Geschosse.", "Große Reichweite, gutes Vorhalten."),
    "rt": ("Roboter, wechselt zwischen Einzelzielen und Streuschuss.", "Super vervielfacht Schüsse. Nah ran, wenn aufgeladen."),
    "willow": ("Gedankenkontrolle.", "Super übernimmt Gegner, nützlich gegen Tanks."),
    "maisie": ("Kanone mit Rückstoß.", "Mittlere Distanz, Kontrolle."),
    "hank": ("Aufgeladene Wasserstrahlen.", "Aufladen vor dem Treffer, Super ist ein großer Schlag."),
    "cordelius": ("Schattenwelt-Duell.", "Super zieht Gegner in ein Duell. Nur mit viel Leben."),
    "doug": ("Hotdog-Heilung.", "Heilt sich und Verbündete, solides Leben."),
    "pearl": ("Hitze-Geschosse.", "Hitze aufbauen, Super im Moment der Überhitzung."),
    "chuck": ("Zugfahrer, Schienen.", "Schienen für Bewegung, Super bringt Zug."),
    "charlie": ("Spinnennetz, Falle.", "Gegner einfangen, dann Schaden."),
    "mico": ("Affe, springt.", "Springt auf Gegner. Nah ran, Schaden aus dem Sprung."),
    "melodie": ("Noten, Tempo.", "Kontrolle über Fläche, bewegt sich schnell."),
    "lily": ("Schnelle Assassine, Schatten.", "Super klont, Schnell und flink."),
    "clancy": ("Wachsender Revolverheld.", "Wird nach und nach stärker; Fern- und Nahkampf."),
    "moe": ("Gräbt, schnelle Verfolger.", "Gräbt sich vor, Verfolger greifen an."),
    "kenji": ("Schwertkämpfer, Dash.", "Aus der Distanz zuschlagen, Super gibt Tempo."),
    "shade": ("Schatten-Assassine.", "Schwache Gegner jagen, Super zum Verschwinden."),
    "juju": ("Wurf-Zauber.", "Zauber über Mauern, Kontrolle."),
    "meeple": ("Spielfigur.", "Spieltaktik mit Zügen."),
    "ollie": ("Spielzeugkämpfer.", "Wendig, mittlerer Abstand."),
    "lumi": ("Licht-Strahl.", "Fernkampf, Dauerlicht."),
    "finx": ("Wendig, Schaden.", "Kontrolle auf mittlerer Distanz."),
    "draco": ("Drache, starker Tank.", "Viel Leben, nah ran."),
    "angelo": ("Bogenschütze, Gift.", "Aufgeladene Pfeile, Abstand halten."),
    "surge": ("Wächst durch Aufstufung.", "Wird mit der Super stärker. Früh Super auslösen."),
    "stu": ("Schneller Dash-Stuntman.", "Dash zum Ausweichen und Angriff, Super springt."),
    "kit": ("Katze, Kisten-Verstecker.", "Super springt auf Verbündete, Schaden aus der Nähe."),
    "mina": ("Kampfsport-Stil.", "Flexibel, mittlere Distanz."),
}

# Zusätzliche Feinabstimmung (geschätzt) für Brawler, die noch keinen Eintrag in TWEAKS haben.
TWEAKS_PLUS = {
    "penny": dict(rng=1.05, aggr=-0.05, proj="lob"), "8bit": dict(rng=1.05, aggr=-0.05),
    "emz": dict(rng=0.90, aggr=0.0), "bibi": dict(rng=0.70, aggr=0.15), "ash": dict(rng=0.70, aggr=0.20),
    "buzz": dict(rng=0.65, aggr=0.20, sup="dash", spd="fast"), "griff": dict(rng=0.95),
    "lou": dict(rng=0.90), "ruffs": dict(rng=1.00), "otis": dict(rng=1.00), "sam": dict(rng=0.70, aggr=0.15),
    "meg": dict(rng=0.85), "chester": dict(rng=0.85), "gus": dict(rng=1.00, sup="heal"),
    "cordelius": dict(rng=0.75, aggr=0.10), "doug": dict(rng=0.80, sup="heal"),
    "grom": dict(rng=1.10, aggr=-0.10, proj="lob"), "kit": dict(rng=0.80, sup="dash"),
    "lily": dict(rng=0.65, aggr=0.15, sup="dash", spd="fast"), "willow": dict(rng=1.10, aggr=-0.10, proj="lob"),
    "sandy": dict(rng=0.90, sup="defense"), "tara": dict(rng=0.95), "larrylawrie": dict(rng=0.90),
    "charlie": dict(rng=1.00), "mico": dict(rng=0.65, aggr=0.20, sup="dash", spd="fast"),
    "berry": dict(rng=0.90), "clancy": dict(rng=1.00), "bonnie": dict(rng=1.00), "hank": dict(rng=0.80),
    "mina": dict(rng=0.85), "buster": dict(rng=0.80, sup="defense"), "moe": dict(rng=0.80),
    "kenji": dict(rng=0.65, aggr=0.20, sup="dash", spd="fast"), "draco": dict(rng=0.70, aggr=0.15),
    "lola": dict(rng=1.00), "gray": dict(rng=1.00), "shade": dict(rng=0.65, aggr=0.15, spd="fast"),
    "janet": dict(rng=1.10, aggr=-0.05, proj="fast"), "melodie": dict(rng=0.75), "chuck": dict(rng=1.05),
    "najia": dict(rng=1.00), "juju": dict(rng=1.05, proj="lob"), "finx": dict(rng=0.95), "eve": dict(rng=1.00),
    "nani": dict(rng=1.10, aggr=-0.10, proj="fast"), "bea": dict(rng=1.15, aggr=-0.10, proj="fast"),
    "rt": dict(rng=0.90), "mrp": dict(rng=1.00),
}
for _k, _v in TWEAKS_PLUS.items():
    TWEAKS.setdefault(_k, _v)

# Vorwissen für die Taktik (Haltungen: 1 nachsetzen, 2 Abstand halten, 3 Rückzug).
# Schlüssel einer Kampflage: Abstand (0 nah / 1 weiter), eigenes Leben (0 niedrig, 1 mittel, 2 hoch),
# Gegnerleben (0 schwach / 1 fit), Gegner dicht dran (0 / 1). Werte = erwarteter Gewinn gegenüber "normal".
def _prior_rules(cls):
    rules = {}
    for d in (0, 1):
        for h in (0, 1, 2):
            for t in (0, 1):
                for n in (0, 1):
                    key = f"{d}{h}{t}{n}"
                    r = {}
                    if h == 0 and n == 1:
                        r[3] = 0.20                         # wenig Leben, Gegner nah: zurückziehen und heilen
                        r[2] = 0.05
                    if t == 0 and h >= 1:
                        r[1] = 0.18                         # Gegner schwach, ich fit genug: Druck machen
                    if h == 1 and n == 1 and t == 1 and d == 0:
                        r[3] = 0.05                         # Duell gegen fitten Gegner mit mittlerem Leben: eher vorsichtig
                    if cls in ("Tank", "Assassin"):
                        if h >= 1:
                            r[1] = r.get(1, 0.0) + 0.10     # Nahkämpfer wollen ran
                            r[2] = r.get(2, 0.0) - 0.10
                    elif cls in ("Sniper", "Marksman", "Artillery", "Thrower"):
                        if h >= 1 and d == 0:
                            r[2] = r.get(2, 0.0) + 0.12     # Fernkämpfer wollen Abstand
                            r[1] = r.get(1, 0.0) - 0.08
                    elif cls in ("Controller", "Support"):
                        if d == 0 and h >= 1:
                            r[2] = r.get(2, 0.0) + 0.06
                    rules[key] = r
    return rules


def _score_text(text, table):
    t = str(text or "").lower()
    best = 0.0
    for keys, val in table:
        if any(k in t for k in keys):
            best = max(best, val)
    return best


def recommend_loadout(brawler, gears, cls="", mode=""):
    """Wählt Gadget, Sternkraft und bis zu 2 Ausrüstungen, die für einen Bot am meisten bringen.
    Ein Bot profitiert vor allem von Dingen, die ohne viel Fingerspitzengefühl wirken: Überleben, Tempo, Schaden."""
    showdown = "showdown" in str(mode).lower()
    ranged = cls in ("Sniper", "Marksman", "Artillery", "Thrower")
    close = cls in ("Tank", "Assassin")
    why = []
    out = dict(gadget=None, star=None, gears=[], why=why)
    gs = []
    for g in brawler.get("gadgets", []) or []:
        k = gadget_kind(g.get("desc", "") + " " + g.get("name", ""))
        sc = {"heal": 3.0 + (0.8 if showdown else 0.0) + (0.6 if cls == "Support" else 0.0),
              "shield": 2.6, "speed": 2.0 + (1.0 if close else 0.5 if ranged else 0.0), "damage": 1.6}.get(k, 1.0)
        gs.append((sc, g, k))
    if gs:
        sc, g, k = max(gs, key=lambda x: x[0])
        out["gadget"] = dict(name=g["name"], desc=g.get("desc", ""))
        why.append(f"Gadget {g['name']}: " + {"heal": "heilt, das hält den Bot länger am Leben",
                                             "shield": "schützt im Kampf", "speed": "Tempo zum Ansetzen oder Fliehen",
                                             "damage": "mehr Schaden im Duell"}.get(k, "nützlich"))
    star_tab = [(("heal", "regenerat", "health", "shield", "damage reduc", "lifesteal", "survive", "revive"), 3.0),
                (("reload", "faster", "speed"), 2.3), (("damage", "more ", "increase", "extra"), 2.0)]
    ss = []
    for sp in brawler.get("star_powers", []) or []:
        sc = _score_text(sp.get("desc", "") + " " + sp.get("name", ""), star_tab) or 1.0
        if cls == "Tank" and any(k in (sp.get("desc", "") + sp.get("name", "")).lower() for k in ("health", "shield")):
            sc += 0.6
        if ranged and any(k in (sp.get("desc", "") + sp.get("name", "")).lower() for k in ("range", "reload")):
            sc += 0.4
        ss.append((sc, sp))
    if ss:
        sc, sp = max(ss, key=lambda x: x[0])
        out["star"] = dict(name=sp["name"], desc=sp.get("desc", ""))
        why.append(f"Sternkraft {sp['name']}: passt am besten zu Überleben und Schaden")
    gear_tab = [(("health", "heal", "shield", "resist", "damage reduc"), 3.0), (("speed", "faster", "move"), 2.5),
                (("damage",), 2.4), (("reload",), 2.2), (("gadget", "super"), 1.6), (("vision",), 1.0)]
    gl = sorted(((_score_text(g.get("name", "") + " " + g.get("desc", ""), gear_tab) or 1.0, g) for g in gears or []),
                key=lambda x: -x[0])
    seen = set()
    for sc, g in gl:
        key = g["name"]
        if key in seen:
            continue
        seen.add(key)
        out["gears"].append(dict(name=g["name"], desc=g.get("desc", "")))
        if len(out["gears"]) >= 2:
            break
    if out["gears"]:
        why.append("Ausrüstung: " + ", ".join(g["name"] for g in out["gears"]))
    return out


def wissen_brawler_info(name):
    return WISSEN_BRAWLER.get(re.sub(r"[^a-z0-9]", "", str(name or "").lower()))


# ======================================================================================
#  RANKED-WISSEN. Stand: Dezember 2026. Kartenwerte: Siegquote (%) und Anzahl Spiele aus
#  Ranked-Kämpfen laut brawlpick.app (Battle-Logs der offiziellen API); Banquoten: brawltime.ninja.
#  Das ändert sich mit jeder Rotation und jedem Balance-Update: nur als Orientierung nutzen.
# ======================================================================================
RANKED_STAND = "Dezember 2026"
RANKED_MAPS = {
    "Edelsteinjagd": {
        "Double Swoosh": [("Bo", 57.9, 3128), ("Bolt", 60.2, 354), ("Clancy", 58.1, 465)],
        "Gem Fort": [("Bo", 56.3, 4036), ("Doug", 58.4, 510), ("Bolt", 58.5, 438)],
        "Hard Rock Mine": [("Thunder Frogs", 65.0, 1830), ("Damian", 64.6, 263), ("Starr Nova", 57.9, 1874)],
        "Undermine": [("Bolt", 59.3, 494), ("Bo", 56.1, 4342), ("Mr. P", 57.1, 1539)],
    },
    "Brawlball": {
        "Center Stage": [("Doug", 59.3, 479), ("El Primo", 55.6, 1250), ("Rico", 54.0, 3972)],
        "Pinball Dreams": [("Cosmo", 75.6, 316), ("Hank", 63.0, 538), ("Thunder Frogs", 60.1, 2427)],
        "Sneaky Fields": [("Cosmo", 70.4, 557), ("Vince", 65.4, 3610), ("Wendy", 66.8, 358)],
        "Triple Dribble": [("Cosmo", 69.2, 519), ("Vince", 66.2, 4483), ("Ollie", 64.3, 702)],
    },
    "Heist": {
        "Bridge Too Far": [("8-Bit", 58.4, 3683), ("Nori", 58.0, 2259), ("Angelo", 56.3, 2060)],
        "Hot Potato": [("Bibi", 60.1, 1405), ("Melodie", 58.0, 3660), ("Jessie", 57.1, 3235)],
        "Kaboom Canyon": [("Nori", 59.6, 2531), ("Melodie", 56.7, 3315), ("Edgar", 56.8, 2664)],
        "Safe Zone": [("Jessie", 60.2, 2070), ("Melodie", 58.8, 2994), ("Nori", 58.2, 2667)],
    },
    "Hot Zone": {
        "Dueling Beetles": [("Hank", 62.7, 322), ("Bo", 57.4, 3620), ("Kenji", 58.9, 637)],
        "Open Business": [("Jessie", 58.5, 796), ("Bo", 56.4, 3723), ("Emz", 56.1, 3787)],
        "Parallel Plays": [("Juju", 59.8, 2293), ("Bibi", 57.9, 3030), ("Hank", 58.6, 1259)],
        "Ring of Fire": [("Bo", 61.5, 4172), ("Draco", 63.6, 184), ("Chuck", 58.4, 620)],
    },
    "Ausschalten": {
        "Belle's Rock": [("Thunder Frogs", 61.0, 2554), ("Mr. P", 57.2, 2197), ("Cosmo", 62.7, 161)],
        "Flaring Phoenix": [("Grom", 58.5, 1075), ("Edgar", 56.8, 2754), ("Pearl", 55.5, 1940)],
        "New Horizons": [("Edgar", 55.9, 2342), ("Brock", 54.1, 5857), ("Mr. P", 54.9, 1719)],
        "Out in the Open": [("Thunder Frogs", 70.1, 4806), ("Cosmo", 65.3, 1232), ("Vince", 64.0, 3554)],
    },
    "Kopfgeld": {
        "Dry Season": [("Mr. P", 59.3, 1706), ("Sprout", 56.8, 567), ("Pearl", 55.2, 1420)],
        "Hideout": [("Mr. P", 58.3, 1528), ("Leon", 55.7, 1885), ("Brock", 53.7, 6492)],
        "Layer Cake": [("Thunder Frogs", 65.0, 2599), ("Bolt", 62.0, 392), ("Vince", 58.3, 1612)],
        "Shooting Star": [("Bolt", 62.4, 503), ("Mr. P", 58.5, 1693), ("Grom", 59.4, 802)],
    },
}
RANKED_MOST_BANNED = [("Edgar", 50.2), ("Thunder Frogs", 49.1), ("Vince", 19.5), ("Nori", 19.1), ("Mico", 17.3),
                      ("Mandy", 17.3)]

WISSEN_RANKED = [
    ("Ablauf und Ränge", [
        "Ranked hat acht Rangstufen von Bronze bis Pro. In den unteren Rängen (Bronze bis Gold) wird in einer Runde ohne feste Reihenfolge gewählt, ab Diamant spielt man Best-of-3: Jede Runde ist eine andere Karte, und gewählte Brawler können nicht noch einmal benutzt werden.",
        "Vor dem Match gibt es eine Bann- und Wahlphase. Beide Teams bannen Brawler, danach wird abwechselnd gewählt (je nach Rang auch gleichzeitig). Wer zuletzt wählt, sieht die Brawler der Gegner und kann kontern.",
        "Plane pro Karte drei Namen: erste Wahl, Ersatz (falls sie gebannt wird) und einen Bann.",
        "Seit dem Ranked-Update im November 2026 gibt es zusätzlich Vorschläge im Team: Man kann einen Brawler zum Bannen vorschlagen und einen Tausch der Wahlreihenfolge anbieten.",
    ]),
    ("Bann-Regeln", [
        "Bann den Karten-Tyrannen: den Brawler, der auf genau dieser Karte am meisten dominiert (siehe die Karten-Daten unten).",
        "Bann den harten Konter zu deiner geplanten ersten Wahl.",
        "Bann den Komfort-Brawler eines Gegners nur, wenn du ihn kennst. Den stärksten Brawler allgemein zu bannen, obwohl er auf der Karte nichts ausmacht, ist der häufigste Fehler.",
        "In offenen Bounty-Karten ist der Scharfschütze mit der größten Reichweite ein guter Bann, in buschigen Edelsteinjagd-Karten ein Assassine, der Büsche kontrolliert.",
    ]),
    ("Wahl-Regeln", [
        "Erste Wahl: eine sichere Rolle, die auf der Karte funktioniert und nicht leicht gekontert wird.",
        "Letzte Wahl: der Konter. Wer zuletzt wählt, sieht alle Gegner-Brawler.",
        "Ein gutes Team hat Kontrolle (Wurfgeschosse oder Betäubung), Beweglichkeit (Assassine oder Tank) und stetigen Schaden. Drei gleiche Rollen verlieren meist gegen gemischte Teams.",
        "Ein Brawler, der in der Statistik stark aussieht, aber nur wenige Spiele hat (unter etwa 300), kann ein Zufall sein. Nimm lieber Picks mit vielen Spielen, wenn du ihn noch nicht gut beherrschst.",
    ]),
]


def ranked_ban_tip(picks):
    """Bannvorschlag für eine Karte: die stärkste Wahl mit genug Spielen (>= 1000), sonst die mit der besten Siegquote."""
    solid = [p for p in picks if p[2] >= 1000]
    best = max(solid or picks, key=lambda p: p[1])
    return best[0]


def ranked_lines(query=""):
    """Ranked-Kartenwissen für den Wissen-Tab (gleiche Struktur wie wissen_lines)."""
    q = (query or "").strip().lower()
    out = []
    for title, facts in WISSEN_RANKED:
        items = [("t", "• " + f) for f in facts]
        if q:
            items = [x for x in items if q in x[1].lower() or q in title.lower() or q in "ranked"]
        if items:
            out.append(("h", "Ranked · " + title))
            out.extend(items)
    mb = ", ".join(f"{n} ({p:.0f} %)" for n, p in RANKED_MOST_BANNED)
    head = f"Am häufigsten gebannt (Stand {RANKED_STAND}, brawltime.ninja): {mb}"
    if not q or q in head.lower() or q in "ranked bann":
        out.append(("h", "Ranked · Meistgebannte Brawler"))
        out.append(("t", head))
    for mode, maps in RANKED_MAPS.items():
        block = []
        for name, picks in maps.items():
            text = "Starke Wahl (Siegquote, Spiele): " + " · ".join(f"{b} {w:.1f} % ({g})" for b, w, g in picks)
            text += f"\nBann-Vorschlag: {ranked_ban_tip(picks)}"
            if q and q not in (name + " " + mode + " " + text).lower() and q not in "ranked karten":
                continue
            block.append(("s", f"{name}  ({mode})"))
            block.append(("t", text))
        if block:
            out.append(("h", f"Ranked-Karten · {mode} (Stand {RANKED_STAND})"))
            out.extend(block)
    return out



def wissen_lines(query=""):
    """Gesamtes Wissen als Liste (Art, Text) für die Anzeige: 'h' Überschrift, 's' Unterüberschrift, 't' Text."""
    q = (query or "").strip().lower()
    out = []

    def add_section(title, items):
        if q:
            items = [x for x in items if q in x[1].lower() or q in title.lower()]
        if items:
            out.append(("h", title))
            out.extend(items)

    for title, facts in WISSEN_MECHANIK:
        add_section("Spielwissen · " + title, [("t", "• " + f) for f in facts])
    out.extend(ranked_lines(query))
    cl = []
    for name, (role, st, wk, pl, ag) in WISSEN_KLASSEN.items():
        cl.append(("s", name))
        cl.append(("t", f"Rolle: {role}\nStärken: {st}\nSchwächen: {wk}\nSo spielen: {pl}\nGegen sie: {ag}"))
    if q:
        cl = [x for i, x in enumerate(cl) if q in x[1].lower() or (i % 2 == 1 and q in cl[i - 1][1].lower())
              or (i % 2 == 0 and q in cl[i + 1][1].lower())]
    if cl:
        out.append(("h", "Brawler-Klassen"))
        out.extend(cl)
    bl = []
    for k, (stil, tipp) in sorted(WISSEN_BRAWLER.items()):
        if q and q not in (k + " " + stil + " " + tipp).lower():
            continue
        tw = TWEAKS.get(k, {})
        extra = []
        if tw.get("proj"):
            extra.append({"fast": "schnelle Geschosse", "lob": "Wurfgeschosse", "slow": "langsame Geschosse",
                          "mid": "mittlere Geschosse"}.get(tw["proj"], ""))
        if tw.get("sup"):
            extra.append({"enemy": "Super auf Gegner", "heal": "Super heilt", "dash": "Super zum Ansetzen",
                          "defense": "Super zur Verteidigung"}.get(tw["sup"], ""))
        if tw.get("spd"):
            extra.append({"fast": "schnell", "slow": "langsam", "normal": ""}.get(tw["spd"], ""))
        bl.append(("s", k.upper() if len(k) <= 3 else k.capitalize()))
        bl.append(("t", f"{stil} {tipp}" + (f"\nVerhalten der KI: Kampfdistanz ×{tw.get('rng', 1.0):.2f}"
                                           + (", " + ", ".join(e for e in extra if e) if any(extra) else "") if tw else "")))
    if bl:
        out.append(("h", "Brawler-Steckbriefe (Auswahl)"))
        out.extend(bl)
    return out



THEMES = {
    "dark": dict(bg="#14161b", card="#1e222a", fg="#eceef4", muted="#8d96a8", accent="#6c5ce7",
                 accent_hover="#8173f0", ok="#2fbf71", ok_hover="#46d287", err="#e5484d",
                 err_hover="#f06a6e", warn="#f5a524", btn="#2a303b", btn_hover="#363d4b",
                 btn_off="#222730", input="#12151a", border="#2f3541", sel="#3b3f7a"),
    "light": dict(bg="#eef0f5", card="#ffffff", fg="#1b1f27", muted="#6a7385", accent="#5848e5",
                  accent_hover="#6e60f0", ok="#1f9d5a", ok_hover="#2bb36b", err="#d83a40",
                  err_hover="#e5545a", warn="#b87400", btn="#e3e7ef", btn_hover="#d3d9e5",
                  btn_off="#eef0f5", input="#f3f5f9", border="#d5dae5", sel="#dcd8ff"),
}


def dist_label(v):
    return ("sehr nah", "nah", "mittel", "fern", "sehr fern")[
        0 if v < 0.16 else 1 if v < 0.21 else 2 if v < 0.27 else 3 if v < 0.33 else 4]


BRAWLER_APIS = ["https://api.brawlify.com/v1/brawlers", "https://api.brawlapi.com/v1/brawlers"]
BRAWLER_IMG = "https://cdn.brawlify.com/brawlers/borderless/{id}.png"
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
IMG_DIR = os.path.join(CACHE_DIR, "brawler")
BRAWLER_CACHE = os.path.join(CACHE_DIR, "brawlers.json")


RARITY_RANK = {"trophy road": 0, "starting": 0, "common": 0, "rare": 1, "super rare": 2,
               "epic": 3, "mythic": 4, "legendary": 5, "ultra legendary": 6}
RARITY_DE = {"trophy road": "Trophäenpfad", "starting": "Start", "common": "Start", "rare": "Selten",
             "super rare": "Superselten", "epic": "Episch", "mythic": "Mythisch",
             "legendary": "Legendär", "ultra legendary": "Ultra-Legendär"}
SORTS = ["Name (A–Z)", "Klasse", "Seltenheit (niedrig → hoch)", "Seltenheit (hoch → niedrig)",
         "Meiste Trophäen", "Wenigste Trophäen"]
BS_API = "https://api.brawlstars.com/v1/players/%23{tag}"
BS_PROXY = "https://bsproxy.royaleapi.dev/v1/players/%23{tag}"
PROXY_IP = "45.79.218.79"
# Deine Liste (zum Abgleich mit der Internet-Liste)
USER_BRAWLERS = ("emz, mortis, kit, sirius, rico, glowy, trunk, bull, piper, bo, surge, colt, larry&lawrie, "
    "colette, fang, bibi, gus, amber, mandy, chester, pierce, dynamike, doug, edgar, ziggy, crow, r-t, griff, "
    "pearl, lumi, najia, grom, stu, ruffs, leon, shelly, gale, maisie, angelo, sprout, gray, hank, max, moe, "
    "star nova, kaze, meg, tara, squeak, lily, brock, nita, frank, shade, juju, mina, carl, meeple, buster, "
    "mico, cosmo, nori, charlie, finx, jessie, penny, jacky, bea, nani, spike, el primo, belle, ash, bonnie, "
    "gigi, darryl, lou, wendy, sandy, cordelius, 8-bit, jae-yong, damian, tick, kenji, otis, berry, willow, "
    "rosa, lola, poco, barley, buzz, gene, byron, eve, mr.p, ollie, melodie, chuck, janet, pam, draco, alli, "
    "clancy, sam, bolt, rey, vince, donnerfrösche, ruby").split(", ")


EXTRA_IMAGES = {
    "rey": (
        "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"
        "of8/9L6e0TRuLisAAAAASUVORK5CYII="
    ),
    "frogs": (
        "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"
    ),
    "ruby": (
        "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"
    ),
}

# Neue Brawler, die in der Internet-Liste noch fehlen können (werden nur ergänzt, wenn sie dort nicht vorkommen)
EXTRA_BRAWLERS = [
    dict(name="Ruby", cls="Damage Dealer", rarity="Mythic", rrank=4, rcolor="#e61e25",
         alias="ruby", skip=("ruby",), img="ruby"),
    dict(name="Rey", cls="Marksman", rarity="Mythic", rrank=4, rcolor="#e61e25",
         alias="rey", skip=("rey",), img="rey"),
    dict(name="Donnerfrösche", cls="Artillery", rarity="Legendary", rrank=5, rcolor="#fff11e",
         alias="thunder frogs thunderfrogs", skip=("frog", "donner"), img="frogs"),
]


def add_extra_brawlers(lst):
    out = list(lst)
    names = [norm_name(b["name"]) for b in out]
    for i, e in enumerate(EXTRA_BRAWLERS):
        if any(any(k == n if k == "rey" else k in n for n in names) for k in e["skip"]):
            continue
        b = {k: v for k, v in e.items() if k != "skip"}
        b.update(id=-(i + 1), urls=[], placeholder=True)
        out.append(b)
    return out


def make_placeholder_png(path, name, color):
    """Einfaches Bild mit Anfangsbuchstaben, solange es kein Original-Bild gibt."""
    try:
        h = (color or "#7060e0").lstrip("#")
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        img = np.zeros((128, 128, 3), np.uint8)
        img[:] = (b, g, r)
        letter = (name[:1] or "?").upper()
        (tw, th), _ = cv2.getTextSize(letter, cv2.FONT_HERSHEY_DUPLEX, 3.0, 5)
        cv2.putText(img, letter, ((128 - tw) // 2, (128 + th) // 2), cv2.FONT_HERSHEY_DUPLEX,
                    3.0, (30, 30, 30), 5, cv2.LINE_AA)
        ok, buf = cv2.imencode(".png", img)
        if ok:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(buf.tobytes())
            return path
    except Exception:
        pass
    return None


HIDDEN_NAMES = ("buzzlightyear", "rsus")      # diese Einträge werden nicht angezeigt


def is_hidden(name):
    n = re.sub(r"[^a-z0-9]", "", str(name).lower())
    return any(h in n for h in HIDDEN_NAMES)


def norm_name(n):
    return re.sub(r"[^a-z0-9äöüß]", "", str(n).lower())


def clean_tag(t):
    t = re.sub(r"[^0-9A-Za-z]", "", str(t)).upper().replace("O", "0")
    return t


def fetch_trophies(tag, key, use_proxy=True):
    """Holt die Trophäen pro Brawler vom offiziellen Brawl-Stars-Server. Gibt ({id: Trophäen}, Fehler) zurück."""
    tag = clean_tag(tag)
    if len(tag) < 3:
        return {}, "Der Spielertag ist ungültig (Beispiel: #2PP)."
    key = re.sub(r"\s+", "", key)          # Zeilenumbrüche aus dem Kopieren entfernen
    if not key:
        return {}, "Der API-Schlüssel fehlt."
    url = (BS_PROXY if use_proxy else BS_API).format(tag=tag)
    try:
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key,
                                                   "Accept": "application/json",
                                                   "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")[:300]
            info = json.loads(body)
            detail = f"{info.get('reason', '')}: {info.get('message', '')}".strip(": ")
        except Exception:
            detail = ""
        if detail:
            return {}, f"Fehler {e.code} von Supercell: {detail} (Schlüssel-Länge: {len(key)} Zeichen)"
        if e.code in (401, 403):
            return {}, ("Schlüssel abgelehnt (Fehler %d). Der Schlüssel muss für die IP-Adresse %s erstellt "
                        "sein, wenn du den Proxy nutzt." % (e.code, PROXY_IP) if use_proxy else
                        "Schlüssel abgelehnt (Fehler %d). Er gilt nur für die IP, mit der er erstellt wurde." % e.code)
        if e.code == 404:
            return {}, "Spielertag nicht gefunden. Prüfe den Tag in deinem Profil."
        return {}, f"Server-Fehler {e.code}."
    except Exception as e:
        return {}, f"{type(e).__name__}: {e}"
    out = {}
    for b in data.get("brawlers", []):
        try:
            out[int(b["id"])] = int(b.get("trophies", 0))
            out["n:" + norm_name(b.get("name", ""))] = int(b.get("trophies", 0))
        except (KeyError, TypeError, ValueError):
            continue
    if not out:
        return {}, "Keine Brawler in der Antwort."
    return out, ""


def _parse_items(items):
    """Gadgets / Star Powers / Gear: [{name, desc, url}] (tolerant gegenüber Formatänderungen)."""
    out = []
    for it in items or []:
        try:
            name = str(it["name"]).strip().title()
        except (KeyError, TypeError):
            continue
        desc = re.sub(r"<[^>]+>", "", str(it.get("description") or it.get("descriptionHtml") or ""))
        url = it.get("imageUrl") or it.get("imageUrl2") or ""
        out.append(dict(name=name, desc=desc.strip(), url=url if str(url).startswith("https://") else ""))
    return out


GEAR_APIS = ["https://api.brawlify.com/v1/gears", "https://api.brawlapi.com/v1/gears"]
GEAR_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "gears.json")
ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "icons")


def load_gears():
    """Liste aller Gears (Ausrüstung). Aus dem Internet, sonst aus dem Zwischenspeicher."""
    for url in GEAR_APIS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.loads(r.read().decode("utf-8"))
            items = data.get("list") if isinstance(data, dict) else data
            lst, seen = [], set()
            for g in _parse_items(items):
                if g["name"] not in seen:
                    seen.add(g["name"])
                    lst.append(g)
            if lst:
                os.makedirs(os.path.dirname(GEAR_CACHE), exist_ok=True)
                with open(GEAR_CACHE, "w", encoding="utf-8") as f:
                    json.dump(lst, f, ensure_ascii=False)
                return lst
        except Exception:
            continue
    try:
        with open(GEAR_CACHE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def ensure_icon(url):
    """Kleines Symbol (nur PNG) laden und lokal merken. Gibt den Pfad oder None zurück."""
    if not url:
        return None
    path = os.path.join(ICON_DIR, re.sub(r"[^A-Za-z0-9]", "_", url)[-80:] + ".png")
    if os.path.exists(path) and os.path.getsize(path) > 100:
        return path
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = r.read()
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            os.makedirs(ICON_DIR, exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
            return path
    except Exception:
        pass
    return None


def parse_brawlers(data):
    """Liest die Brawlify-Antwort. Tolerant gegenüber kleinen Formatänderungen."""
    items = data.get("list") if isinstance(data, dict) else data
    if items is None and isinstance(data, dict):
        items = data.get("items") or data.get("brawlers")
    out = []
    for b in items or []:
        try:
            bid = int(b["id"])
            name = str(b["name"]).strip().title()
        except (KeyError, TypeError, ValueError):
            continue
        cls = b.get("class")
        cname = cls.get("name", "") if isinstance(cls, dict) else (cls if isinstance(cls, str) else "")
        rar = b.get("rarity")
        rname = str(rar.get("name", "")) if isinstance(rar, dict) else (rar if isinstance(rar, str) else "")
        rcolor = str(rar.get("color", "")) if isinstance(rar, dict) else ""
        rrank = RARITY_RANK.get(rname.lower())
        if rrank is None:
            rid = rar.get("id") if isinstance(rar, dict) else None
            rrank = int(rid) - 1 if isinstance(rid, int) else -1
        urls = [BRAWLER_IMG.format(id=bid)]
        for k in ("imageUrl3", "imageUrl2", "imageUrl"):
            u = b.get(k)
            if isinstance(u, str) and u.startswith("https://") and u not in urls:
                urls.append(u)
        out.append(dict(id=bid, name=name, cls=cname, urls=urls, rarity=rname,
                        gadgets=_parse_items(b.get("gadgets")), star_powers=_parse_items(b.get("starPowers")),
                        rrank=rrank, rcolor=rcolor if re.fullmatch(r"#[0-9a-fA-F]{6}", rcolor) else ""))
    out.sort(key=lambda x: x["name"].lower())
    return out


def load_brawlers(force_online=False):
    """Liste aus dem Internet laden (und speichern); sonst die zuletzt gespeicherte nehmen.
    Gibt (Liste, 'online'|'cache'|'none', Fehlertext) zurück."""
    err = ""
    for url in BRAWLER_APIS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read().decode("utf-8")
            lst = parse_brawlers(json.loads(raw))
            if lst:
                os.makedirs(CACHE_DIR, exist_ok=True)
                with open(BRAWLER_CACHE, "w", encoding="utf-8") as f:
                    json.dump(lst, f, ensure_ascii=False)
                return lst, "online", ""
            err = f"{url}: Antwort ohne Brawler"
        except Exception as e:
            err = f"{url}: {type(e).__name__}: {e}"
    try:
        with open(BRAWLER_CACHE, "r", encoding="utf-8") as f:
            lst = json.load(f)
        if lst:
            return lst, "cache", err
    except Exception:
        pass
    return [], "none", err


def brawler_image_path(b):
    return os.path.join(IMG_DIR, f"{b['id']}.png")


def ensure_brawler_image(b):
    """Stellt sicher, dass das Bild lokal liegt (PNG). Gibt den Pfad oder None zurück."""
    path = brawler_image_path(b)
    if os.path.exists(path) and os.path.getsize(path) > 100 and not b.get("placeholder"):
        return path
    if b.get("placeholder"):
        data = EXTRA_IMAGES.get(b.get("img", ""))
        if data:
            try:
                import base64
                os.makedirs(IMG_DIR, exist_ok=True)
                with open(path, "wb") as f:
                    f.write(base64.b64decode(data))
                return path
            except Exception:
                pass
        return make_placeholder_png(path, b["name"], b.get("rcolor"))
    os.makedirs(IMG_DIR, exist_ok=True)
    for u in b.get("urls", []):
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read()
            if data[:8] == b"\x89PNG\r\n\x1a\n":      # Tk kann hier nur PNG anzeigen
                with open(path, "wb") as f:
                    f.write(data)
                return path
        except Exception:
            continue
    return None


DEFAULT_UPDATE_URL = "https://raw.githubusercontent.com/jasonderboss/jason-ai/main/version.json"
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
DEFAULT_SETTINGS = dict(serial=DEFAULT_SERIAL, mode=DEFAULT_MODE, range=0.22,
                        super=True, update_url=DEFAULT_UPDATE_URL, auto_update=True,
                        auto_start=True, adb_path="",
                        brawler_id=0, brawler_name="", brawler_class="", theme="dark",
                        b_sort=SORTS[0], player_tag="", api_key="", use_proxy=True, trophies={}, loadouts={}, control="adb", crop=[0, 0, 0, 0],
                        k_up="w", k_left="a", k_down="s", k_right="d", k_super="e", k_gadget="f", k_attack="space", k_hyper="shift",
                        stats=dict(wins=0, losses=0, unknown=0), learn=True, record=True, collect=True, trophy_result=True, fast_input=False, aimbot=True, dodge_proj=True, pro_use=True, pro_region=None)


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            s.update(json.load(f))
    except Exception:
        pass
    if not str(s.get("update_url", "")).strip():
        s["update_url"] = DEFAULT_UPDATE_URL     # leere gespeicherte Quelle -> Standard
    return s


def save_settings(s):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


# ----------------------------------------------------------------------------
# Updates
# ----------------------------------------------------------------------------
def _ver(v):
    return tuple(int(p) for p in str(v).strip().split(".") if p.isdigit())


def fresh(url):
    """Hängt einen Zeitstempel an, damit GitHub nicht eine alte, zwischengespeicherte Datei liefert."""
    return url + ("&" if "?" in url else "?") + "t=" + str(int(time.time()))


def fetch_update_info(url):
    """version.json: {"version": "1.2.0", "download": "https://.../brawl_bot.py", "notes": "..."}"""
    if not url.startswith("https://"):
        raise ValueError("Die Update-Quelle muss mit https:// beginnen.")
    req = urllib.request.Request(fresh(url), headers={"Cache-Control": "no-cache", "User-Agent": "JasonAI"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def install_from_text(text):
    """Installiert neuen Bot-Code (aus Download oder Zwischenablage). Gibt die Version zurück."""
    text = text.lstrip("\ufeff")
    compile(text, "update", "exec")          # nur gültigen Python-Code zulassen
    m = re.search(r'^VERSION\s*=\s*"([\d.]+)"', text, re.M)
    if not m or "class App" not in text or "def find_adb" not in text:
        raise ValueError("Das ist nicht der komplette Bot-Code.")
    path = os.path.abspath(__file__)
    shutil.copy2(path, path + ".bak")        # Sicherung der alten Version
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return m.group(1)


def install_update(download_url):
    if not download_url.startswith("https://"):
        raise ValueError("Download-Link muss mit https:// beginnen.")
    req = urllib.request.Request(fresh(download_url), headers={"Cache-Control": "no-cache", "User-Agent": "JasonAI"})
    with urllib.request.urlopen(req, timeout=20) as r:
        src = r.read()
    install_from_text(src.decode("utf-8"))


# ----------------------------------------------------------------------------
# ADB
# ----------------------------------------------------------------------------
class Adb:
    def __init__(self, serial):
        self.serial = serial

    def _run(self, *args, capture=False):
        return subprocess.run([adb_bin(), "-s", self.serial, *args],
                              capture_output=capture, timeout=15, creationflags=CREATE_NO_WINDOW)

    def connect(self):
        subprocess.run([adb_bin(), "connect", self.serial], capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)

    def candidate_ports(self):
        """Ports aus der BlueStacks-Konfiguration + übliche Ports."""
        ports = []
        for base in (os.environ.get("ProgramData", r"C:\ProgramData"),):
            for name in ("BlueStacks_nxt", "BlueStacks_msi5", "BlueStacks", "BlueStacks_bgp64"):
                conf = os.path.join(base, name, "bluestacks.conf")
                try:
                    with open(conf, encoding="utf-8", errors="ignore") as f:
                        ports += [int(x) for x in re.findall(r'adb_port="(\d+)"', f.read())]
                except OSError:
                    pass
        try:
            ports.insert(0, int(self.serial.rsplit(":", 1)[1]))
        except (IndexError, ValueError):
            pass
        ports += [6610, 5555, 5556, 5565, 5575, 5585, 5595, 5554]
        seen, out = set(), []
        for pt in ports:
            if pt not in seen:
                seen.add(pt)
                out.append(pt)
        return out

    def auto_connect(self):
        """Verbindet mit BlueStacks. Probiert die eingetragene Adresse, dann gefundene/übliche Ports.
        Gibt (verbunden, Liste der probierten Ports) zurück und setzt self.serial bei Erfolg."""
        tried = []
        for pt in self.candidate_ports():
            addr = f"127.0.0.1:{pt}"
            tried.append(pt)
            subprocess.run([adb_bin(), "connect", addr], capture_output=True, timeout=15,
                           creationflags=CREATE_NO_WINDOW)
            devs = self.devices()
            if addr in devs:
                self.serial = addr
                return True, tried
            if devs and self.serial not in devs and pt == tried[0]:
                pass
        devs = self.devices()
        if devs:                      # z. B. Gerät "emulator-5554" ist schon verbunden
            self.serial = devs[0]
            return True, tried
        return False, tried

    def devices(self):
        out = subprocess.run([adb_bin(), "devices"], capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
        lines = out.stdout.decode(errors="ignore").splitlines()[1:]
        return [l.split()[0] for l in lines if l.strip().endswith("device")]

    def ping(self):
        """Antwortzeit von BlueStacks (ADB) in Millisekunden oder None."""
        try:
            t = time.perf_counter()
            r = self._run("shell", "echo", "ok", capture=True)
            if b"ok" in (r.stdout or b""):
                return max(1, int((time.perf_counter() - t) * 1000))
        except Exception:
            pass
        return None

    def shell_out(self, cmd):
        out = self._run("shell", cmd, capture=True)
        return out.stdout.decode(errors="ignore")

    def screenshot(self):
        out = self._run("exec-out", "screencap", "-p", capture=True).stdout
        if not out:
            return None
        return cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_COLOR)

    def tap(self, x, y):
        self._run("shell", "input", "tap", str(int(x)), str(int(y)))

    def swipe(self, x1, y1, x2, y2, ms=200):
        self._run("shell", "input", "swipe", str(int(x1)), str(int(y1)),
                  str(int(x2)), str(int(y2)), str(int(ms)))


# ----------------------------------------------------------------------------
# Bilderkennung
# ----------------------------------------------------------------------------
def find_bars(img, color):
    return [(x, y) for x, y, _ in find_bars_w(img, color)]


def patch_fraction(img, frac, kind):
    """Anteil gelber (Super) bzw. grüner (Gadget) Pixel rund um einen Button: grob 'ist bereit'."""
    h, w = img.shape[:2]
    cx, cy, r = int(frac[0] * w), int(frac[1] * h), int(0.032 * w)
    patch = img[max(0, cy - r):cy + r, max(0, cx - r):cx + r]
    if patch.size == 0:
        return 0.0
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    if kind == "yellow":
        m = cv2.inRange(hsv, (18, 130, 180), (34, 255, 255))
    else:
        m = cv2.inRange(hsv, (45, 110, 130), (85, 255, 255))
    return float(m.sum() / 255.0) / m.size


def find_bars_w(img, color):
    """Findet Lebensbalken (grün = ich, rot = Gegner). Farbe großzügig, dafür strenge Form: ein echter Balken ist ein
    sauberes, volles, flaches Rechteck. Gras, Kisten und Wände (ähnliche Farbe, ausgefranst) fallen so heraus."""
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    if color == "red":
        raw = cv2.inRange(hsv, (0, 120, 140), (8, 255, 255)) | cv2.inRange(hsv, (172, 120, 140), (180, 255, 255))
    else:
        raw = cv2.inRange(hsv, (38, 100, 150), (82, 255, 255))
    m = cv2.morphologyEx(raw, cv2.MORPH_CLOSE, np.ones((3, 5), np.uint8))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    scale = w / 1920.0
    res = []
    for c in cnts:
        x, y, bw, bh = cv2.boundingRect(c)
        if not (14 * scale < bw < 220 * scale and 5 * scale < bh < 30 * scale and bw > bh * 2.2 and y < h * 0.85):
            continue
        part = raw[y:y + bh, x:x + bw]
        fill = float(part.mean()) / 255.0
        if fill < 0.62:
            continue
        # Zeilen: ein Balken füllt fast jede Zeile durchgehend (Gras hat Lücken)
        rows = (part > 0).mean(axis=1)
        if float((rows > 0.7).mean()) < 0.45:
            continue
        res.append((x + bw / 2, y + bh / 2, float(bw)))
    return res


def find_ammo(img, bar):
    """Liest die Munition: drei orange Segmente direkt unter dem eigenen Lebensbalken.
    bar = (x_mitte, y_mitte, breite) des grünen Balkens. Gibt (volle Segmente, Summe mit Teilfüllung)
    zurück, oder None wenn der Bildausschnitt nicht passt."""
    h, w = img.shape[:2]
    sc = w / 1920.0
    gx, gy, gw = bar
    x0, x1 = max(0, int(gx - gw / 2)), min(w, int(gx + gw / 2))
    y0, y1 = max(0, int(gy + 6 * sc)), min(h, int(gy + 20 * sc))
    if x1 - x0 < 24 or y1 - y0 < 4:
        return None
    hsv = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, (5, 120, 150), (24, 255, 255)) > 0
    colfill = m.mean(axis=0) > 0.4
    fr = [float(t.mean()) for t in np.array_split(colfill, 3)]
    return sum(1 for f in fr if f > 0.8), min(3.0, sum(fr) / 0.9)


STANCES = ("normal", "nachsetzen", "Abstand halten", "Rückzug")
MISTAKES = {
    "gift": "Im Gift gestorben",
    "mehrere": "Von mehreren Gegnern gleichzeitig erwischt",
    "munition": "Ohne Munition im Kampf",
    "leichtsinn": "Zu aggressiv bei wenig Leben",
    "rueckzug": "Beim Rückzug erwischt",
    "wenig_schaden": "Kaum Schaden gemacht, viel kassiert",
    "nahkampf": "Im Nahkampf unterlegen",
}


# Was die KI gegen einen häufigen Fehler zuerst probiert (Richtung der Änderung pro Einstellung)
GOAL_HINT = dict(
    mehrere=dict(retreat=1),
    leichtsinn=dict(retreat=1, aggr=-1),
    rueckzug=dict(retreat=1),
    wenig_schaden=dict(lead=1),
    nahkampf=dict(range=1),
)
GOAL_WINDOW = 12        # so viele letzte Matches zeigen, was gerade das häufigste Problem ist


def tactic_state(dr, my_hp, t_hp, ammo, n_close):
    """Kampflage als kurzer Schlüssel (bewusst grob, damit schnell gelernt wird):
    Abstand (nah / weiter), eigenes Leben (3 Stufen), Gegnerleben (schwach / fit), Gegner dicht dran (nein / ja)."""
    d = 0 if dr < 1.0 else 1
    h = 0 if my_hp < 0.35 else 1 if my_hp < 0.7 else 2
    t = 0 if t_hp < 0.35 else 1
    n = 1 if n_close >= 1 else 0
    return f"{d}{h}{t}{n}"


ENEMY_STYLES = {"nah": "Nahkämpfer", "mittel": "Mittelstrecke", "fern": "Fernkämpfer"}
STYLE_NEAR, STYLE_FAR = 4.5, 7.5          # Felder: so weit ist der Gegner im Mittel, wenn er mich trifft


def enemy_style(hits):
    """Schätzt den Kampfstil eines Gegners aus den Entfernungen (in Feldern), aus denen er mich getroffen hat.
    Braucht mindestens 2 Treffer. Gibt 'nah', 'mittel', 'fern' oder None zurück."""
    if not hits or len(hits) < 2:
        return None
    h = sorted(hits[-12:])
    med = h[len(h) // 2] if len(h) % 2 else 0.5 * (h[len(h) // 2 - 1] + h[len(h) // 2])
    return "nah" if med <= STYLE_NEAR else "fern" if med >= STYLE_FAR else "mittel"


def style_key(style, cls):
    return f"@{style}/{cls or '?'}" if style else None


def _style_rules(cls, style):
    """Konter-Vorwissen: gegen wen will ich ran, gegen wen Abstand halten? (schwache Startwerte)"""
    short = cls in ("Tank", "Assassin")
    long_ = cls in ("Sniper", "Marksman", "Artillery", "Thrower")
    rules = {}
    for d in (0, 1):
        for h in (0, 1, 2):
            for t in (0, 1):
                for n in (0, 1):
                    r = {}
                    if h >= 1:
                        if style == "fern":
                            if short:
                                r[1], r[2] = 0.22, -0.15            # Fernkämpfer lässt man nicht schießen: ran
                            elif not long_:
                                r[1] = 0.10
                            else:
                                r[2] = -0.05
                        elif style == "nah":
                            if long_:
                                r[2], r[1] = 0.22, -0.18            # Nahkämpfer nicht ranlassen
                            elif not short:
                                r[2], r[1] = 0.10, -0.06
                    if h == 0 and style == "nah":
                        r[3] = 0.15
                    rules[f"{d}{h}{t}{n}"] = r
    return rules


def tactic_label(state):
    d, h, t, n = (int(c) for c in state)
    return (f"Gegner {('nah', 'weiter weg')[d]} · Leben {('niedrig', 'mittel', 'hoch')[h]} · "
            f"Gegner {('schwach', 'fit')[t]}{' · jemand dicht dran' if n else ''}")


def classify_mistake(ctx):
    """ctx: Liste von Dicts der letzten Sekunden vor dem Tod/Matchende. Gibt eine Fehlerart zurück."""
    if not ctx:
        return None
    n = len(ctx)
    if sum(1 for c in ctx if c.get("gas")) >= max(2, n // 3):
        return "gift"
    if sum(1 for c in ctx if c.get("nc", 0) >= 2) >= max(2, n // 2):
        return "mehrere"
    if sum(1 for c in ctx if c.get("am", 3) < 1.0) >= max(2, n // 2):
        return "munition"
    if sum(1 for c in ctx if c.get("ret")) >= max(2, n // 2):
        return "rueckzug"
    if sum(1 for c in ctx if c.get("hp", 1) < 0.5 and not c.get("ret") and c.get("dr", 9) < 1.0) >= max(2, n // 3):
        return "leichtsinn"
    if ctx[-1].get("dealt_low"):
        return "wenig_schaden"
    return "nahkampf"


def find_cubes(img):
    """Power-Würfel (leuchtend magenta-violette Edelsteine) im Showdown erkennen.
    Gemessen an echten Bildern: H 142-150, S > 200, V > 245 (Boden: V ~150, Wände: H 168).
    Gibt eine Liste (x, y, Fläche) in Bildpixeln zurück."""
    h, w = img.shape[:2]
    s = 4
    sm = cv2.resize(img, (w // s, h // s), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(sm, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, (138, 170, 228), (154, 255, 255))
    sh, sw = m.shape
    for fx, fy in (ATTACK, SUPER, GADGET, (0.86, 0.90)):    # nur die Knöpfe selbst, nicht die ganze Ecke
        cv2.circle(m, (int(fx * sw), int(fy * sh)), int(0.055 * sw), 0, -1)
    m[:int(sh * 0.20), :int(sw * 0.30)] = 0          # Anzeige oben links
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    m = cv2.dilate(m, np.ones((3, 3), np.uint8))
    n, _lab, st, cen = cv2.connectedComponentsWithStats(m)
    return [(float(cen[i][0] * s), float(cen[i][1] * s), int(st[i, 4]))
            for i in range(1, n) if 10 <= st[i, 4] <= 400]


def find_gas(img, me):
    """Showdown-Gift (helle, blassgrüne Wolken) erkennen. me = (x, y) der eigenen Figur im Bild.
    Gibt None zurück, wenn kein Gift sichtbar ist, sonst ein Dict:
    inside (steht im Gift), strength 0..1 (wie dicht am Gift), ax/ay (Fluchtrichtung nah),
    gax/gay (Richtung weg vom gesamten Gift), total (Anteil Gift im Bild)."""
    h, w = img.shape[:2]
    sm = cv2.resize(img, (w // 4, h // 4), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(sm, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, (38, 55, 185), (78, 150, 255))
    hs, ws = m.shape
    m[int(hs * 0.82):, int(ws * 0.62):] = 0          # Knöpfe unten rechts nicht mitzählen
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    ys, xs = np.nonzero(m)
    total = len(xs) / float(hs * ws)
    if total < 0.004:
        return None
    mx, my = me[0] / 4.0, me[1] / 4.0
    dx, dy = xs - mx, ys - my
    d = np.hypot(dx, dy) + 1e-6
    r_in, r_near = 0.05 * ws, 0.22 * ws
    f_in = float((d < r_in).sum()) / (math.pi * r_in * r_in)
    sel = d < r_near
    f_near = float(sel.sum()) / (math.pi * r_near * r_near)
    ax = ay = 0.0
    if sel.any():
        wgt = 1.0 / d[sel]
        ax, ay = -float((dx[sel] / d[sel] * wgt).sum()), -float((dy[sel] / d[sel] * wgt).sum())
        n = math.hypot(ax, ay) or 1.0
        ax, ay = ax / n, ay / n
    gx, gy = -float(dx.mean()), -float(dy.mean())
    gn = math.hypot(gx, gy) or 1.0
    return dict(inside=f_in > 0.12, strength=min(1.0, f_near * 5.0), ax=ax, ay=ay,
                gax=gx / gn, gay=gy / gn, total=total)


# ----------------------------------------------------------------------------
# Bot
# ----------------------------------------------------------------------------
def find_yellow_button(img):
    """Sucht den großen gelben Button unten (Spielen / Weiter / Nochmal).
    Gibt (x_mitte, y_mitte, (x, y, breite, höhe)) zurück oder None."""
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, (18, 140, 180), (34, 255, 255))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for c in cnts:
        x, y, bw, bh = cv2.boundingRect(c)
        cx, cy = x + bw / 2, y + bh / 2
        if bw > 0.12 * w and bh > 0.05 * h and 1.5 < bw / bh < 7 and cy > 0.84 * h:
            if best is None or bw * bh > best[0]:
                best = (bw * bh, cx, cy, (x, y, bw, bh))
    return (best[1], best[2], best[3]) if best else None



def find_action_button(img):
    """Sucht unten in der Mitte einen großen, einfarbigen Knopf (gelb, grün oder blau), zum Beispiel „Weiter“ auf dem
    Ergebnisbildschirm. Gibt (x, y) oder None."""
    h, w = img.shape[:2]
    x0, x1, y0, y1 = int(0.25 * w), int(0.98 * w), int(0.78 * h), h      # auch rechts unten: „Nochmal spielen“
    roi = img[y0:y1, x0:x1]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    best = None
    for lo, hi in (((18, 130, 170), (34, 255, 255)), ((45, 120, 140), (85, 255, 255)), ((95, 130, 150), (125, 255, 255))):
        m = cv2.inRange(hsv, lo, hi)
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
        cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in cnts:
            x, y, bw, bh = cv2.boundingRect(c)
            if not (0.10 * w <= bw <= 0.36 * w and 0.05 * h <= bh <= 0.15 * h and 1.5 <= bw / float(bh) <= 6.5):
                continue
            if float(m[y:y + bh, x:x + bw].mean()) / 255.0 < 0.65:
                continue
            if best is None or bw * bh > best[0]:
                best = (bw * bh, x0 + x + bw / 2.0, y0 + y + bh / 2.0)
    return (best[1], best[2]) if best else None


def find_leave_button(img):
    """Sucht den weiß umrandeten „Verlassen“-Knopf unten in der Mitte (erscheint nach „Besiegt“).
    Erkennt den weißen Rahmen mit Text (Füllung egal, leicht gedreht ist ok). Gibt (x_mitte, y_mitte) oder None."""
    h, w = img.shape[:2]
    x0, x1, y0, y1 = int(0.34 * w), int(0.66 * w), int(0.70 * h), int(0.98 * h)
    roi = img[y0:y1, x0:x1]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, (0, 0, 175), (180, 90, 255))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for c in cnts:
        (cx, cy), (rw, rh), _ang = cv2.minAreaRect(c)
        bw, bh = max(rw, rh), min(rw, rh)
        if bh < 1 or not (0.05 * w <= bw <= 0.20 * w and 0.04 * h <= bh <= 0.14 * h and 1.3 <= bw / bh <= 5.0):
            continue
        hull = cv2.convexHull(c)
        if cv2.contourArea(hull) < 0.80 * bw * bh:       # Umriss muss ein gefülltes Rechteck ergeben (kleine Lücken sind ok)
            continue
        fill = np.zeros(m.shape, np.uint8)
        cv2.drawContours(fill, [hull], -1, 255, -1)
        inside = float((m[fill > 0] > 0).mean())          # Rahmen plus Text: nicht leer, nicht ganz weiß
        if not (0.04 <= inside <= 0.55):
            continue
        score = bw * bh
        if best is None or score > best[0]:
            best = (score, x0 + cx, y0 + cy)
    return (best[1], best[2]) if best else None


# ----------------------------------------------------------------------------
# Windows-Direktsteuerung: Bild direkt vom BlueStacks-Fenster, Eingabe per Tastatur und Maus
# ----------------------------------------------------------------------------
VK_NAMES = {"space": 0x20, "shift": 0x10, "ctrl": 0x11, "alt": 0x12, "tab": 0x09, "enter": 0x0D,
            "esc": 0x1B, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27}
DEFAULT_KEYS = dict(k_up="w", k_left="a", k_down="s", k_right="d", k_super="e", k_gadget="f", k_attack="space", k_hyper="shift")
STOP_KEY_VK = 0x78   # F9 stoppt (F8 startet, siehe App._hotkey_tick)
START_KEY_VK = 0x77  # F8


def parse_combo(text):
    """'shift+e' -> [0x10, 0x45]; einzelne Taste -> [vk]; ungültige Teile werden ignoriert."""
    return [vk for vk in (parse_key(x) for x in str(text or "").split("+")) if vk]


def parse_key(name):
    n = str(name or "").strip().lower()
    if not n:
        return 0
    if n in VK_NAMES:
        return VK_NAMES[n]
    if re.fullmatch(r"f([1-9]|1[0-2])", n):
        return 0x70 + int(n[1:]) - 1
    if len(n) == 1:
        return ord(n.upper())
    return 0


class Win32:
    """Dünne Hülle um Windows-Funktionen (user32). Funktioniert nur unter Windows."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.u = ctypes.windll.user32
        u = self.u
        ULONG_PTR = ctypes.c_size_t

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]
        self.INPUT, self.KB, self.MS, self.U = INPUT, KEYBDINPUT, MOUSEINPUT, _U
        u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetAncestor.restype = wintypes.HWND
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self.ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self._tl = threading.local()

    def thread_dpi(self):
        """Pro Thread auf echte Pixel umstellen (ohne die Oberfläche zu verändern)."""
        if getattr(self._tl, "dpi", False):
            return
        try:
            self.u.SetThreadDpiAwarenessContext(self.ct.c_void_p(-4))
        except Exception:
            pass
        self._tl.dpi = True

    def _text(self, hwnd):
        buf = self.ct.create_unicode_buffer(256)
        self.u.GetWindowTextW(hwnd, buf, 256)
        return buf.value

    def _cls(self, hwnd):
        buf = self.ct.create_unicode_buffer(256)
        self.u.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def _rect(self, hwnd):
        r = self.wt.RECT()
        self.u.GetWindowRect(hwnd, ct_byref(self.ct, r))
        return r.left, r.top, r.right - r.left, r.bottom - r.top

    def windows(self):
        out = []

        def cb(hwnd, lp):
            if self.u.IsWindowVisible(hwnd) and not self.u.IsIconic(hwnd):
                t = self._text(hwnd)
                if t:
                    out.append((int(hwnd), t, self._rect(hwnd)))
            return True
        self.u.EnumWindows(self.ENUMPROC(cb), 0)
        return out

    def is_window(self, hwnd):
        return bool(self.u.IsWindow(hwnd))

    def is_iconic(self, hwnd):
        return bool(self.u.IsIconic(hwnd))

    def client_rect(self, hwnd):
        r = self.wt.RECT()
        self.u.GetClientRect(hwnd, ct_byref(self.ct, r))
        pt = self.wt.POINT(0, 0)
        self.u.ClientToScreen(hwnd, ct_byref(self.ct, pt))
        return pt.x, pt.y, r.right - r.left, r.bottom - r.top

    def children(self, hwnd):
        out = []

        def cb(h, lp):
            out.append((int(h), self._cls(h), self._text(h), self._rect(h)))
            return True
        self.u.EnumChildWindows(hwnd, self.ENUMPROC(cb), 0)
        return out

    def foreground_root(self):
        fg = self.u.GetForegroundWindow()
        return int(self.u.GetAncestor(fg, 2) or fg or 0)

    def root_of(self, hwnd):
        return int(self.u.GetAncestor(hwnd, 2) or hwnd)

    def fg_is_ours(self):
        """Steht gerade ein Fenster dieses Programms (zum Beispiel Jason AI selbst) im Vordergrund?"""
        try:
            import ctypes
            pid = ctypes.c_ulong(0)
            self.u.GetWindowThreadProcessId(self.u.GetForegroundWindow(), ctypes.byref(pid))
            return int(pid.value) == os.getpid()
        except Exception:
            return False

    def focus(self, hwnd):
        if self.u.IsIconic(hwnd):
            self.u.ShowWindow(hwnd, 9)
        self.u.SetForegroundWindow(hwnd)

    def key(self, vk, down):
        scan = self.u.MapVirtualKeyW(vk, 0)
        flags = 0x0008 | (0 if down else 0x0002)
        un = self.U()
        un.ki = self.KB(vk, scan, flags, 0, 0)
        inp = self.INPUT(1, un)
        self.u.SendInput(1, ct_byref(self.ct, inp), self.ct.sizeof(self.INPUT))

    def mouse_move(self, x, y):
        self.u.SetCursorPos(int(x), int(y))

    def mouse_button(self, down):
        mi = self.MS(0, 0, 0, 0x0002 if down else 0x0004, 0, 0)
        un = self.U()
        un.mi = mi
        inp = self.INPUT(0, un)
        self.u.SendInput(1, ct_byref(self.ct, inp), self.ct.sizeof(self.INPUT))

    def async_key(self, vk):
        return bool(self.u.GetAsyncKeyState(vk) & 0x8000)

    def grab(self, left, top, w, h):
        import mss
        sct = getattr(self._tl, "sct", None)
        if sct is None:
            sct = self._tl.sct = mss.mss()
        shot = sct.grab({"left": int(left), "top": int(top), "width": int(w), "height": int(h)})
        return cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2BGR)


def ct_byref(ct, obj):
    return ct.byref(obj)


INPUT_SCALE = 1.0          # 0.5 = Schnell-Modus: halb so lange Pausen zwischen Maus- und Tastendrücken


def _nap(sec):
    time.sleep(max(0.008, sec * INPUT_SCALE))


def _timed_input(fn):
    """Misst, wie viel Zeit ein Eingabebefehl braucht (für die Zeitmessung im Status-Tab)."""
    def wrap(self, *a, **k):
        t0 = time.perf_counter()
        try:
            return fn(self, *a, **k)
        finally:
            self.in_acc = getattr(self, "in_acc", 0.0) + (time.perf_counter() - t0)
    wrap.__name__ = fn.__name__
    return wrap


class WinBackend:
    """Gleiche Aufrufe wie Adb, aber über das BlueStacks-Fenster von Windows.
    Bewegung: Tasten W/A/S/D (gehalten), Zielen/Schießen: Maus, Super/Gadget: Tasten."""
    direct = True

    def __init__(self, keys=None, crop=(0, 0, 0, 0), api=None):
        self.api = api or Win32()
        self.keys = dict(DEFAULT_KEYS)
        self.keys.update(keys or {})
        self.crop = tuple(crop)          # links, oben, rechts, unten (Pixel), zusätzlich zur Erkennung
        self.serial = "Windows (BlueStacks-Fenster)"
        self.hwnd = None
        self.area = None
        self.pressed = set()
        self.last_ms = None
        self.err = ""
        self._area_t = 0.0
        self._lock = threading.RLock()

    # ---- Fenster -------------------------------------------------------------
    def find(self):
        self.api.thread_dpi()
        best = None
        for hwnd, title, (l, t, w, h) in self.api.windows():
            if "bluestacks" in title.lower() and w > 300 and h > 200:
                if best is None or w * h > best[1]:
                    best = (hwnd, w * h)
        if best is None:
            self.hwnd, self.area = None, None
            self.err = ("BlueStacks-Fenster nicht gefunden. BlueStacks muss geöffnet und nicht "
                        "minimiert sein.")
            return False
        self.hwnd = best[0]
        self._refresh_area(force=True)
        self.err = ""
        return True

    def _refresh_area(self, force=False):
        now = time.time()
        if not force and now - self._area_t < 1.0 and self.area:
            return self.area
        self._area_t = now
        rect = None
        for h, cls, title, r in self.api.children(self.hwnd):
            if ("plrnative" in cls.lower() or "android" in title.lower()) and r[2] > 200 and r[3] > 150:
                if rect is None or r[2] * r[3] > rect[2] * rect[3]:
                    rect = r
        if rect is None:
            rect = self.api.client_rect(self.hwnd)
        l, t, w, h = rect
        cl, ct_, cr, cb = self.crop
        self.area = (l + cl, t + ct_, max(10, w - cl - cr), max(10, h - ct_ - cb))
        return self.area

    def focus(self):
        if self.hwnd:
            self.api.focus(self.hwnd)

    def has_focus(self):
        return bool(self.hwnd) and self.api.foreground_root() == self.api.root_of(self.hwnd)

    def fg_is_ours(self):
        try:
            return self.api.fg_is_ours()
        except Exception:
            return False

    # ---- gleiche Schnittstelle wie Adb ----------------------------------------------
    def connect(self):
        self.find()

    def devices(self):
        return [self.serial] if self.hwnd and self.api.is_window(self.hwnd) else []

    def auto_connect(self):
        return self.find(), []

    def shell_out(self, cmd):
        return BRAWL_PKG if "dumpsys" in cmd else ""      # im Fensterbetrieb nicht prüfbar

    def screenshot(self):
        self.api.thread_dpi()
        t0 = time.perf_counter()
        try:
            if not self.hwnd or not self.api.is_window(self.hwnd) or self.api.is_iconic(self.hwnd):
                if not self.find():
                    return None
            l, t, w, h = self._refresh_area()
            img = self.api.grab(l, t, w, h)
        except Exception as e:
            self.err = f"Bild holen fehlgeschlagen: {e}"
            return None
        self.last_ms = int((time.perf_counter() - t0) * 1000)
        return img

    def _screen(self, x, y):
        l, t, w, h = self.area
        return l + max(2, min(w - 3, x)), t + max(2, min(h - 3, y))

    def can_input(self):
        return bool(self.hwnd and self.area and self.has_focus())

    @_timed_input
    def tap(self, x, y):
        if not self.can_input():
            return
        sx, sy = self._screen(x, y)
        self.api.mouse_move(sx, sy)
        _nap(0.03)
        self.api.mouse_button(True)
        _nap(0.05)
        self.api.mouse_button(False)

    def swipe(self, *a, **k):          # wird im Fensterbetrieb nicht benutzt
        pass

    # ---- Bewegung (Tasten halten) --------------------------------------------------
    def _set_keys(self, want):
        with self._lock:
            for vk in list(self.pressed - want):
                self.api.key(vk, False)
                self.pressed.discard(vk)
            for vk in want - self.pressed:
                self.api.key(vk, True)
                self.pressed.add(vk)

    def set_move(self, ux, uy):
        if not self.can_input():
            self._set_keys(set())
            return
        k = self.keys
        want = set()
        if ux < -0.38:
            want.add(parse_key(k["k_left"]))
        if ux > 0.38:
            want.add(parse_key(k["k_right"]))
        if uy < -0.38:
            want.add(parse_key(k["k_up"]))
        if uy > 0.38:
            want.add(parse_key(k["k_down"]))
        want.discard(0)
        now_ = time.time()
        if want and want == (self.pressed & self._move_vks()) and now_ - getattr(self, "_resend_t", 0.0) > 1.2:
            self._resend_t = now_                       # kurz loslassen und neu drücken: Taste kommt sicher an
            self._set_keys(self.pressed - want)
        self._set_keys(want | (self.pressed - self._move_vks()))

    def _move_vks(self):
        return {parse_key(self.keys[n]) for n in ("k_up", "k_left", "k_down", "k_right")}

    def stop_move(self):
        self._set_keys(self.pressed - self._move_vks())

    def release_all(self):
        self._set_keys(set())
        try:
            self.api.mouse_button(False)
        except Exception:
            pass

    # ---- Zielen / Schießen / Fähigkeiten --------------------------------------------
    @_timed_input
    def aim_attack(self, tx, ty):
        if not self.can_input():
            return
        sx, sy = self._screen(tx, ty)
        self.api.mouse_move(sx, sy)
        _nap(0.012)
        vk = parse_key(self.keys.get("k_attack", "space"))
        if vk:                                  # Angriffstaste (BlueStacks: Leertaste, Maus zielt)
            self.api.key(vk, True)
            _nap(0.03)
            self.api.key(vk, False)
        else:                                   # Feld leer = linke Maustaste
            self.api.mouse_button(True)
            _nap(0.04)
            self.api.mouse_button(False)

    @_timed_input
    def aim_super(self, tx, ty):
        if not self.can_input():
            return
        vks = parse_combo(self.keys["k_super"])
        if not vks:
            return
        sx, sy = self._screen(tx, ty)
        self.api.mouse_move(sx, sy)
        _nap(0.02)
        for vk in vks:                     # z. B. Shift+E: erst Shift halten, dann E
            self.api.key(vk, True)
            _nap(0.03)
        _nap(0.05)
        for vk in reversed(vks):
            self.api.key(vk, False)

    @_timed_input
    def press_hyper(self):
        vks = parse_combo(self.keys.get("k_hyper", ""))
        if vks and self.can_input():
            for vk in vks:
                self.api.key(vk, True)
            _nap(0.05)
            for vk in reversed(vks):
                self.api.key(vk, False)

    @_timed_input
    def press_gadget(self):
        vk = parse_key(self.keys["k_gadget"])
        if vk and self.can_input():
            self.api.key(vk, True)
            _nap(0.05)
            self.api.key(vk, False)

    def stop_pressed(self):
        try:
            return self.api.async_key(STOP_KEY_VK)
        except Exception:
            return False

    def window_test(self):
        """Speichert, was der Bot vom BlueStacks-Fenster sieht (zur Kontrolle)."""
        img = self.screenshot()
        if img is None:
            return None, self.err or "Kein Bild"
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fenster_test.png")
        ok, buf = cv2.imencode(".png", img)
        if ok:
            with open(path, "wb") as f:
                f.write(buf.tobytes())
        return img, path


def ensure_mss(log=None):
    """Installiert das Bildaufnahme-Paket 'mss', falls es fehlt. Gibt True zurück, wenn vorhanden."""
    import importlib.util
    if importlib.util.find_spec("mss") is not None:
        return True
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):
        alt = exe[:-len("pythonw.exe")] + "python.exe"
        if os.path.exists(alt):
            exe = alt
    try:
        if log:
            log("Installiere Bildaufnahme-Paket (mss) ...")
        subprocess.run([exe, "-m", "pip", "install", "mss"], capture_output=True, timeout=180,
                       creationflags=CREATE_NO_WINDOW)
        importlib.invalidate_caches()
        return importlib.util.find_spec("mss") is not None
    except Exception as e:
        if log:
            log(f"✗ mss konnte nicht installiert werden: {e}")
        return False


def fit_velocity(hist):
    """Geschwindigkeit aus den letzten Positionen (Ausgleichsgerade). Gibt (vx, vy, Verlässlichkeit 0..1) oder None.
    Verlässlichkeit: wie gerade der Gegner läuft (1 = gleichmäßig geradeaus, nahe 0 = Zickzack/ruckartig)."""
    n = len(hist)
    if n < 3:
        return None
    t0 = hist[-1][0]
    ts = [h[0] - t0 for h in hist]
    if ts[0] > -0.12:
        return None
    mt = sum(ts) / n
    den = sum((t - mt) ** 2 for t in ts)
    if den < 1e-6:
        return None
    mx = sum(h[1] for h in hist) / n
    my = sum(h[2] for h in hist) / n
    vx = sum((t - mt) * (h[1] - mx) for t, h in zip(ts, hist)) / den
    vy = sum((t - mt) * (h[2] - my) for t, h in zip(ts, hist)) / den
    # Abweichung von der Geraden
    res = sum(math.hypot(h[1] - (mx + vx * (t - mt)), h[2] - (my + vy * (t - mt))) for t, h in zip(ts, hist)) / n
    spd = math.hypot(vx, vy) * (ts[-1] - ts[0])
    conf = 1.0 / (1.0 + 4.0 * res / max(8.0, spd))
    return vx, vy, max(0.0, min(1.0, conf))


class Tracker:
    """Verfolgt Gegner über mehrere Bilder in Weltkoordinaten (Kamera/Eigenbewegung herausgerechnet):
    Position relativ zu mir, echte Geschwindigkeit, Leben, ob das Ziel stillsteht (z. B. eine Kiste)."""

    def __init__(self):
        self.tracks = []
        self._next = 1

    def reset(self):
        self.tracks, self._next = [], 1

    def update(self, dets, now, w, cam=(0.0, 0.0)):
        """dets: Liste (rx, ry, balkenbreite) relativ zu mir; cam = zurückgelegter Weg der eigenen Figur.
        Gibt die in diesem Bild gesehenen Tracks zurück."""
        gate = 0.16 * w
        for tr in self.tracks:
            tr["seen"] = False
        for rx, ry, bw in sorted(dets, key=lambda d: math.hypot(d[0], d[1])):
            wx, wy = rx + cam[0], ry + cam[1]
            best, bd = None, gate
            for tr in self.tracks:
                if tr["seen"]:
                    continue
                dt = min(0.5, max(0.0, now - tr["t"]))
                d = math.hypot(wx - (tr["wpos"][0] + tr["vel"][0] * dt), wy - (tr["wpos"][1] + tr["vel"][1] * dt))
                if d < bd:
                    best, bd = tr, d
            if best is None:
                self.tracks.append(dict(id=self._next, pos=(rx, ry), wpos=(wx, wy), first=(wx, wy), t0=now,
                                        vel=(0.0, 0.0), t=now, maxw=bw, hp=1.0, age=1, seen=True,
                                        static=False, hist=[(now, wx, wy)], conf=0.0))
                self._next += 1
                continue
            dt = now - best["t"]
            if 0.05 < dt < 1.5:
                raw = ((wx - best["wpos"][0]) / dt, (wy - best["wpos"][1]) / dt)
                best["vel"] = (0.5 * best["vel"][0] + 0.5 * raw[0], 0.5 * best["vel"][1] + 0.5 * raw[1])
            hs = best.setdefault("hist", [])
            hs.append((now, wx, wy))
            while len(hs) > 10 or (len(hs) > 3 and now - hs[0][0] > 0.7):
                hs.pop(0)
            fit = fit_velocity(hs)
            if fit:                                      # Gerade durch die letzten Positionen: ruhiger als zwei Bilder
                best["vel"] = (0.35 * best["vel"][0] + 0.65 * fit[0], 0.35 * best["vel"][1] + 0.65 * fit[1])
                best["conf"] = fit[2]
            best["wpos"], best["pos"], best["t"], best["seen"] = (wx, wy), (rx, ry), now, True
            best["age"] += 1
            best["maxw"] = max(best["maxw"], bw)
            best["hp"] = max(0.0, min(1.0, bw / best["maxw"])) if best["maxw"] else 1.0
            moved = math.hypot(wx - best["first"][0], wy - best["first"][1])
            best["static"] = best["age"] >= 8 and now - best["t0"] > 1.5 and moved < 0.04 * w
        self.tracks = [t for t in self.tracks if t["seen"] or now - t["t"] < 1.2]
        return [t for t in self.tracks if t["seen"]]


# ----------------------------------------------------------------------------
# Profi-Beobachter: misst aus Clips oder Live-Streams, wie gute Spieler laufen und ausweichen
# ----------------------------------------------------------------------------
PRO_W = 640                  # Breite, auf die der beobachtete Bildausschnitt verkleinert wird
PRO_MIN_REV = 40             # so viele Seitenwechsel braucht die KI, bevor sie den Profi-Takt übernimmt


def pro_bars(img):
    """Sucht im Bild den grünen (eigenen) und roten (gegnerischen) Lebensbalken. Gibt ((x, y), (x, y)) oder None je Seite
    zurück, Koordinaten auf PRO_W Breite umgerechnet."""
    h0, w0 = img.shape[:2]
    if w0 < 120 or h0 < 60:
        return None, None
    if w0 != PRO_W:
        img = cv2.resize(img, (PRO_W, max(1, int(h0 * PRO_W / float(w0)))), interpolation=cv2.INTER_AREA)
    hh, ww = img.shape[:2]
    x0, y0 = int(ww * 0.08), int(hh * 0.13)                  # Ränder weglassen: dort liegen Anzeigen und Knöpfe
    img = img[y0:int(hh * 0.88), x0:int(ww * 0.92)]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    res = []
    for m in (cv2.inRange(hsv, (45, 130, 170), (80, 255, 255)),
              cv2.bitwise_or(cv2.inRange(hsv, (0, 150, 150), (8, 255, 255)),
                             cv2.inRange(hsv, (172, 150, 150), (180, 255, 255)))):
        n, _lab, st, cen = cv2.connectedComponentsWithStats(m)
        best = None
        for i in range(1, n):
            x, y, bw, bh, a = st[i]
            if bw >= 7 and 2 <= bh <= 10 and bw / float(bh) >= 3.0 and a >= 14:
                if best is None or a > best[2]:
                    best = (float(x + bw / 2.0), float(y + bh / 2.0), int(a))
        res.append(None if best is None else (best[0] + x0, best[1] + y0))
    return res[0], res[1]


def pro_analyze_run(run):
    """run: Liste (t, gx, gy, rx, ry) über lückenlos erkannte Bilder. Gibt Messwerte zurück oder None.
    Messwerte: Sekunden, Abstände (Anteil der Bildbreite), Seitenwechsel-Abstände (s), Näherung/Entfernung/Ruhe."""
    n = len(run)
    if n < 12:
        return None
    a = [list(x) for x in zip(*run)]
    t = a[0]
    span = t[-1] - t[0]
    if span < 0.5:
        return None
    fps = (n - 1) / span
    k = max(3, int(round(0.17 * fps)) | 1)

    def sm(x):
        pad = k // 2
        xp = [x[0]] * pad + list(x) + [x[-1]] * pad
        return [sum(xp[i:i + k]) / k for i in range(len(x))]
    gx, gy, rx, ry = (sm(a[i]) for i in (1, 2, 3, 4))
    dx = [r - g for r, g in zip(rx, gx)]
    dy = [r - g for r, g in zip(ry, gy)]
    d = [math.hypot(x, y) for x, y in zip(dx, dy)]
    vt, vr = [], []
    for i in range(n - 1):
        dt = t[i + 1] - t[i]
        if dt <= 0:
            vt.append(0.0)
            vr.append(0.0)
            continue
        ux, uy = dx[i] / max(d[i], 1.0), dy[i] / max(d[i], 1.0)
        vdx, vdy = (dx[i + 1] - dx[i]) / dt, (dy[i + 1] - dy[i]) / dt
        vr.append((vdx * ux + vdy * uy) / PRO_W)
        vt.append((-vdx * uy + vdy * ux) / PRO_W)
    ks = max(3, int(round(0.3 * fps)) | 1)
    pad = ks // 2
    vp = [vt[0]] * pad + vt + [vt[-1]] * pad
    vts = [sum(vp[i:i + ks]) / ks for i in range(len(vt))]
    rev, last, lt = [], 0, None
    for i, v in enumerate(vts):
        s = 0 if abs(v) < 0.04 else (1 if v > 0 else -1)
        if s == 0:
            continue
        if last and s != last and lt is not None:
            rev.append(t[i] - lt)
        if s != last:
            lt = t[i]
        last = s
    appr = [sum(1 for v in vr if v < -0.03), sum(1 for v in vr if v > 0.03), sum(1 for v in vr if abs(v) <= 0.03)]
    ds = sorted(x / PRO_W for x in d)
    return dict(sec=span, dist=ds[len(ds) // 2], rev=[round(x, 3) for x in rev if 0.05 < x < 3.0], appr=appr)


class ProStats:
    """Sammelt Messwerte aus einer Folge von Bildern (live oder aus einer Datei)."""

    def __init__(self):
        self.run = []
        self.sec = 0.0
        self.rev = []
        self.dist = []
        self.appr = [0, 0, 0]
        self.frames = 0
        self.seen = 0
        self.bad = 0

    def add(self, t, g, r):
        self.frames += 1
        if g and r and math.hypot(r[0] - g[0], r[1] - g[1]) > 0.55 * PRO_W:
            g = r = None                       # weit weg oder Fehlerkennung (Intro, Menüs): kein Kampfabstand
        if g and r:
            self.seen += 1
            if self.run and t - self.run[-1][0] > 0.35:
                self.flush()
            if self.run:
                lt = self.run[-1]
                if (math.hypot(g[0] - lt[1], g[1] - lt[2]) > 0.30 * PRO_W
                        or math.hypot(r[0] - lt[3], r[1] - lt[4]) > 0.30 * PRO_W):
                    self.bad += 1              # Sprung: meist ein Ausreißer, nur bei Dauer neue Szene
                    if self.bad > 5:
                        self.flush()
                        self.bad = 0
                    else:
                        return
                else:
                    self.bad = 0
            self.run.append((t, g[0], g[1], r[0], r[1]))
            if len(self.run) > 500:
                self.flush()
        elif self.run and t - self.run[-1][0] > 0.35:
            self.flush()

    def flush(self):
        res = pro_analyze_run(self.run) if self.run else None
        self.run = []
        if res:
            self.sec += res["sec"]
            self.rev += res["rev"]
            self.dist.append(res["dist"])
            self.appr = [x + y for x, y in zip(self.appr, res["appr"])]

    def summary(self):
        rv = sorted(self.rev)
        ds = sorted(self.dist)
        tot = float(sum(self.appr)) or 1.0
        return dict(sec=self.sec, n_rev=len(rv), rev_med=rv[len(rv) // 2] if rv else None,
                    dist_med=ds[len(ds) // 2] if ds else None,
                    appr=[x / tot for x in self.appr], vis=self.seen / float(max(1, self.frames)))


def pro_analyze_video(path, stop=None, progress=None, crop_right=0.0):
    """Wertet eine Videodatei aus (ca. 20 Bilder pro Sekunde). Gibt ProStats zurück."""
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise RuntimeError("Video lässt sich nicht öffnen")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    step = max(1, int(round(fps / 20.0)))
    st = ProStats()
    i = 0
    try:
        while True:
            if stop is not None and stop():
                break
            ok = cap.grab()
            if not ok:
                break
            if i % step == 0:
                ok, fr = cap.retrieve()
                if not ok:
                    break
                if crop_right > 0:
                    fr = fr[:, :int(fr.shape[1] * (1.0 - crop_right))]
                g, r = pro_bars(fr)
                st.add(i / fps, g, r)
                if progress and total and (i // step) % 40 == 0:
                    progress(min(1.0, i / total))
            i += 1
    finally:
        cap.release()
    st.flush()
    if progress:
        progress(1.0)
    return st
RESULT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")


def result_fractions(img):
    """Farbanteile im oberen/mittleren Bildbereich: (gelb, rot, blau). Grundlage der Sieg/Niederlage-Erkennung."""
    h, w = img.shape[:2]
    band = img[int(h * 0.05):int(h * 0.60), int(w * 0.10):int(w * 0.90)]
    band = cv2.resize(band, (160, 90), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    hh, ss, vv = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    n = float(hh.size)
    yellow = ((hh >= 18) & (hh <= 34) & (ss > 150) & (vv > 190)).sum() / n
    red = (((hh < 9) | (hh > 170)) & (ss > 150) & (vv > 120)).sum() / n
    blue = ((hh >= 96) & (hh <= 130) & (ss > 110) & (vv > 110)).sum() / n
    return yellow, red, blue


# ----------------------------------------------------------------------------
# Gehirn: lernt nach jedem Match, was bei welchem Brawler besser funktioniert
# ----------------------------------------------------------------------------
BRAIN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gehirn.json")
# Gen: (Standard, Minimum, Maximum, Schrittweite beim Ausprobieren, Anzeigename)
GENES = dict(
    aggr=(0.0, -0.35, 0.35, 0.10, "Angriffslust"),
    range=(1.0, 0.70, 1.35, 0.10, "Kampfabstand"),
    retreat=(0.0, -0.15, 0.15, 0.05, "Rückzug ab Leben"),
    strafe=(1.0, 0.60, 1.80, 0.20, "Ausweichen (Dauer)"),
    lead=(1.0, 0.40, 1.60, 0.20, "Vorhalt beim Zielen"),
    press=(0.40, 0.25, 0.60, 0.05, "Druck ab Gegnerleben"),
)


def default_genes():
    return {k: v[0] for k, v in GENES.items()}


def clamp_genes(g):
    out = default_genes()
    for k, (d, lo, hi, _sg, _n) in GENES.items():
        try:
            out[k] = round(max(lo, min(hi, float(g.get(k, d)))), 3)
        except (TypeError, ValueError):
            out[k] = d
    return out


CAND_BLOCK = 3


def rnd_sign():
    return random.random() < 0.5


def match_score(result, m):
    """0..1: Ergebnis zählt am meisten, dazu Schaden geteilt / bekommen und Überleben."""
    base = {"win": 1.0, "loss": 0.0}.get(result, 0.5)
    dealt, taken = float(m.get("dealt", 0)), float(m.get("taken", 0))
    eff = dealt / (dealt + taken + 0.2)
    surv = 1.0 - min(int(m.get("deaths", 0)), 3) / 3.0
    td = m.get("tdelta")                                     # Trophäenänderung = grobe Platzierung (Showdown: -/+ je nach Rang)
    if td is not None:
        plc = (max(-10.0, min(10.0, float(td))) + 10.0) / 20.0
    else:
        plc = base
    alive = min(float(m.get("dur", 0)), 200.0) / 200.0        # wie lange durchgehalten
    cub = min(int(m.get("cubes", 0)), 8) / 8.0                # eingesammelte Power-Würfel
    return round(0.25 * base + 0.20 * plc + 0.25 * eff + 0.10 * surv + 0.10 * alive + 0.10 * cub, 4)


class Brain:
    """Pro Brawler eine kleine Gruppe von Einstellungen ("Population"). Jede wird über mehrere Matches
    bewertet; die beste (mit Vorsicht gegen Zufallstreffer) wird gespielt und leicht verändert."""

    PRIOR_K = 3          # so viele "Durchschnitts-Matches" zählen als Vorsicht bei wenig Daten
    POP_MAX = 10

    def __init__(self, path=BRAIN_FILE):
        self.path = path
        self.lock = threading.Lock()
        self.mlock = threading.RLock()
        self.data = {"brawlers": {}, "lessons": [], "total": 0, "history": [], "tact": {}, "mistakes": {}, "plays": []}
        self.active = None
        self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get("brawlers"), dict):
                self.data = {"brawlers": d["brawlers"], "lessons": list(d.get("lessons", []))[-60:],
                             "total": int(d.get("total", 0)), "history": list(d.get("history", []))[-400:],
                             "tact": d.get("tact") if isinstance(d.get("tact"), dict) else {},
                             "mistakes": d.get("mistakes") if isinstance(d.get("mistakes"), dict) else {},
                             "plays": list(d.get("plays", []))[-40:],
                             "seeded": d.get("seeded") if isinstance(d.get("seeded"), dict) else {}}
                if isinstance(d.get("goal"), dict) and d["goal"].get("kind"):
                    self.data["goal"] = d["goal"]
                if isinstance(d.get("pro"), dict):
                    self.data["pro"] = d["pro"]
                if isinstance(d.get("goals_done"), int):
                    self.data["goals_done"] = d["goals_done"]
        except Exception:
            pass

    def save(self):
        try:
            with self.lock:
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, ensure_ascii=False, indent=1)
                os.replace(tmp, self.path)
        except Exception:
            pass

    def reset(self):
        self.data = {"brawlers": {}, "lessons": [], "total": 0, "history": [], "tact": {}, "mistakes": {}, "plays": [],
                     "seeded": {}}
        self.active = None
        self.save()

    def entry(self, name):
        e = self.data["brawlers"].setdefault(name, {})
        e.setdefault("matches", 0)
        e.setdefault("wins", 0)
        e.setdefault("losses", 0)
        e.setdefault("tries", 0)
        e.setdefault("accepted", 0)
        e.setdefault("scores", [])
        e.setdefault("rest", 0)
        e.setdefault("next_id", 1)
        e.setdefault("cand", None)
        if not e.get("pop"):
            e["pop"] = [dict(id=0, g=default_genes(), s=[])]
            e["leader"] = 0
        for m in e["pop"]:
            m["g"] = clamp_genes(m.get("g") or {})
        e["best"] = self.member(e, e["leader"])["g"] if self.member(e, e.get("leader")) else default_genes()
        return e

    @staticmethod
    def member(e, mid):
        for m in e["pop"]:
            if m["id"] == mid:
                return m
        return None

    def shrunk(self, e, m):
        """Mittelwert der Bewertungen, bei wenig Daten Richtung Durchschnitt gezogen."""
        sc = e["scores"][-40:]
        prior = sum(sc) / len(sc) if sc else 0.5
        return (sum(m["s"]) + self.PRIOR_K * prior) / (len(m["s"]) + self.PRIOR_K)

    def best_avg(self, e):
        m = self.member(e, e["leader"])
        return self.shrunk(e, m) if m and m["s"] else None

    def _pick_leader(self, e):
        """Gibt True zurück, wenn die beste Einstellung gewechselt hat."""
        cur = self.member(e, e["leader"])
        cands = [m for m in e["pop"] if len(m["s"]) >= CAND_BLOCK]
        if not cands:
            return False
        top = max(cands, key=lambda m: self.shrunk(e, m))
        if top is not cur and (cur is None or self.shrunk(e, top) > self.shrunk(e, cur) + 0.02):
            e["leader"] = top["id"]
            return True
        return False

    def _mutate(self, e, rnd):
        lead = self.member(e, e["leader"])
        g = dict(lead["g"])
        gen = e["accepted"]
        decay = max(0.35, 1.0 / (1.0 + 0.12 * gen))
        hint = e.pop("hint", None) or {}
        goal = self.data.get("goal")
        if not hint and goal and GOAL_HINT.get(goal.get("kind")) and rnd.random() < 0.5:
            hint = dict(GOAL_HINT[goal["kind"]])             # eigenes Lernziel lenkt die Versuche
        explore = self.meta()["explore"]
        keys = list(hint) or rnd.sample(list(GENES), 2)
        for k in keys:
            step = rnd.gauss(0, GENES[k][3] * decay * explore * (2.0 if rnd.random() < 0.15 else 1.0))
            g[k] = g[k] + step + hint.get(k, 0) * GENES[k][3] * 0.7     # Hinweis aus den Fehlern: Richtung
        return clamp_genes(g)

    # ---- Taktik: lernt in jeder Kampfsituation, welche Haltung am besten funktioniert ----
    def _tq(self, name, state):
        return self.data.setdefault("tact", {}).setdefault(name, {}).setdefault(state, {})

    def seed_prior(self, name, cls):
        """Gibt der Taktik das Vorwissen (Klasse, Lebenslage, Gegnerleben) als Startwerte mit.
        Eigene Erfahrung überstimmt das Vorwissen nach wenigen Matches."""
        with self.mlock:
            sd = self.data.setdefault("seeded", {})
            if "*" not in sd:
                sd["*"] = 1
                for st_, acts in _prior_rules("").items():
                    tb = self._tq("*", st_)
                    for a_, mu in acts.items():
                        tb[str(a_)] = [3, 3.0 * mu]
                    if acts:
                        tb.setdefault("0", [3, 0.0])
            for sty in ENEMY_STYLES:
                sk = style_key(sty, cls)
                if sk not in sd:
                    sd[sk] = 1
                    if not self.data.get("tact", {}).get(sk):
                        for st_, acts in _style_rules(cls or "", sty).items():
                            for a_, mu in acts.items():
                                tb = self._tq(sk, st_)
                                tb[str(a_)] = [3, 3.0 * mu]
                                tb.setdefault("0", [3, 0.0])
            if name in sd:
                return
            sd[name] = 1
            if self.data.get("tact", {}).get(name):
                return                                    # hat schon eigene Erfahrung
            for st_, acts in _prior_rules(cls or "").items():
                tb = self._tq(name, st_)
                for a_, mu in acts.items():
                    if abs(mu) >= 0.03:
                        tb[str(a_)] = [4, 4.0 * mu]
                if acts:
                    tb.setdefault("0", [4, 0.0])

    def tact_value(self, name, state, a, mode=None, style=None):
        """Geschätzter Wert einer Haltung. Bei wenig Daten zieht er Richtung Modus-Erfahrung, dann Richtung
        Durchschnitt über alle Brawler (Brawler > Modus > alle)."""
        n, sm = self._tq(name, state).get(str(a), [0, 0.0])
        gn, gs = self._tq("*", state).get(str(a), [0, 0.0])
        pm = gs / gn if gn else 0.0
        extra = 0.0
        if mode:
            mn, ms = self._tq("#" + mode, state).get(str(a), [0, 0.0])
            if mn:
                pm = (ms + 2.0 * pm) / (mn + 2.0)
                extra = min(mn, 12) / 2.0           # viel Modus-Erfahrung zählt, auch wenn der Brawler neu ist
        if style:
            yn, ys = self._tq(style, state).get(str(a), [0, 0.0])
            if yn:
                pm = (ys + 2.0 * pm) / (yn + 2.0)   # Erfahrung gegen diesen Gegnerstil
                extra += min(yn, 12) / 2.0
        return (sm + 2.0 * pm) / (n + 2.0), n + extra

    def tact_choose(self, name, state, allowed, rnd=random, mode=None, style=None):
        with self.mlock:
            tot = sum(self._tq(name, state).get(str(a), [0, 0.0])[0] for a in allowed)
            eps = min(0.6, max(0.05, 0.25 / (1.0 + tot / 15.0)) * self.meta()["explore"])   # anfangs viel ausprobieren, später kaum noch; bei Stillstand wieder mehr
            if len(allowed) > 1 and rnd.random() < eps:
                return rnd.choice(allowed)
            best, bv = 0, self.tact_value(name, state, 0, mode, style)[0]
            for a in allowed:
                if a == 0:
                    continue
                v, n = self.tact_value(name, state, a, mode, style)
                if n >= 3 and v > bv + 0.03:                     # nur wenn deutlich besser als "normal"
                    best, bv = a, v
            return best

    def tact_update(self, name, state, a, r, mode=None, style=None):
        with self.mlock:
            keys = ((name, "*", "#" + mode) if mode else (name, "*")) + ((style,) if style else ())
            for key in keys:
                cell = self._tq(key, state).setdefault(str(a), [0, 0.0])
                cell[0] += 1
                cell[1] += float(r)
                if cell[0] > 200:                                 # alte Erfahrung verblasst langsam
                    cell[0] *= 0.5
                    cell[1] *= 0.5

    def begin(self, name, rnd=random):
        with self.mlock:
            return self._begin(name, rnd)

    def end(self, name, result, m, act=None):
        with self.mlock:
            return self._end(name, result, m, act)

    def _begin(self, name, rnd=random):
        """Wählt die Einstellung für das nächste Match. Gibt (Gene, Art) zurück."""
        e = self.entry(name)
        lead = self.member(e, e["leader"])
        if len(lead["s"]) < CAND_BLOCK:
            mid, kind = lead["id"], "base"
        elif e["cand"] is not None and self.member(e, e["cand"]) and len(self.member(e, e["cand"])["s"]) < CAND_BLOCK:
            mid, kind = e["cand"], "cand"
        elif e["rest"] > 0:
            mid, kind = lead["id"], "best"
        else:
            g = self._mutate(e, rnd)
            mid = e["next_id"]
            e["next_id"] += 1
            e["pop"].append(dict(id=mid, g=g, s=[]))
            e["cand"] = mid
            kind = "cand"
        self.active = dict(name=name, mid=mid, kind=kind)
        return dict(self.member(e, mid)["g"]), kind

    def describe_change(self, name, genes):
        best = self.entry(name)["best"]
        parts = []
        for k, (d, lo, hi, sg, label) in GENES.items():
            if abs(genes[k] - best[k]) > 1e-6:
                parts.append(f"{label} {best[k]:.2f}→{genes[k]:.2f}")
        return ", ".join(parts)

    def _lesson(self, name, text):
        self.data["lessons"].append(dict(t=time.strftime("%d.%m. %H:%M"), brawler=name, text=text))
        self.data["lessons"] = self.data["lessons"][-60:]

    def _end(self, name, result, m, act=None):
        """Wertet ein beendetes Match aus. Gibt die Liste der Lektionen (Texte) zurück.
        act = die beim Matchstart gewählte Einstellung (wichtig, wenn das Ergebnis erst später feststeht)."""
        e = self.entry(name)
        if act is None:
            act = self.active if self.active and self.active["name"] == name else dict(
                name=name, mid=e["leader"], kind="best")
        mem = self.member(e, act["mid"]) or self.member(e, e["leader"])
        score = match_score(result, m)
        out = []
        e["matches"] += 1
        self.data["total"] = self.data.get("total", 0) + 1
        if result == "win":
            e["wins"] += 1
        elif result == "loss":
            e["losses"] += 1
        e["scores"] = (e["scores"] + [score])[-60:]
        mem["s"] = (mem["s"] + [score])[-30:]
        plays = m.get("plays") or []
        if plays:                                                 # Spielzüge dieses Matches merken
            pl = self.data.setdefault("plays", [])
            pl.append(dict(b=name, r=1 if result == "win" else 0 if result == "loss" else None, w=plays[-60:]))
            self.data["plays"] = pl[-40:]
            if result in ("win", "loss"):                         # Ergebnis nachträglich auf die letzten Züge verteilen
                mag = 0.15
                if m.get("tdelta") is not None:                   # große Trophäenänderung = deutlicheres Signal
                    mag = max(0.1, min(0.45, 0.1 + abs(float(m["tdelta"])) * 0.035))
                for st_, a_, _r in plays[-3:]:
                    self.tact_update(name, st_, a_, mag if result == "win" else -mag)
        mk = self.data.setdefault("mistakes", {})
        for kind in (m.get("mk") or []):
            mk[kind] = mk.get(kind, 0) + 1
        hist = self.data.setdefault("history", [])
        hist.append(dict(t=int(time.time()), b=name, r=1 if result == "win" else 0 if result == "loss" else None,
                         s=round(float(score), 3), d=round(float(m.get("dealt", 0)), 3),
                         k=round(float(m.get("taken", 0)), 3), x=int(m.get("deaths", 0)),
                         st=list(m.get("st") or []), mk=list(m.get("mk") or []),
                         c=int(m.get("cubes", 0)), du=int(m.get("dur", 0)), td=m.get("tdelta")))
        self.data["history"] = hist[-400:]
        old_leader = e["leader"]
        if act["kind"] == "cand":
            if len(mem["s"]) >= CAND_BLOCK:
                e["tries"] += 1
                e["cand"], e["rest"] = None, CAND_BLOCK
                before = self.shrunk(e, self.member(e, old_leader))
                diff = self.describe_change(name, mem["g"])
                if self._pick_leader(e):
                    e["accepted"] += 1
                    out.append(f"Neue beste Einstellung ({self.shrunk(e, mem):.2f} statt {before:.2f}): {diff}")
                else:
                    out.append(f"Versuch nicht besser ({self.shrunk(e, mem):.2f} statt {before:.2f}): {diff} - wird nicht übernommen")
        else:
            if e["rest"] > 0 and act["kind"] == "best":
                e["rest"] -= 1
            # Der bisher Beste kann auch absteigen, wenn er nur Glück hatte
            if self._pick_leader(e):
                out.append("Ein früherer Versuch hat sich als besser erwiesen - wechsle zu ihm")
        # Population klein halten: schlechteste fertig bewertete Einstellungen entfernen
        if len(e["pop"]) > self.POP_MAX:
            keep = {e["leader"], e["cand"]}
            pool = [m2 for m2 in e["pop"] if m2["id"] not in keep]
            worst = min(pool, key=lambda m2: self.shrunk(e, m2) if m2["s"] else 9)
            e["pop"] = [m2 for m2 in e["pop"] if m2 is not worst]
        # Lektionen aus den Fehlern: erst wenn dasselbe Problem 3 Matches hintereinander auftritt,
        # gibt es einen Hinweis für den nächsten Versuch (einzelne Matches sind zu zufällig)
        st = e.setdefault("streak", {})
        dealt, taken = float(m.get("dealt", 0)), float(m.get("taken", 0))
        deaths = int(m.get("deaths", 0))
        flags = dict(
            risky=deaths >= 2 or (taken > 1.5 and dealt < taken * 0.7),
            passive=m.get("frames", 0) > 40 and m.get("contact", 0) / max(1, m["frames"]) < 0.2,
            solid=result == "win" and deaths == 0 and taken < 0.6,
            miss=m.get("shots", 0) >= 20 and dealt / m["shots"] < 0.01)
        for k, on in flags.items():
            st[k] = st.get(k, 0) + 1 if on else 0
        hint = e.setdefault("hint", {})
        if st["risky"] >= 3:
            st["risky"] = 0
            hint.update(retreat=1, aggr=-1)
            out.append("3 Matches hintereinander zu viel Schaden kassiert - nächster Versuch: früher zurückziehen")
        if st["solid"] >= 3:
            st["solid"] = 0
            hint.update(aggr=1)
            out.append("3 souveräne Siege hintereinander - nächster Versuch: etwas mutiger")
        if st["passive"] >= 3:
            st["passive"] = 0
            hint.update(aggr=1, range=-1)
            out.append("Wiederholt kaum Gegnerkontakt - nächster Versuch: aktiver nach Gegnern suchen")
        if st["miss"] >= 3:
            st["miss"] = 0
            hint.update(lead=1 if rnd_sign() else -1)
            out.append("Trefferquote dauerhaft niedrig - nächster Versuch: anderer Vorhalt")
        if not hint:
            e.pop("hint", None)
        try:
            out.extend(self._goal_step())
        except Exception:
            pass
        for t in out:
            self._lesson(name, t)
        self.active = None
        self.save()
        return out

    def pro_add(self, st):
        """Übernimmt Messwerte des Profi-Beobachters ins Gedächtnis."""
        sm = st.summary()
        if sm["sec"] < 1.0:
            return
        with self.mlock:
            d = self.data.setdefault("pro", dict(sec=0.0, rev=[], dist=[], appr=[0, 0, 0], runs=0))
            d["sec"] = round(float(d.get("sec", 0.0)) + sm["sec"], 1)
            d["rev"] = (list(d.get("rev", [])) + [round(x, 3) for x in st.rev])[-500:]
            d["dist"] = (list(d.get("dist", [])) + [round(x, 3) for x in st.dist])[-200:]
            d["appr"] = [int(x) + int(y) for x, y in zip(d.get("appr", [0, 0, 0]), st.appr)]
            d["runs"] = int(d.get("runs", 0)) + 1
        self.save()

    def pro_tempo(self):
        """Typische Dauer zwischen zwei Seitenwechseln bei den beobachteten Profis (Sekunden), sonst None."""
        d = self.data.get("pro")
        if not d:
            return None
        rv = sorted(d.get("rev", []))
        if len(rv) < PRO_MIN_REV:
            return None
        return max(0.2, min(0.9, rv[len(rv) // 2] * 1.15))

    def meta(self):
        """Wie läuft das Lernen gerade insgesamt? Bei Stillstand oder Rückschritt probiert die KI mutiger,
        wenn es besser wird, hält sie fest, was funktioniert."""
        h = self.data.get("history") or []
        c = getattr(self, "_meta_c", None)
        if c and c[0] == len(h):
            return c[1]
        sc = [float(x["s"]) for x in h if x.get("s") is not None]
        if len(sc) < 20:
            res = dict(explore=1.0, text="sammelt erste Erfahrung")
        else:
            a = sum(sc[-15:]) / 15.0
            prev = sc[-30:-15] if len(sc) >= 30 else sc[:-15]
            b = sum(prev) / len(prev)
            if a > b + 0.03:
                res = dict(explore=0.8, text="wird besser, hält fest")
            elif a < b - 0.03:
                res = dict(explore=1.5, text="Rückschritt, probiert mehr aus")
            elif len(sc) >= 30:
                res = dict(explore=1.3, text="Stillstand, probiert mutiger")
            else:
                res = dict(explore=1.0, text="gleichbleibend")
        self._meta_c = (len(h), res)
        return res

    def goal_text(self):
        g = self.data.get("goal")
        if not g:
            n = len(self.data.get("history") or [])
            return "sucht sich eins aus, sobald genug Matches da sind" if n < GOAL_WINDOW else "kein häufiges Problem"
        done = max(0, self.data.get("total", 0) - g["start"])
        return f"{MISTAKES.get(g['kind'], g['kind'])} seltener machen (seit {done} Matches)"

    def _goal_step(self):
        """Setzt sich selbst ein Lernziel: das häufigste Problem der letzten Matches. Erreicht, wenn es nur noch
        halb so oft oder fast nie vorkommt; nach 40 Matches ohne Erfolg wird gewechselt."""
        out = []
        h = self.data.get("history") or []
        tot = self.data.get("total", 0)
        g = self.data.get("goal")
        if g:
            n_since = min(len(h), max(0, tot - g["start"]))
            if n_since >= 8:
                rows = h[-n_since:]
                rate = sum(1 for x in rows if g["kind"] in (x.get("mk") or [])) / len(rows)
                if rate <= max(0.1, g["base"] * 0.5):
                    out.append(f"Lernziel erreicht: „{MISTAKES.get(g['kind'], g['kind'])}“ kommt nur noch in {rate * 100:.0f} % der Matches vor (vorher {g['base'] * 100:.0f} %)")
                    self.data["goals_done"] = self.data.get("goals_done", 0) + 1
                    self.data["goal"] = g = None
                elif n_since >= 40:
                    cnt0 = {}
                    for x in h[-GOAL_WINDOW:]:
                        for kd in set(x.get("mk") or []):
                            if kd != g["kind"]:
                                cnt0[kd] = cnt0.get(kd, 0) + 1
                    if cnt0 and max(cnt0.values()) >= 3:      # ein anderes Problem ist gerade dringender
                        out.append(f"Lernziel „{MISTAKES.get(g['kind'], g['kind'])}“ noch nicht erreicht - wechsle zu einem anderen Problem")
                        self.data["skip_goal"] = g["kind"]
                        self.data["goal"] = g = None
                    else:                                       # kein anderes Problem: weiter am selben, neue Messung
                        rate0 = sum(1 for x in h[-GOAL_WINDOW:] if g["kind"] in (x.get("mk") or [])) / float(GOAL_WINDOW)
                        g["start"], g["base"] = tot, round(max(rate0, 0.1), 3)
        if not g and len(h) >= GOAL_WINDOW:
            rows = h[-GOAL_WINDOW:]
            cnt = {}
            for x in rows:
                for kd in set(x.get("mk") or []):
                    cnt[kd] = cnt.get(kd, 0) + 1
            sk = self.data.pop("skip_goal", None)
            if sk and len(cnt) > 1:
                cnt.pop(sk, None)
            if cnt:
                kd, c = max(cnt.items(), key=lambda kv: kv[1])
                if c >= 3:
                    self.data["goal"] = dict(kind=kd, start=tot, base=round(c / float(GOAL_WINDOW), 3))
                    out.append(f"Neues Lernziel: „{MISTAKES.get(kd, kd)}“ seltener machen (kam in {c} der letzten {GOAL_WINDOW} Matches vor)")
        return out

    def level(self):
        n = self.data.get("total", 0)
        for lim, nm in ((10, "Anfänger"), (50, "Lehrling"), (150, "Fortgeschritten"), (400, "Profi")):
            if n < lim:
                return nm
        return "Meister"

    def trend(self, name):
        sc = self.entry(name)["scores"]
        if len(sc) < 6:
            return "noch zu wenig Daten"
        k = min(5, len(sc) // 2)
        a, b2 = sum(sc[-k:]) / k, sum(sc[-2 * k:-k]) / k
        if a > b2 + 0.03:
            return "wird besser ↑"
        if a < b2 - 0.03:
            return "wird schlechter ↓"
        return "gleichbleibend →"


BRAIN = Brain()

# ----------------------------------------------------------------------------
# Bewegungsmessung, Aufnahme von Fehlern
# ----------------------------------------------------------------------------
REC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aufnahmen")
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "protokoll.txt")
SHRINK = 4          # Verkleinerung für die Bewegungsmessung


def small_gray(img, me=None):
    """Kleines Graubild nur aus der Bildmitte (ohne Knöpfe, Joystick und Listen am Rand)."""
    h, w = img.shape[:2]
    x0, x1, y0, y1 = int(0.20 * w), int(0.80 * w), int(0.12 * h), int(0.76 * h)
    g = cv2.resize(img[y0:y1, x0:x1], ((x1 - x0) // SHRINK, (y1 - y0) // SHRINK), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(g, cv2.COLOR_BGR2GRAY)


def estimate_shift(prev, cur):
    """Wie weit hat sich der Hintergrund verschoben (in kleinen Pixeln)? Es werden zwei Ausschnitte links
    und rechts von der Figur im nächsten Bild gesucht. Gibt (sx, sy, Verlässlichkeit 0..1)."""
    hh, ww = prev.shape[:2]
    best = (0, 0, 0.0)
    for fx0, fx1 in ((0.12, 0.40), (0.60, 0.88)):
        x0, x1, y0, y1 = int(fx0 * ww), int(fx1 * ww), int(0.18 * hh), int(0.82 * hh)
        t = prev[y0:y1, x0:x1]
        if t.std() < 4:                                  # fast einfarbig: nicht messbar
            continue
        r = cv2.matchTemplate(cur, t, cv2.TM_CCOEFF_NORMED)
        _, mv, _, loc = cv2.minMaxLoc(r)
        if mv > best[2]:
            fx, fy = float(loc[0]), float(loc[1])
            if 0 < loc[0] < r.shape[1] - 1:                      # Teilpixel-Genauigkeit (Parabel um den Höchstwert)
                l_, c_, r_ = float(r[loc[1], loc[0] - 1]), float(r[loc[1], loc[0]]), float(r[loc[1], loc[0] + 1])
                dn = l_ - 2 * c_ + r_
                if dn < -1e-6:
                    fx += max(-0.5, min(0.5, 0.5 * (l_ - r_) / dn))
            if 0 < loc[1] < r.shape[0] - 1:
                u_, c_, d_ = float(r[loc[1] - 1, loc[0]]), float(r[loc[1], loc[0]]), float(r[loc[1] + 1, loc[0]])
                dn = u_ - 2 * c_ + d_
                if dn < -1e-6:
                    fy += max(-0.5, min(0.5, 0.5 * (u_ - d_) / dn))
            best = (fx - x0, fy - y0, float(mv))
    return best


def find_moving_dots(prev, cur, sx, sy):
    """Kleine Flecken, die gegenüber dem (um die Kameraverschiebung ausgerichteten) letzten Bild heller wurden:
    Kandidaten für Geschosse. Gibt Liste (x, y, Fläche) in kleinen Bildpixeln zurück."""
    M = np.float32([[1, 0, sx], [0, 1, sy]])
    pa = cv2.warpAffine(prev, M, (cur.shape[1], cur.shape[0]), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    d = cv2.GaussianBlur(cv2.subtract(cur, pa), (3, 3), 0)
    m = (d > 34).astype(np.uint8)
    mg = 4
    m[:mg, :] = 0
    m[-mg:, :] = 0
    m[:, :mg] = 0
    m[:, -mg:] = 0
    n, _lab, st, cen = cv2.connectedComponentsWithStats(m)
    return [(float(cen[i][0]), float(cen[i][1]), int(st[i, 4])) for i in range(1, n) if 3 <= st[i, 4] <= 160
            and max(st[i, 2], st[i, 3]) <= 26]


class ProjTracker:
    """Verfolgt kleine helle Flecken in Weltkoordinaten. Ein Fleck, der in mindestens 3 Bildern geradeaus und schnell
    fliegt, gilt als Geschoss."""
    VMIN, VMAX = 0.16, 1.5               # Bildbreiten pro Sekunde

    def __init__(self):
        self.tr = []
        self._n = 1

    def reset(self):
        self.tr, self._n = [], 1

    def update(self, dots, now, w, skip=()):
        """dots: [(wx, wy)] in Weltkoordinaten (Pixel im großen Bild). skip: [(wx, wy, r)] Bereiche, die nicht zählen.
        Gibt die Liste gültiger Geschosse zurück: dict(x, y, vx, vy, n)."""
        used = set()
        for tr in self.tr:
            tr["seen"] = False
        dots = [d for d in dots if not any(math.hypot(d[0] - sx_, d[1] - sy_) < r_ for sx_, sy_, r_ in skip)]
        for tr in sorted(self.tr, key=lambda t: -t["n"]):
            lt, lx, ly = tr["pts"][-1]
            dt = now - lt
            if dt <= 0 or dt > 0.5:
                continue
            if tr["n"] >= 2:
                px_, py_ = lx + tr["v"][0] * dt, ly + tr["v"][1] * dt
                gate = 0.045 * w + 0.12 * math.hypot(*tr["v"]) * dt
            else:
                px_, py_, gate = lx, ly, 0.14 * w
            best, bd = None, gate
            for i, (dx_, dy_) in enumerate(dots):
                if i in used:
                    continue
                d_ = math.hypot(dx_ - px_, dy_ - py_)
                if d_ < bd:
                    best, bd = i, d_
            if best is None:
                continue
            used.add(best)
            tr["pts"].append((now, dots[best][0], dots[best][1]))
            tr["pts"] = tr["pts"][-5:]
            tr["n"] += 1
            tr["seen"] = True
            t0, x0, y0 = tr["pts"][0]
            tl, xl, yl = tr["pts"][-1]
            if tl - t0 > 0.05:
                tr["v"] = ((xl - x0) / (tl - t0), (yl - y0) / (tl - t0))
        for i, (dx_, dy_) in enumerate(dots):
            if i not in used:
                self.tr.append(dict(id=self._n, pts=[(now, dx_, dy_)], v=(0.0, 0.0), n=1, seen=True))
                self._n += 1
        self.tr = [t for t in self.tr if t["seen"] or now - t["pts"][-1][0] < 0.35][-60:]
        out = []
        for tr in self.tr:
            if tr["n"] < 3 or now - tr["pts"][-1][0] > 0.3:
                continue
            vx, vy = tr["v"]
            sp = math.hypot(vx, vy) / w
            if not (self.VMIN <= sp <= self.VMAX):
                continue
            t0, x0, y0 = tr["pts"][0]
            ok = True
            for t_, x_, y_ in tr["pts"][1:-1]:                       # alle Punkte nah an der Geraden?
                f = (t_ - t0)
                if math.hypot(x0 + vx * f - x_, y0 + vy * f - y_) > 0.025 * w:
                    ok = False
                    break
            if ok:                                                    # jedes Teilstück muss gleich schnell und in dieselbe Richtung gehen
                vn = math.hypot(vx, vy) or 1.0
                for (ta, xa, ya), (tb, xb, yb) in zip(tr["pts"][:-1], tr["pts"][1:]):
                    dts = tb - ta
                    seg = math.hypot(xb - xa, yb - ya)
                    if dts <= 0 or seg / dts < 0.6 * self.VMIN * w or ((xb - xa) * vx + (yb - ya) * vy) / (seg * vn + 1e-9) < 0.7:
                        ok = False
                        break
            if ok:
                tl, xl, yl = tr["pts"][-1]
                out.append(dict(x=xl, y=yl, vx=vx, vy=vy, n=tr["n"], t=tl))
        return out


class Recorder:
    """Merkt sich die letzten Bilder und speichert sie bei Fehlern (besiegt, viel Schaden, festgefahren)."""

    def __init__(self):
        self.buf = collections.deque(maxlen=16)
        self.last_add = 0.0
        self.last_save = {}
        self.enabled = True

    def add(self, img, meta, now):
        if not self.enabled or now - self.last_add < 0.25:
            return
        self.last_add = now
        h, w = img.shape[:2]
        sm = cv2.resize(img, (640, max(1, int(640 * h / w))), interpolation=cv2.INTER_AREA)
        ok, b = cv2.imencode(".jpg", sm, [cv2.IMWRITE_JPEG_QUALITY, 55])
        if ok:
            self.buf.append((b.tobytes(), dict(meta, t=round(now, 2))))

    def save(self, reason, now, extra=None):
        if not self.enabled or not self.buf or now - self.last_save.get(reason, -999) < 20:
            return None
        self.last_save[reason] = now
        try:
            d = os.path.join(REC_DIR, time.strftime("%Y%m%d_%H%M%S") + "_" + reason)
            os.makedirs(d, exist_ok=True)
            meta = []
            for i, (jpg, m) in enumerate(list(self.buf)):
                with open(os.path.join(d, f"{i:02d}.jpg"), "wb") as f:
                    f.write(jpg)
                meta.append(dict(m, bild=f"{i:02d}.jpg"))
            with open(os.path.join(d, "info.json"), "w", encoding="utf-8") as f:
                json.dump(dict(grund=reason, extra=extra or {}, bilder=meta), f, ensure_ascii=False, indent=1)
            dirs = sorted(x for x in os.listdir(REC_DIR) if os.path.isdir(os.path.join(REC_DIR, x)))
            for old in dirs[:-40]:
                shutil.rmtree(os.path.join(REC_DIR, old), ignore_errors=True)
            return os.path.basename(d)
        except Exception:
            return None


GEGNER_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gegner_daten")


class EnemySampler:
    """Sammelt kleine Bilder von Gegnern (und der eigenen Figur) für die Brawler-Erkennung.
    Pro Match ein Ordner mit JPG-Ausschnitten und info.json. Keine Spielernamen, nur Bilder der Figuren."""
    PER_TRACK, PER_MATCH, EVERY, KEEP = 6, 60, 1.2, 40

    def __init__(self):
        self.dir = None
        self.info = {}
        self.per = {}
        self.last = {}
        self.n = 0
        self.me_n = 0
        self.me_last = 0.0

    def start(self, mode, brawler):
        self.dir = os.path.join(GEGNER_DIR, time.strftime("%Y%m%d_%H%M%S"))
        self.info = dict(modus=mode, ich=brawler or "", start=time.time(), spuren={}, ergebnis="")
        self.per, self.last, self.n, self.me_n, self.me_last = {}, {}, 0, 0, 0.0

    def _save(self, img, cx, cy, half_w, top, bottom, name):
        h, w = img.shape[:2]
        x0, x1 = int(max(0, cx - half_w)), int(min(w, cx + half_w))
        y0, y1 = int(max(0, cy - top)), int(min(h, cy + bottom))
        if x1 - x0 < 40 or y1 - y0 < 40:
            return False
        ok, buf = cv2.imencode(".jpg", img[y0:y1, x0:x1], [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not ok:
            return False
        os.makedirs(self.dir, exist_ok=True)
        with open(os.path.join(self.dir, name), "wb") as f:
            f.write(buf.tobytes())
        return True

    def add_enemy(self, img, tr, mx, my, now, w):
        if self.dir is None or self.n >= self.PER_MATCH:
            return
        tid = tr["id"]
        if tr.get("static") or tr["age"] < 3 or self.per.get(tid, 0) >= self.PER_TRACK or now - self.last.get(tid, -9) < self.EVERY:
            return
        bw = max(40.0, float(tr.get("maxw", 100.0)))
        cx, cy = mx + tr["pos"][0], my + tr["pos"][1]                 # Mitte der Figur im Bild
        off = 70 * (w / 1920.0)
        k = self.per.get(tid, 0)
        if self._save(img, cx, cy, 0.78 * bw, off + 0.1 * bw, 0.95 * bw, f"g{tid:03d}_{k}.jpg"):
            self.per[tid] = k + 1
            self.last[tid] = now
            self.n += 1
            self.info["spuren"].setdefault(str(tid), []).append(f"g{tid:03d}_{k}.jpg")

    def add_me(self, img, mx, my, gw, now, w):
        if self.dir is None or self.me_n >= 6 or now - self.me_last < 3.0:
            return
        bw = max(40.0, float(gw))
        off = 70 * (w / 1920.0)
        if self._save(img, mx, my, 0.78 * bw, off + 0.1 * bw, 0.95 * bw, f"ich_{self.me_n}.jpg"):
            self.me_n += 1
            self.me_last = now
            self.info.setdefault("ich_bilder", []).append(f"ich_{self.me_n - 1}.jpg")

    def finish(self, result):
        """Match zu Ende: info.json schreiben, leere Ordner entfernen, alte aufräumen. Gibt den Ordner oder None zurück."""
        d, self.dir = self.dir, None
        if d is None or not os.path.isdir(d):
            return None
        self.info["ergebnis"] = result
        self.info["dauer"] = round(time.time() - self.info.get("start", time.time()), 1)
        try:
            with open(os.path.join(d, "info.json"), "w", encoding="utf-8") as f:
                json.dump(self.info, f, ensure_ascii=False, indent=1)
            dirs = sorted(x for x in os.listdir(GEGNER_DIR) if os.path.isdir(os.path.join(GEGNER_DIR, x)))
            for old in dirs[:-self.KEEP]:
                shutil.rmtree(os.path.join(GEGNER_DIR, old), ignore_errors=True)
        except Exception:
            return None
        return d


def fetch_battle_brawlers(tag, key, use_proxy=True, since=0.0):
    """Holt aus dem Kampfprotokoll das neueste Match, das nach 'since' (Unix-Zeit) begann.
    Gibt (dict mit Brawlern und Ergebnis oder None, Fehlertext) zurück. Keine Spielernamen oder Tags."""
    tag = clean_tag(tag)
    key = re.sub(r"\s+", "", key or "")
    if len(tag) < 3 or not key:
        return None, "Tag oder Schlüssel fehlt."
    url = (BS_PROXY if use_proxy else BS_API).format(tag=tag) + "/battlelog"
    try:
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key, "Accept": "application/json",
                                                   "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        return None, str(e)[:120]
    for it in data.get("items", [])[:3]:
        try:
            bt = calendar.timegm(time.strptime(it["battleTime"][:15], "%Y%m%dT%H%M%S"))          # UTC -> Unix
        except Exception:
            continue
        if bt + 600 < since:
            continue
        b = it.get("battle", {})
        players = list(b.get("players", []) or [])
        for team in b.get("teams", []) or []:
            players += list(team)
        names = [str((p.get("brawler") or {}).get("name", "")).upper() for p in players]
        return dict(modus=(it.get("event") or {}).get("mode", b.get("mode", "")), karte=(it.get("event") or {}).get("map", ""),
                    brawler=[n for n in names if n], ergebnis=b.get("result") or b.get("rank"),
                    trophaeen=b.get("trophyChange")), ""
    return None, "Noch kein neues Match im Kampfprotokoll."


def make_enemy_package(dest):
    """Packt die gesammelten Gegnerbilder (ohne Namen, ohne Schlüssel) in eine ZIP-Datei."""
    import zipfile
    n = 0
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_STORED) as z:
        if os.path.isdir(GEGNER_DIR):
            for dname in sorted(x for x in os.listdir(GEGNER_DIR) if os.path.isdir(os.path.join(GEGNER_DIR, x)))[-40:]:
                for fn in os.listdir(os.path.join(GEGNER_DIR, dname)):
                    z.write(os.path.join(GEGNER_DIR, dname, fn), f"{dname}/{fn}")
                    n += 1
    return n


def make_error_package(dest):
    """Packt die neuesten Aufnahmen, das Protokoll und das Gehirn in eine ZIP-Datei."""
    import zipfile
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        if os.path.exists(LOG_FILE):
            try:
                with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
                    z.writestr("protokoll.txt", "".join(f.readlines()[-400:]))
            except Exception:
                pass
        if os.path.exists(BRAIN_FILE):
            z.write(BRAIN_FILE, "gehirn.json")
        try:
            cfg = {k: v for k, v in load_settings().items()
                   if k in ("mode", "range", "super", "control", "crop", "brawler_name", "brawler_class",
                            "k_up", "k_left", "k_down", "k_right", "k_super", "k_gadget", "k_attack", "k_hyper")}
            z.writestr("einstellungen.json", json.dumps(cfg, ensure_ascii=False, indent=1))
        except Exception:
            pass
        if os.path.isdir(REC_DIR):
            dirs = sorted(x for x in os.listdir(REC_DIR) if os.path.isdir(os.path.join(REC_DIR, x)))[-15:]
            for dname in dirs:
                for fn in os.listdir(os.path.join(REC_DIR, dname)):
                    z.write(os.path.join(REC_DIR, dname, fn), f"aufnahmen/{dname}/{fn}")
        rd = RESULT_DIR
        if os.path.isdir(rd):
            for fn in sorted(os.listdir(rd))[-6:]:
                z.write(os.path.join(rd, fn), f"ergebnisbilder/{fn}")
    return dest



class Bot:
    def __init__(self, serial, log):
        self.adb = Adb(serial)
        self.log = log
        self.running = False
        self.paused = False
        self.serial_cb = None
        self.brawler_class = ""
        self.brawler_name = ""
        self.tweak = {}
        self.gadget_kind = ""            # "" = kein Gadget gewählt
        self.tracker = Tracker()
        self._me_maxw = 0.0
        self._mv = (0.0, 0.0, 0.0)
        self._retreating = False
        self._strafe = (1, 0.0)
        self._last_gadget = 0.0
        self._last_seen_enemy = 0.0
        self._moved = False
        self._me_px = (0.0, 0.0)
        self.use_super = True
        self.mode = DEFAULT_MODE
        self.range_frac = 0.22
        self.aggr = 0.5
        self.last_super = 0
        self.last_menu = 0
        self._last_match = 0
        self._in_match = False
        self._other_since = None
        self.on_result = None          # wird mit "win" / "loss" / "unknown" aufgerufen
        self.on_match_start = None     # App: Trophäen-Stand vor dem Match merken
        self.result_resolver = None    # App: Ergebnis per Trophäen bestimmen (res, callback)
        self._match_first = None
        self._last_match_frame = 0
        self._menu_first = None
        self._votes = [0, 0]
        self.brain = BRAIN
        self.learn = True
        self.aimbot = True
        self._super_det = False
        self._leave_n = 0
        self._last_leave = 0.0
        self._last_post = 0.0
        self._menu_run0 = None
        self._menu_taps = 0
        self._nofocus_t = None
        self._nofocus_logged = False
        self._style_logged = set()
        self._proj_tr = ProjTracker()
        self._proj = []
        self._shift_info = None
        self._proj_log = 0.0
        self.dodge_proj = True
        self._blk_ev = []
        self._last_recover = 0.0
        self.pro_use = True
        self.genes = default_genes()
        self._m = self._new_metrics()
        self._prev_hp = None
        self._last_hp = {}
        self._bar_lost = None
        self._last_hyper = 0.0
        self._gas = None
        self._gas_log = 0.0
        self._ammo = 3.0                # geschätzte/gelesene Munition (Segmente)
        self._ammo_seen = False         # wurde der Munitionsbalken in diesem Match schon erkannt?
        self._ammo_zero = 0
        self._ammo_t = 0.0
        self._last_shot = 0.0
        self.rec = Recorder()
        self.record = True
        self.collect = True
        self.sampler = EnemySampler()
        self.battle_cb = None            # App: holt nach dem Match die Brawler-Liste aus dem Kampfprotokoll
        self._last_img = None
        self._prev_gray = None
        self._prev_cmd = None
        self._blocked = None            # (ux, uy, bis_wann): in diese Richtung geht es nicht weiter
        self._blk_n = 0
        self._slide_side = 1
        self._spd_samples = []
        self._mode = (True, 0.0)
        self._cube_goal = None
        self._cube_skip = []
        self._cubes_n = 0
        self._tw = None                 # laufendes Taktik-Fenster
        self._ctx = []                  # Lage der letzten Sekunden (für die Fehleranalyse)
        self._cam = (0.0, 0.0)          # zurückgelegter Weg der eigenen Figur in dieser Runde (Pixel)
        self._walls = []                # gemerkte Hindernisse (Welt-X, Welt-Y, Zeit)
        self._w_last = None
        self._threats = []              # Gegner dieses Bildes für die Wegwahl
        self._steer_on = True
        self._prev_me = None
        self._lock_id = None
        self._shot_id = None
        self._blind = {}
        self._hit_t = 0.0
        self._dmg = collections.deque(maxlen=30)
        self._dt = 0.0                  # gemessene Dauer eines Durchlaufs (geglättet)
        # Status für die Anzeige
        self.s = dict(connected=None, state="–", enemies=0, matches=0,
                      action="–", error="–", ready=None, started=None, my_hp=None, t_hp=None)

    def apply_mode(self, name):
        p = MODES.get(name, MODES[DEFAULT_MODE])
        self.mode = name
        self.tweak = tweak_for(self.brawler_name)
        self.range_frac, self.aggr = profile_for(name, self.brawler_class, self.brawler_name)
        self.use_super = p["super"]

    @staticmethod
    def _new_metrics():
        return dict(dealt=0.0, taken=0.0, deaths=0, shots=0, frames=0, contact=0, plays=[], mk=[], st=[0, 0, 0, 0], cubes=0)

    def _reset_match(self):
        self.last_super = time.time()
        self._last_gadget = time.time()
        self._last_hyper = time.time()
        self.tracker.reset()
        self._me_maxw = 0.0
        self._retreating = False
        self._gas = None
        self._cube_goal = None            # (wx, wy, seit, beste_Distanz)
        self._cube_skip = []              # unerreichbare Würfel: (wx, wy, bis)
        self._style_logged = set()
        self._proj_tr.reset()
        self._proj = []
        self._cubes_n = 0
        self._tw = None
        self._ctx = []
        self._ammo = 3.0
        self._ammo_seen = False
        self._ammo_zero = 0
        self._ammo_t = time.time()
        self._last_shot = 0.0
        self._prev_gray = None
        self._prev_cmd = None
        self._blocked = None
        self._blk_n = 0
        self._spd_samples = []
        self._cam = (0.0, 0.0)
        self._walls = []
        self._prev_me = None
        self._lock_id = None
        self._shot_id = None
        self._blind = {}
        self._hit_t = 0.0
        self._dmg.clear()
        self._m = self._new_metrics()
        self._prev_hp = None
        self._last_hp = {}
        self._bar_lost = None
        if self.learn:
            try:
                name = self.brawler_name or "Unbekannt"
                self.brain.seed_prior(name, self.brawler_class)
                self.genes, kind = self.brain.begin(name)
                if kind == "cand":
                    self.log("🧠 Neues Match - ich probiere etwas aus: " + self.brain.describe_change(name, self.genes))
                elif kind == "base":
                    self.log("🧠 Neues Match - erste Einstellung für diesen Brawler (Ausgangswert)")
                else:
                    self.log("🧠 Neues Match - ich spiele meine bisher beste Einstellung")
            except Exception:
                self.genes = default_genes()
        else:
            self.genes = default_genes()

    def _learn_from_match(self, res, dur, snap=None):
        if not self.learn:
            return
        snap = snap or dict(m=dict(self._m), act=None, name=self.brawler_name or "Unbekannt",
                            spd=list(self._spd_samples))
        m = dict(snap["m"])
        m["dur"] = dur
        try:
            name = snap["name"]
            if len(snap["spd"]) >= 20:                         # gemessenes Lauftempo festhalten
                sm = sorted(snap["spd"])
                top = sm[len(sm) // 2:]
                val = top[len(top) // 2]
                if 0.04 <= val <= 0.2:
                    e0 = self.brain.entry(name)
                    e0["spd"] = round(0.7 * e0["spd"] + 0.3 * val, 4) if e0.get("spd") else round(val, 4)
            if res == "loss" and snap.get("act") is None:
                self._clip("niederlage")
            td, self._tdelta = getattr(self, "_tdelta", None), None
            if td is not None:
                m["tdelta"] = td
            lessons = self.brain.end(name, res, m, snap.get("act"))
            extra = f", Würfel {m.get('cubes', 0)}, Dauer {int(dur)} s" + (f", Trophäen {td:+d}" if td is not None else "")
            self.log(f"🧠 Match ausgewertet: {({'win':'Sieg','loss':'Niederlage'}).get(res,'unklar')} | "
                     f"Schaden gemacht {m['dealt']:.1f}, kassiert {m['taken']:.1f}, besiegt {m['deaths']}x{extra}")
            for t in lessons:
                self.log("🧠 Gelernt: " + t)
        except Exception as e:
            self.log(f"Lernen fehlgeschlagen: {e}")

    def get_state(self, img):
        """'menu' = gelber Button da (Lobby/Ergebnis), 'match' = grüner Balken, sonst 'other'."""
        btn = find_yellow_button(img)
        if btn:
            return "menu", btn
        if find_bars(img, "green"):
            return "match", None
        return "other", None

    def pt(self, frac, size):
        return frac[0] * size[0], frac[1] * size[1]

    # ---- Ergebnis (Sieg / Niederlage) ------------------------------------
    def _vote(self, img):
        y, r, b = result_fractions(img)
        good = y + b
        if good > 0.05 and good > r * 1.5:
            self._votes[0] += 1
        elif r > 0.05 and r > good * 1.5:
            self._votes[1] += 1
        return y, r, b

    def _finish_result(self, img):
        first, last = self._match_first, self._last_match_frame
        self._match_first = None
        self._menu_first = None
        win, loss = self._votes
        self._votes = [0, 0]
        if first is None or last - first < 20:       # zu kurz: kein echtes Match
            return
        if win >= 2 and win > loss * 1.5:
            res = "win"
        elif loss >= 2 and loss > win * 1.5:
            res = "loss"
        else:
            res = "unknown"
        dur = last - first
        try:
            sd = self.sampler.finish(res)
            if sd and self.battle_cb:
                self.battle_cb(sd, first)
        except Exception:
            pass
        self._tactic_close(last)
        if res == "loss" and not self._m["mk"] and self._ctx:
            self._note_mistake(self._ctx[-1]["t"], "ende")
        snap = dict(m=dict(self._m), act=dict(self.brain.active) if self.brain.active else None,
                    name=self.brawler_name or "Unbekannt", spd=list(self._spd_samples))
        try:
            y, r, b = result_fractions(img)
            os.makedirs(RESULT_DIR, exist_ok=True)
            name = f"{time.strftime('%Y%m%d_%H%M%S')}_{res}_y{y:.2f}_r{r:.2f}_b{b:.2f}.jpg"
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 70])
            if ok:
                with open(os.path.join(RESULT_DIR, name), "wb") as f:
                    f.write(buf.tobytes())
            files = sorted(os.listdir(RESULT_DIR))
            for old in files[:-40]:
                os.remove(os.path.join(RESULT_DIR, old))
        except Exception:
            pass

        def fin(final):
            self._learn_from_match(final, dur, snap)
            if self.on_result:
                self.on_result(final)
        if self.result_resolver:
            try:
                self.result_resolver(res, fin)
                return
            except Exception as e:
                self.log(f"Trophäen-Auswertung nicht möglich: {e}")
        fin(res)

    def set_backend(self, kind, serial="", keys=None, crop=(0, 0, 0, 0)):
        """'adb' (Handy-Eingabe über ADB) oder 'win' (Tastatur/Maus im BlueStacks-Fenster)."""
        if kind == "win":
            if isinstance(self.adb, WinBackend):
                self.adb.keys.update(keys or {})
                self.adb.crop = tuple(crop)
            else:
                try:
                    self.adb = WinBackend(keys, crop)
                except Exception as e:      # z. B. kein Windows
                    self.log(f"✗ Fenster-Steuerung nicht möglich: {e}")
        elif isinstance(self.adb, WinBackend):
            self.adb.release_all()
            self.adb = Adb(serial)

    @property
    def direct(self):
        return bool(getattr(self.adb, "direct", False))

    def _tactic_close(self, now):
        """Beendet das laufende Taktik-Fenster und lernt aus seinem Ergebnis."""
        tw, self._tw = self._tw, None
        if not tw or not self.learn:
            return
        m = self._m
        dd = m["dealt"] - tw["m0"][0]
        tk = m["taken"] - tw["m0"][1]
        dth = m["deaths"] - tw["m0"][2]
        cb = m.get("cubes", 0) - (tw["m0"][3] if len(tw["m0"]) > 3 else m.get("cubes", 0))
        r = max(-1.5, min(1.5, dd - 1.2 * tk - 0.5 * dth + 0.25 * cb))
        try:
            self.brain.tact_update(tw["name"], tw["s"], tw["a"], r, tw.get("mode"), tw.get("style"))
        except Exception:
            return
        m["plays"].append([tw["s"], tw["a"], round(r, 2)])
        if len(m["plays"]) > 80:
            del m["plays"][:-80]
        if dth > 0:                               # der Zug davor war wohl mitschuld
            prev = m["plays"][-2] if len(m["plays"]) >= 2 else None
            if prev:
                self.brain.tact_update(tw["name"], prev[0], prev[1], -0.4, tw.get("mode"), tw.get("style"))

    def _tactic(self, now, dist, want, my_hp, t_hp, n_close, style=None):
        """Wählt für ca. 1,4 s eine Haltung (0 normal, 1 nachsetzen, 2 Abstand, 3 Rückzug)."""
        if not self.learn:
            return 0
        tw = self._tw
        if tw and now - tw["t"] < 1.4:
            return tw["a"]
        self._tactic_close(now)
        name = self.brawler_name or "Unbekannt"
        st = tactic_state(dist / max(1.0, want), my_hp, t_hp, self._ammo, n_close)
        allowed = [0, 2]
        if my_hp > 0.4:
            allowed.append(1)
        if my_hp < 0.75:
            allowed.append(3)
        try:
            a = self.brain.tact_choose(name, st, allowed, mode=self.mode, style=style)
        except Exception:
            a = 0
        self._tw = dict(t=now, s=st, a=a, name=name, mode=self.mode, style=style, m0=(self._m["dealt"], self._m["taken"], self._m["deaths"], self._m.get("cubes", 0)))
        self._m["st"][a] += 1
        return a

    def _note_mistake(self, now, why_end):
        """Analysiert die letzten Sekunden vor einem Tod / Matchende und merkt die Fehlerart."""
        ctx = [c for c in self._ctx if now - c["t"] < 4.0] or self._ctx[-6:]
        if ctx:
            ctx[-1]["dealt_low"] = (self._m["dealt"] - self._m.get("_d0", 0.0)) < 0.05 and self._m["taken"] > 0.3
        kind = classify_mistake(ctx)
        if kind:
            self._m["mk"].append(kind)
            self.log(f"🧠 Fehler erkannt: {MISTAKES.get(kind, kind)}")

    def _search_heading(self, now):
        """Feste Laufrichtung für die Suche. Die Kamera folgt der Figur, also ist „zur Bildmitte“ immer ungefähr null.
        Wir bleiben 3 bis 5 s auf einem Kurs und drehen früher ab, wenn eine Wand im Weg ist oder wir kaum vorankommen."""
        sh = getattr(self, "_srch", None)
        cx, cy = self._cam
        bl = self._blocked
        turn = False
        if sh is None or now > sh["until"]:
            turn = True
        elif bl and now < bl[2] and sh["ux"] * bl[0] + sh["uy"] * bl[1] > 0.3:
            turn = True
        elif now - sh["t0"] > 1.6 and math.hypot(cx - sh["c0"][0], cy - sh["c0"][1]) < 0.03 * float(self._w_last or 1280):
            turn = True                                     # 1,6 s gelaufen, kaum bewegt: stecken geblieben
        if turn:
            if sh is None:
                a = random.uniform(0, 2 * math.pi)
            else:
                a = math.atan2(sh["uy"], sh["ux"]) + random.choice((-1, 1)) * random.uniform(0.7, 2.2)
            sh = dict(ux=math.cos(a), uy=math.sin(a), until=now + random.uniform(3.0, 5.0), t0=now, c0=(cx, cy))
            self._srch = sh
        return sh["ux"] * 300.0, sh["uy"] * 300.0

    def _go_cube(self, img, now, w, mx, my, size, danger):
        """Nächsten Power-Würfel ansteuern. True, wenn gelaufen wurde."""
        try:
            cubes = find_cubes(img)
        except Exception:
            return False
        self._cubes_n = len(cubes)
        self.s["cubes"] = len(cubes)
        self._cube_skip = [c for c in self._cube_skip if c[2] > now]
        cx0, cy0 = self._cam
        best = None
        for x, y, _a in cubes:
            rx, ry = x - mx, y - my
            d = math.hypot(rx, ry)
            if d < 0.012 * w or d > 0.55 * w:
                continue
            wx, wy = rx + cx0, ry + cy0
            if any(math.hypot(wx - sx, wy - sy) < 0.05 * w for sx, sy, _u in self._cube_skip):
                continue
            if best is None or d < best[0]:
                best = (d, rx, ry, wx, wy)
        if best is None:
            self._cube_goal = None
            return False
        d, rx, ry, wx, wy = best
        gl = self._cube_goal
        if gl is not None and d < 0.035 * w and math.hypot(wx - gl[0], wy - gl[1]) < 0.06 * w:
            self._m["cubes"] = self._m.get("cubes", 0) + 1       # Würfel erreicht: zählt als eingesammelt
            self._cube_skip.append((wx, wy, now + 6.0))
            self._cube_goal = None
            return False
        if gl is None or math.hypot(wx - gl[0], wy - gl[1]) > 0.06 * w:
            self._cube_goal = [wx, wy, now, d]
        else:
            if d < gl[3] - 0.01 * w:
                gl[3] = d
                gl[2] = now                       # kommt näher: Zeit zurücksetzen
            elif now - gl[2] > 3.5:               # kommt nicht näher: Wand? aufgeben
                self._cube_skip.append((wx, wy, now + 10.0))
                self._cube_goal = None
                return False
        if danger:
            return False
        self.s["action"] = f"Sammle Power-Würfel ({len(cubes)} sichtbar)"
        self.move(rx, ry, size, 300)
        return True

    def _proj_update(self, img, now, w, mx, my):
        """Sucht Geschosse im Bild und merkt die, die auf mich zufliegen (relative Lage, Weltgeschwindigkeit)."""
        info = self._shift_info
        if not self.dodge_proj or info is None:
            self._proj = []
            return
        prev, cur, sx, sy = info
        dots = find_moving_dots(prev, cur, sx, sy)
        if len(dots) > 40:                                  # Bild wackelt oder Effekte überall: nichts glauben
            self._proj = []
            return
        h_, w_ = img.shape[:2]
        x0f, y0f = int(0.20 * w_), int(0.12 * h_)
        cx, cy = self._cam
        world = [(x0f + d[0] * SHRINK - mx + cx, y0f + d[1] * SHRINK - my + cy) for d in dots]
        skip = [(cx, cy, 0.055 * w)]                         # um die eigene Figur herum
        for t_ in self.tracker.tracks:
            if t_["seen"] or now - t_["t"] < 0.4:
                skip.append((t_["wpos"][0], t_["wpos"][1], 0.06 * w))
        projs = self._proj_tr.update(world, now, w, skip)
        keep = []
        for p_ in projs:
            rx, ry = p_["x"] - cx, p_["y"] - cy                    # relativ zu mir jetzt
            vx, vy = p_["vx"], p_["vy"]
            d0 = math.hypot(rx, ry)
            if d0 > 0.6 * w or d0 < 0.03 * w:
                continue
            if rx * vx + ry * vy >= 0:                            # fliegt weg von mir (zum Beispiel mein eigener Schuss)
                continue
            keep.append(dict(rx=rx, ry=ry, vx=vx, vy=vy))
        self._proj = keep
        if keep:
            self._m["proj"] = self._m.get("proj", 0) + 1
            if now - self._proj_log > 5.0:
                self._proj_log = now
                self.log(f"Geschoss erkannt - weiche aus ({len(keep)})")

    def _pen(self, hx, hy, w, now):
        """Wie gefährlich ist es, in Richtung (hx, hy) zu laufen? Nähe zu Gegnern (besonders mehreren) und gemerkte Wände."""
        L2 = 0.18 * w                                      # so weit schaut die Wegwahl voraus
        pen = 0.0
        for e in self._threats:
            ex, ey = e["x"], e["y"]
            d0 = math.hypot(ex, ey)
            t = max(0.0, min(L2, ex * hx + ey * hy))
            dmin = math.hypot(ex - hx * t, ey - hy * t)        # engste Annäherung auf dem geplanten Weg
            cl = 0.6 * e["r"]
            start = min(d0, cl)
            if dmin < start:
                pen += e["k"] * 1.5 * (start - dmin) / cl
        if self._proj:                                      # fliegende Geschosse: Bahn nicht kreuzen
            sp = self._speed(w)
            R = 0.05 * w
            for p_ in self._proj:
                best = 1e9
                for k in range(1, 21):
                    t = 0.05 * k
                    dx_ = p_["rx"] + (p_["vx"] - hx * sp) * t
                    dy_ = p_["ry"] + (p_["vy"] - hy * sp) * t
                    d_ = math.hypot(dx_, dy_)
                    if d_ < best:
                        best = d_
                if best < R:
                    pen += 1.8 * (1.0 - best / R)
        cx, cy = self._cam
        reach = 0.13 * w
        for wx, wy, t in self._walls:
            if now - t > 90:
                continue
            px, py = wx - cx, wy - cy
            tt = max(0.0, min(reach, px * hx + py * hy))               # nächster Punkt auf dem Weg nach vorn
            d = math.hypot(px - hx * tt, py - hy * tt)
            if d < 0.05 * w:
                pen += 1.2 * (1.0 - d / (0.05 * w))
        return pen

    def _steer(self, ux, uy, w, now):
        """Wählt aus 16 Richtungen die beste: möglichst nah an der Absicht, aber nicht in Gegnergruppen, nicht in
        bekannte Wände, mit Vorliebe für die bisherige Richtung (kein Zittern)."""
        if not self._steer_on or not (self._threats or self._walls or self._proj):
            return ux, uy
        base_pen = self._pen(ux, uy, w, now)
        pc = self._prev_cmd
        best, bs = (ux, uy), None
        for i in range(16):
            a = i * math.pi / 8.0
            hx, hy = math.cos(a), math.sin(a)
            c = hx * ux + hy * uy
            if c < -0.05:
                continue                                  # nie in die Gegenrichtung der Absicht
            sc = 1.6 * c - self._pen(hx, hy, w, now)
            if pc and now - pc[2] < 0.5:
                sc += 0.7 * (hx * pc[0] + hy * pc[1])
            if bs is None or sc > bs:
                best, bs = (hx, hy), sc
        if bs is None:
            return ux, uy
        # nur abweichen, wenn die Absicht wirklich Gefahr birgt
        if base_pen < 0.35:
            return ux, uy
        return best

    def move(self, dx, dy, size, ms=250):
        now = time.time()
        n = math.hypot(dx, dy) or 1
        ux, uy = dx / n, dy / n
        urgent = False
        g = self._gas
        if g and (g["inside"] or g["strength"] > 0.15):      # Gift meiden
            if g["inside"]:
                ux, uy = (g["ax"] or g["gax"]), (g["ay"] or g["gay"])
                urgent = True
            else:
                k = 2.0 * g["strength"]
                ux, uy = ux + g["ax"] * k, uy + g["ay"] * k
            m = math.hypot(ux, uy) or 1.0
            ux, uy = ux / m, uy / m
        if not urgent:
            try:
                ux, uy = self._steer(ux, uy, float(self._w_last or 1280), now)
            except Exception:
                pass
        pc = self._prev_cmd                                  # Glättung: nicht jedes Bild die Richtung wechseln
        if self.direct and not urgent and pc and now - pc[2] < 0.4:
            sx_, sy_ = 0.5 * ux + 0.5 * pc[0], 0.5 * uy + 0.5 * pc[1]
            m = math.hypot(sx_, sy_)
            if m > 0.25:
                ux, uy = sx_ / m, sy_ / m
        bl = self._blocked                                    # Wand voraus: seitlich daran entlang gleiten
        if bl and now < bl[2]:
            dot = ux * bl[0] + uy * bl[1]
            if dot > 0.3:
                vx, vy = ux - dot * bl[0], uy - dot * bl[1]
                if math.hypot(vx, vy) < 0.35:
                    vx, vy = -bl[1] * self._slide_side, bl[0] * self._slide_side
                m = math.hypot(vx, vy) or 1.0
                ux, uy = vx / m, vy / m
        self._mv = (ux, uy, now)
        self._prev_cmd = (ux, uy, now)
        self._moved = True
        if self.direct:
            self.adb.set_move(ux, uy)
            return
        jx, jy = self.pt(JOYSTICK, size)
        r = JOY_RADIUS * size[0]
        self.adb.swipe(jx, jy, jx + ux * r, jy + uy * r, ms)

    def _speed(self, w):
        """Lauftempo in Pixel pro Sekunde: gemessen (wenn schon bekannt), sonst geschätzt."""
        try:
            e = self.brain.data["brawlers"].get(self.brawler_name or "Unbekannt")
            if e and e.get("spd"):
                return float(e["spd"]) * w
        except Exception:
            pass
        return SPEED_FRAC.get(self.tweak.get("spd", "normal"), 0.105) * w

    def _motion(self, img, now, w):
        """Misst per Bildverschiebung, ob die Figur wirklich läuft. Läuft sie nicht, obwohl sie soll,
        steckt sie an einer Wand fest: dann gleitet der Bot seitlich daran entlang."""
        gray = small_gray(img)
        prev, self._prev_gray = self._prev_gray, (gray, now)
        cmd = self._prev_cmd
        pme, self._prev_me = self._prev_me, self._me_px
        if prev is None or prev[0].shape != gray.shape:
            self._blk_n = 0
            return
        dtc = now - prev[1]
        measured = False
        self._shift_info = None
        if 0.03 < dtc < 0.8:                              # Eigenweg aus Bildverschiebung + Verschiebung der Figur im Bild
            sx0, sy0, resp0 = estimate_shift(prev[0], gray)
            if resp0 >= 0.5:
                dx_ = -sx0 * float(SHRINK) + ((self._me_px[0] - pme[0]) if pme else 0.0)
                dy_ = -sy0 * float(SHRINK) + ((self._me_px[1] - pme[1]) if pme else 0.0)
                self._cam = (self._cam[0] + dx_, self._cam[1] + dy_)
                measured = True
                self._shift_info = (prev[0], gray, sx0, sy0)
        if not measured and cmd is not None and 0.03 < dtc < 0.8 and now - cmd[2] < 0.7 \
                and not (self._blocked and now < self._blocked[2]):
            sp = self._speed(w) * dtc                      # nicht messbar: Befehl annehmen
            self._cam = (self._cam[0] + cmd[0] * sp, self._cam[1] + cmd[1] * sp)
        if cmd is None:
            self._blk_n = 0
            return
        dt = now - prev[1]
        if dt < 0.03 or dt > 0.6 or cmd[2] < prev[1] - 0.05 or now - cmd[2] > 0.7:
            self._blk_n = 0
            return
        sx, sy, resp = estimate_shift(prev[0], gray)
        if resp < 0.5:
            self._blk_n = 0
            return
        mvx, mvy = -sx * float(SHRINK), -sy * float(SHRINK)                      # Bild läuft entgegengesetzt zur Figur
        along = mvx * cmd[0] + mvy * cmd[1]
        exp = self._speed(w) * dt
        if along < 0.25 * exp:
            self._blk_n += 1
        else:
            self._blk_n = 0
            self._spd_samples.append(min(0.25, math.hypot(mvx, mvy) / dt / w))
            self._spd_samples = self._spd_samples[-300:]
        if self._blk_n >= 3:
            self._blk_n = 0
            if self._blocked and now - self._blocked[3] < 2.0:
                self._slide_side = -self._slide_side
            self._blocked = (cmd[0], cmd[1], now + 1.2, now)
            self._walls.append((self._cam[0] + cmd[0] * 0.05 * w, self._cam[1] + cmd[1] * 0.05 * w, now))
            self._walls = [x for x in self._walls if now - x[2] < 90][-40:]
            self.s["action"] = "Wand voraus - gleite seitlich"
            self._clip("festgefahren")
            self._blk_ev = [t_ for t_ in self._blk_ev if now - t_ < 8.0] + [now]
            if self.direct and len(self._blk_ev) >= 3 and now - self._last_recover > 10.0:
                self._last_recover = now
                self._blk_ev = []
                self.log("Bewegung kommt kaum an - sende die Tasten neu und hole BlueStacks nach vorn")
                try:
                    self.adb.release_all()
                    self.adb.focus()
                except Exception:
                    pass

    def _clip(self, reason, extra=None):
        if not self.record:
            return None
        name = self.rec.save(reason, time.time(), extra)
        if name:
            self.log(f"🎥 Aufnahme gespeichert: {name}")
        return name

    def _chase(self, now, p):
        """Entscheidung 'nachsetzen oder ausweichen' für ein paar Zehntelsekunden beibehalten."""
        if now > self._mode[1]:
            self._mode = (random.random() < p, now + random.uniform(0.4, 0.8))
        return self._mode[0]

    def shoot(self, dx, dy, size, button=ATTACK, power=1.0):
        if button == ATTACK:
            self._m["shots"] += 1
        if self.direct:
            tx, ty = self._me_px[0] + dx, self._me_px[1] + dy
            if button == SUPER:
                self.adb.aim_super(tx, ty)
            else:
                self.adb.aim_attack(tx, ty)
            return
        n = math.hypot(dx, dy) or 1
        bx, by = self.pt(button, size)
        r = AIM_RADIUS * size[0] * power
        self.adb.swipe(bx, by, bx + dx / n * r, by + dy / n * r, 90)

    # ---- Bereit machen ----------------------------------------------------
    def prepare(self, cb):
        """Prüft alles, wählt den Modus und drückt in der Lobby auf Spielen. cb(label, ok, detail)."""
        ok_all = True

        def rep(label, ok, detail=""):
            nonlocal ok_all
            ok_all = ok_all and ok
            cb(label, ok, detail)

        try:
            old_serial = self.adb.serial
            ok, tried = self.adb.auto_connect()
            if ok and not self.direct and self.adb.serial != old_serial and self.serial_cb:
                self.serial_cb(self.adb.serial)
            if self.direct:
                if ok:
                    self.adb.focus()
                rep("BlueStacks-Fenster", ok, "gefunden" if ok else self.adb.err)
            else:
                rep("ADB-Verbindung", ok, self.adb.serial if ok else
                    "Keine Verbindung (Ports probiert: " + ", ".join(map(str, tried[:8])) + "). "
                    "In BlueStacks unter Zahnrad > Erweitert steht die Adresse bei ADB "
                    "(z. B. 127.0.0.1:6610). Trage genau diese oben im Feld ADB-Adresse ein.")
            if not ok:
                self.s["connected"], self.s["ready"] = False, False
                return False
            self.s["connected"] = True

            img = self.adb.screenshot()
            if img is None:
                rep("Screenshot", False, "Kein Bild erhalten")
                self.s["ready"] = False
                return False
            h, w = img.shape[:2]
            land = w > h
            rep("Auflösung", land, f"{w}x{h}" + ("" if land else
                " - bitte BlueStacks auf Querformat stellen"))

            def running():
                out = self.adb.shell_out("dumpsys window windows | grep -E 'mCurrentFocus|mFocusedApp'")
                return BRAWL_PKG in out

            if running():
                rep("Brawl Stars läuft", True)
            else:
                cb("Starte Brawl Stars ...", True, "")
                self.adb.shell_out(f"monkey -p {BRAWL_PKG} -c android.intent.category.LAUNCHER 1")
                started = False
                for _ in range(15):
                    time.sleep(3)
                    if running():
                        started = True
                        break
                rep("Brawl Stars gestartet", started, "" if started else
                    "App nicht gefunden - ist Brawl Stars in BlueStacks installiert?")
                if not started:
                    self.s["ready"] = False
                    return False
                time.sleep(10)  # Ladezeit bis zur Lobby

            img = self.adb.screenshot()
            state, btn = self.get_state(img) if img is not None else ("other", None)

            if state == "match":
                rep("Match läuft bereits", True, "Der Bot übernimmt direkt")
            elif state == "menu":
                rep("Lobby erkannt", True)
                if self.mode != DEFAULT_MODE:                  # der Bot wechselt den Modus im Spiel nie selbst
                    rep(f"Spielstil: {self.mode}", True,
                        "Der Bot wechselt den Modus nicht. Er spielt den Modus, der im Spiel gerade ausgewählt ist")
                if state == "menu":
                    self.adb.tap(btn[0], btn[1])
                    detail = "Suche nach Match ..."
                else:
                    self.adb.tap(*self.pt(PLAY_BUTTON, (w, h)))
                    detail = "Button nicht erkannt - Standardposition benutzt"
                self.last_menu = time.time()
                rep("Spielen gedrückt", True, detail)
            else:
                rep("Lobby erkannt", False,
                    "Weder Lobby noch Match erkannt - gehe im Spiel ins Hauptmenü "
                    "(Menü Status > Debug-Screenshot hilft bei der Fehlersuche)")

            self.s["ready"] = ok_all
            return ok_all
        except Exception as e:
            rep("Fehler beim Bereitmachen", False, str(e))
            self.s["ready"] = False
            return False

    # ---- Spiellogik -------------------------------------------------------
    def step(self):
        self._moved = False
        try:
            if self.direct:
                if self.adb.stop_pressed():
                    self.running = False
                    self.log("F9 gedrückt - Bot gestoppt")
                    return
                if self.adb.hwnd and not self.adb.has_focus():
                    self.adb.release_all()
                    now_ = time.time()
                    if self._nofocus_t is None:
                        self._nofocus_t = now_
                        self._nofocus_logged = False
                    if now_ - self._nofocus_t > 1.0:
                        if self.adb.fg_is_ours():            # Jason AI selbst ist vorne (zum Beispiel nach Klick auf Start)
                            self.adb.focus()
                            if not self._nofocus_logged:
                                self._nofocus_logged = True
                                self.log("BlueStacks war nicht vorne - hole es nach vorn")
                        elif not self._nofocus_logged:
                            self._nofocus_logged = True
                            self.log("Eingaben pausiert: ein anderes Programm ist im Vordergrund. Klick auf BlueStacks.")
                    self.s["action"] = "BlueStacks nicht im Vordergrund - Eingaben pausiert"
                    time.sleep(0.4)
                    return
                self._nofocus_t = None
            self._step_inner()
            if self._in_match and self.record and self._last_img is not None:
                self.rec.enabled = True
                self.rec.add(self._last_img, dict(
                    aktion=self.s.get("action"), hp=None if self.s.get("my_hp") is None else round(self.s["my_hp"], 2),
                    ziel_hp=None if self.s.get("t_hp") is None else round(self.s["t_hp"], 2),
                    gegner=self.s.get("enemies"), munition=round(self._ammo, 1), gift=bool(self._gas), wand=bool(self._blocked and time.time() < self._blocked[2]),
                    tempo=round(self.s.get("fps") or 0, 1), brawler=self.brawler_name), time.time())
        finally:
            if self.direct and not self._moved:
                try:
                    self.adb.stop_move()
                except Exception:
                    pass

    def _step_inner(self):
        img = self.adb.screenshot()
        if img is None:
            self.s["connected"] = False
            self.s["action"] = "Kein Screenshot - ADB verbunden?"
            time.sleep(1)
            return
        self.s["connected"] = True
        self._last_img = img
        h, w = img.shape[:2]
        size = (w, h)
        now = time.time()
        self._w_last = w
        self._threats = []
        state, btn = self.get_state(img)

        # Lobby / Ergebnisbildschirm: gelben Button drücken (Spielen, Weiter, Nochmal)
        if state != "menu":
            self._menu_run0 = None
        if state == "menu":
            self._in_match = False
            self._bar_lost = None
            self._other_since = None
            self.s["state"] = "Menü"
            self.s["enemies"] = 0
            if self._match_first is not None and now - self._last_match_frame < 150:
                if self._menu_first is None:
                    self._menu_first = now
                self._vote(img)
                decided = max(self._votes) >= 3 and min(self._votes) == 0
                if now - self._menu_first < 2.5 and not decided:
                    self.s["action"] = "Ergebnis wird gelesen ..."
                    time.sleep(0.3)
                    return
                self._finish_result(img)
            if self._menu_run0 is None:
                self._menu_run0, self._menu_taps = now, 0
            if now - self.last_menu > 3:
                self._menu_taps += 1
                if self._menu_taps > 3 and now - self._menu_run0 > 10 and self._menu_taps % 2 == 0:
                    ab2 = find_action_button(img)                  # derselbe Bildschirm bleibt stehen: anderen Knopf versuchen
                    spot = ab2 or self.pt(PLAY_BUTTON, size)
                    self.adb.tap(spot[0], spot[1])
                    self.log(f"Bildschirm ändert sich nicht - probiere anderen Knopf ({int(spot[0])},{int(spot[1])})")
                else:
                    self.adb.tap(btn[0], btn[1])
                    self.log(f"Gelben Button gedrückt ({int(btn[0])},{int(btn[1])}), Versuch {self._menu_taps}")
                self.last_menu = now
                self.s["action"] = "Gelben Button gedrückt (Spielen/Weiter)"
            else:
                self.s["action"] = "Warte auf Spielstart"
            time.sleep(0.4)
            return

        # Suche, Laden, Pop-ups: warten, bei langem Stillstand vorsichtig nachhelfen
        if state == "other":
            if self._in_match and self._bar_lost is None:
                self._bar_lost = now
            self._in_match = False
            self._prev_gray = None
            if self._match_first is not None and now - self._last_match_frame < 8:
                self._vote(img)
            self.s["state"] = "Suche/Laden"
            self.s["enemies"] = 0
            if self._match_first is not None and now - self._last_match_frame < 120:
                lv = find_leave_button(img)
                self._leave_n = (self._leave_n + 1) if lv else 0
                if lv and self._leave_n >= 2 and now - self._last_leave > 3.0:
                    self.adb.tap(lv[0], lv[1])
                    self._last_leave = now
                    self._leave_n = 0
                    self.s["action"] = "Besiegt - drücke Verlassen"
                    self.log("Besiegt: „Verlassen“ gedrückt, nächstes Match folgt")
                    time.sleep(0.6)
                    return
            ref_t = max(self._last_leave, self._last_match_frame if now - self._last_match_frame > 8 else 0.0)   # Verlassen, sonst Matchende
            if ref_t and now - ref_t < 90 and now - self._last_post > 2.5:
                ab = find_action_button(img)             # nach dem Verlassen: Ergebnis- und Belohnungsbildschirme wegklicken
                since = now - ref_t
                if ab:
                    self.adb.tap(ab[0], ab[1])
                    self._last_post = now
                    self.s["action"] = "Nach dem Match: Weiter gedrückt"
                    self.log("Nach dem Match: Knopf unten gedrückt")
                    time.sleep(0.5)
                    return
                if since > 6:
                    self._post_n = getattr(self, "_post_n", 0) + 1
                    spot = ((0.5, 0.91), PLAY_BUTTON, (0.5, 0.91), (0.88, 0.90))[self._post_n % 4]   # auch rechts unten: „Nochmal spielen“
                    self.adb.tap(*self.pt(spot, size))
                    self._last_post = now
                    self.s["action"] = "Nach dem Match: tippe unten"
                    self.log(f"Nach dem Match: Knopf nicht erkannt, tippe {int(spot[0] * 100)}%/{int(spot[1] * 100)}%")
                    time.sleep(0.5)
                    return
            if self._other_since is None:
                self._other_since = now
            idle = now - self._other_since
            if idle > 45:
                self.adb.tap(*self.pt(PLAY_BUTTON, size))
                self._other_since = now
                self.s["action"] = "Lange nichts passiert - drücke Spielen"
            elif idle > 20 and now - self.last_menu > 10:
                self.adb.tap(*self.pt((0.5, 0.5), size))
                self.last_menu = now
                self.s["action"] = "Tippe Bildschirmmitte (Pop-up weg?)"
            else:
                self.s["action"] = f"Warte auf Spiel ({int(idle)}s)"
            time.sleep(0.5)
            return

        # ---- Match ----
        self._other_since = None
        if self._match_first is None or now - self._last_match_frame > 150:
            self._match_first = now
            self._votes = [0, 0]
            self._reset_match()
            if self.collect:
                self.sampler.start(self.mode, self.brawler_name)
            if self.on_match_start:
                try:
                    self.on_match_start()
                except Exception:
                    pass
        self._last_match_frame = now
        self._menu_first = None
        if self._bar_lost is not None:
            if 2.0 < now - self._bar_lost < 45:
                self._m["deaths"] += 1
                self._prev_hp = None
                self._retreating = False
                self._note_mistake(self._bar_lost, "tod")
                self._clip("besiegt")
            self._bar_lost = None
        greens = find_bars_w(img, "green")
        reds = find_bars_w(img, "red")
        self.s["state"] = "Match"
        if not self._in_match and now - self._last_match > 20:
            self.s["matches"] += 1
            self._last_match = now
        self._in_match = True

        off = 70 * (w / 1920.0)
        gx, gy, gw = min(greens, key=lambda g: math.hypot(g[0] - w / 2, g[1] - h * 0.45))
        mx, my = gx, gy + off
        self._me_px = (mx, my)
        self._me_maxw = max(self._me_maxw, gw)
        my_hp = max(0.0, min(1.0, gw / self._me_maxw)) if self._me_maxw else 1.0
        self.s["my_hp"] = my_hp
        # Munition: Schätzung (lädt nach) und Messung am Munitionsbalken
        self._ammo = min(3.0, self._ammo + (now - self._ammo_t) / 1.4) if self._ammo_t else self._ammo
        self._ammo_t = now
        try:
            am = find_ammo(img, (gx, gy, gw))
        except Exception:
            am = None
        if am is not None and am[1] > 0.3:               # Anzeige gesehen: Messwert übernehmen
            self._ammo = float(am[1])
            self._ammo_seen = True
            self._ammo_zero = 0
        elif am is not None and self._ammo_seen and self._ammo < 1.5:
            self._ammo_zero += 1                          # nichts Oranges: erst nach 4 Bildern als "leer" glauben
            if self._ammo_zero >= 4:
                self._ammo = 0.0
        self.s["ammo"] = self._ammo

        try:
            self._motion(img, now, w)
        except Exception:
            self._prev_gray = None
        try:
            self._proj_update(img, now, w, mx, my)
        except Exception:
            self._proj = []
        try:
            self._gas = find_gas(img, (mx, my))
        except Exception:
            self._gas = None
        gas = self._gas
        if gas and (gas["inside"] or gas["strength"] > 0.3) and now - self._gas_log > 6:
            self._gas_log = now
            self.log("☣ Gift in der Nähe - weiche aus" if not gas["inside"] else "☣ Im Gift - laufe heraus")
        tracks = self.tracker.update([(ex - mx, ey + off - my, ew) for ex, ey, ew in reds], now, w, self._cam)
        if self.collect:
            try:
                for t_ in tracks:
                    self.sampler.add_enemy(img, t_, mx, my, now, w)
                self.sampler.add_me(img, mx, my, gw, now, w)
            except Exception:
                pass
        self.s["enemies"] = len(tracks)
        g = self.genes
        self._m["frames"] += 1
        if tracks:
            self._m["contact"] += 1
        if self._prev_hp is not None and my_hp < self._prev_hp - 0.02:
            self._m["taken"] += self._prev_hp - my_hp
            self._dmg.append((now, self._prev_hp - my_hp))
            src_ = [t_ for t_ in tracks if not t_.get("static")]
            if src_:                                         # Treffer dem nächsten Gegner zuschreiben: aus welcher Entfernung?
                s0 = min(src_, key=lambda t_: math.hypot(*t_["pos"]))
                s0.setdefault("hits", []).append(math.hypot(*s0["pos"]) / (w / TILES_ON_SCREEN))
                del s0["hits"][:-12]
            if now - self._hit_t > 0.5:                      # getroffen: Richtung wechseln, Ausweichen verstärken
                self._hit_t = now
                self._strafe = (-self._strafe[0], now + random.uniform(0.5, 0.9))
            if sum(d for t_, d in self._dmg if now - t_ < 2.5) > 0.4:
                self._clip("viel_schaden", dict(hp=round(my_hp, 2)))
        self._prev_hp = my_hp
        for t in tracks:
            ph = self._last_hp.get(t["id"])
            if ph is not None and t["age"] >= 2 and t["hp"] < ph - 0.02:
                self._m["dealt"] += ph - t["hp"]
            self._last_hp[t["id"]] = t["hp"]

        if not tracks:
            self.s["t_hp"] = None
            self._tactic_close(now)
            if gas and gas["total"] > 0.012:                 # Zone zieht zu: Richtung Mitte laufen
                self.s["action"] = "Gift sichtbar - laufe von der Zone weg"
                self.move(gas["gax"], gas["gay"], size, 350)
                return
            self.s["action"] = "Kein Gegner - suche"
            if my_hp < 0.6 and now - self._last_seen_enemy < 5:
                self.s["action"] = "Gegner weg - erhole mich"
                return
            if self._go_cube(img, now, w, mx, my, size, False):
                return
            hx, hy = self._search_heading(now)                # echte Suchrichtung statt Zufallszittern in der Bildmitte
            self.s["action"] = "Kein Gegner - laufe weiter und suche"
            self.move(hx, hy, size, 350)
            return
        if all(t.get("static") for t in tracks):             # nur Kisten in Sicht: erst Würfel einsammeln
            self.s["t_hp"] = None
            if self._go_cube(img, now, w, mx, my, size, False):
                return
        else:
            self._cube_goal = None
        self._last_seen_enemy = now

        want = self.range_frac * w * g["range"]
        # Ziel: nah dran und möglichst verletzt
        def _prio(t):
            k = math.hypot(*t["pos"]) * (0.6 + 0.8 * t["hp"])
            if t.get("static"):
                k *= 1.8                       # stillstehend = meist Kiste: echte Gegner zuerst
            if t["id"] == self._lock_id:
                k *= 0.75                      # beim Ziel bleiben statt jedes Bild zu wechseln
            return k
        tgt = min(tracks, key=_prio)
        self._lock_id = tgt["id"]
        dx, dy = tgt["pos"]
        dist = math.hypot(dx, dy) or 1.0
        t_hp = tgt["hp"]
        self.s["t_hp"] = t_hp
        n_close = sum(1 for t in tracks if not t.get("static") and math.hypot(*t["pos"]) < want * 1.6)
        reach = max(want * 1.25, 0.20 * w)
        self._threats = [dict(x=t["pos"][0], y=t["pos"][1], r=reach, k=(0.12 if t["id"] == tgt["id"] else 1.0))
                         for t in tracks if not t.get("static")]

        # Rückzug / Druck anhand des Lebens
        aggr_g = max(0.05, min(0.98, self.aggr + g["aggr"]))
        retreat_hp = max(0.12, min(0.6, 0.40 - 0.2 * (aggr_g - 0.5) + g["retreat"]))
        if self._retreating:
            if my_hp > 0.65:
                self._retreating = False
        elif my_hp < retreat_hp or (n_close >= 2 and my_hp < 0.6):
            self._retreating = True
        pressing = (not self._retreating) and t_hp < g["press"] and my_hp > 0.45
        sty = enemy_style(tgt.get("hits"))                       # wie kämpft das Ziel? (aus den Entfernungen seiner Treffer)
        if sty and tgt["id"] not in self._style_logged:
            self._style_logged.add(tgt["id"])
            self.log(f"Gegner-Stil erkannt: {ENEMY_STYLES[sty]}")
        self.s["estyle"] = ENEMY_STYLES.get(sty, "noch unbekannt")
        stance = self._tactic(now, dist, want, my_hp, t_hp, n_close, style_key(sty, self.brawler_class))
        if stance == 1 and my_hp > 0.3:                       # nachsetzen
            self._retreating = False
            pressing = True
        elif stance == 2:                                      # Abstand halten
            pressing = False
        elif stance == 3:                                      # zurückziehen
            self._retreating = True
        aggr = min(1.0, aggr_g + (0.35 if pressing else 0.0))
        band = want * (0.75 if pressing else 1.3 if stance == 2 else 1.0)
        if sty == "nah" and self.brawler_class not in ("Tank", "Assassin"):
            band *= 1.15                                         # Nahkämpfer nicht ranlassen
        elif sty == "fern":
            band *= 0.88                                         # Fernkämpfer: enger ran
        self._ctx.append(dict(t=now, hp=my_hp, nc=n_close, dr=dist / max(1.0, want), am=self._ammo,
                              ret=bool(self._retreating), gas=bool(gas and gas["inside"]), st=stance))
        if len(self._ctx) > 60:
            del self._ctx[:-60]
        if stance:
            self.s["stance"] = STANCES[stance]
        else:
            self.s.pop("stance", None)

        # Würfel mitnehmen, wenn der Gegner noch weit weg ist oder der Würfel viel näher liegt als er
        melee = self.range_frac * g["range"] <= 0.16
        if (not self._retreating) and my_hp > 0.35 and dist > 0.17 * w and not tgt.get("static"):
            try:
                cl = [c for c in find_cubes(img) if 0.012 * w < math.hypot(c[0] - mx, c[1] - my) < 0.32 * w]
            except Exception:
                cl = []
            if cl:
                dc = min(math.hypot(c[0] - mx, c[1] - my) for c in cl)
                if dist > 0.30 * w or dc < 0.5 * dist:
                    if self._go_cube(img, now, w, mx, my, size, False):
                        return
        # Bewegung
        ux, uy = dx / dist, dy / dist
        if now > self._strafe[1]:
            sd = random.choice((-1, 1))
            try:                                               # Seite bevorzugen, auf der weniger Gefahr/Wand liegt
                pa = self._pen(-uy, ux, w, now)
                pb = self._pen(uy, -ux, w, now)
                if abs(pa - pb) > 0.15 and random.random() < 0.8:
                    sd = 1 if pa < pb else -1
            except Exception:
                pass
            pt_ = None
            try:
                pt_ = self.brain.pro_tempo() if self.pro_use else None
            except Exception:
                pass
            m_ = pt_ or 0.35
            self._strafe = (sd, now + random.triangular(0.5 * m_, 2.4 * m_, m_) * g["strafe"])
        side = self._strafe[0]
        if self._retreating:
            if dist > want * 2.0:
                self.s["action"] = f"Erhole mich ({int(my_hp * 100)}% Leben)"
            else:
                self.s["action"] = f"Ziehe mich zurück ({int(my_hp * 100)}% Leben)"
                self.move(-ux - uy * side * 0.5, -uy + ux * side * 0.5, size, 260)
        elif dist > band * 1.15:
            self.s["action"] = ("Setze nach (Gegner schwach)" if pressing else "Nähere mich") + f" ({int(dist)}px)"
            self.move(ux, uy, size, 220)
        elif dist < band * 0.6 and not (melee and stance != 2 and my_hp > 0.4):
            self.s["action"] = f"Halte Abstand ({int(dist)}px)"
            self.move(-ux - uy * side * 0.4, -uy + ux * side * 0.4, size, 220)
        elif self._chase(now, 0.95 if melee and stance != 2 else 0.85 if pressing else aggr * 0.6):
            self.s["action"] = f"Setze nach ({int(dist)}px)"
            self.move(ux - uy * side * 0.3, uy + ux * side * 0.3, size, 180)
        else:
            self.s["action"] = f"Weiche seitlich aus ({int(dist)}px)"
            self.move(-uy * side, ux * side, size, 200)

        # Aimbot: Schussziel getrennt vom Laufziel wählen (in Reichweite, verletzt, gut vorhersagbar)
        stgt = tgt
        if self.aimbot:
            cand = [t for t in tracks if not t.get("static") and math.hypot(*t["pos"]) < want * 1.6]
            if cand:
                def _sprio(t):
                    d_ = math.hypot(*t["pos"])
                    k = d_ * (0.45 + 0.9 * t["hp"]) * (1.25 - 0.4 * t.get("conf", 0.5))
                    if t["id"] == self._shot_id:
                        k *= 0.8                      # beim Schussziel bleiben, nicht dauernd wechseln
                    return k
                stgt = min(cand, key=_sprio)
                self._shot_id = stgt["id"]
        sdx, sdy = stgt["pos"]
        proj = self.tweak.get("proj") or CLASS_PROJ.get(self.brawler_class, "mid")
        # Verzögerung bis der Schuss wirkt: gemessene Schleifenzeit + Eingabe (Fenster) bzw. fest (ADB)
        lat = max(0.08, min(0.35, self._dt + 0.05)) if self.direct and self._dt else LATENCY
        ax, ay = sdx, sdy
        if stgt["age"] >= 2 and not stgt.get("static"):
            vx, vy = stgt["vel"]                          # echte Geschwindigkeit des Gegners (Eigenbewegung schon abgezogen)
            lead_k = g["lead"] * ((0.55 + 0.45 * stgt.get("conf", 0.5)) if self.aimbot else 1.0)
            if math.hypot(vx, vy) > 0.02 * w:
                tt = lat
                for _ in range(3):                         # Flugzeit hängt vom Treffpunkt ab: Näherung wiederholen
                    if proj == "lob":
                        tt = LOB_TIME + lat
                        break
                    px_, py_ = sdx + vx * tt, sdy + vy * tt
                    tiles = math.hypot(px_, py_) / (w / TILES_ON_SCREEN)
                    tt = lat + tiles / PROJ_TILES.get(proj, 9.0)
                ox, oy = vx * tt * lead_k, vy * tt * lead_k
                cap = 0.16 * w
                n = math.hypot(ox, oy)
                if n > cap:
                    ox, oy = ox * cap / n, oy * cap / n
                ax, ay = sdx + ox, sdy + oy
        power = 1.0
        if proj == "lob":
            power = max(0.25, min(1.0, math.hypot(ax, ay) / (want * 1.6)))

        sdist = math.hypot(sdx, sdy) or 1.0
        if (sdist if self.aimbot else dist) < want * 1.6:
            fire = True
            why = ""
            if self._retreating and dist > want * 0.7:
                fire, why = False, "zum Heilen nicht schießen"          # Leben lädt erst nach ein paar Sekunden ohne Angriff
            elif my_hp < 0.75 and not pressing and dist > want * 1.15:
                fire, why = False, "Abstand zu groß, lade Leben"
            elif self._ammo < 1.0:
                fire, why = False, "Munition leer"
            elif self._ammo < 2.0 and not (dist <= want * 1.1 or t_hp < 0.35 or pressing):
                fire, why = False, "letzte Munition aufsparen"
            elif now - self._last_shot < (0.17 if (self.aimbot and self._ammo >= 2.0) else 0.25):
                fire = False
            elif self._blind.get(stgt["id"], (0, 1.0, 0.0))[2] > now and sdist > want * 0.45:
                fire, why = False, "Schüsse treffen nicht (Wand?)"
            if fire:
                self.shoot(ax, ay, size, ATTACK, power)
                self._last_shot = now
                bl_ = self._blind.get(stgt["id"])
                if bl_ is None or stgt["hp"] < bl_[1] - 0.02 or now - bl_[3] > 4.0:
                    self._blind[stgt["id"]] = (1, stgt["hp"], 0.0, now)
                else:
                    n_ = bl_[0] + 1
                    self._blind[stgt["id"]] = (0, stgt["hp"], now + 3.5, now) if n_ >= 5 else (n_, bl_[1], bl_[2], now)
                if len(self._blind) > 30:
                    self._blind = {k: v for k, v in self._blind.items() if now - v[3] < 10}
                self._ammo = max(0.0, self._ammo - 1.0)
            elif why:
                self.s["action"] = f"{self.s['action']} | {why}"
            self._use_special(img, size, now, sdist if self.aimbot else dist, want, my_hp, stgt["hp"] if self.aimbot else t_hp, ax, ay, power,
                              static=bool(stgt.get("static")))

    def _use_special(self, img, size, now, dist, want, my_hp, t_hp, ax, ay, power, static=False):
        """Super und Gadget einsetzen, wenn sie bereit sind und die Lage passt."""
        # Hypercharge (Taste im Fenster-Modus): nur im Kampf, ist die Taste nicht bereit, passiert nichts
        if self.direct and self.use_super and not static and now - self._last_hyper > 8 and dist < want * 1.4:
            self.adb.press_hyper()
            self._last_hyper = now
        # Super
        if self.use_super and now - self.last_super > 6:
            sup = self.tweak.get("sup", "enemy")
            ready_seen = patch_fraction(img, SUPER, "yellow") > 0.18
            # Ohne erkannte Bereitschaft nur ausnahmsweise (alle 25 s) und nur auf ein nahes, echtes Ziel
            if ready_seen:
                self._super_det = True                 # die Bereit-Erkennung funktioniert bei diesem Fenster
            ready = ready_seen or (not self._super_det and now - self.last_super > 25 and dist < want * 0.9)
            ok = {"enemy": want * 0.25 < dist < want * 1.35,
                  "heal": my_hp < 0.6 and dist < want * 1.6,
                  "dash": want * 0.9 < dist < want * 2.4 and my_hp > 0.4,
                  "defense": my_hp < 0.5 and dist < want * 1.3}.get(sup, want * 0.25 < dist < want * 1.35)
            if static:
                ok = False                              # nie auf Kisten oder Wände
            if ready and ok:
                self.shoot(ax, ay, size, SUPER, power)
                self.last_super = now
                self.s["action"] = "Super eingesetzt"
        # Gadget (nur wenn im Loadout gewählt)
        if self.gadget_kind and now - self._last_gadget > 6 and patch_fraction(img, GADGET, "green") > 0.18:
            k = self.gadget_kind
            ok = {"heal": my_hp < 0.55,
                  "shield": dist < want * 1.3 and my_hp < 0.8,
                  "speed": self._retreating or dist > want * 1.6,
                  "damage": dist < want * 1.3}.get(k, dist < want * 1.3)
            if ok:
                if self.direct:
                    self.adb.press_gadget()
                else:
                    bx, by = self.pt(GADGET, size)
                    self.adb.tap(bx, by)
                self._last_gadget = now
                self.s["action"] = f"Gadget eingesetzt ({k})"

    def loop(self):
        self.adb.connect()
        if self.direct:
            self.adb.focus()
            self.log("Fenstermodus: Zum Stoppen F9 drücken. Maus und Tastatur gehören dem Bot, solange er läuft.")
        self.log("Bot gestartet - Modus: " + self.mode)
        while self.running:
            if self.paused:
                self.s["action"] = "Pausiert"
                time.sleep(0.2)
                continue
            try:
                t0 = time.perf_counter()
                self.step()
                dt = time.perf_counter() - t0
                try:
                    cap = float(getattr(self.adb, "last_ms", None) or 0)
                    inp = getattr(self.adb, "in_acc", 0.0) * 1000
                    self.adb.in_acc = 0.0
                    ana = max(0.0, dt * 1000 - cap - inp)
                    for k, v in (("ms_cap", cap), ("ms_in", inp), ("ms_ana", ana)):
                        old = self.s.get(k)
                        self.s[k] = v if old is None else 0.85 * old + 0.15 * v
                except Exception:
                    pass
                self._dt = dt if not self._dt else 0.85 * self._dt + 0.15 * dt
                self.s["fps"] = 1.0 / self._dt if self._dt > 0 else None
            except Exception as e:
                self.s["error"] = str(e)
                self.log(f"Fehler: {e}")
                time.sleep(1)
        if self.direct:
            try:
                self.adb.release_all()
            except Exception:
                pass
        self.s["state"] = "–"
        self.s["action"] = "Gestoppt"
        self.log("Bot gestoppt")


# ----------------------------------------------------------------------------
# Oberfläche
# ----------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Jason AI  v{VERSION}")
        try:
            self.iconbitmap(os.path.join(os.path.dirname(os.path.abspath(__file__)), "jason_ai.ico"))
        except Exception:
            pass
        self.geometry("720x990")
        self.minsize(640, 760)
        self.cfg = load_settings()
        self.theme = self.cfg.get("theme") if self.cfg.get("theme") in THEMES else "dark"
        self.P = THEMES[self.theme]
        self.adb_custom = self.cfg.get("adb_path", "")
        set_adb_path(self.adb_custom)
        self.bot = None
        self.preparing = False

        self.serial = tk.StringVar(value=self.cfg["serial"])
        mode = self.cfg["mode"] if self.cfg["mode"] in MODES else DEFAULT_MODE
        self.mode_var = tk.StringVar(value=mode)
        self.dist = tk.DoubleVar(value=self.cfg["range"])
        self.brawler_id = self.cfg.get("brawler_id", 0)
        self.brawler_name = self.cfg.get("brawler_name", "")
        self.brawler_class = self.cfg.get("brawler_class", "")
        self.brawlers = []
        self.sort_var = tk.StringVar(value=self.cfg.get("b_sort") if self.cfg.get("b_sort") in SORTS else SORTS[0])
        self.player_tag = self.cfg.get("player_tag", "")
        self.api_key = self.cfg.get("api_key", "")
        self.use_proxy = bool(self.cfg.get("use_proxy", True))
        self.trophies = {(int(k) if str(k).lstrip("-").isdigit() else k): v
                         for k, v in (self.cfg.get("trophies") or {}).items()}
        self.b_buttons = {}
        self.b_images = {}
        self.b_loading = False
        st0 = self.cfg.get("stats") or {}
        self.stats = dict(wins=int(st0.get("wins", 0)), losses=int(st0.get("losses", 0)),
                          unknown=int(st0.get("unknown", 0)))
        self.control = tk.StringVar(value=self.cfg.get("control") if self.cfg.get("control") in ("adb", "win") else "adb")
        self.keyvars = {k: tk.StringVar(value=self.cfg.get(k) or DEFAULT_KEYS[k]) for k in DEFAULT_KEYS}
        if "k_attack" not in self.cfg and self.keyvars["k_gadget"].get() == "q":   # alte Standardwerte (1.12/1.13)
            self.keyvars["k_gadget"].set("f")
        if self.keyvars["k_super"].get().strip().lower() == "shift+e":   # Shift ist die Hypercharge, E die Super
            self.keyvars["k_super"].set("e")
        if not self.cfg.get("k_hyper") and "k_hyper" not in self.cfg:
            self.keyvars["k_hyper"].set("shift")
        cr = self.cfg.get("crop") or [0, 0, 0, 0]
        self.cropvars = [tk.StringVar(value=str(cr[i] if i < len(cr) else 0)) for i in range(4)]
        lo0 = self.cfg.get("loadouts") or {}
        self.loadouts = {str(k): v for k, v in lo0.items() if isinstance(v, dict)}
        self.gears = []
        self.ping_ms = None
        self._pinging = False
        self.update_info = None
        self.learn = tk.BooleanVar(value=bool(self.cfg.get("learn", True)))
        self.record = tk.BooleanVar(value=bool(self.cfg.get("record", True)))
        self.collect = tk.BooleanVar(value=bool(self.cfg.get("collect", True)))
        self.trophy_result = tk.BooleanVar(value=bool(self.cfg.get("trophy_result", True)))
        self.fast_input = tk.BooleanVar(value=bool(self.cfg.get("fast_input", False)))
        self.aimbot = tk.BooleanVar(value=bool(self.cfg.get("aimbot", True)))
        self.dodge_proj = tk.BooleanVar(value=bool(self.cfg.get("dodge_proj", True)))
        self.pro_use = tk.BooleanVar(value=bool(self.cfg.get("pro_use", True)))
        self.pro_region = self.cfg.get("pro_region") if isinstance(self.cfg.get("pro_region"), list) and len(self.cfg.get("pro_region")) == 4 else None
        self.pro_live = False
        self._tbase = {}                 # Trophäen-Stand pro Brawler vor dem Match
        self._tpending = 0               # Anzahl laufender Ergebnis-Abfragen
        self._tnote = False
        try:
            if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 1_000_000:
                os.remove(LOG_FILE)
        except Exception:
            pass
        self.sup = tk.BooleanVar(value=self.cfg["super"])
        self.update_url = tk.StringVar(value=self.cfg["update_url"])
        self.auto_update = tk.BooleanVar(value=self.cfg["auto_update"])
        self.auto_start = tk.BooleanVar(value=self.cfg["auto_start"])

        self.build_ui()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(500, self.refresh)
        self._f8_was = self._f9_was = True               # beim Start gedrückt gehaltene Tasten ignorieren
        self.after(300, self._hotkey_tick)
        self.after(1200, self._auto_update_tick)      # erst wenn das Fenster läuft
        self.after(3000, self._ping_tick)
        self.after(1500, self._brain_tick)

    # ---- Aussehen (Hell / Dunkel) --------------------------------------------
    def apply_theme(self, name=None):
        if name in THEMES:
            self.theme = name
        P = self.P = THEMES[self.theme]
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        self.configure(bg=P["bg"])
        if hasattr(self, "upd_icon"):
            self._draw_update_icon()
        st.configure(".", background=P["bg"], foreground=P["fg"], fieldbackground=P["input"],
                     bordercolor=P["border"], lightcolor=P["bg"], darkcolor=P["bg"],
                     troughcolor=P["input"], focuscolor=P["bg"], font=("Segoe UI", 10))
        st.configure("TFrame", background=P["bg"])
        st.configure("Card.TFrame", background=P["card"])
        st.configure("TLabel", background=P["bg"], foreground=P["fg"])
        st.configure("Card.TLabel", background=P["card"], foreground=P["fg"])
        st.configure("Muted.TLabel", background=P["bg"], foreground=P["muted"])
        st.configure("CardMuted.TLabel", background=P["card"], foreground=P["muted"])
        st.configure("Title.TLabel", background=P["bg"], foreground=P["fg"], font=("Segoe UI", 19, "bold"))
        st.configure("H2.TLabel", background=P["card"], foreground=P["fg"], font=("Segoe UI", 11, "bold"))
        st.configure("Big.TLabel", background=P["card"], foreground=P["fg"], font=("Segoe UI", 15, "bold"))
        st.configure("Tile.TLabel", background=P["card"], foreground=P["fg"], font=("Segoe UI", 16, "bold"))
        st.configure("TileCap.TLabel", background=P["card"], foreground=P["muted"], font=("Segoe UI", 9))
        st.configure("Banner.TFrame", background=P["accent"])
        st.configure("Banner.TLabel", background=P["accent"], foreground="#ffffff", font=("Segoe UI", 10, "bold"))
        st.configure("Pill.TLabel", background=P["bg"], foreground=P["muted"], font=("Segoe UI", 10, "bold"))

        def button(style, bg, hover, fg="#ffffff", pad=(14, 9)):
            st.configure(style, background=bg, foreground=fg, borderwidth=0, focusthickness=0,
                         focuscolor=bg, padding=pad, relief="flat",
                         lightcolor=bg, darkcolor=bg, bordercolor=bg)
            st.map(style, background=[("disabled", P["btn_off"]), ("pressed", hover), ("active", hover)],
                   foreground=[("disabled", P["muted"])],
                   lightcolor=[("active", hover)], darkcolor=[("active", hover)],
                   bordercolor=[("active", hover)])
        button("TButton", P["btn"], P["btn_hover"], P["fg"])
        button("Accent.TButton", P["accent"], P["accent_hover"])
        button("Go.TButton", P["ok"], P["ok_hover"])
        button("Stop.TButton", P["err"], P["err_hover"])
        button("Seg.TButton", P["btn"], P["btn_hover"], P["muted"], (12, 5))
        button("SegOn.TButton", P["accent"], P["accent_hover"], "#ffffff", (12, 5))

        st.configure("TNotebook", background=P["bg"], borderwidth=0, tabmargins=(0, 0, 0, 0))
        st.configure("Horizontal.TProgressbar", troughcolor=P["input"], background=P["accent"], borderwidth=0, thickness=10)
        st.configure("TNotebook.Tab", background=P["btn"], foreground=P["muted"], padding=(9, 9),
                     borderwidth=0, font=("Segoe UI", 10, "bold"),
                     lightcolor=P["btn"], bordercolor=P["btn"])
        st.map("TNotebook.Tab",
               background=[("selected", P["accent"]), ("active", P["btn_hover"])],
               foreground=[("selected", "#ffffff"), ("active", P["fg"])],
               lightcolor=[("selected", P["accent"])], bordercolor=[("selected", P["accent"])],
               padding=[("selected", (20, 9))], expand=[("selected", (0, 0, 0, 0))])

        st.configure("TEntry", fieldbackground=P["input"], foreground=P["fg"], insertcolor=P["fg"],
                     bordercolor=P["border"], lightcolor=P["input"], darkcolor=P["input"], padding=7)
        st.map("TEntry", bordercolor=[("focus", P["accent"])], lightcolor=[("focus", P["accent"])])
        st.configure("TCombobox", fieldbackground=P["input"], background=P["btn"], foreground=P["fg"],
                     arrowcolor=P["fg"], bordercolor=P["border"], lightcolor=P["input"],
                     darkcolor=P["input"], padding=7, selectbackground=P["input"],
                     selectforeground=P["fg"])
        st.map("TCombobox", fieldbackground=[("readonly", P["input"])],
               foreground=[("readonly", P["fg"])], background=[("active", P["btn_hover"])],
               selectbackground=[("readonly", P["input"])], selectforeground=[("readonly", P["fg"])])
        self.option_add("*TCombobox*Listbox.background", P["input"])
        self.option_add("*TCombobox*Listbox.foreground", P["fg"])
        self.option_add("*TCombobox*Listbox.selectBackground", P["accent"])
        self.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

        st.configure("Card.TCheckbutton", background=P["card"], foreground=P["fg"],
                     focuscolor=P["card"], indicatorbackground=P["input"],
                     indicatorforeground="#ffffff", upperbordercolor=P["border"],
                     lowerbordercolor=P["border"], padding=3)
        st.configure("Card.TRadiobutton", background=P["card"], foreground=P["fg"],
                     focuscolor=P["card"], indicatorbackground=P["input"],
                     indicatorforeground="#ffffff", upperbordercolor=P["border"],
                     lowerbordercolor=P["border"], padding=4)
        st.map("Card.TRadiobutton", background=[("active", P["card"])],
               indicatorbackground=[("selected", P["accent"]), ("!selected", P["input"])])
        st.map("Card.TCheckbutton", background=[("active", P["card"])],
               indicatorbackground=[("selected", P["accent"]), ("!selected", P["input"])],
               indicatorforeground=[("selected", "#ffffff")])
        st.configure("Card.Horizontal.TScale", background=P["accent"], troughcolor=P["input"],
                     bordercolor=P["border"], lightcolor=P["accent"], darkcolor=P["accent"])
        st.map("Card.Horizontal.TScale", background=[("active", P["accent_hover"])])
        st.configure("Vertical.TScrollbar", background=P["btn"], troughcolor=P["card"],
                     bordercolor=P["card"], arrowcolor=P["fg"], lightcolor=P["btn"], darkcolor=P["btn"])
        st.map("Vertical.TScrollbar", background=[("active", P["btn_hover"])])

        # Widgets ohne ttk-Stil von Hand umfärben
        if hasattr(self, "logbox"):
            self.logbox.configure(bg=P["input"], fg=P["fg"], insertbackground=P["fg"],
                                  selectbackground=P["accent"], selectforeground="#ffffff")
            self.logbox.tag_configure("time", foreground=P["muted"])
            self.logbox.tag_configure("ok", foreground=P["ok"])
            self.logbox.tag_configure("err", foreground=P["err"])
            self.logbox.tag_configure("info", foreground=P["fg"])
        if hasattr(self, "wtext"):
            self.wtext.configure(bg=P["input"], fg=P["fg"], selectbackground=P["accent"], selectforeground="#ffffff")
            self.wtext.tag_configure("h", foreground=P["accent_hover"], font=("Segoe UI", 12, "bold"),
                                     spacing1=14, spacing3=4)
            self.wtext.tag_configure("s", foreground=P["fg"], font=("Segoe UI", 10, "bold"), spacing1=8)
            self.wtext.tag_configure("t", foreground=P["muted"], font=("Segoe UI", 9), spacing1=2, spacing3=2,
                                     lmargin1=6, lmargin2=18)
        for w in getattr(self, "_card_plain", []):
            w.configure(bg=P["card"])
        for w in getattr(self, "_box_plain", []):
            w.configure(bg=P["input"])
        for bid, btn in getattr(self, "b_buttons", {}).items():
            self._style_brawler_button(btn, bid == self.brawler_id)
        if hasattr(self, "btn_light"):
            self.btn_light.configure(style="SegOn.TButton" if self.theme == "light" else "Seg.TButton")
            self.btn_dark.configure(style="SegOn.TButton" if self.theme == "dark" else "Seg.TButton")
        self._titlebar()

    def _titlebar(self):
        """Dunkle Titelleiste unter Windows 10/11 (wird sonst nicht mit umgefärbt)."""
        if os.name != "nt":
            return
        try:
            import ctypes
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            val = ctypes.c_int(1 if self.theme == "dark" else 0)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    def set_theme(self, name):
        self.apply_theme(name)
        self.log(f"Design: {'Dunkel' if name == 'dark' else 'Hell'}")

    def _style_brawler_button(self, btn, selected):
        P = self.P
        try:
            btn.configure(bg=P["sel"] if selected else P["card"], fg=P["fg"],
                          activebackground=P["btn_hover"], activeforeground=P["fg"],
                          highlightthickness=2,
                          highlightbackground=getattr(btn, "_rc", "") or P["card"],
                          highlightcolor=getattr(btn, "_rc", "") or P["accent"],
                          bd=0, relief="flat")
        except Exception:
            pass

    # ---- Aufbau ---------------------------------------------------------------
    def card(self, parent, title=None, pady=(0, 8), fill="x", expand=False):
        outer = ttk.Frame(parent, style="Card.TFrame", padding=(14, 10))
        outer.pack(fill=fill, expand=expand, pady=pady)
        if title:
            ttk.Label(outer, text=title, style="H2.TLabel").pack(anchor="w", pady=(0, 6))
        return outer

    def _box(self, parent, size):
        """Quadratisches Bildfeld mit fester Pixelgröße."""
        box = tk.Frame(parent, width=size, height=size)
        box.pack_propagate(False)
        lbl = tk.Label(box)
        lbl.pack(fill="both", expand=True)
        self._box_plain += [box, lbl]
        return box, lbl

    def build_ui(self):
        self._card_plain, self._box_plain = [], []
        # Kopfzeile: Name, Status, Hell/Dunkel
        head = ttk.Frame(self, padding=(18, 14, 18, 2))
        head.pack(fill="x")
        left = ttk.Frame(head)
        left.pack(side="left")
        ttk.Label(left, text="Jason AI", style="Title.TLabel").pack(side="left")
        ttk.Label(left, text=f"  v{VERSION}", style="Muted.TLabel").pack(side="left", pady=(9, 0))
        right = ttk.Frame(head)
        right.pack(side="right")
        self.btn_light = ttk.Button(right, text="Hell", command=lambda: self.set_theme("light"))
        self.btn_light.pack(side="left", padx=(0, 4))
        self.btn_dark = ttk.Button(right, text="Dunkel", command=lambda: self.set_theme("dark"))
        self.btn_dark.pack(side="left")
        self.upd_icon = tk.Canvas(left, width=34, height=34, highlightthickness=0, bd=0, cursor="hand2")
        self.upd_icon.bind("<Button-1>", lambda e: self.show_update_page())
        self._draw_update_icon()
        self.pill = ttk.Label(head, text="● Noch nicht verbunden", style="Pill.TLabel")
        self.pill.pack(side="right", padx=(10, 16))
        self.ping_lbl = ttk.Label(head, text="Ping –", style="Pill.TLabel", width=9)
        self.ping_lbl.pack(side="right")

        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=18, pady=(8, 18))

        self._build_control_tab()
        self._build_brawler_tab()
        self._build_status_tab()
        self._build_brain_tab()
        self._build_settings_tab()
        self._build_wissen_tab()
        self._build_update_tab()
        self.tabs.hide(self.upd_page)                 # Updates-Seite ist nur bei einem Update sichtbar
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)
        self.apply_theme()
        self.on_dist()

    def _page(self, title):
        page = ttk.Frame(self.tabs, padding=(0, 14, 0, 0))
        self.tabs.add(page, text=title)
        return page

    def _build_control_tab(self):
        t1 = self._page("Steuerung")

        tiles = ttk.Frame(t1, style="Card.TFrame", padding=(10, 6))
        tiles.pack(fill="x", pady=(0, 8))
        self.tile_vars, self.tile_lbls, self.tile_caps = {}, {}, {}
        for i, (key, cap) in enumerate([("wins", "Siege"), ("losses", "Niederlagen"),
                                        ("rate", "Siegquote"), ("ping", "Ping")]):
            tiles.columnconfigure(i, weight=1, uniform="tile")
            f = ttk.Frame(tiles, style="Card.TFrame")
            f.grid(row=0, column=i, sticky="nsew")
            self.tile_vars[key] = tk.StringVar(value="–")
            lbl = ttk.Label(f, textvariable=self.tile_vars[key], style="Tile.TLabel")
            lbl.pack()
            self.tile_caps[key] = ttk.Label(f, text=cap, style="TileCap.TLabel")
            self.tile_caps[key].pack()
            self.tile_lbls[key] = lbl

        # Live-Anzeige: was macht der Bot gerade?
        live = ttk.Frame(t1, style="Card.TFrame", padding=(14, 8))
        live.pack(fill="x", pady=(0, 8))
        live.columnconfigure(0, weight=1)
        self.live_state = tk.StringVar(value="■ Gestoppt")
        self.live_action = tk.StringVar(value="Drücke Start oder F8.")
        self.live_state_lbl = ttk.Label(live, textvariable=self.live_state, style="Card.TLabel",
                                        font=("Segoe UI", 14, "bold"))
        self.live_state_lbl.grid(row=0, column=0, sticky="w")
        ttk.Label(live, textvariable=self.live_action, style="CardMuted.TLabel", wraplength=300,
                  justify="left").grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.live_vars = {}
        mini = ttk.Frame(live, style="Card.TFrame")
        mini.grid(row=0, column=1, rowspan=2, sticky="e")
        for i, (key, cap) in enumerate((("hp", "Leben"), ("ammo", "Munition"), ("fps", "Tempo"))):
            f = ttk.Frame(mini, style="Card.TFrame")
            f.grid(row=0, column=i, padx=(14, 0))
            self.live_vars[key] = tk.StringVar(value="–")
            ttk.Label(f, textvariable=self.live_vars[key], style="Card.TLabel",
                      font=("Segoe UI", 12, "bold")).pack()
            ttk.Label(f, text=cap, style="TileCap.TLabel").pack()

        c1 = self.card(t1, "1 · Verbindung")
        seg = ttk.Frame(c1, style="Card.TFrame")
        seg.pack(fill="x", pady=(0, 8))
        self.btn_ctl_win = ttk.Button(seg, text="Fenster-Steuerung (empfohlen)",
                                      command=lambda: self.set_control("win"))
        self.btn_ctl_win.pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.btn_ctl_adb = ttk.Button(seg, text="ADB", command=lambda: self.set_control("adb"))
        self.btn_ctl_adb.pack(side="left", expand=True, fill="x", padx=(4, 0))
        self.win_box = ttk.Frame(c1, style="Card.TFrame")
        ttk.Label(self.win_box, style="CardMuted.TLabel", wraplength=560, justify="left", text=(
            "Direktsteuerung per Tastatur und Maus. BlueStacks sichtbar lassen. F8 startet, F9 stoppt.")).pack(anchor="w")
        wrow = ttk.Frame(self.win_box, style="Card.TFrame")
        wrow.pack(fill="x", pady=(6, 0))
        ttk.Button(wrow, text="Fenster testen", command=self.window_test).pack(
            side="left", expand=True, fill="x", padx=(0, 4))
        ttk.Button(wrow, text="Tasten anpassen", command=lambda: self.tabs.select(4)).pack(
            side="left", expand=True, fill="x", padx=(4, 0))
        self.adb_box = ttk.Frame(c1, style="Card.TFrame")
        row = ttk.Frame(self.adb_box, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Entry(row, textvariable=self.serial).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Prüfen", command=self.check_connection).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="ADB wählen …", command=self.select_adb).pack(side="left", padx=(8, 0))
        ttk.Label(self.adb_box, style="CardMuted.TLabel", wraplength=560, justify="left", text=(
            "BlueStacks: Zahnrad → Erweitert → ADB einschalten.")).pack(anchor="w", pady=(6, 0))
        self._show_control_box()

        c2 = self.card(t1, "2 · Spiel")
        g = ttk.Frame(c2, style="Card.TFrame")
        g.pack(fill="x")
        g.columnconfigure(1, weight=1)
        ttk.Label(g, text="Spielstil", style="Card.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 16), pady=4)
        cb = ttk.Combobox(g, textvariable=self.mode_var, values=list(MODES), state="readonly")
        cb.grid(row=0, column=1, columnspan=2, sticky="ew", pady=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_mode())
        ttk.Label(g, text="Brawler", style="Card.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 16), pady=4)
        bf = ttk.Frame(g, style="Card.TFrame")
        bf.grid(row=1, column=1, sticky="w", pady=4)
        box, self.ctl_img = self._box(bf, 52)
        box.pack(side="left", padx=(0, 10))
        tf = ttk.Frame(bf, style="Card.TFrame")
        tf.pack(side="left")
        self.ctl_name = tk.StringVar(value="Kein Brawler gewählt")
        self.ctl_cls = tk.StringVar(value="")
        ttk.Label(tf, textvariable=self.ctl_name, style="Card.TLabel",
                  font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(tf, textvariable=self.ctl_cls, style="CardMuted.TLabel").pack(anchor="w")
        ttk.Button(g, text="Ändern", command=lambda: self.tabs.select(1)).grid(row=1, column=2, padx=(10, 0))
        ttk.Label(g, text="Brawler suchen", style="Card.TLabel").grid(row=2, column=0, sticky="w",
                                                                        padx=(0, 16), pady=(8, 0))
        self.pick_var = tk.StringVar()
        self.pick_cb = ttk.Combobox(g, textvariable=self.pick_var, values=[])
        self.pick_cb.grid(row=2, column=1, columnspan=2, sticky="ew", pady=(8, 0))
        self.pick_cb.bind("<KeyRelease>", self._pick_typed)
        self.pick_cb.bind("<Return>", lambda e: self.pick_brawler(self.pick_var.get()))
        self.pick_cb.bind("<<ComboboxSelected>>", lambda e: self.pick_brawler(self.pick_var.get()))
        self.pick_hint = tk.StringVar(value="")
        hint_lbl = ttk.Label(g, textvariable=self.pick_hint, style="CardMuted.TLabel")
        hint_lbl.grid(row=3, column=1, columnspan=2, sticky="w", pady=(2, 0))
        hint_lbl.grid_remove()
        self.pick_hint.trace_add("write", lambda *a: hint_lbl.grid() if self.pick_hint.get() else hint_lbl.grid_remove())

        c3 = self.card(t1, "3 · Verhalten")
        r = ttk.Frame(c3, style="Card.TFrame")
        r.pack(fill="x", pady=(0, 8))
        ttk.Label(r, text="Kampfdistanz", style="Card.TLabel").pack(side="left")
        self.dist_txt = tk.StringVar()
        ttk.Label(r, textvariable=self.dist_txt, style="CardMuted.TLabel").pack(side="right")
        cr = ttk.Frame(c3, style="Card.TFrame")
        cr.pack(fill="x")
        ttk.Checkbutton(cr, text="Super automatisch einsetzen", variable=self.sup,
                        command=self.on_sup, style="Card.TCheckbutton").pack(side="left")
        ttk.Label(cr, text="F8 = Start   ·   F9 = Stop", style="CardMuted.TLabel").pack(side="right")

        act = ttk.Frame(t1)
        act.pack(fill="x", pady=(0, 10))
        self.btn_start = ttk.Button(act, text="Start  (F8)", style="Go.TButton", command=self.start_press)
        self.btn_start.pack(side="left", expand=True, fill="x", padx=(0, 6))
        self.btn_stop = ttk.Button(act, text="Stop  (F9)", style="Stop.TButton", command=self.stop_press)
        self.btn_stop.pack(side="left", expand=True, fill="x", padx=(6, 0))

        lc = self.card(t1, None, pady=(0, 0), fill="both", expand=True)
        hd = ttk.Frame(lc, style="Card.TFrame")
        hd.pack(fill="x", pady=(0, 8))
        ttk.Label(hd, text="Protokoll", style="H2.TLabel").pack(side="left")
        ttk.Button(hd, text="Leeren", style="Seg.TButton", command=self.clear_log).pack(side="right")
        self.logbox = tk.Text(lc, height=5, state="disabled", relief="flat", wrap="word",
                              font=("Consolas", 9), borderwidth=0, padx=8, pady=6, highlightthickness=0)
        self.logbox.pack(fill="both", expand=True)

    def _build_brawler_tab(self):
        t_b = self._page("Brawler")
        top = self.card(t_b)
        box, self.sel_img = self._box(top, 96)
        box.pack(side="left", padx=(0, 14))
        ttk.Button(top, text="Loadout …", style="Accent.TButton", command=self.loadout_dialog).pack(
            side="right", anchor="n")
        info = ttk.Frame(top, style="Card.TFrame")
        info.pack(side="left", fill="x", expand=True)
        self.sel_name = tk.StringVar(value="Kein Brawler gewählt")
        self.sel_cls = tk.StringVar(value="Wähle unten, welchen Brawler du spielst.")
        self.b_status = tk.StringVar(value="")
        ttk.Label(info, textvariable=self.sel_name, style="Big.TLabel").pack(anchor="w")
        ttk.Label(info, textvariable=self.sel_cls, style="CardMuted.TLabel", wraplength=380,
                  justify="left").pack(anchor="w", pady=(2, 0))
        self.lo_txt = tk.StringVar(value="")
        ttk.Label(info, textvariable=self.lo_txt, style="Card.TLabel", wraplength=380,
                  justify="left").pack(anchor="w", pady=(4, 0))
        ttk.Label(info, textvariable=self.b_status, style="CardMuted.TLabel", wraplength=380,
                  justify="left").pack(anchor="w", pady=(6, 0))

        bar = ttk.Frame(t_b)
        bar.pack(fill="x", pady=(0, 10))
        self.b_search = tk.StringVar()
        self.b_search.trace_add("write", lambda *a: self.filter_brawlers())
        ent = ttk.Entry(bar, textvariable=self.b_search)
        ent.pack(side="left", fill="x", expand=True)
        ent.bind("<Return>", lambda e: self.pick_brawler(self.b_search.get()))
        ttk.Button(bar, text="Neu laden", command=self.reload_brawlers).pack(side="left", padx=(8, 0))
        bar2 = ttk.Frame(t_b)
        bar2.pack(fill="x", pady=(0, 8))
        ttk.Label(bar2, text="Sortieren:", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        cb = ttk.Combobox(bar2, textvariable=self.sort_var, values=SORTS, state="readonly", width=28)
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self.filter_brawlers())
        ttk.Button(bar2, text="Trophäen laden …", command=self.trophy_dialog).pack(side="right")
        self.b_count = tk.StringVar(value="")
        ttk.Label(bar2, textvariable=self.b_count, style="Muted.TLabel").pack(side="right", padx=(0, 12))
        ttk.Label(t_b, text="Suche: Name, Klasse oder Seltenheit. Enter wählt den ersten Treffer.",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 6))

        wrap = ttk.Frame(t_b, style="Card.TFrame", padding=8)
        wrap.pack(fill="both", expand=True)
        self.b_canvas = tk.Canvas(wrap, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.b_canvas.yview)
        self.b_canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.b_canvas.pack(side="left", fill="both", expand=True)
        self.b_grid = tk.Frame(self.b_canvas)
        self._card_plain += [self.b_canvas, self.b_grid]
        self.b_canvas.create_window((0, 0), window=self.b_grid, anchor="nw")
        self.b_grid.bind("<Configure>", lambda e: self.b_canvas.configure(
            scrollregion=self.b_canvas.bbox("all")))
        self.b_canvas.bind("<Enter>", lambda e: self.b_canvas.bind_all("<MouseWheel>", self._wheel))
        self.b_canvas.bind("<Leave>", lambda e: self.b_canvas.unbind_all("<MouseWheel>"))
        self.b_canvas.bind("<Configure>", self._canvas_resized)

    def _build_status_tab(self):
        self.tab_status = self._page("Status")
        self.sv, self.sv_lbl = {}, {}

        def group(title, items):
            c = self.card(self.tab_status, title)
            c.columnconfigure(1, weight=1)
            g = ttk.Frame(c, style="Card.TFrame")
            g.pack(fill="x")
            g.columnconfigure(1, weight=1)
            for i, (key, label) in enumerate(items):
                ttk.Label(g, text=label, style="CardMuted.TLabel", width=18).grid(
                    row=i, column=0, sticky="nw", pady=2)
                self.sv[key] = tk.StringVar(value="–")
                lbl = ttk.Label(g, textvariable=self.sv[key], style="Card.TLabel", wraplength=340,
                                justify="left")
                lbl.grid(row=i, column=1, sticky="w", pady=2)
                self.sv_lbl[key] = lbl

        group("Allgemein", [("conn", "Verbindung"), ("ping", "Ping (ADB)"), ("fps", "Tempo (Bilder/s)"), ("ms", "Zeit pro Bild (ms)"), ("bot", "Bot"),
                            ("state", "Zustand"), ("ready", "Bereit")])
        group("Spiel", [("mode", "Modus"), ("brawler", "Brawler"), ("enemies", "Gegner sichtbar"),
                        ("matches", "Matches gespielt"), ("hp", "Leben (ich / Ziel)"), ("wins", "Siege"), ("losses", "Niederlagen"),
                        ("rate", "Siegquote"), ("unk", "Ergebnis unklar"), ("time", "Laufzeit")])
        group("Details", [("action", "Letzte Aktion"), ("estyle", "Gegner-Stil"), ("error", "Letzter Fehler"),
                          ("version", "Version")])
        row = ttk.Frame(self.tab_status)
        row.pack(fill="x")
        ttk.Button(row, text="Verbindung prüfen", command=self.check_connection).pack(
            side="left", expand=True, fill="x", padx=(0, 6))
        ttk.Button(row, text="Debug-Screenshot speichern", command=self.debug_screenshot).pack(
            side="left", expand=True, fill="x", padx=(6, 0))
        ttk.Button(self.tab_status, text="Selbsttest: prüft alles, was der Bot braucht", style="Accent.TButton",
                   command=self.run_selftest).pack(fill="x", pady=(8, 0))
        ttk.Button(self.tab_status, text="Statistik zurücksetzen (Siege / Niederlagen)",
                   command=self.reset_stats).pack(fill="x", pady=(8, 0))

    def _build_brain_tab(self):
        t = self._page("Gehirn")
        c1 = self.card(t)
        top = ttk.Frame(c1, style="Card.TFrame")
        top.pack(fill="x")
        top.columnconfigure(0, weight=1)
        self.bv = {}
        self.bv["level"] = tk.StringVar(value="–")
        self.bv["next"] = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.bv["level"], style="Card.TLabel",
                  font=("Segoe UI", 16, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(top, textvariable=self.bv["next"], style="CardMuted.TLabel").grid(row=0, column=1, sticky="e")
        self.lvl_bar = ttk.Progressbar(c1, maximum=100, style="Horizontal.TProgressbar")
        self.lvl_bar.pack(fill="x", pady=(6, 8))
        ttk.Checkbutton(c1, text="Die KI lernt aus jedem Match (empfohlen)", variable=self.learn,
                        style="Card.TCheckbutton", command=lambda: self._sync_bot()).pack(anchor="w")

        cp = self.card(t, "Lernfortschritt")
        self.prog_verdict = tk.StringVar(value="Noch keine Matches gespielt.")
        ttk.Label(cp, textvariable=self.prog_verdict, style="Card.TLabel", wraplength=560, justify="left",
                  font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 6))
        self.prog_tiles = {}
        tr = ttk.Frame(cp, style="Card.TFrame")
        tr.pack(fill="x", pady=(0, 8))
        for i, (k, cap) in enumerate((("win", "Siegquote"), ("eff", "Schaden-Bilanz"), ("deaths", "Tode / Match"),
                                      ("score", "Gesamtnote"))):
            tr.columnconfigure(i, weight=1, uniform="pt")
            f = ttk.Frame(tr, style="Card.TFrame")
            f.grid(row=0, column=i, sticky="ew")
            v = tk.StringVar(value="–")
            lb = ttk.Label(f, textvariable=v, style="Card.TLabel", font=("Segoe UI", 12, "bold"))
            lb.pack()
            ttk.Label(f, text=cap, style="TileCap.TLabel").pack()
            self.prog_tiles[k] = (v, lb)
        self.prog_canvas = tk.Canvas(cp, height=105, highlightthickness=0, bd=0)
        self.prog_canvas.pack(fill="x")
        self.prog_canvas.bind("<Configure>", lambda e: self._draw_progress())
        self.prog_note = tk.StringVar(value="")
        ttk.Label(cp, textvariable=self.prog_note, style="CardMuted.TLabel", wraplength=560,
                  justify="left").pack(anchor="w", pady=(6, 0))

        for k in ("brawler", "trend", "genes", "total"):
            self.bv[k] = tk.StringVar(value="–")
        ttk.Label(c1, textvariable=self.bv["brawler"], style="CardMuted.TLabel").pack(anchor="w", pady=(4, 0))

        c3 = self.card(t, "Gedächtnis: Fehler und Taktik")
        self.bv["mem"] = tk.StringVar(value="Noch keine Spielzüge gespeichert.")
        ttk.Label(c3, textvariable=self.bv["mem"], style="Card.TLabel", font=("Segoe UI", 10, "bold"),
                  wraplength=560, justify="left").pack(anchor="w")
        for key, cap in (("mistakes", "Häufigste Fehler"), ("rules", "Gelernte Taktik"), ("lessons", "Letzte Lektion")):
            ttk.Label(c3, text=cap, style="CardMuted.TLabel").pack(anchor="w", pady=(8, 1))
            self.bv[key] = tk.StringVar(value="–")
            ttk.Label(c3, textvariable=self.bv[key], style="Card.TLabel", wraplength=560,
                      justify="left").pack(anchor="w")
        ttk.Button(t, text="Gehirn zurücksetzen (alles Gelernte löschen)",
                   command=self.reset_brain).pack(fill="x", pady=(2, 0))

    # ---- Profi-Beobachter (Oberfläche) --------------------------------------------
    def _seg_switch(self, parent, items):
        """Umschalter mit Knöpfen. items: Liste (Beschriftung, Rahmen). Zeigt immer nur einen Rahmen."""
        bar = ttk.Frame(parent)
        bar.pack(fill="x", pady=(0, 8))
        btns = {}

        def show(i):
            for j, (_lab, fr) in enumerate(items):
                fr.pack_forget()
                btns[j].configure(style="Seg.TButton")
            items[i][1].pack(fill="both", expand=True)
            btns[i].configure(style="SegOn.TButton")
        for i, (lab, _fr) in enumerate(items):
            b = ttk.Button(bar, text=lab, style="Seg.TButton", command=lambda i=i: show(i))
            b.pack(side="left", fill="x", expand=True, padx=(0 if i == 0 else 4, 0))
            btns[i] = b
        show(0)
        return show

    def _build_pro_panel(self, f):
        c = self.card(f, "Profi-Beobachter")
        ttk.Label(c, style="CardMuted.TLabel", wraplength=560, justify="left", text=(
            "Die KI schaut zu, wie gute Spieler laufen und ausweichen, und übernimmt ihren Rhythmus. Öffne einen Stream "
            "(zum Beispiel auf Twitch) oder ein Video und lass das Spielfeld mit den Lebensbalken sichtbar.")).pack(anchor="w", pady=(0, 8))
        tiles = ttk.Frame(c, style="Card.TFrame")
        tiles.pack(fill="x", pady=(0, 6))
        self.pro_vars = {}
        for i, (k, cap) in enumerate((("min", "Beobachtet"), ("rev", "Seitenwechsel"), ("tempo", "Profi-Takt"), ("dist", "Abstand"))):
            tiles.columnconfigure(i, weight=1, uniform="pt")
            fr = ttk.Frame(tiles, style="Card.TFrame")
            fr.grid(row=0, column=i, sticky="nsew")
            self.pro_vars[k] = tk.StringVar(value="–")
            ttk.Label(fr, textvariable=self.pro_vars[k], style="Tile.TLabel").pack()
            ttk.Label(fr, text=cap, style="TileCap.TLabel").pack()
        self.pro_status = tk.StringVar(value="")
        ttk.Label(c, textvariable=self.pro_status, style="Card.TLabel", wraplength=560, justify="left").pack(anchor="w", pady=(6, 6))
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x")
        self.btn_pro_live = ttk.Button(row, text="Live zuschauen starten", style="Accent.TButton", command=self.pro_live_toggle)
        self.btn_pro_live.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Bereich wählen …", command=self.pro_pick_region).pack(side="left", padx=(6, 0))
        row2 = ttk.Frame(c, style="Card.TFrame")
        row2.pack(fill="x", pady=(6, 0))
        ttk.Button(row2, text="Video-Datei analysieren …", command=self.pro_clip).pack(side="left", fill="x", expand=True)
        self.pro_prog = ttk.Progressbar(c, mode="determinate", maximum=1.0)
        self.pro_prog.pack(fill="x", pady=(8, 0))
        ttk.Checkbutton(c, text="Die KI nutzt die Profi-Werte beim Ausweichen", variable=self.pro_use,
                        style="Card.TCheckbutton", command=self._pro_use_changed).pack(anchor="w", pady=(10, 0))
        c2 = self.card(f, "So geht es am besten")
        for line in ("1. Stream oder Video im Vollbild oder in einem großen Fenster öffnen, Brawl Stars im Bild.",
                     "2. „Bereich wählen“ und das Spielfeld (ohne Kamera und Chat) mit der Maus aufziehen.",
                     "3. „Live zuschauen“ starten. Je länger, desto genauer, ab etwa 40 Seitenwechseln wirkt es.",
                     "4. Am besten Duelle und Kämpfe. In ruhigen Phasen oder ohne Lebensbalken wird nichts gemessen."):
            ttk.Label(c2, text=line, style="CardMuted.TLabel", wraplength=560, justify="left").pack(anchor="w", pady=1)
        self._pro_refresh()

    def _pro_use_changed(self):
        self._save()
        self._sync_bot()

    def _pro_refresh(self):
        d = BRAIN.data.get("pro") or {}
        live = getattr(self, "pro_live_stats", None)
        sec = float(d.get("sec", 0.0)) + (live.sec if live else 0.0)
        n = len(d.get("rev", [])) + (len(live.rev) if live else 0)
        tp = BRAIN.pro_tempo()
        ds = sorted(d.get("dist", []))
        self.pro_vars["min"].set(f"{sec / 60:.1f} min" if sec else "–")
        self.pro_vars["rev"].set(str(n) if n else "–")
        self.pro_vars["tempo"].set(f"{tp:.2f} s" if tp else "–")
        self.pro_vars["dist"].set(f"{ds[len(ds) // 2] * 100:.0f} %" if ds else "–")
        if getattr(self, "pro_live", False):
            self.pro_status.set("● Live: beobachte den gewählten Bereich" + (" · Spieler und Gegner erkannt" if getattr(self, "pro_seen_now", False) else " · noch kein Duell erkannt"))
        elif tp:
            self.pro_status.set(f"Profi-Takt aktiv: Seitenwechsel etwa alle {tp:.2f} Sekunden.")
        else:
            self.pro_status.set(f"Noch zu wenig Daten: {n} von {PRO_MIN_REV} Seitenwechseln gemessen.")

    def pro_live_toggle(self):
        if getattr(self, "pro_live", False):
            self.pro_live = False
            self.btn_pro_live.configure(text="Live zuschauen starten")
            return
        if not ensure_mss(self.log):
            return
        self.pro_live = True
        self.btn_pro_live.configure(text="Zuschauen beenden")
        self.log("Profi-Beobachter: Live-Zuschauen gestartet")
        threading.Thread(target=self._pro_live_run, daemon=True).start()
        self._pro_tick()

    def _pro_tick(self):
        self._pro_refresh()
        if getattr(self, "pro_live", False):
            self.after(1000, self._pro_tick)

    def _pro_grab_default(self):
        import mss
        sct = mss.mss()
        reg = self.pro_region
        mon = dict(left=reg[0], top=reg[1], width=reg[2], height=reg[3]) if reg else sct.monitors[1]

        def grab():
            return np.array(sct.grab(mon))[:, :, :3]
        return grab

    def _pro_live_run(self):
        try:
            grab = self._pro_grab_default() if getattr(self, "_pro_grab", None) is None else self._pro_grab()
            st = ProStats()
            self.pro_live_stats = st
            t0 = time.time()
            last_save = t0
            while self.pro_live:
                t = time.time()
                img = grab()
                if img is None:
                    break
                g, r = pro_bars(img)
                st.add(t - t0, g, r)
                self.pro_seen_now = bool(g and r)
                if t - last_save > 30:
                    last_save = t
                    st.flush()
                    BRAIN.pro_add(st)
                    st = ProStats()
                    self.pro_live_stats = st
                    t0 = t
                dt = time.time() - t
                time.sleep(max(0.0, 1.0 / 15.0 - dt))
            st.flush()
            BRAIN.pro_add(st)
        except Exception as e:
            self.log(f"✗ Profi-Beobachter: {e}")
        finally:
            self.pro_live = False
            self.pro_live_stats = None
            self.after(0, lambda: (self.btn_pro_live.configure(text="Live zuschauen starten"), self._pro_refresh()))
            self.log("Profi-Beobachter: Live-Zuschauen beendet")

    def pro_pick_region(self):
        if not ensure_mss(self.log):
            return
        try:
            import mss
            mw = mss.mss().monitors[1]["width"]
        except Exception as e:
            messagebox.showerror("Bereich wählen", str(e))
            return
        top = tk.Toplevel(self)
        top.attributes("-fullscreen", True)
        try:
            top.attributes("-alpha", 0.3)
            top.attributes("-topmost", True)
        except Exception:
            pass
        top.configure(bg="black")
        cv = tk.Canvas(top, bg="black", highlightthickness=0, cursor="crosshair")
        cv.pack(fill="both", expand=True)
        cv.create_text(top.winfo_screenwidth() // 2, 60, fill="white", font=("Segoe UI", 18, "bold"),
                       text="Spielfeld mit der Maus aufziehen · Esc bricht ab")
        st = {}

        def down(e):
            st["x"], st["y"] = e.x_root, e.y_root
            st["id"] = cv.create_rectangle(e.x, e.y, e.x, e.y, outline="#6c5ce7", width=3)

        def drag(e):
            if "id" in st:
                cv.coords(st["id"], st["x"] - top.winfo_rootx(), st["y"] - top.winfo_rooty(), e.x, e.y)

        def up(e):
            if "x" not in st:
                return
            x0, x1 = sorted((st["x"], e.x_root))
            y0, y1 = sorted((st["y"], e.y_root))
            top.destroy()
            if x1 - x0 < 120 or y1 - y0 < 80:
                self.log("Bereich zu klein - nichts geändert")
                return
            k = mw / float(self.winfo_screenwidth() or mw)
            self.pro_region = [int(x0 * k), int(y0 * k), int((x1 - x0) * k), int((y1 - y0) * k)]
            self._save()
            self.log(f"Profi-Beobachter: Bereich {self.pro_region[2]}x{self.pro_region[3]} gewählt")
        cv.bind("<ButtonPress-1>", down)
        cv.bind("<B1-Motion>", drag)
        cv.bind("<ButtonRelease-1>", up)
        top.bind("<Escape>", lambda e: top.destroy())
        top.focus_force()

    def pro_clip(self):
        path = filedialog.askopenfilename(title="Video wählen", filetypes=[("Video", "*.mp4 *.mov *.mkv *.avi *.webm"), ("Alle", "*.*")])
        if not path:
            return
        self.pro_prog.configure(value=0)
        self.pro_status.set("Analysiere das Video …")

        def work():
            try:
                st = pro_analyze_video(path, progress=lambda p: self.after(0, lambda: self.pro_prog.configure(value=p)))
                sm = st.summary()
                BRAIN.pro_add(st)
                msg = (f"Video fertig: {sm['sec']:.0f} s Kampf erkannt, {sm['n_rev']} Seitenwechsel"
                       + (f", Median {sm['rev_med']:.2f} s" if sm["rev_med"] else ""))
                self.log("✓ " + msg)
            except Exception as e:
                self.log(f"✗ Video-Analyse fehlgeschlagen: {e}")
            self.after(0, self._pro_refresh)
        threading.Thread(target=work, daemon=True).start()

    def _build_wissen_tab(self):
        t = self._page("Wissen")
        fw, fp = ttk.Frame(t), ttk.Frame(t)
        self._build_pro_panel(fp)
        self._seg_switch(t, [("Nachschlagen", fw), ("Profi-Beobachter", fp)])
        c = self.card(fw, pady=(0, 8))
        self.wissen_head = tk.StringVar(value="")
        ttk.Label(c, textvariable=self.wissen_head, style="Card.TLabel", font=("Segoe UI", 10, "bold"),
                  wraplength=560, justify="left").pack(anchor="w")
        self.wissen_me = tk.StringVar(value="")
        ttk.Label(c, textvariable=self.wissen_me, style="CardMuted.TLabel", wraplength=560,
                  justify="left").pack(anchor="w", pady=(4, 6))
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Label(row, text="Suchen", style="Card.TLabel").pack(side="left", padx=(0, 8))
        self.wissen_q = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.wissen_q)
        e.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Alle zeigen", command=lambda: self.wissen_q.set("")).pack(side="left", padx=(8, 0))
        self.wissen_q.trace_add("write", lambda *a: self.after_idle(self._wissen_render))
        box = ttk.Frame(fw, style="Card.TFrame", padding=2)
        box.pack(fill="both", expand=True)
        sb = ttk.Scrollbar(box, orient="vertical")
        self.wtext = tk.Text(box, wrap="word", relief="flat", borderwidth=0, padx=12, pady=6, highlightthickness=0,
                             yscrollcommand=sb.set, cursor="arrow")
        sb.configure(command=self.wtext.yview)
        sb.pack(side="right", fill="y")
        self.wtext.pack(side="left", fill="both", expand=True)
        self.wtext.bind("<Key>", lambda e: "break" if e.state & 4 == 0 and e.keysym not in
                        ("Up", "Down", "Prior", "Next", "Home", "End") else None)
        self._wissen_render()

    def _wissen_render(self):
        if not hasattr(self, "wtext"):
            return
        q = self.wissen_q.get()
        rows = wissen_lines(q)
        self.wtext.configure(state="normal")
        self.wtext.delete("1.0", "end")
        if not rows:
            self.wtext.insert("end", "Dazu weiß die KI noch nichts. Anderes Stichwort probieren.", "t")
        for kind, text in rows:
            self.wtext.insert("end", text + "\n", kind)
        self.wtext.configure(state="disabled")
        n_f = sum(len(f) for _t, f in WISSEN_MECHANIK)
        self.wissen_head.set(f"Die KI kennt {n_f} Spielregeln, {len(WISSEN_KLASSEN)} Klassen, {len(WISSEN_BRAWLER)} "
                             f"Brawler-Steckbriefe, 24 Ranked-Karten und 7 Modi. Davon wirken Klasse, Brawler und Kampflagen direkt im Verhalten.")
        info = wissen_brawler_info(self.brawler_name)
        self.wissen_me.set(f"Dein Brawler {self.brawler_name}: {info[0]} {info[1]}" if info and self.brawler_name else
                           (f"Dein Brawler {self.brawler_name}: noch kein eigener Steckbrief, die KI nutzt die Klasse "
                            f"({self.brawler_class or 'unbekannt'})." if self.brawler_name else ""))

    def reset_brain(self):
        if messagebox.askyesno("Gehirn zurücksetzen", "Wirklich alles Gelernte löschen?"):
            BRAIN.reset()
            self._brain_update()

    def _brain_update(self):
        try:
            self._progress_update()
        except Exception:
            pass
        name = self.brawler_name or "Unbekannt"
        d = BRAIN.data
        e = d["brawlers"].get(name)
        tot = d.get("total", 0)
        self.bv["level"].set(BRAIN.level())
        self.bv["total"].set(str(tot))
        steps = (0, 10, 50, 150, 400)
        nxt = next((x for x in steps[1:] if tot < x), None)
        if nxt is None:
            self.bv["next"].set(f"{tot} Matches · höchste Stufe")
            self.lvl_bar.configure(value=100)
        else:
            lo = max(x for x in steps if x <= tot)
            self.bv["next"].set(f"{tot} Matches · noch {nxt - tot} bis zur nächsten Stufe")
            self.lvl_bar.configure(value=100 * (tot - lo) / (nxt - lo))
        if not e or not e.get("matches"):
            self.bv["brawler"].set(f"{name}: noch keine Matches")
            self.bv["trend"].set("–")
            self.bv["genes"].set("Standard (noch nichts gelernt)")
        else:
            n = e["matches"]
            rate = int(100 * e["wins"] / max(1, e["wins"] + e["losses"]))
            self.bv["brawler"].set(f"{name}: {n} Matches, {e['wins']} Siege / {e['losses']} Niederlagen ({rate}%)")
            self.bv["trend"].set(f"{BRAIN.trend(name)} | {e['accepted']} von {e['tries']} Versuchen übernommen")
            self.bv["genes"].set("   ·   ".join(
                f"{GENES[k][4]} {e['best'][k]:+.2f}" if k in ("aggr", "retreat") else f"{GENES[k][4]} {e['best'][k]:.2f}"
                for k in GENES))
        ls = d.get("lessons", [])[-1:]
        if ls:
            x = ls[0]
            self.bv["lessons"].set(f"{x['brawler']}: " + (x['text'] if len(x['text']) <= 110 else x['text'][:107] + "…"))
        # Spielgedächtnis
        plays = d.get("plays", [])
        n_pl = sum(len(x.get("w", [])) for x in plays)
        n_states = sum(len(v) for k, v in d.get("tact", {}).items() if k == "*")
        self.bv["mem"].set(f"{n_pl} Spielzüge aus {len(plays)} Matches gespeichert · {n_states} Kampflagen bekannt"
                           if plays else "Noch keine Spielzüge gespeichert - spiel ein paar Matches.")
        mk = d.get("mistakes", {})
        tot_mk = sum(mk.values())
        if tot_mk:
            top = sorted(mk.items(), key=lambda kv: -kv[1])[:3]
            self.bv["mistakes"].set("\n".join(
                f"{i + 1}. {MISTAKES.get(k, k)} – {v}× ({100 * v // tot_mk} %)" for i, (k, v) in enumerate(top)))
        else:
            self.bv["mistakes"].set("Noch keine Fehler ausgewertet.")
        rules = []
        for st_, cells in d.get("tact", {}).get("*", {}).items():
            try:
                base = BRAIN.tact_value("*", st_, 0)
                for a_ in (1, 2, 3):
                    v, n_ = BRAIN.tact_value("*", st_, a_)
                    if n_ >= 6 and v > base[0] + 0.08:
                        rules.append((v - base[0], st_, a_, int(n_)))
            except Exception:
                continue
        rules.sort(reverse=True)
        self.bv["rules"].set("\n".join(
            f"{tactic_label(st_)} → {STANCES[a_]} (+{gain:.2f}, {n_}×)"
            for gain, st_, a_, n_ in rules[:3]) if rules else "Noch nichts Eindeutiges gefunden - die KI probiert weiter aus.")

    def _progress_rows(self):
        h = [x for x in BRAIN.data.get("history", []) if isinstance(x, dict) and "s" in x]
        if not h:                                    # ältere Daten ohne Verlauf: Noten des erfahrensten Brawlers
            bs = BRAIN.data.get("brawlers", {})
            if bs:
                nm = max(bs, key=lambda k: len(bs[k].get("scores", [])))
                h = [dict(b=nm, r=None, s=v) for v in bs[nm].get("scores", [])]
        return h

    @staticmethod
    def _avg(rows, f):
        v = [f(x) for x in rows if f(x) is not None]
        return sum(v) / len(v) if v else None

    def _progress_update(self):
        h = self._progress_rows()
        n = len(h)
        if n < 6:
            self.prog_verdict.set(f"Noch zu wenig Daten für einen Vergleich ({n} von 6 Matches).")
            for v, lb in self.prog_tiles.values():
                v.set("–")
            self.prog_note.set("Der Vergleich zeigt deine ersten Matches gegen die letzten. "
                               "Je mehr Matches, desto aussagekräftiger.")
            return
        k = max(3, min(10, n // 2))
        a, b = h[:k], h[-k:]
        P = self.P

        def eff(x):
            d, t = x.get("d"), x.get("k")
            return None if d is None or t is None else d / (d + t + 0.2)

        def row(key, f, fmt, better_high=True):
            va, vb = self._avg(a, f), self._avg(b, f)
            v, lb = self.prog_tiles[key]
            if va is None or vb is None:
                v.set("–")
                lb.configure(foreground=P["fg"])
                return None
            diff = vb - va
            good = diff > 0 if better_high else diff < 0
            same = abs(diff) < (0.02 if key != "deaths" else 0.05)
            arrow = "→" if same else ("↑" if diff > 0 else "↓")
            v.set(f"{fmt(va)} {arrow} {fmt(vb)}")
            lb.configure(foreground=P["fg"] if same else (P["ok"] if good else P["err"]))
            return 0 if same else (1 if good else -1)

        pct = lambda x: f"{x * 100:.0f} %"
        r1 = row("win", lambda x: None if x.get("r") is None else float(x["r"]), pct)
        r2 = row("eff", eff, pct)
        r3 = row("deaths", lambda x: float(x["x"]) if x.get("x") is not None else None, lambda x: f"{x:.1f}", False)
        r4 = row("score", lambda x: float(x["s"]), lambda x: f"{x:.2f}")
        votes = [r for r in (r1, r2, r3, r4) if r is not None]
        tot = sum(votes)
        if r4 == 1 or (tot >= 2):
            msg = "Die KI wird besser."
        elif r4 == -1 and tot <= -2:
            msg = "Zuletzt läuft es schlechter als am Anfang - das Gehirn probiert weiter."
        else:
            msg = "Bisher ungefähr auf dem Niveau vom Anfang."
        self.prog_verdict.set(f"{msg}  (erste {k} Matches → letzte {k})")
        ok = sum(e.get("accepted", 0) for e in BRAIN.data["brawlers"].values())
        tr = sum(e.get("tries", 0) for e in BRAIN.data["brawlers"].values())
        self.prog_note.set(f"{n} Matches · {ok} von {tr} Versuchen übernommen · Lernmodus: {BRAIN.meta()['text']}\n"
                           f"Eigenes Lernziel: {BRAIN.goal_text()}")
        self._draw_progress()

    def _draw_progress(self):
        c = getattr(self, "prog_canvas", None)
        if c is None:
            return
        P = self.P
        c.delete("all")
        c.configure(bg=P["input"])
        h = self._progress_rows()
        W, H = max(200, c.winfo_width()), 105
        pl, pr, pt, pb = 34, 10, 10, 18
        for i in range(3):                           # Hilfslinien 0 / 0.5 / 1
            y = pt + (H - pt - pb) * i / 2
            c.create_line(pl, y, W - pr, y, fill=P["border"])
            c.create_text(pl - 6, y, text=f"{1 - i / 2:.1f}", fill=P["muted"], anchor="e", font=("Segoe UI", 8))
        if len(h) < 2:
            c.create_text(W / 2, H / 2, text="Noch keine Matches", fill=P["muted"], font=("Segoe UI", 9))
            return
        n = len(h)
        X = lambda i: pl + (W - pl - pr) * i / max(1, n - 1)
        Y = lambda v: pt + (H - pt - pb) * (1 - max(0.0, min(1.0, v)))
        for i, x in enumerate(h):
            r = x.get("r")
            col = P["ok"] if r == 1 else P["err"] if r == 0 else P["muted"]
            c.create_oval(X(i) - 2.5, Y(x["s"]) - 2.5, X(i) + 2.5, Y(x["s"]) + 2.5, fill=col, outline="")
        pts = []
        for i in range(n):
            w = h[max(0, i - 4):i + 1]
            pts += [X(i), Y(sum(q["s"] for q in w) / len(w))]
        c.create_line(*pts, fill=P["accent"], width=2, smooth=True)
        c.create_text(pl, H - 4, text="älteste", fill=P["muted"], anchor="sw", font=("Segoe UI", 8))
        c.create_text(W - pr, H - 4, text="neueste", fill=P["muted"], anchor="se", font=("Segoe UI", 8))

    def _brain_tick(self):
        try:
            self._brain_update()
        except Exception:
            pass
        self.after(3000, self._brain_tick)

    def _build_settings_tab(self):
        t = self._page("Einstellungen")
        fv, fs, ff = ttk.Frame(t), ttk.Frame(t), ttk.Frame(t)
        self._seg_switch(t, [("Verhalten", fv), ("Steuerung", fs), ("Fehlersuche", ff)])
        ca = self.card(fv, "Zielen")
        ttk.Checkbutton(ca, text="Aimbot-Zielen: bestes Schussziel wählen, Bewegung genauer vorhersagen", variable=self.aimbot,
                        style="Card.TCheckbutton", command=self._save).pack(anchor="w")
        ttk.Label(ca, style="CardMuted.TLabel", wraplength=560, justify="left", text=(
            "Wählt unter allen Gegnern in Reichweite den, der am besten zu treffen ist (verletzt, nah, läuft gleichmäßig), "
            "schätzt die Laufrichtung aus mehreren Bildern und schießt etwas schneller nacheinander. Gilt ab dem nächsten Start.")).pack(anchor="w", pady=(4, 0))
        cd = self.card(fv, "Ausweichen")
        ttk.Checkbutton(cd, text="Geschossen ausweichen: fliegende Geschosse erkennen und seitlich aus der Bahn gehen",
                        variable=self.dodge_proj, style="Card.TCheckbutton",
                        command=lambda: (self._sync_bot(), self._save())).pack(anchor="w")
        ttk.Label(cd, style="CardMuted.TLabel", wraplength=560, justify="left", text=(
            "Erkennt kleine helle Flecken, die schnell geradeaus auf dich zufliegen, und rechnet aus, ob sie dich treffen "
            "würden. Wenn ja, läuft die KI zur Seite. Im Protokoll steht „Geschoss erkannt - weiche aus“.")).pack(anchor="w", pady=(4, 0))
        cf = self.card(fv, "Eingabe-Tempo")
        ttk.Checkbutton(cf, text="Schnell-Modus: kürzere Pausen bei Schüssen und Fähigkeiten", variable=self.fast_input,
                        style="Card.TCheckbutton", command=self._save).pack(anchor="w")
        ttk.Label(cf, style="CardMuted.TLabel", wraplength=560, justify="left", text=(
            "Halbiert die Wartezeit zwischen Mausbewegung und Tastendruck. Die KI zielt und schießt schneller. "
            "Wenn BlueStacks Schüsse verschluckt, wieder ausschalten. Gilt ab dem nächsten Start.")).pack(anchor="w", pady=(4, 0))
        cs = self.card(fv, "Siegerkennung")
        ttk.Checkbutton(cs, text="Sieg oder Niederlage nach Trophäen entscheiden", variable=self.trophy_result,
                        style="Card.TCheckbutton", command=self._save).pack(anchor="w")
        ttk.Label(cs, style="CardMuted.TLabel", wraplength=560, justify="left", text=(
            "Mehr Trophäen nach dem Match = Sieg. Weniger oder gleich viele = Niederlage. Die App fragt dafür "
            "deinen Stand beim Supercell-Server ab (bis zu 80 Sekunden nach dem Match). Braucht API-Schlüssel "
            "und Spielertag aus „Trophäen laden“ im Brawler-Tab.")).pack(anchor="w", pady=(4, 0))

        c2 = self.card(fs, "Tastenbelegung")
        g = ttk.Frame(c2, style="Card.TFrame")
        g.pack(fill="x")
        names = [("k_up", "Hoch"), ("k_left", "Links"), ("k_down", "Runter"), ("k_right", "Rechts"),
                 ("k_super", "Super"), ("k_gadget", "Gadget"), ("k_attack", "Angriff"),
                 ("k_hyper", "Hypercharge")]
        for i, (k, label) in enumerate(names):
            r, c = divmod(i, 3)
            ttk.Label(g, text=label, style="Card.TLabel").grid(row=r, column=c * 2, sticky="w", padx=(0, 6), pady=3)
            ttk.Entry(g, textvariable=self.keyvars[k], width=7).grid(row=r, column=c * 2 + 1, padx=(0, 18), pady=3)
            self.keyvars[k].trace_add("write", lambda *a: self.after_idle(self._sync_bot))
        ttk.Label(c2, style="CardMuted.TLabel", wraplength=560, justify="left", text=(
            "Muss zur BlueStacks-Steuerung passen. Gezielt wird mit der Maus. Angriff leer = linke Maustaste."
            )).pack(anchor="w", pady=(6, 0))

        cu = self.card(ff, "Updates")
        ttk.Label(cu, text=f"Installiert: {VERSION}. Das blaue Zeichen oben rechts erscheint, wenn es ein Update gibt.",
                  style="CardMuted.TLabel", wraplength=540, justify="left").pack(anchor="w")
        ttk.Button(cu, text="Jetzt nach Updates suchen / Update aus Datei", command=self.show_update_page).pack(
            fill="x", pady=(8, 0))
        cg = self.card(ff, "Gegner-Bilder sammeln")
        ttk.Checkbutton(cg, text="Beim Spielen kleine Bilder der Gegner sammeln (für die Brawler-Erkennung)",
                        variable=self.collect, style="Card.TCheckbutton",
                        command=lambda: self._sync_bot()).pack(anchor="w")
        ttk.Label(cg, style="CardMuted.TLabel", wraplength=560, justify="left", text=(
            "Speichert pro Match höchstens 60 kleine Ausschnitte von Figuren (keine Namen). Mit Spielertag und API-Schlüssel "
            "(Brawler → Trophäen laden) merkt sich die App nach dem Match auch, welche Brawler gespielt haben. "
            "Mit ein paar Dutzend Matches kann Claude daraus die Erkennung bauen.")).pack(anchor="w", pady=(4, 6))
        ttk.Button(cg, text="Gegner-Daten als ZIP packen", style="Accent.TButton",
                   command=self.enemy_package).pack(fill="x")

        c4 = self.card(ff, "Fehlersuche")
        ttk.Checkbutton(c4, text="Bei Fehlern Bildfolgen aufnehmen (besiegt, viel Schaden, festgefahren)",
                        variable=self.record, style="Card.TCheckbutton",
                        command=lambda: self._sync_bot()).pack(anchor="w")
        ttk.Label(c4, style="CardMuted.TLabel", wraplength=560, justify="left", text=(
            "Speichert die Sekunden vor dem Fehler (kleine Bilder, höchstens 40 Aufnahmen). Das Paket enthält "
            "keinen API-Schlüssel.")).pack(anchor="w", pady=(4, 6))
        ttk.Button(c4, text="Fehler-Paket erstellen (ZIP)", style="Accent.TButton",
                   command=self.error_package).pack(fill="x")

        c3 = self.card(fs, "BlueStacks-Fenster")
        ttk.Label(c3, style="CardMuted.TLabel", wraplength=560, justify="left", text=(
            "Ränder abschneiden (Pixel). „Fenster testen“ speichert fenster_test.png.")).pack(anchor="w", pady=(0, 6))
        row = ttk.Frame(c3, style="Card.TFrame")
        row.pack(fill="x")
        for i, label in enumerate(("Links", "Oben", "Rechts", "Unten")):
            ttk.Label(row, text=label, style="Card.TLabel").pack(side="left", padx=(0, 4))
            ttk.Entry(row, textvariable=self.cropvars[i], width=5).pack(side="left", padx=(0, 14))
            self.cropvars[i].trace_add("write", lambda *a: self.after_idle(self._sync_bot))
        ttk.Button(c3, text="Fenster testen", style="Accent.TButton", command=self.window_test).pack(
            fill="x", pady=(10, 0))

    def error_package(self):
        dest = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fehlerpaket.zip")
        try:
            make_error_package(dest)
            size = os.path.getsize(dest) / 1e6
            self.log(f"✓ Fehler-Paket erstellt: fehlerpaket.zip ({size:.1f} MB)")
            messagebox.showinfo("Fehler-Paket", f"Fertig: fehlerpaket.zip ({size:.1f} MB).\n"
                                "Der Ordner öffnet sich. Zieh die Datei in den Chat mit Claude.")
            try:
                subprocess.Popen(["explorer", "/select,", dest])
            except Exception:
                pass
        except Exception as e:
            self.log(f"✗ Fehler-Paket fehlgeschlagen: {e}")

    def set_control(self, kind):
        if self.control.get() != kind:
            self.control.set(kind)
            self.on_control()

    def _show_control_box(self):
        win = self.control.get() == "win"
        self.adb_box.pack_forget()
        self.win_box.pack_forget()
        (self.win_box if win else self.adb_box).pack(fill="x")
        self.btn_ctl_win.configure(style="SegOn.TButton" if win else "Seg.TButton")
        self.btn_ctl_adb.configure(style="Seg.TButton" if win else "SegOn.TButton")

    def on_control(self):
        self._show_control_box()
        if self.control.get() == "win":
            threading.Thread(target=lambda: ensure_mss(self.log), daemon=True).start()
            self.log("Steuerung: Fenster (Tastatur/Maus). F8 startet, F9 stoppt den Bot.")
        else:
            self.log("Steuerung: ADB")
        self._sync_bot()

    def window_test(self):
        if self.control.get() != "win":
            messagebox.showinfo("Fenster testen", "Wähle oben zuerst die Fenster-Steuerung.")
            return

        def work():
            if not ensure_mss(self.log):
                return
            b = self.get_bot()
            img, info = b.adb.window_test()
            if img is None:
                self.log("✗ " + info)
            else:
                h, w = img.shape[:2]
                state, _ = b.get_state(img)
                self.log(f"✓ Fenster gesehen: {w}x{h} px, Zustand: {state}. Bild: fenster_test.png")
        threading.Thread(target=work, daemon=True).start()

    def _build_update_tab(self):
        t3 = self._page("Updates")
        self.upd_page = t3
        c1 = self.card(t3, "Version")
        ttk.Label(c1, text=f"Installiert: {VERSION}", style="Big.TLabel").pack(anchor="w")
        self.upd_text = tk.StringVar(value="Suche nach Updates …" if self.auto_update.get()
                                     else "Automatische Suche ist aus.")
        ttk.Label(c1, textvariable=self.upd_text, style="CardMuted.TLabel", wraplength=560,
                  justify="left").pack(anchor="w", pady=(4, 0))
        # Nur sichtbar, wenn es ein Update gibt
        self.upd_new = ttk.Frame(c1, style="Card.TFrame")
        self.upd_notes = tk.StringVar(value="")
        ttk.Label(self.upd_new, textvariable=self.upd_notes, style="Card.TLabel", wraplength=560,
                  justify="left").pack(anchor="w", pady=(8, 8))
        self.btn_install = ttk.Button(self.upd_new, text="Jetzt installieren", style="Accent.TButton",
                                      command=self.install_now)
        self.btn_install.pack(fill="x")
        ttk.Label(self.upd_new, style="CardMuted.TLabel", text=(
            "Vor dem Update wird eine Sicherung (jason_ai.py.bak) angelegt.")).pack(anchor="w", pady=(6, 0))
        row = self.upd_row = ttk.Frame(c1, style="Card.TFrame")
        row.pack(fill="x", pady=(10, 0))
        ttk.Checkbutton(row, text="Automatisch suchen (beim Start und alle 30 Minuten)",
                        variable=self.auto_update, style="Card.TCheckbutton").pack(side="left")
        ttk.Button(row, text="Jetzt prüfen", command=lambda: self.start_update_check(False)).pack(side="right")

        c2 = self.card(t3, "Andere Wege")
        ttk.Button(c2, text="Update aus Datei …", command=self.update_from_file).pack(fill="x")
        ttk.Button(c2, text="Update aus Zwischenablage", command=self.update_from_clipboard).pack(
            fill="x", pady=(8, 0))
        ttk.Label(c2, text="Update-Quelle (https-Link zur version.json):", style="CardMuted.TLabel").pack(
            anchor="w", pady=(12, 4))
        ttk.Entry(c2, textvariable=self.update_url).pack(fill="x")

        hn = self.card(t3, "Hinweis", pady=(0, 0))
        ttk.Label(hn, style="CardMuted.TLabel", wraplength=540, justify="left", text=(
            "Supercell verbietet Bots in den Nutzungsbedingungen. Dein Account kann gesperrt werden. "
            "Am sichersten testest du mit einem Zweitaccount.")).pack(anchor="w")

    # ---- Hilfsfunktionen -------------------------------------------------
    def log(self, msg):
        tag = "ok" if msg.startswith("✓") or msg.startswith("Bereit!") else \
              "err" if msg.startswith("✗") or "Fehler" in msg or "Nicht bereit" in msg else "info"

        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(time.strftime("%d.%m. %H:%M:%S  ") + msg + "\n")
        except Exception:
            pass

        def _w():
            self.logbox.configure(state="normal")
            self.logbox.insert("end", time.strftime("%H:%M:%S  "), "time")
            self.logbox.insert("end", msg + "\n", tag)
            self.logbox.see("end")
            self.logbox.configure(state="disabled")
        self.after(0, _w)

    def clear_log(self):
        self.logbox.configure(state="normal")
        self.logbox.delete("1.0", "end")
        self.logbox.configure(state="disabled")

    def get_bot(self):
        if self.bot is None:
            self.bot = Bot(self.serial.get().strip(), self.log)
            self.bot.serial_cb = lambda sv: self.after(0, lambda: self.serial.set(sv))
            self.bot.on_result = lambda r: self.after(0, lambda: self._count_result(r))
            self.bot.on_match_start = self._trophy_match_start
            self.bot.battle_cb = self._battle_capture
            self.bot.result_resolver = self._trophy_resolve
        self._sync_bot()
        return self.bot

    def _crop(self):
        out = []
        for v in self.cropvars:
            try:
                out.append(max(0, int(float(v.get().strip() or 0))))
            except ValueError:
                out.append(0)
        return tuple(out)

    def _loadout(self):
        return self.loadouts.get(str(self.brawler_id), {})

    def _sync_bot(self):
        b = self.bot
        if b is None:
            return
        b.brawler_class = self.brawler_class
        b.brawler_name = self.brawler_name
        lo = self._loadout()
        g = lo.get("gadget") or {}
        b.gadget_kind = gadget_kind((g.get("desc", "") + " " + g.get("name", ""))) if g.get("name") else ""
        b.apply_mode(self.mode_var.get())
        b.set_backend(self.control.get(), self.serial.get().strip(),
                      {k: v.get().strip() for k, v in self.keyvars.items()}, self._crop())
        if not b.direct:
            b.adb.serial = self.serial.get().strip()
        b.use_super = self.sup.get()
        global INPUT_SCALE
        INPUT_SCALE = 0.5 if self.fast_input.get() else 1.0
        b.learn = self.learn.get()
        b.aimbot = self.aimbot.get()
        b.dodge_proj = self.dodge_proj.get()
        b.pro_use = self.pro_use.get()
        b.record = self.record.get()
        b.collect = self.collect.get()
        b.rec.enabled = b.record

    def on_mode(self):
        name = self.mode_var.get()
        self.dist.set(profile_for(name, self.brawler_class, self.brawler_name)[0])
        self.on_dist()
        self.sup.set(MODES[name]["super"])
        if self.bot:
            self._sync_bot()
        self.log("Modus: " + name)

    def on_dist(self, _=None):
        v = self.dist.get()
        self.dist_txt.set(f"automatisch je nach Brawler  ·  {dist_label(v)}")

    def on_sup(self):
        if self.bot:
            self.bot.use_super = self.sup.get()

    # ---- Aktionen -----------------------------------------------------------
    def prepare(self):
        if self.preparing:
            return
        b = self.get_bot()
        b.apply_mode(self.mode_var.get())
        self.preparing = True
        self.btn_start.config(state="disabled")
        self.log("Bereit machen ...")

        def cb(label, ok, detail):
            self.log(("✓ " if ok else "✗ ") + label + (" - " + detail if detail else ""))

        def work():
            if b.direct and not ensure_mss(self.log):
                self.log("✗ Nicht bereit - das Paket mss fehlt (Internet nötig).")
                self.preparing = False
                self.after(0, lambda: self.btn_start.config(state="normal"))
                return
            ok = b.prepare(cb)
            self.log("Bereit!" if ok else "Nicht bereit - siehe oben.")
            if ok and self.auto_start.get() and not b.running:
                self.log("Starte den Bot ...")
                self.after(0, self.toggle)
            self.preparing = False
            self.after(0, lambda: self.btn_start.config(state="normal"))

        threading.Thread(target=work, daemon=True).start()

    def toggle(self):
        b = self.get_bot()
        if b.running:
            b.running = False
            return
        b.running = True
        b.paused = False
        b.s["started"] = time.time()

        def run():
            if b.direct and not ensure_mss(self.log):
                self.log("✗ Start abgebrochen - das Paket mss fehlt (Internet nötig).")
                b.running = False
                return
            b.loop()
        threading.Thread(target=run, daemon=True).start()

    def start_press(self):
        """Start = Bereit machen und sofort losspielen (Knopf oder F8)."""
        b = self.bot
        if self.preparing or (b is not None and b.running):
            return
        self.auto_start.set(True)
        self.prepare()

    def stop_press(self):
        """Stop (Knopf oder F9)."""
        b = self.bot
        if b is not None and b.running:
            b.running = False
            b.paused = False
            self.log("Stop - Bot gestoppt")

    def _hotkey_tick(self):
        """F8 startet, F9 stoppt, auch wenn BlueStacks im Vordergrund ist (nur Windows)."""
        try:
            if sys.platform.startswith("win"):
                import ctypes
                gk = ctypes.windll.user32.GetAsyncKeyState
                f8, f9 = bool(gk(START_KEY_VK) & 0x8000), bool(gk(STOP_KEY_VK) & 0x8000)
                if f8 and not self._f8_was:
                    self.start_press()
                if f9 and not self._f9_was:
                    self.stop_press()
                self._f8_was, self._f9_was = f8, f9
        except Exception:
            pass
        self.after(60, self._hotkey_tick)

    def selftest_rows(self):
        """Prüft alles, was der Bot braucht. Liefert Zeilen (Symbol, Titel, Hinweis); Symbol: ok / warn / fail."""
        rows = []

        def add(sym, title, hint=""):
            rows.append((sym, title, hint))
        try:
            add("ok", f"Programm: Jason AI {VERSION}, Python {sys.version.split()[0]}, OpenCV {cv2.__version__}, "
                      f"NumPy {np.__version__}")
        except Exception as e:
            add("fail", "Pakete", str(e))
        add("ok" if sys.platform.startswith("win") else "warn",
            "Betriebssystem: " + ("Windows" if sys.platform.startswith("win") else sys.platform),
            "" if sys.platform.startswith("win") else "Die Fenster-Steuerung funktioniert nur unter Windows.")
        # Tasten
        bad = []
        for k, v in self.keyvars.items():
            val = v.get().strip()
            if k == "k_attack" and not val:
                continue
            if not parse_combo(val):
                bad.append(f"{k[2:]} ({val or 'leer'})")
        add("fail" if bad else "ok", "Tastenbelegung " + ("fehlerhaft: " + ", ".join(bad) if bad else "gültig"),
            "Einstellungen → Tastenbelegung prüfen." if bad else "")
        # Steuerung
        if self.control.get() == "win":
            try:
                if not ensure_mss():
                    add("fail", "Bildaufnahme-Paket mss fehlt", "Mit INSTALLIEREN.bat oder: pip install mss")
                else:
                    b = self.get_bot()
                    img, info = b.adb.window_test()
                    if img is None:
                        add("fail", "BlueStacks-Fenster: " + str(info), "BlueStacks öffnen, nicht minimieren.")
                    else:
                        h, w = img.shape[:2]
                        bright = float(img.mean())
                        add("ok", f"BlueStacks-Fenster gesehen: {w}×{h} px")
                        if bright < 6:
                            add("fail", "Das Bild ist schwarz",
                                "BlueStacks verdeckt oder minimiert? Grafik-Modus (DirectX/OpenGL) wechseln.")
                        ar = w / max(1, h)
                        add("ok" if 1.6 <= ar <= 1.9 else "warn", f"Seitenverhältnis {ar:.2f}",
                            "" if 1.6 <= ar <= 1.9 else "BlueStacks sollte im Querformat 16:9 laufen, sonst stimmen die Positionen nicht.")
                        state, _ = b.get_state(img)
                        add("ok", "Spielzustand erkannt: " + {"menu": "Menü/Lobby", "match": "im Match"}.get(state, "unbekannt"))
            except Exception as e:
                add("fail", "Fenster-Test fehlgeschlagen", f"{type(e).__name__}: {e}")
        else:
            exe = find_adb()
            add("ok" if exe else "fail", "ADB gefunden" if exe else "ADB nicht gefunden",
                "" if exe else "Im Reiter Steuerung „ADB wählen …“ drücken.")
        # Dateien
        try:
            test = SETTINGS_FILE + ".tmp"
            with open(test, "w", encoding="utf-8") as f:
                f.write("x")
            os.remove(test)
            add("ok", "Einstellungen speicherbar")
        except Exception as e:
            add("fail", "Ordner nicht beschreibbar", str(e))
        add("ok", f"Gehirn geladen: {BRAIN.data.get('total', 0)} Matches, "
                  f"{len(BRAIN.data.get('brawlers', {}))} Brawler gelernt")
        # Brawler
        add("ok" if self.brawler_id else "warn",
            f"Brawler: {self.brawler_name}" if self.brawler_id else "Kein Brawler gewählt",
            "" if self.brawler_id else "Im Reiter Brawler einen auswählen.")
        # Netz: Update-Server
        try:
            info = fetch_update_info(self.update_url.get().strip())
            add("ok", f"Update-Server erreichbar (neueste Version {info.get('version', '?')})")
        except Exception as e:
            add("warn", "Update-Server nicht erreichbar", f"{type(e).__name__}: {str(e)[:80]}")
        # Trophäen
        if self.trophy_result.get():
            if self.player_tag.strip() and self.api_key.strip():
                data, err = fetch_trophies(self.player_tag, self.api_key, self.use_proxy)
                add("ok" if not err else "fail", "Trophäen-Abruf funktioniert" if not err else "Trophäen-Abruf: " + err[:120],
                    "" if not err else "Siegerkennung per Trophäen fällt sonst auf die Bilderkennung zurück.")
            else:
                add("warn", "Siegerkennung per Trophäen: Schlüssel oder Spielertag fehlt",
                    "Brawler → Trophäen laden. Ohne beides zählt die Bilderkennung.")
        return rows

    def run_selftest(self):
        P = self.P
        win = tk.Toplevel(self)
        win.title("Selbsttest")
        win.configure(bg=P["bg"])
        win.transient(self)
        win.geometry("620x560")
        outer = ttk.Frame(win, padding=14)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Selbsttest", style="Title.TLabel").pack(anchor="w")
        head = tk.StringVar(value="Prüfe alles ...")
        ttk.Label(outer, textvariable=head, style="Muted.TLabel").pack(anchor="w", pady=(2, 8))
        box = tk.Text(outer, wrap="word", relief="flat", borderwidth=0, padx=10, pady=8, highlightthickness=0,
                      bg=P["input"], fg=P["fg"], font=("Segoe UI", 10), cursor="arrow")
        box.pack(fill="both", expand=True)
        box.tag_configure("ok", foreground=P["ok"], font=("Segoe UI", 10, "bold"))
        box.tag_configure("warn", foreground=P["warn"], font=("Segoe UI", 10, "bold"))
        box.tag_configure("fail", foreground=P["err"], font=("Segoe UI", 10, "bold"))
        box.tag_configure("hint", foreground=P["muted"], lmargin1=22, lmargin2=22)
        box.configure(state="disabled")

        def show(rows):
            box.configure(state="normal")
            box.delete("1.0", "end")
            for sym, title, hint in rows:
                box.insert("end", {"ok": "✓ ", "warn": "! ", "fail": "✗ "}[sym], sym)
                box.insert("end", title + "\n")
                if hint:
                    box.insert("end", hint + "\n", "hint")
            box.configure(state="disabled")
            bad = sum(1 for r in rows if r[0] == "fail")
            warn = sum(1 for r in rows if r[0] == "warn")
            head.set("Alles in Ordnung." if not bad and not warn else
                     f"{bad} Problem(e), {warn} Hinweis(e). Details unten.")
            self.log(f"Selbsttest: {len(rows) - bad - warn} ok, {warn} Hinweis(e), {bad} Problem(e)")

        def work():
            try:
                rows = self.selftest_rows()
            except Exception as e:
                rows = [("fail", "Selbsttest abgestürzt", f"{type(e).__name__}: {e}")]
            self.after(0, lambda: show(rows))
        threading.Thread(target=work, daemon=True).start()
        ttk.Button(outer, text="Schließen", command=win.destroy).pack(fill="x", pady=(8, 0))

    def check_connection(self):
        def work():
            b = self.get_bot()
            try:
                if b.direct and not ensure_mss(self.log):
                    raise RuntimeError("Paket mss fehlt")
                b.adb.connect()
                ok = b.adb.serial in b.adb.devices()
            except Exception as e:
                ok = False
                self.log(f"Verbindungsfehler: {e}")
            b.s["connected"] = ok
            if b.direct:
                self.log("✓ BlueStacks-Fenster gefunden" if ok else "✗ " + (b.adb.err or "Fenster nicht gefunden"))
            else:
                self.log("✓ ADB verbunden" if ok else "✗ ADB nicht verbunden")
        threading.Thread(target=work, daemon=True).start()

    # ---- Updates -----------------------------------------------------------------
    def set_update_url(self):
        url = simpledialog.askstring("Update-Quelle", "https-Link zur version.json:",
                                     initialvalue=self.update_url.get(), parent=self)
        if url is not None:
            self.update_url.set(url.strip())

    def start_update_check(self, silent):
        """Liest die Adresse im Hauptprogramm (nicht im Hintergrund) und startet dann die Prüfung."""
        url = self.update_url.get().strip()
        threading.Thread(target=self.check_updates, args=(silent, url), daemon=True).start()

    def check_updates(self, silent, url=""):
        """Meldet sich nur, wenn es wirklich ein neueres Update gibt (kein Pop-up bei 'alles aktuell')."""
        if not url:
            if not silent:
                self.after(0, lambda: self.upd_text.set("Keine Update-Quelle festgelegt."))
            return
        try:
            info = fetch_update_info(url)
            newer = _ver(info["version"]) > _ver(VERSION)
        except Exception as e:
            self.after(0, lambda err=e: self.upd_text.set(
                f"Prüfung fehlgeschlagen: {err}" if not silent else "Updates konnten gerade nicht geprüft werden."))
            return
        self.after(0, lambda: self._set_update(info if newer else None))

    def _draw_update_icon(self):
        c = self.upd_icon
        c.configure(bg=self.P["bg"] if hasattr(self, "P") else THEMES["dark"]["bg"])
        c.delete("all")
        c.create_oval(2, 2, 32, 32, fill="#2f9be8", outline="")
        c.create_line(17, 9, 17, 21, fill="#ffffff", width=3)
        c.create_line(11, 16, 17, 22, 23, 16, fill="#ffffff", width=3)
        c.create_line(10, 26, 24, 26, fill="#ffffff", width=3)

    def show_update_page(self):
        try:
            self.tabs.add(self.upd_page)
        except tk.TclError:
            pass
        self.tabs.select(self.upd_page)

    def _set_update(self, info):
        self.update_info = info
        if info:
            self.upd_icon.pack(side="left", padx=(10, 0), pady=(6, 0))
            self.tabs.add(self.upd_page)
            self.tabs.tab(self.upd_page, text="Update")
            self.upd_text.set(f"⬆ Neue Version {info['version']} ist verfügbar.")
            self.upd_notes.set(info.get("notes", "") or "Verbesserungen und Fehlerbehebungen.")
            self.upd_new.pack(fill="x", before=self.upd_row)
        else:
            self.upd_icon.pack_forget()
            if str(self.tabs.select()) == str(self.upd_page):
                self.tabs.select(0)
            self.tabs.hide(self.upd_page)
            self.upd_new.pack_forget()
            self.upd_text.set(f"✓ Du hast die neueste Version ({VERSION}).")

    def _auto_update_tick(self):
        if self.auto_update.get() and self.update_url.get().strip() and not self.update_info:
            self.start_update_check(True)
        self.after(30 * 60 * 1000, self._auto_update_tick)

    def install_now(self):
        info = self.update_info
        if not info:
            return
        self.upd_text.set("Lade und installiere Update …")
        self.btn_install.configure(state="disabled")

        def done_ok():
            messagebox.showinfo("Update", "Update installiert. Die App startet neu.")
            self.on_close(restart=True)

        def failed(err):
            self.btn_install.configure(state="normal")
            self.upd_text.set(f"Update fehlgeschlagen: {err}")
            messagebox.showerror("Update fehlgeschlagen", str(err))

        def work():
            try:
                install_update(info["download"])
                self.after(0, done_ok)
            except Exception as e:
                self.after(0, lambda err=e: failed(err))
        threading.Thread(target=work, daemon=True).start()

    # ---- Ping, Statistik ------------------------------------------------------
    def _ping_tick(self):
        b = self.bot
        if b and b.direct:
            self.ping_ms = b.adb.last_ms if b.s.get("connected") else None
        elif b and b.s.get("connected") and not self.preparing:
            if not self._pinging:
                self._pinging = True
                ser = b.adb.serial

                def work():
                    ms = Adb(ser).ping()
                    self.after(0, lambda: self._ping_done(ms))
                threading.Thread(target=work, daemon=True).start()
        else:
            self.ping_ms = None
        self.after(4000, self._ping_tick)

    def _ping_done(self, ms):
        self._pinging = False
        self.ping_ms = ms

    def _trophy_ready(self):
        if self.mode_var.get() == "Ranked":              # Ranked verändert keine Brawler-Trophäen: Bilderkennung nutzen
            return False
        return bool(self.trophy_result.get() and self.player_tag.strip() and self.api_key.strip() and self.brawler_id)

    def _battle_capture(self, folder, started):
        """Nach dem Match: Brawler-Liste aus dem Kampfprotokoll zu den gesammelten Bildern speichern (im Hintergrund)."""
        tag, key, prox = self.player_tag, self.api_key, self.use_proxy
        if not (tag.strip() and key.strip()):
            return

        def work():
            for i in range(5):
                time.sleep(25 if i == 0 else 20)
                res, err = fetch_battle_brawlers(tag, key, prox, started)
                if res:
                    try:
                        fp = os.path.join(folder, "info.json")
                        with open(fp, "r", encoding="utf-8") as f:
                            info = json.load(f)
                        info["kampfprotokoll"] = res
                        with open(fp, "w", encoding="utf-8") as f:
                            json.dump(info, f, ensure_ascii=False, indent=1)
                    except Exception:
                        pass
                    return
        threading.Thread(target=work, daemon=True).start()

    def enemy_package(self):
        dest = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gegner_daten.zip")
        try:
            n = make_enemy_package(dest)
            if not n:
                messagebox.showinfo("Gegner-Daten", "Noch keine Bilder gesammelt. Lass den Bot ein paar Matches spielen.")
                return
            size = os.path.getsize(dest) / 1e6
            self.log(f"✓ Gegner-Daten gepackt: gegner_daten.zip ({n} Dateien, {size:.1f} MB)")
            messagebox.showinfo("Gegner-Daten", f"Fertig: gegner_daten.zip ({size:.1f} MB, {n} Dateien).\n"
                                "Der Ordner öffnet sich. Zieh die Datei in den Chat mit Claude.")
            try:
                subprocess.Popen(["explorer", "/select,", dest])
            except Exception:
                pass
        except Exception as e:
            self.log(f"✗ Gegner-Daten fehlgeschlagen: {e}")

    def _trophy_match_start(self):
        """Match beginnt: Trophäen-Stand des Brawlers als Ausgangswert holen (im Hintergrund)."""
        if not self._trophy_ready() or self._tpending > 0:
            if self.trophy_result.get() and not self._trophy_ready() and not self._tnote \
                    and self.mode_var.get() != "Ranked":
                self._tnote = True
                self.log("Hinweis: Siegerkennung per Trophäen braucht API-Schlüssel, Spielertag und gewählten Brawler "
                         "(Brawler → Trophäen laden). Bis dahin zählt die Bilderkennung.")
            return
        bid, tag, key, prox = self.brawler_id, self.player_tag, self.api_key, self.use_proxy

        def work():
            data, err = fetch_trophies(tag, key, prox)
            if not err and bid in data:
                self._tbase[bid] = data[bid]
            elif err:
                self.log("Trophäen vor dem Match nicht abrufbar: " + err[:120])
        threading.Thread(target=work, daemon=True).start()

    def _trophy_resolve(self, screen_res, fin):
        """Match vorbei: Trophäen wiederholt abfragen. Mehr = Sieg, weniger oder gleich = Niederlage."""
        if not self._trophy_ready():
            fin(screen_res)
            return
        bid, tag, key, prox = self.brawler_id, self.player_tag, self.api_key, self.use_proxy
        base = self._tbase.get(bid)
        if base is None:
            self.log("Trophäen-Ausgangswert fehlt - nutze die Bilderkennung für dieses Match")
            fin(screen_res)
            return
        self._tpending += 1
        self.log("Prüfe Trophäen für das Ergebnis ... (bis zu 80 Sekunden)")

        def work():
            res, new, got = None, None, False
            try:
                for i in range(9):
                    data, err = fetch_trophies(tag, key, prox)
                    if not err and bid in data:
                        got = True
                        new = data[bid]
                        if new != base:
                            res = "win" if new > base else "loss"
                            break
                    if i < 8:
                        time.sleep(9)
                if res is None:
                    if got:
                        res = "loss"
                        self.log(f"Trophäen unverändert ({base}) → Niederlage")
                    else:
                        res = screen_res
                        self.log("Trophäen nicht abrufbar - nutze die Bilderkennung für dieses Match")
                else:
                    self.log(f"Trophäen {base} → {new} ({new - base:+d}) → {'Sieg' if res == 'win' else 'Niederlage'}")
                    self.bot._tdelta = new - base
                    self._tbase[bid] = new
                if got and new is not None:
                    self._tbase[bid] = new
            finally:
                self._tpending = max(0, self._tpending - 1)
                self.after(0, lambda r=res or screen_res: fin(r))
        threading.Thread(target=work, daemon=True).start()

    def _count_result(self, res):
        if res == "win":
            self.stats["wins"] += 1
            self.log("✓ Match gewonnen")
        elif res == "loss":
            self.stats["losses"] += 1
            self.log("✗ Match verloren")
        else:
            self.stats["unknown"] += 1
            self.log("Match beendet – Ergebnis nicht erkannt (z. B. Showdown). Tipp: Einstellungen → Siegerkennung per Trophäen")
        self._save()

    def reset_stats(self):
        if messagebox.askyesno("Statistik", "Siege, Niederlagen und unklare Ergebnisse auf 0 setzen?"):
            self.stats = dict(wins=0, losses=0, unknown=0)
            self._save()

    def update_from_clipboard(self):
        try:
            text = self.clipboard_get()
        except tk.TclError:
            text = ""
        if not text.strip():
            messagebox.showinfo("Update", "Die Zwischenablage ist leer.\n"
                                "Kopiere zuerst den neuen Code aus dem Chat.")
            return
        m = re.search(r'^VERSION\s*=\s*"([\d.]+)"', text, re.M)
        if not m:
            messagebox.showerror("Update", "In der Zwischenablage ist kein Bot-Code.\n"
                                 "Kopiere den kompletten Code-Block aus dem Chat.")
            return
        if not messagebox.askyesno(
                "Update aus Zwischenablage",
                f"Neuer Code gefunden: Version {m.group(1)} ({len(text) // 1024} KB).\n"
                f"Installiert: {VERSION}\n\nJetzt installieren?\n"
                "(Die alte Version wird als brawl_bot.py.bak gesichert.)"):
            return
        try:
            v = install_from_text(text)
            messagebox.showinfo("Update", f"Version {v} installiert. Die App startet neu.")
            self.on_close(restart=True)
        except Exception as e:
            messagebox.showerror("Update fehlgeschlagen", str(e))

    def quick_update(self):
        if self.update_url.get().strip():
            self.start_update_check(False)
        else:
            self.update_from_file()

    # ---- Brawler-Auswahl -----------------------------------------------------
    def _wheel(self, e):
        self.b_canvas.yview_scroll(int(-e.delta / 120), "units")

    def _tab_changed(self, _e=None):
        try:
            tab = self.tabs.tab(self.tabs.select(), "text")
            if tab == "Brawler" and not self.brawlers and not self.b_loading:
                self.reload_brawlers()
            elif tab == "Wissen":
                self._wissen_render()
        except Exception:
            pass

    def reload_brawlers(self):
        if self.b_loading:
            return
        self.b_loading = True
        self.b_status.set("Lade Brawler-Liste ...")

        def work():
            lst, src, err = load_brawlers()
            try:
                self.gears = load_gears()
            except Exception:
                pass
            self.after(0, lambda: self._brawlers_loaded(lst, src, err))
        threading.Thread(target=work, daemon=True).start()

    def _brawlers_loaded(self, lst, src, err=""):
        self.b_loading = False
        if not lst:
            self.b_status.set("Liste konnte nicht geladen werden. Klicke auf Neu laden.\n" + err)
            self.log("✗ Brawler-Liste: " + err)
            return
        lst = add_extra_brawlers([b for b in lst if not is_hidden(b["name"])])
        lst.sort(key=lambda b: b["name"].lower())
        self.brawlers = lst
        for w in self.b_grid.winfo_children():
            w.destroy()
        self.b_buttons.clear()
        self.b_images.clear()
        for b in lst:
            btn = tk.Button(self.b_grid, text=self._btn_text(b), compound="top", width=9, height=4,
                            font=("Segoe UI", 8), wraplength=70, relief="flat", borderwidth=2,
                            cursor="hand2", command=lambda bb=b: self.select_brawler(bb))
            btn._rc = b.get("rcolor", "")
            self._style_brawler_button(btn, b["id"] == self.brawler_id)
            self.b_buttons[b["id"]] = btn
        self.filter_brawlers()
        have = {norm_name(b["name"]) for b in lst}
        miss = [n for n in USER_BRAWLERS if norm_name(n) not in have]
        txt = f"{len(lst)} Brawler" + (" (aus dem Zwischenspeicher, Internet-Abruf: "
                                       + err[:80] + ")" if src == "cache" else "")
        if miss:
            txt += f"  ·  {len(miss)} aus deiner Liste nicht gefunden"
            self.log("Nicht in der Brawler-Liste gefunden: " + ", ".join(miss[:20]))
        self.b_status.set(txt)
        self.pick_cb.configure(values=[b["name"] for b in lst])
        self._update_selection_view()
        threading.Thread(target=self._load_images, args=(list(lst),), daemon=True).start()

    def _load_images(self, lst):
        for b in lst:
            path = ensure_brawler_image(b)
            if path:
                self.after(0, lambda bb=b, pp=path: self._set_button_image(bb, pp))

    def _set_button_image(self, b, path):
        btn = self.b_buttons.get(b["id"])
        if btn is None or not btn.winfo_exists():
            return
        try:
            img = tk.PhotoImage(file=path)
            f = max(1, round(max(img.width(), img.height()) / 56))   # auf ca. 56 px verkleinern
            small = img.subsample(f, f)
            self.b_images[b["id"]] = (img, small)
            btn.configure(image=small, height=0, width=0)
            btn.configure(width=66)
            if b["id"] == self.brawler_id:
                self._update_selection_view()
        except Exception:
            pass

    def _cols(self):
        """Anzahl Spalten passend zur Fensterbreite (egal wie stark Windows skaliert)."""
        w = self.b_canvas.winfo_width()
        if w < 80:
            w = 480
        cell = 110
        for btn in self.b_buttons.values():
            cell = btn.winfo_reqwidth() + 8
            break
        return max(2, w // cell)

    def _canvas_resized(self, _e=None):
        if self.b_buttons and self._cols() != getattr(self, "_last_cols", 0):
            self.filter_brawlers()

    def filter_brawlers(self):
        q = self.b_search.get().strip().lower()
        cols = self._cols()
        self._last_cols = cols
        for btn in self.b_buttons.values():
            btn.grid_forget()
        i = 0
        for b in self._sorted_brawlers():
            hay = " ".join([b["name"], b.get("alias", ""), b.get("cls") or "", b.get("rarity") or "",
                            RARITY_DE.get((b.get("rarity") or "").lower(), "")]).lower()
            if q and q not in hay:
                continue
            self.b_buttons[b["id"]].grid(row=i // cols, column=i % cols, padx=2, pady=2, sticky="n")
            i += 1
        total = len(self.brawlers)
        self.b_count.set(f"{total} Brawler" if i == total else f"{i} von {total} Brawlern")

    def _match_brawlers(self, text):
        q = norm_name(text)
        if not q:
            return []
        nm = lambda b: [norm_name(b["name"])] + [norm_name(a) for a in b.get("alias", "").split()]
        exact = [b for b in self.brawlers if q in nm(b)]
        starts = [b for b in self.brawlers if any(n.startswith(q) for n in nm(b)) and b not in exact]
        inside = [b for b in self.brawlers if any(q in n for n in nm(b)) and b not in exact + starts]
        return exact + starts + inside

    def _pick_typed(self, e=None):
        if e is not None and e.keysym in ("Return", "Up", "Down", "Left", "Right", "Escape", "Tab"):
            return
        m = self._match_brawlers(self.pick_var.get())
        names = [b["name"] for b in (m or sorted(self.brawlers, key=lambda b: b["name"].lower()))]
        self.pick_cb.configure(values=names)
        if self.pick_var.get().strip():
            self.pick_hint.set(f"{len(m)} Treffer – Enter wählt „{m[0]['name']}“." if m
                               else "Kein Brawler mit diesem Namen gefunden.")
        else:
            self.pick_hint.set("")

    def pick_brawler(self, text):
        m = self._match_brawlers(text)
        if not m:
            self.pick_hint.set("Kein Brawler mit diesem Namen gefunden.")
            return
        self.select_brawler(m[0])
        self.pick_var.set(m[0]["name"])
        self.pick_hint.set(f"✓ {m[0]['name']} ausgewählt.")

    def _tr(self, b):
        t = self.trophies.get(b["id"])
        if t is None:
            for a in [b["name"]] + b.get("alias", "").split():
                t = self.trophies.get("n:" + norm_name(a))
                if t is not None:
                    break
        return t

    def _btn_text(self, b):
        t = self._tr(b)
        return b["name"] + (f"\n{t} Tr." if t is not None else "")

    def _sorted_brawlers(self):
        mode = self.sort_var.get()
        key_name = lambda b: b["name"].lower()
        lst = list(self.brawlers)
        if mode == SORTS[1]:
            return sorted(lst, key=lambda b: ((b.get("cls") or "zzz").lower(), key_name(b)))
        if mode in (SORTS[2], SORTS[3]):
            sign = 1 if mode == SORTS[2] else -1
            return sorted(lst, key=lambda b: (sign * b.get("rrank", -1), key_name(b)))
        if mode in (SORTS[4], SORTS[5]):
            sign = -1 if mode == SORTS[4] else 1
            have = [b for b in lst if self._tr(b) is not None]
            rest = [b for b in lst if self._tr(b) is None]
            have.sort(key=lambda b: (sign * self._tr(b), key_name(b)))
            return have + sorted(rest, key=key_name)
        return sorted(lst, key=key_name)

    def trophy_dialog(self):
        win = tk.Toplevel(self)
        win.title("Trophäen laden")
        win.configure(bg=self.P["bg"])
        win.transient(self)
        win.geometry("560x640")
        win.minsize(560, 640)
        f = ttk.Frame(win, padding=16, style="Card.TFrame")
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Trophäen pro Brawler", style="H2.TLabel").pack(anchor="w")
        ttk.Label(f, justify="left", wraplength=510, style="CardMuted.TLabel", text=(
            "Nur mit dem Spielertag geht es nicht: Supercell gibt die Zahlen nur mit einem kostenlosen "
            "API-Schlüssel heraus. So bekommst du ihn (einmalig, ca. 3 Minuten):\n\n"
            "1. Öffne developer.brawlstars.com und erstelle einen Account.\n"
            "2. Klicke auf „My Account“ → „Create New Key“.\n"
            "3. Name und Beschreibung: egal, z. B. „Jason AI“.\n"
            f"4. Bei „Allowed IP Addresses“ trägst du {PROXY_IP} ein (das ist der RoyaleAPI-Proxy, "
            "damit der Schlüssel auch mit wechselnder Heim-IP funktioniert).\n"
            "5. Den langen Schlüssel kopierst du unten hinein.\n\n"
            "Deinen Spielertag findest du im Spiel auf deinem Profil (mit #).")).pack(anchor="w", pady=(6, 12))
        tag = tk.StringVar(value=self.player_tag)
        key = tk.StringVar(value=self.api_key)
        prox = tk.BooleanVar(value=self.use_proxy)
        ttk.Label(f, text="Spielertag (z. B. #2PP)", style="Card.TLabel").pack(anchor="w")
        ttk.Entry(f, textvariable=tag).pack(fill="x", pady=(2, 8))
        ttk.Label(f, text="API-Schlüssel", style="Card.TLabel").pack(anchor="w")
        ttk.Entry(f, textvariable=key, show="•").pack(fill="x", pady=(2, 8))
        ttk.Checkbutton(f, text=f"Über RoyaleAPI-Proxy (empfohlen, Schlüssel für {PROXY_IP})",
                        variable=prox, style="Card.TCheckbutton").pack(anchor="w")
        msg = tk.StringVar(value="Der Schlüssel wird nur in settings.json auf deinem PC gespeichert.")
        ttk.Label(f, textvariable=msg, style="CardMuted.TLabel", wraplength=510, justify="left").pack(
            anchor="w", pady=(10, 8))

        def go():
            self.player_tag, self.api_key, self.use_proxy = tag.get().strip(), key.get().strip(), prox.get()
            msg.set("Lade ...")

            def work():
                data, err = fetch_trophies(self.player_tag, self.api_key, self.use_proxy)
                self.after(0, lambda: done(data, err))
            threading.Thread(target=work, daemon=True).start()

        def done(data, err):
            if err:
                msg.set("✗ " + err)
                self.log("✗ Trophäen: " + err)
                return
            self.trophies = data
            self.log(f"✓ Trophäen für {len([k for k in data if isinstance(k, int)])} Brawler geladen")
            for b in self.brawlers:
                btn = self.b_buttons.get(b["id"])
                if btn is not None:
                    btn.configure(text=self._btn_text(b))
            if self.sort_var.get() not in (SORTS[4], SORTS[5]):
                self.sort_var.set(SORTS[4])
            self.filter_brawlers()
            self._update_selection_view()
            win.destroy()
        ttk.Button(f, text="Trophäen laden", style="Accent.TButton", command=go).pack(fill="x")

    def loadout_dialog(self):
        cur = next((x for x in self.brawlers if x["id"] == self.brawler_id), None)
        if not cur:
            messagebox.showinfo("Loadout", "Wähle zuerst einen Brawler aus.")
            return
        P = self.P
        win = tk.Toplevel(self)
        win.title(f"Loadout – {cur['name']}")
        win.configure(bg=P["bg"])
        win.transient(self)
        win.geometry("640x760")
        win.minsize(560, 560)
        outer = ttk.Frame(win, padding=14)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text=f"Loadout: {cur['name']}", style="Title.TLabel").pack(anchor="w")
        ttk.Label(outer, style="Muted.TLabel", wraplength=590, justify="left", text=(
            "Wähle, was du im Spiel ausgerüstet hast. Die App nutzt das, um Gadget und Super passend "
            "einzusetzen. Ins Spiel einstellen musst du es selbst.")).pack(anchor="w", pady=(2, 8))
        # scrollbarer Bereich
        wrap = ttk.Frame(outer)
        wrap.pack(fill="both", expand=True)
        cv = tk.Canvas(wrap, highlightthickness=0, bg=P["bg"])
        sb = ttk.Scrollbar(wrap, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="both", expand=True)
        body = ttk.Frame(cv)
        cv.create_window((0, 0), window=body, anchor="nw", width=580)
        body.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Enter>", lambda e: cv.bind_all("<MouseWheel>", lambda ev: cv.yview_scroll(int(-ev.delta / 120), "units")))
        cv.bind("<Leave>", lambda e: cv.unbind_all("<MouseWheel>"))

        lo = self._loadout()
        icons, widgets = [], []

        def section(title, items, var, none_text):
            c = ttk.Frame(body, style="Card.TFrame", padding=12)
            c.pack(fill="x", pady=(0, 10))
            ttk.Label(c, text=title, style="H2.TLabel").pack(anchor="w", pady=(0, 6))
            if not items:
                ttk.Label(c, style="CardMuted.TLabel", wraplength=540, justify="left", text=(
                    "Keine Daten gefunden. Klicke im Brawler-Reiter auf „Neu laden“ "
                    "(Internet nötig).")).pack(anchor="w")
                return
            ttk.Radiobutton(c, text=none_text, value="", variable=var, style="Card.TRadiobutton").pack(anchor="w")
            for it in items:
                f = ttk.Frame(c, style="Card.TFrame")
                f.pack(fill="x", pady=2)
                rb = ttk.Radiobutton(f, text=it["name"], value=it["name"], variable=var, style="Card.TRadiobutton")
                rb.pack(anchor="w")
                widgets.append((rb, it))
                if it.get("desc"):
                    ttk.Label(f, text=it["desc"], style="CardMuted.TLabel", wraplength=520, justify="left").pack(
                        anchor="w", padx=(26, 0))

        g_var = tk.StringVar(value=(lo.get("gadget") or {}).get("name", ""))
        s_var = tk.StringVar(value=(lo.get("star") or {}).get("name", ""))
        rec_msg = tk.StringVar(value="")
        gear_vars = {}

        def apply_rec():
            rec = recommend_loadout(cur, self.gears, self.brawler_class, self.mode_var.get())
            g_var.set((rec["gadget"] or {}).get("name", ""))
            s_var.set((rec["star"] or {}).get("name", ""))
            names = {g["name"] for g in rec["gears"]}
            for n_, v_ in gear_vars.items():
                v_.set(n_ in names)
            rec_msg.set("Empfehlung der KI übernommen: " + " · ".join(rec["why"]) if rec["why"] else
                        "Keine Daten für eine Empfehlung. Im Brawler-Tab „Neu laden“ drücken.")
        rb = ttk.Frame(body, style="Card.TFrame", padding=12)
        rb.pack(fill="x", pady=(0, 10))
        ttk.Button(rb, text="KI-Empfehlung übernehmen", style="Accent.TButton", command=apply_rec).pack(fill="x")
        ttk.Label(rb, textvariable=rec_msg, style="CardMuted.TLabel", wraplength=520, justify="left").pack(
            anchor="w", pady=(6, 0))
        section("Gadget", cur.get("gadgets", []), g_var, "Kein Gadget einsetzen")
        section("Star Power", cur.get("star_powers", []), s_var, "Keine Auswahl")

        # Gear: bis zu 2
        gc = ttk.Frame(body, style="Card.TFrame", padding=12)
        gc.pack(fill="x", pady=(0, 10))
        ttk.Label(gc, text="Ausrüstung (Gear) – bis zu 2", style="H2.TLabel").pack(anchor="w", pady=(0, 6))
        have = {g["name"] for g in lo.get("gears", [])}
        msg = tk.StringVar(value="")
        if not self.gears:
            ttk.Label(gc, style="CardMuted.TLabel", wraplength=540, justify="left", text=(
                "Keine Gear-Daten gefunden. Klicke im Brawler-Reiter auf „Neu laden“ "
                "(Internet nötig).")).pack(anchor="w")
        for g in self.gears:
            v = tk.BooleanVar(value=g["name"] in have)
            gear_vars[g["name"]] = v

            def toggled(name=g["name"], var=v):
                if var.get() and sum(1 for x in gear_vars.values() if x.get()) > 2:
                    var.set(False)
                    msg.set("Es sind höchstens 2 Gears möglich.")
                else:
                    msg.set("")
            f = ttk.Frame(gc, style="Card.TFrame")
            f.pack(fill="x", pady=2)
            cb = ttk.Checkbutton(f, text=g["name"], variable=v, command=toggled, style="Card.TCheckbutton")
            cb.pack(anchor="w")
            widgets.append((cb, g))
            if g.get("desc"):
                ttk.Label(f, text=g["desc"], style="CardMuted.TLabel", wraplength=520, justify="left").pack(
                    anchor="w", padx=(26, 0))
        ttk.Label(outer, textvariable=msg, style="Muted.TLabel").pack(anchor="w", pady=(4, 0))

        def save():
            def pick(items, name):
                for it in items:
                    if it["name"] == name:
                        return dict(name=it["name"], desc=it.get("desc", ""))
                return None
            entry = dict(gadget=pick(cur.get("gadgets", []), g_var.get()),
                         star=pick(cur.get("star_powers", []), s_var.get()),
                         gears=[dict(name=g["name"], desc=g.get("desc", "")) for g in self.gears
                                if gear_vars.get(g["name"]) and gear_vars[g["name"]].get()])
            self.loadouts[str(self.brawler_id)] = entry
            self._sync_bot()
            self._update_selection_view()
            self._save()
            self.log(f"✓ Loadout gespeichert: {cur['name']}")
            win.destroy()
        ttk.Button(outer, text="Speichern", style="Accent.TButton", command=save).pack(fill="x", pady=(8, 0))

        # Symbole nachladen (falls vorhanden)
        def load_icons():
            for w, it in widgets:
                path = ensure_icon(it.get("url", ""))
                if path:
                    self.after(0, lambda w=w, path=path: set_icon(w, path))

        def set_icon(w, path):
            try:
                if not w.winfo_exists():
                    return
                img = tk.PhotoImage(file=path)
                f = max(1, round(max(img.width(), img.height()) / 32))
                small = img.subsample(f, f)
                icons.append((img, small))
                w.configure(image=small, compound="left")
            except Exception:
                pass
        threading.Thread(target=load_icons, daemon=True).start()

    def select_brawler(self, b):
        self.brawler_id = b["id"]
        self.brawler_name = b["name"]
        self.brawler_class = b.get("cls", "")
        rng, aggr = profile_for(self.mode_var.get(), self.brawler_class, self.brawler_name)
        self.dist.set(rng)
        self.on_dist()
        self._sync_bot()
        self.log(f"Brawler: {self.brawler_name} ({self.brawler_class or 'Klasse unbekannt'}) - "
                 f"Kampfdistanz {rng:.2f}, Aggressivität {aggr:.2f}")
        self._update_selection_view()

    def _update_selection_view(self):
        for bid, btn in self.b_buttons.items():
            self._style_brawler_button(btn, bid == self.brawler_id)
        if self.brawler_name:
            self.sel_name.set(self.brawler_name)
            cur = next((x for x in self.brawlers if x["id"] == self.brawler_id), {})
            rar = RARITY_DE.get((cur.get("rarity") or "").lower(), cur.get("rarity") or "")
            self.sel_cls.set(f"Klasse: {self.brawler_class or 'unbekannt'}"
                             + (f" · Seltenheit: {rar}" if rar else "")
                             + (f" · {self._tr(cur)} Trophäen" if cur and self._tr(cur) is not None else "")
                             + ". Der Bot passt Abstand und Angriffslust daran an.")
            self.ctl_name.set(self.brawler_name)
            lo = self._loadout()
            parts = [x for x in (("Gadget: " + lo["gadget"]["name"]) if lo.get("gadget") else "",
                                 ("Star Power: " + lo["star"]["name"]) if lo.get("star") else "") if x]
            self.lo_txt.set("Loadout: " + " · ".join(parts + ([("Gear: " + ", ".join(g["name"] for g in lo["gears"]))]
                                                              if lo.get("gears") else []))
                            if (parts or lo.get("gears")) else "Loadout: nichts gewählt (Knopf „Loadout …“)")
            self.ctl_cls.set((self.brawler_class or "Klasse unbekannt") + (" · " + " · ".join(parts) if parts else ""))
            imgs = self.b_images.get(self.brawler_id)
            if imgs:
                for lbl in (self.sel_img, self.ctl_img):
                    lbl.configure(image=imgs[1])
                    lbl.image = imgs[1]
        else:
            self.sel_name.set("Kein Brawler gewählt")
            self.ctl_name.set("Kein Brawler gewählt")
            self.ctl_cls.set("")

    def select_adb(self):
        path = filedialog.askopenfilename(
            title="adb.exe oder HD-Adb.exe auswählen", filetypes=[("Programm", "*.exe")])
        if path and set_adb_path(path):
            self.adb_custom = path
            self.log("✓ ADB gesetzt: " + path)

    def _offer_install(self, text, quelle):
        m = re.search(r'^VERSION\s*=\s*"([\d.]+)"', text, re.M)
        if not m:
            messagebox.showerror("Update", f"In {quelle} ist kein Bot-Code.")
            return
        if not messagebox.askyesno(
                "Update", f"Neuer Code aus {quelle}: Version {m.group(1)}.\n"
                          f"Installiert: {VERSION}\n\nJetzt installieren?\n"
                          "(Die alte Version wird als jason_ai.py.bak gesichert.)"):
            return
        try:
            v = install_from_text(text)
            messagebox.showinfo("Update", f"Version {v} installiert. Die App startet neu.")
            self.on_close(restart=True)
        except Exception as e:
            messagebox.showerror("Update fehlgeschlagen", str(e))

    def update_from_file(self):
        start = os.path.join(os.path.expanduser("~"), "Downloads")
        path = filedialog.askopenfilename(
            title="Neue jason_ai.py auswählen (meist im Ordner Downloads)",
            initialdir=start if os.path.isdir(start) else None,
            filetypes=[("Python-Datei", "*.py")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except Exception as e:
            messagebox.showerror("Update", f"Datei konnte nicht gelesen werden:\n{e}")
            return
        self._offer_install(text, "der Datei")

    def debug_screenshot(self):
        def work():
            try:
                b = self.get_bot()
                img = b.adb.screenshot()
                if img is None:
                    self.log("✗ Kein Screenshot - ADB verbunden?")
                    return
                state, btn = b.get_state(img)
                out = img.copy()
                if btn:
                    x, y, bw, bh = btn[2]
                    cv2.rectangle(out, (x, y), (x + bw, y + bh), (255, 0, 0), 4)
                for (cx, cy) in find_bars(img, "green"):
                    cv2.circle(out, (int(cx), int(cy)), 18, (0, 255, 0), 4)
                for (cx, cy) in find_bars(img, "red"):
                    cv2.circle(out, (int(cx), int(cy)), 18, (0, 0, 255), 4)
                cv2.putText(out, f"Zustand: {state}", (30, 60),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.6, (255, 255, 255), 6)
                here = os.path.dirname(os.path.abspath(__file__))
                path = os.path.join(here, "debug_screenshot.png")
                ok, buf = cv2.imencode(".png", out)
                with open(path, "wb") as f:
                    f.write(buf.tobytes())
                self.log(f"✓ Debug-Screenshot gespeichert (Zustand: {state}): {path}")
                try:
                    os.startfile(here)
                except Exception:
                    pass
            except Exception as e:
                self.log(f"✗ Debug-Screenshot fehlgeschlagen: {e}")
        threading.Thread(target=work, daemon=True).start()

    # ---- Status-Anzeige -----------------------------------------------------------
    def refresh(self):
        P = self.P
        b = self.bot
        s = b.s if b else {}
        c = s.get("connected")
        running = bool(b and b.running)
        r = s.get("ready")

        def put(key, text, color=None):
            self.sv[key].set(text)
            self.sv_lbl[key].configure(foreground=color or P["fg"])

        put("conn", "✓ Verbunden" if c else ("✗ Nicht verbunden" if c is False else "nicht geprüft"),
            P["ok"] if c else (P["err"] if c is False else P["muted"]))
        if running:
            put("bot", "⏸ Pausiert" if b.paused else "▶ Läuft", P["warn"] if b.paused else P["ok"])
        else:
            put("bot", "■ Gestoppt", P["muted"])
        put("state", s.get("state", "–"))
        put("ready", "✓ Ja" if r else ("✗ Nein" if r is False else "nicht geprüft"),
            P["ok"] if r else (P["err"] if r is False else P["muted"]))
        put("mode", self.mode_var.get())
        put("brawler", self.brawler_name or "nicht gewählt",
            None if self.brawler_name else P["muted"])
        put("enemies", str(s.get("enemies", 0)))
        put("matches", str(s.get("matches", 0)))
        mh, th = s.get("my_hp"), s.get("t_hp")
        put("hp", (f"{int(mh * 100)} %" if mh is not None else "–") + "  /  " +
            (f"{int(th * 100)} %" if th is not None else "–"))
        w_, l_, u_ = self.stats["wins"], self.stats["losses"], self.stats["unknown"]
        rate = f"{w_ * 100 // (w_ + l_)} %" if (w_ + l_) else "–"
        put("wins", str(w_), P["ok"] if w_ else None)
        put("losses", str(l_), P["err"] if l_ else None)
        put("rate", rate)
        put("unk", str(u_), P["muted"])
        ms = self.ping_ms if c else None
        ptxt = f"{ms} ms" if ms is not None else "–"
        pcol = P["muted"] if ms is None else (P["ok"] if ms < 150 else (P["warn"] if ms < 400 else P["err"]))
        put("ping", ptxt, pcol)
        self.ping_lbl.configure(text=f"Ping {ptxt}" if (c and self.control.get() == "adb") else "", foreground=pcol)
        for k, v in (("wins", str(w_)), ("losses", str(l_)), ("rate", rate), ("ping", ptxt)):
            self.tile_vars[k].set(v)
        self.tile_lbls["wins"].configure(foreground=P["ok"] if w_ else P["fg"])
        self.tile_lbls["losses"].configure(foreground=P["err"] if l_ else P["fg"])
        self.tile_lbls["ping"].configure(foreground=pcol if ms is not None else P["fg"])
        fps0 = s.get("fps")
        if self.control.get() == "win":                 # im Fenster-Modus zeigt die Kachel das Tempo statt den ADB-Ping
            self.tile_caps["ping"].configure(text="Bilder / s")
            self.tile_vars["ping"].set(f"{fps0:.0f}" if running and fps0 else "–")
            self.tile_lbls["ping"].configure(foreground=P["fg"])
        else:
            self.tile_caps["ping"].configure(text="Ping")
        # Live-Karte
        if running:
            self.live_state.set("⏸ Pausiert" if b.paused else "▶ Läuft")
            self.live_state_lbl.configure(foreground=P["warn"] if b.paused else P["ok"])
            self.live_action.set(s.get("action") or "–")
        else:
            self.live_state.set("■ Gestoppt")
            self.live_state_lbl.configure(foreground=P["muted"])
            self.live_action.set("Drücke Start oder F8.")
        self.live_vars["hp"].set(f"{int(mh * 100)} %" if (running and mh is not None) else "–")
        am = s.get("ammo")
        if running and am is not None:
            n = max(0, min(3, int(round(am))))
            self.live_vars["ammo"].set("●" * n + "○" * (3 - n))
        else:
            self.live_vars["ammo"].set("–")
        self.live_vars["fps"].set(f"{fps0:.0f}/s" if running and fps0 else "–")
        st = s.get("started")
        if running and st:
            t = int(time.time() - st)
            put("time", f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}")
        fps = s.get("fps")
        put("fps", f"{fps:.1f} pro Sekunde" if running and fps else "–")
        if running and s.get("ms_cap") is not None:
            put("ms", f"Bild holen {s['ms_cap']:.0f} · Eingabe {s['ms_in']:.0f} · Analyse und Rest {s['ms_ana']:.0f}")
        else:
            put("ms", "–")
        put("action", s.get("action", "–"))
        put("estyle", s.get("estyle", "–") if running else "–")
        err = s.get("error", "–")
        put("error", err, P["err"] if err not in ("–", "") else P["muted"])
        put("version", VERSION)

        # Kopfzeile: Status-Anzeige
        if running:
            txt, col = ("⏸ Pausiert", P["warn"]) if b.paused else ("▶ Läuft", P["ok"])
        elif c:
            txt, col = "● Verbunden", P["ok"]
        elif c is False:
            txt, col = "● Nicht verbunden", P["err"]
        else:
            txt, col = "● Noch nicht verbunden", P["muted"]
        self.pill.configure(text=txt, foreground=col)

        self.btn_start.configure(state="disabled" if (running or self.preparing) else "normal")
        self.btn_stop.configure(state="normal" if running else "disabled")
        v = self.dist.get()
        self.dist_txt.set(f"automatisch je nach Brawler  ·  {dist_label(v)}")
        self.after(500, self.refresh)

    def _save(self):
        save_settings(dict(serial=self.serial.get().strip(), mode=self.mode_var.get(),
                           range=self.dist.get(), super=self.sup.get(),
                           update_url=self.update_url.get().strip(),
                           auto_update=self.auto_update.get(),
                           auto_start=self.auto_start.get(),
                           adb_path=self.adb_custom, brawler_id=self.brawler_id,
                           brawler_name=self.brawler_name, brawler_class=self.brawler_class,
                           theme=self.theme, b_sort=self.sort_var.get(),
                           player_tag=self.player_tag, api_key=self.api_key,
                           use_proxy=self.use_proxy, trophies=self.trophies,
                           stats=self.stats, loadouts=self.loadouts, control=self.control.get(), learn=self.learn.get(), record=self.record.get(), collect=self.collect.get(), trophy_result=self.trophy_result.get(), fast_input=self.fast_input.get(), aimbot=self.aimbot.get(), dodge_proj=self.dodge_proj.get(), pro_use=self.pro_use.get(), pro_region=self.pro_region,
                           crop=self._crop(), **{k: v.get().strip() for k, v in self.keyvars.items()}))

    def on_close(self, restart=False):
        if self.bot:
            self.bot.running = False
        self._save()
        self.destroy()
        if restart:
            subprocess.Popen([sys.executable, os.path.abspath(__file__)])


def install_shortcuts():
    """Legt 'Jason AI' auf dem Desktop und im Startmenü an (ohne Konsolenfenster) und startet die App."""
    import tempfile
    here = os.path.dirname(os.path.abspath(__file__))
    script = os.path.join(here, "jason_ai.py")
    ico = os.path.join(here, "jason_ai.ico")
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = sys.executable

    def q(t):  # für PowerShell-Strings in einfachen Anführungszeichen
        return t.replace("'", "''")

    ps = f"""
$ws = New-Object -ComObject WScript.Shell
foreach ($folder in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {{
  $s = $ws.CreateShortcut((Join-Path $folder 'Jason AI.lnk'))
  $s.TargetPath = '{q(pyw)}'
  $s.Arguments = '"{q(script)}"'
  $s.WorkingDirectory = '{q(here)}'
  $s.IconLocation = '{q(ico)}'
  $s.Description = 'Jason AI'
  $s.Save()
}}
"""
    tmp = os.path.join(tempfile.gettempdir(), "jason_ai_shortcut.ps1")
    with open(tmp, "w", encoding="utf-8-sig") as f:
        f.write(ps)
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tmp],
                       capture_output=True, creationflags=CREATE_NO_WINDOW)
    if r.returncode != 0:
        print(r.stderr.decode(errors="ignore"))
        return False
    subprocess.Popen([pyw, script], cwd=here)
    return True


def main():
    if "--install" in sys.argv:
        ok = install_shortcuts()
        print("OK: Jason AI wurde auf dem Desktop angelegt." if ok else
              "Fehler: Verknuepfung konnte nicht erstellt werden.")
        sys.exit(0 if ok else 1)
    try:
        App().mainloop()
    except Exception:
        import traceback
        log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jason_ai_error.log")
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(traceback.format_exc())
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror("Jason AI", "Unerwarteter Fehler.\nDetails stehen in:\n" + log_path)


if __name__ == "__main__":
    main()
