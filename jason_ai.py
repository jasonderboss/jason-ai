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
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog

import cv2
import numpy as np

VERSION = "1.6.2"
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


def profile_for(mode_name, brawler_class):
    """Kampfdistanz und Aggressivität aus Modus und (optional) Brawler-Klasse."""
    p = MODES.get(mode_name, MODES[DEFAULT_MODE])
    cp = CLASS_PROFILES.get(brawler_class or "")
    if cp:
        return cp[0], (p["aggr"] + cp[1]) / 2
    return p["range"], p["aggr"]


BRAWLER_APIS = ["https://api.brawlify.com/v1/brawlers", "https://api.brawlapi.com/v1/brawlers"]
BRAWLER_IMG = "https://cdn.brawlify.com/brawlers/borderless/{id}.png"
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
IMG_DIR = os.path.join(CACHE_DIR, "brawler")
BRAWLER_CACHE = os.path.join(CACHE_DIR, "brawlers.json")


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
        urls = [BRAWLER_IMG.format(id=bid)]
        for k in ("imageUrl3", "imageUrl2", "imageUrl"):
            u = b.get(k)
            if isinstance(u, str) and u.startswith("https://") and u not in urls:
                urls.append(u)
        out.append(dict(id=bid, name=name, cls=cname, urls=urls))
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
    if os.path.exists(path) and os.path.getsize(path) > 100:
        return path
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
                        brawler_id=0, brawler_name="", brawler_class="")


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
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    if color == "red":
        m = cv2.inRange(hsv, (0, 150, 150), (8, 255, 255)) | \
            cv2.inRange(hsv, (172, 150, 150), (180, 255, 255))
    else:
        m = cv2.inRange(hsv, (45, 150, 150), (80, 255, 255))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 9), np.uint8))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    scale = w / 1920.0
    res = []
    for c in cnts:
        x, y, bw, bh = cv2.boundingRect(c)
        if 35 * scale < bw < 220 * scale and 5 * scale < bh < 30 * scale \
                and bw > bh * 2.5 and y < h * 0.85:
            res.append((x + bw / 2, y + bh / 2))
    return res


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


class Bot:
    def __init__(self, serial, log):
        self.adb = Adb(serial)
        self.log = log
        self.running = False
        self.paused = False
        self.serial_cb = None
        self.brawler_class = ""
        self.use_super = True
        self.mode = DEFAULT_MODE
        self.range_frac = 0.22
        self.aggr = 0.5
        self.last_super = 0
        self.last_menu = 0
        self._last_match = 0
        self._in_match = False
        self._other_since = None
        # Status für die Anzeige
        self.s = dict(connected=None, state="–", enemies=0, matches=0,
                      action="–", error="–", ready=None, started=None)

    def apply_mode(self, name):
        p = MODES.get(name, MODES[DEFAULT_MODE])
        self.mode = name
        self.range_frac, self.aggr = profile_for(name, self.brawler_class)
        self.use_super = p["super"]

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

    def move(self, dx, dy, size, ms=250):
        n = math.hypot(dx, dy) or 1
        jx, jy = self.pt(JOYSTICK, size)
        r = JOY_RADIUS * size[0]
        self.adb.swipe(jx, jy, jx + dx / n * r, jy + dy / n * r, ms)

    def shoot(self, dx, dy, size, button=ATTACK):
        n = math.hypot(dx, dy) or 1
        bx, by = self.pt(button, size)
        r = AIM_RADIUS * size[0]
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
            if ok and self.adb.serial != old_serial and self.serial_cb:
                self.serial_cb(self.adb.serial)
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
                if self.mode != DEFAULT_MODE:
                    p = MODES[self.mode]
                    self.adb.tap(*self.pt(MODE_BUTTON, (w, h)))
                    time.sleep(1.5)
                    self.adb.tap(*self.pt(p["tap"], (w, h)))
                    rep(f"Modus gewählt: {self.mode}", True,
                        "Position ist geschätzt - bitte im Spiel kurz prüfen")
                    for _ in range(4):
                        time.sleep(1)
                        img = self.adb.screenshot()
                        state, btn = self.get_state(img) if img is not None else ("other", None)
                        if state == "menu":
                            break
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
        img = self.adb.screenshot()
        if img is None:
            self.s["connected"] = False
            self.s["action"] = "Kein Screenshot - ADB verbunden?"
            time.sleep(1)
            return
        self.s["connected"] = True
        h, w = img.shape[:2]
        size = (w, h)
        now = time.time()
        state, btn = self.get_state(img)

        # Lobby / Ergebnisbildschirm: gelben Button drücken (Spielen, Weiter, Nochmal)
        if state == "menu":
            self._in_match = False
            self._other_since = None
            self.s["state"] = "Menü"
            self.s["enemies"] = 0
            if now - self.last_menu > 3:
                self.adb.tap(btn[0], btn[1])
                self.last_menu = now
                self.s["action"] = "Gelben Button gedrückt (Spielen/Weiter)"
            else:
                self.s["action"] = "Warte auf Spielstart"
            time.sleep(0.4)
            return

        # Suche, Laden, Pop-ups: warten, bei langem Stillstand vorsichtig nachhelfen
        if state == "other":
            self._in_match = False
            self.s["state"] = "Suche/Laden"
            self.s["enemies"] = 0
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
        me = find_bars(img, "green")
        enemies = find_bars(img, "red")
        self.s["enemies"] = len(enemies)
        self.s["state"] = "Match"
        if not self._in_match and now - self._last_match > 20:
            self.s["matches"] += 1
            self._last_match = now
        self._in_match = True

        mx, my = me[0]
        my += 70 * (w / 1920.0)

        if not enemies:
            self.s["action"] = "Kein Gegner - suche"
            self.move(w / 2 - mx + random.randint(-150, 150),
                      h / 2 - my + random.randint(-150, 150), size, 350)
            return

        ex, ey = min(enemies, key=lambda e: math.hypot(e[0] - mx, e[1] - my))
        ey += 70 * (w / 1920.0)
        dx, dy = ex - mx, ey - my
        dist = math.hypot(dx, dy)
        want = self.range_frac * w

        if dist > want * 1.15:
            self.s["action"] = f"Nähere mich ({int(dist)}px)"
            self.move(dx, dy, size, 220)
        elif dist < want * 0.6:
            self.s["action"] = f"Weiche aus ({int(dist)}px)"
            self.move(-dx, -dy, size, 220)
        elif random.random() < self.aggr:
            self.s["action"] = f"Setze nach ({int(dist)}px)"
            self.move(dx, dy, size, 180)
        else:
            self.s["action"] = f"Weiche seitlich aus ({int(dist)}px)"
            side = random.choice((-1, 1))
            self.move(-dy * side, dx * side, size, 180)

        if dist < want * 1.6:
            self.shoot(dx, dy, size)
            if self.use_super and now - self.last_super > 8:
                self.shoot(dx, dy, size, SUPER)
                self.last_super = now

    def loop(self):
        self.adb.connect()
        self.log("Bot gestartet - Modus: " + self.mode)
        while self.running:
            if self.paused:
                self.s["action"] = "Pausiert"
                time.sleep(0.2)
                continue
            try:
                self.step()
            except Exception as e:
                self.s["error"] = str(e)
                self.log(f"Fehler: {e}")
                time.sleep(1)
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
        self.geometry("560x640")
        self.cfg = load_settings()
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
        self.b_buttons = {}
        self.b_images = {}
        self.b_loading = False
        self.sup = tk.BooleanVar(value=self.cfg["super"])
        self.update_url = tk.StringVar(value=self.cfg["update_url"])
        self.auto_update = tk.BooleanVar(value=self.cfg["auto_update"])
        self.auto_start = tk.BooleanVar(value=self.cfg["auto_start"])

        self.build_menu()
        self.build_tabs()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(500, self.refresh)
        if self.auto_update.get() and self.update_url.get():
            self.after(1200, lambda: self.start_update_check(True))   # erst wenn das Fenster läuft

    # ---- Menü -------------------------------------------------------------
    def build_menu(self):
        mb = tk.Menu(self)

        m_bot = tk.Menu(mb, tearoff=0)
        m_bot.add_command(label="Bereit machen", command=self.prepare)
        m_bot.add_separator()
        m_bot.add_command(label="Start / Stop", command=self.toggle)
        m_bot.add_command(label="Pause / Weiter", command=self.toggle_pause)
        m_bot.add_separator()
        m_bot.add_command(label="Beenden", command=self.on_close)
        mb.add_cascade(label="Bot", menu=m_bot)

        m_mode = tk.Menu(mb, tearoff=0)
        for name in MODES:
            m_mode.add_radiobutton(label=name, variable=self.mode_var, value=name,
                                   command=self.on_mode)
        mb.add_cascade(label="Modus", menu=m_mode)

        m_stat = tk.Menu(mb, tearoff=0)
        m_stat.add_command(label="Bot-Status anzeigen", command=lambda: self.tabs.select(self.tab_status))
        m_stat.add_command(label="Verbindung prüfen", command=self.check_connection)
        m_stat.add_command(label="Debug-Screenshot speichern", command=self.debug_screenshot)
        m_stat.add_command(label="ADB-Programm auswählen ...", command=self.select_adb)
        mb.add_cascade(label="Status", menu=m_stat)

        m_up = tk.Menu(mb, tearoff=0)
        m_up.add_command(label="Nach Updates suchen", command=lambda: self.start_update_check(False))
        m_up.add_command(label="Update aus Datei ...", command=self.update_from_file)
        m_up.add_command(label="Update aus Zwischenablage", command=self.update_from_clipboard)
        m_up.add_command(label="Update-Quelle festlegen ...", command=self.set_update_url)
        m_up.add_checkbutton(label="Beim Start automatisch suchen", variable=self.auto_update)
        mb.add_cascade(label="Updates", menu=m_up)

        m_help = tk.Menu(mb, tearoff=0)
        m_help.add_command(label="Über", command=lambda: messagebox.showinfo(
            "Über", f"Jason AI\nVersion {VERSION}\n\n"
                    "Hinweis: Supercell verbietet Bots - Account kann gesperrt werden."))
        mb.add_cascade(label="Hilfe", menu=m_help)
        self.config(menu=mb)

    # ---- Tabs -------------------------------------------------------------
    def build_tabs(self):
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=8, pady=8)

        # Steuerung
        t1 = ttk.Frame(self.tabs, padding=12)
        self.tabs.add(t1, text="Steuerung")
        ttk.Label(t1, text="ADB-Adresse (BlueStacks):").pack(anchor="w")
        ttk.Entry(t1, textvariable=self.serial).pack(fill="x", pady=(0, 8))

        ttk.Label(t1, text="Spielmodus:").pack(anchor="w")
        cb = ttk.Combobox(t1, textvariable=self.mode_var, values=list(MODES), state="readonly")
        cb.pack(fill="x", pady=(0, 8))
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_mode())

        ttk.Label(t1, text="Kampfdistanz (nah <-> fern):").pack(anchor="w")
        ttk.Scale(t1, from_=0.10, to=0.40, variable=self.dist,
                  command=self.on_dist).pack(fill="x", pady=(0, 8))
        ttk.Checkbutton(t1, text="Super automatisch einsetzen", variable=self.sup,
                        command=self.on_sup).pack(anchor="w")
        ttk.Checkbutton(t1, text="Nach Bereit machen automatisch losspielen",
                        variable=self.auto_start).pack(anchor="w")

        row = ttk.Frame(t1)
        row.pack(fill="x", pady=8)
        self.btn_ready = ttk.Button(row, text="Bereit machen", command=self.prepare)
        self.btn_ready.pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.btn_start = ttk.Button(row, text="Start", command=self.toggle)
        self.btn_start.pack(side="left", expand=True, fill="x", padx=4)
        self.btn_pause = ttk.Button(row, text="Pause", command=self.toggle_pause)
        self.btn_pause.pack(side="left", expand=True, fill="x", padx=(4, 0))

        ttk.Button(t1, text="⟳ Update", command=self.quick_update).pack(fill="x", pady=(0, 8))
        self.logbox = tk.Text(t1, height=10, state="disabled")
        self.logbox.pack(fill="both", expand=True)

        # Brawler
        t_b = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(t_b, text="Brawler")
        top = ttk.Frame(t_b)
        top.pack(fill="x")
        img_box = tk.Frame(top, width=96, height=96, bg="#e4e4e4")
        img_box.pack(side="left", padx=(0, 10))
        img_box.pack_propagate(False)
        self.sel_img = tk.Label(img_box, bg="#e4e4e4")
        self.sel_img.pack(fill="both", expand=True)
        info = ttk.Frame(top)
        info.pack(side="left", fill="x", expand=True)
        self.sel_name = tk.StringVar(value="Kein Brawler gewählt")
        self.sel_cls = tk.StringVar(value="Wähle unten, welchen Brawler du spielst.")
        ttk.Label(info, textvariable=self.sel_name, font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(info, textvariable=self.sel_cls, wraplength=360, foreground="#555").pack(anchor="w")
        self.b_status = tk.StringVar(value="")
        ttk.Label(info, textvariable=self.b_status, foreground="#666", wraplength=380,
                  justify="left").pack(anchor="w", pady=(4, 0))
        bar = ttk.Frame(t_b)
        bar.pack(fill="x", pady=(8, 4))
        ttk.Label(bar, text="Suche:").pack(side="left")
        self.b_search = tk.StringVar()
        self.b_search.trace_add("write", lambda *a: self.filter_brawlers())
        ttk.Entry(bar, textvariable=self.b_search).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(bar, text="Neu laden", command=self.reload_brawlers).pack(side="left")
        wrap = ttk.Frame(t_b)
        wrap.pack(fill="both", expand=True)
        self.b_canvas = tk.Canvas(wrap, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.b_canvas.yview)
        self.b_canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.b_canvas.pack(side="left", fill="both", expand=True)
        self.b_grid = tk.Frame(self.b_canvas)
        self.b_canvas.create_window((0, 0), window=self.b_grid, anchor="nw")
        self.b_grid.bind("<Configure>", lambda e: self.b_canvas.configure(
            scrollregion=self.b_canvas.bbox("all")))
        self.b_canvas.bind("<Enter>", lambda e: self.b_canvas.bind_all("<MouseWheel>", self._wheel))
        self.b_canvas.bind("<Leave>", lambda e: self.b_canvas.unbind_all("<MouseWheel>"))
        self.b_canvas.bind("<Configure>", self._canvas_resized)
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)

        # Status
        self.tab_status = ttk.Frame(self.tabs, padding=12)
        self.tabs.add(self.tab_status, text="Bot-Status")
        self.sv = {}
        for key, label in [("conn", "Verbindung"), ("bot", "Bot"), ("state", "Zustand"),
                           ("mode", "Modus"), ("brawler", "Brawler"), ("ready", "Bereit"), ("enemies", "Gegner sichtbar"),
                           ("matches", "Matches gespielt"), ("time", "Laufzeit"),
                           ("action", "Letzte Aktion"), ("error", "Letzter Fehler"),
                           ("version", "Version")]:
            r = ttk.Frame(self.tab_status)
            r.pack(fill="x", pady=2)
            ttk.Label(r, text=label + ":", width=18).pack(side="left")
            self.sv[key] = tk.StringVar(value="–")
            ttk.Label(r, textvariable=self.sv[key], wraplength=300).pack(side="left")

        # Updates
        t3 = ttk.Frame(self.tabs, padding=12)
        self.tabs.add(t3, text="Updates")
        ttk.Label(t3, text=f"Installierte Version: {VERSION}").pack(anchor="w", pady=(0, 8))
        ttk.Button(t3, text="Update aus Zwischenablage installieren",
                   command=self.update_from_clipboard).pack(fill="x")
        ttk.Button(t3, text="Update aus Datei installieren ...",
                   command=self.update_from_file).pack(fill="x", pady=(6, 0))
        ttk.Label(t3, foreground="#666", justify="left", wraplength=440, text=(
            "Neuen Code aus dem Chat kopieren (Kopieren-Knopf am Code-Block), "
            "dann hier klicken. Kein Download, kein Entpacken nötig.")).pack(anchor="w", pady=(4, 12))
        ttk.Label(t3, text="Update-Quelle (https-Link zu version.json):").pack(anchor="w")
        ttk.Entry(t3, textvariable=self.update_url).pack(fill="x", pady=(0, 8))
        ttk.Checkbutton(t3, text="Beim Start automatisch nach Updates suchen",
                        variable=self.auto_update).pack(anchor="w")
        ttk.Button(t3, text="Nach Updates suchen",
                   command=lambda: self.start_update_check(False)).pack(fill="x", pady=8)
        ttk.Label(t3, justify="left", foreground="#666", text=(
            "version.json Format:\n"
            '{"version": "1.2.0",\n "download": "https://.../brawl_bot.py",\n'
            ' "notes": "Was ist neu"}\n\n'
            "Vor jedem Update wird eine Sicherung (brawl_bot.py.bak) angelegt.")).pack(anchor="w")

    # ---- Hilfsfunktionen -------------------------------------------------
    def log(self, msg):
        def _w():
            self.logbox.configure(state="normal")
            self.logbox.insert("end", time.strftime("%H:%M:%S ") + msg + "\n")
            self.logbox.see("end")
            self.logbox.configure(state="disabled")
        self.after(0, _w)

    def get_bot(self):
        if self.bot is None:
            self.bot = Bot(self.serial.get().strip(), self.log)
            self.bot.serial_cb = lambda sv: self.after(0, lambda: self.serial.set(sv))
            self.bot.brawler_class = self.brawler_class
            self.bot.apply_mode(self.mode_var.get())
        self.bot.adb.serial = self.serial.get().strip()
        self.bot.range_frac = self.dist.get()
        self.bot.use_super = self.sup.get()
        return self.bot

    def on_mode(self):
        name = self.mode_var.get()
        self.dist.set(profile_for(name, self.brawler_class)[0])
        self.sup.set(MODES[name]["super"])
        if self.bot:
            self.bot.brawler_class = self.brawler_class
            self.bot.apply_mode(name)
        self.log("Modus: " + name)

    def on_dist(self, _):
        if self.bot:
            self.bot.range_frac = self.dist.get()

    def on_sup(self):
        if self.bot:
            self.bot.use_super = self.sup.get()

    # ---- Aktionen -----------------------------------------------------------
    def prepare(self):
        if self.preparing:
            return
        b = self.get_bot()
        b.apply_mode(self.mode_var.get())
        b.range_frac = self.dist.get()
        self.preparing = True
        self.btn_ready.config(state="disabled")
        self.log("Bereit machen ...")

        def cb(label, ok, detail):
            self.log(("✓ " if ok else "✗ ") + label + (" - " + detail if detail else ""))

        def work():
            ok = b.prepare(cb)
            self.log("Bereit!" if ok else "Nicht bereit - siehe oben.")
            if ok and self.auto_start.get() and not b.running:
                self.log("Starte den Bot ...")
                self.after(0, self.toggle)
            self.preparing = False
            self.after(0, lambda: self.btn_ready.config(state="normal"))

        threading.Thread(target=work, daemon=True).start()

    def toggle(self):
        b = self.get_bot()
        if b.running:
            b.running = False
            return
        b.running = True
        b.paused = False
        b.s["started"] = time.time()
        threading.Thread(target=b.loop, daemon=True).start()

    def toggle_pause(self):
        if self.bot and self.bot.running:
            self.bot.paused = not self.bot.paused
            self.log("Pausiert" if self.bot.paused else "Weiter")

    def check_connection(self):
        def work():
            b = self.get_bot()
            try:
                b.adb.connect()
                ok = b.adb.serial in b.adb.devices()
            except Exception as e:
                ok = False
                self.log(f"Verbindungsfehler: {e}")
            b.s["connected"] = ok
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
        if not url:
            if not silent:
                self.after(0, lambda: messagebox.showinfo(
                    "Updates", "Keine Update-Quelle festgelegt.\n"
                               "Menü: Updates > Update-Quelle festlegen ..."))
            return
        try:
            info = fetch_update_info(url)
            new = info["version"]
            if _ver(new) <= _ver(VERSION):
                if not silent:
                    self.after(0, lambda: messagebox.showinfo(
                        "Updates", f"Du hast die neueste Version ({VERSION})."))
                return
            notes = info.get("notes", "")
            dl = info["download"]

            def ask():
                if messagebox.askyesno(
                        "Update verfügbar",
                        f"Neue Version {new} (installiert: {VERSION}).\n\n{notes}\n\n"
                        f"Quelle: {dl}\n\nJetzt installieren?"):
                    try:
                        install_update(dl)
                        messagebox.showinfo("Update", "Update installiert. Die App startet neu.")
                        self.on_close(restart=True)
                    except Exception as e:
                        messagebox.showerror("Update fehlgeschlagen", str(e))
            self.after(0, ask)
        except Exception as e:
            if not silent:
                self.after(0, lambda err=e: messagebox.showerror("Updates", f"Prüfung fehlgeschlagen:\n{err}"))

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
            if self.tabs.tab(self.tabs.select(), "text") == "Brawler" and not self.brawlers \
                    and not self.b_loading:
                self.reload_brawlers()
        except Exception:
            pass

    def reload_brawlers(self):
        if self.b_loading:
            return
        self.b_loading = True
        self.b_status.set("Lade Brawler-Liste ...")

        def work():
            lst, src, err = load_brawlers()
            self.after(0, lambda: self._brawlers_loaded(lst, src, err))
        threading.Thread(target=work, daemon=True).start()

    def _brawlers_loaded(self, lst, src, err=""):
        self.b_loading = False
        if not lst:
            self.b_status.set("Liste konnte nicht geladen werden. Klicke auf Neu laden.\n" + err)
            self.log("✗ Brawler-Liste: " + err)
            return
        self.brawlers = lst
        for w in self.b_grid.winfo_children():
            w.destroy()
        self.b_buttons.clear()
        self.b_images.clear()
        for b in lst:
            btn = tk.Button(self.b_grid, text=b["name"], compound="top", width=9, height=4,
                            font=("Segoe UI", 8), wraplength=70, relief="flat", borderwidth=2,
                            command=lambda bb=b: self.select_brawler(bb))
            self.b_buttons[b["id"]] = btn
        self.filter_brawlers()
        self.b_status.set(f"{len(lst)} Brawler" + (" (aus dem Zwischenspeicher, Internet-Abruf: "
                          + err[:80] + ")" if src == "cache" else ""))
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
        for b in self.brawlers:
            if q and q not in b["name"].lower() and q not in (b.get("cls") or "").lower():
                continue
            self.b_buttons[b["id"]].grid(row=i // cols, column=i % cols, padx=2, pady=2, sticky="n")
            i += 1

    def select_brawler(self, b):
        self.brawler_id = b["id"]
        self.brawler_name = b["name"]
        self.brawler_class = b.get("cls", "")
        rng, aggr = profile_for(self.mode_var.get(), self.brawler_class)
        self.dist.set(rng)
        if self.bot:
            self.bot.brawler_class = self.brawler_class
            self.bot.apply_mode(self.mode_var.get())
            self.bot.range_frac = rng
        self.log(f"Brawler: {self.brawler_name} ({self.brawler_class or 'Klasse unbekannt'}) - "
                 f"Kampfdistanz {rng:.2f}, Aggressivität {aggr:.2f}")
        self._update_selection_view()

    def _update_selection_view(self):
        for bid, btn in self.b_buttons.items():
            try:
                btn.configure(bg="#bcd7ff" if bid == self.brawler_id else self.cget("bg"))
            except Exception:
                pass
        if self.brawler_name:
            self.sel_name.set(self.brawler_name)
            self.sel_cls.set(f"Klasse: {self.brawler_class or 'unbekannt'}. Der Bot passt "
                             "Abstand und Angriffslust daran an.")
            imgs = self.b_images.get(self.brawler_id)
            if imgs:
                self.sel_img.configure(image=imgs[1])
                self.sel_img.image = imgs[1]
        else:
            self.sel_name.set("Kein Brawler gewählt")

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
        b = self.bot
        s = b.s if b else {}
        c = s.get("connected")
        self.sv["conn"].set("✓ Verbunden" if c else ("✗ Nicht verbunden" if c is False else "nicht geprüft"))
        if b and b.running:
            self.sv["bot"].set("⏸ Pausiert" if b.paused else "▶ Läuft")
        else:
            self.sv["bot"].set("■ Gestoppt")
        self.sv["state"].set(s.get("state", "–"))
        self.sv["mode"].set(self.mode_var.get())
        self.sv["brawler"].set(self.brawler_name or "nicht gewählt")
        r = s.get("ready")
        self.sv["ready"].set("✓ Ja" if r else ("✗ Nein" if r is False else "nicht geprüft"))
        self.sv["enemies"].set(str(s.get("enemies", 0)))
        self.sv["matches"].set(str(s.get("matches", 0)))
        st = s.get("started")
        if b and b.running and st:
            t = int(time.time() - st)
            self.sv["time"].set(f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}")
        self.sv["action"].set(s.get("action", "–"))
        self.sv["error"].set(s.get("error", "–"))
        self.sv["version"].set(VERSION)

        running = bool(b and b.running)
        self.btn_start.config(text="Stop" if running else "Start")
        self.btn_pause.config(text="Weiter" if (b and b.paused) else "Pause",
                              state="normal" if running else "disabled")
        self.after(500, self.refresh)

    def on_close(self, restart=False):
        if self.bot:
            self.bot.running = False
        save_settings(dict(serial=self.serial.get().strip(), mode=self.mode_var.get(),
                           range=self.dist.get(), super=self.sup.get(),
                           update_url=self.update_url.get().strip(),
                           auto_update=self.auto_update.get(),
                           auto_start=self.auto_start.get(),
                           adb_path=self.adb_custom, brawler_id=self.brawler_id,
                           brawler_name=self.brawler_name, brawler_class=self.brawler_class))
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
