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
import urllib.error
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog

import cv2
import numpy as np

VERSION = "1.10.0"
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


# Neue Brawler, die in der Internet-Liste noch fehlen können (werden nur ergänzt, wenn sie dort nicht vorkommen)
EXTRA_BRAWLERS = [
    dict(name="Ruby", cls="Damage Dealer", rarity="Mythic", rrank=4, rcolor="#e61e25",
         alias="ruby", skip=("ruby",)),
    dict(name="Rey", cls="Marksman", rarity="Mythic", rrank=4, rcolor="#e61e25",
         alias="rey", skip=("rey",)),
    dict(name="Donnerfrösche", cls="Artillery", rarity="Legendary", rrank=5, rcolor="#fff11e",
         alias="thunder frogs thunderfrogs", skip=("frog", "donner")),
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
    if os.path.exists(path) and os.path.getsize(path) > 100:
        return path
    if b.get("placeholder"):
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
                        b_sort=SORTS[0], player_tag="", api_key="", use_proxy=True, trophies={},
                        stats=dict(wins=0, losses=0, unknown=0))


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
        self.on_result = None          # wird mit "win" / "loss" / "unknown" aufgerufen
        self._match_first = None
        self._last_match_frame = 0
        self._menu_first = None
        self._votes = [0, 0]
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
        if self.on_result:
            self.on_result(res)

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
            if self._match_first is not None and now - self._last_match_frame < 8:
                self._vote(img)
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
        if self._match_first is None or now - self._last_match_frame > 150:
            self._match_first = now
            self._votes = [0, 0]
        self._last_match_frame = now
        self._menu_first = None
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
        self.geometry("690x960")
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
        self.ping_ms = None
        self._pinging = False
        self.update_info = None
        self.sup = tk.BooleanVar(value=self.cfg["super"])
        self.update_url = tk.StringVar(value=self.cfg["update_url"])
        self.auto_update = tk.BooleanVar(value=self.cfg["auto_update"])
        self.auto_start = tk.BooleanVar(value=self.cfg["auto_start"])

        self.build_ui()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(500, self.refresh)
        self.after(1200, self._auto_update_tick)      # erst wenn das Fenster läuft
        self.after(3000, self._ping_tick)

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
        st.configure("Tile.TLabel", background=P["card"], foreground=P["fg"], font=("Segoe UI", 20, "bold"))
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
        st.configure("TNotebook.Tab", background=P["btn"], foreground=P["muted"], padding=(20, 9),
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
    def card(self, parent, title=None, pady=(0, 10), fill="x", expand=False):
        outer = ttk.Frame(parent, style="Card.TFrame", padding=14)
        outer.pack(fill=fill, expand=expand, pady=pady)
        if title:
            ttk.Label(outer, text=title, style="H2.TLabel").pack(anchor="w", pady=(0, 8))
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
        self.pill = ttk.Label(head, text="● Noch nicht verbunden", style="Pill.TLabel")
        self.pill.pack(side="right", padx=(10, 16))
        self.ping_lbl = ttk.Label(head, text="Ping –", style="Pill.TLabel")
        self.ping_lbl.pack(side="right")

        # Update-Hinweis: nur sichtbar, wenn es wirklich ein Update gibt
        self.banner = ttk.Frame(self, style="Banner.TFrame", padding=(14, 8))
        self.banner_txt = tk.StringVar(value="")
        ttk.Label(self.banner, textvariable=self.banner_txt, style="Banner.TLabel").pack(side="left")
        ttk.Button(self.banner, text="Jetzt installieren", style="Go.TButton",
                   command=self.install_now).pack(side="right")

        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=18, pady=(8, 18))

        self._build_control_tab()
        self._build_brawler_tab()
        self._build_status_tab()
        self._build_update_tab()
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)
        self.apply_theme()
        self.on_dist()

    def _page(self, title):
        page = ttk.Frame(self.tabs, padding=(0, 14, 0, 0))
        self.tabs.add(page, text=title)
        return page

    def _build_control_tab(self):
        t1 = self._page("Steuerung")

        tiles = ttk.Frame(t1, style="Card.TFrame", padding=(10, 10))
        tiles.pack(fill="x", pady=(0, 10))
        self.tile_vars, self.tile_lbls = {}, {}
        for i, (key, cap) in enumerate([("wins", "Siege"), ("losses", "Niederlagen"),
                                        ("rate", "Siegquote"), ("ping", "Ping")]):
            tiles.columnconfigure(i, weight=1, uniform="tile")
            f = ttk.Frame(tiles, style="Card.TFrame")
            f.grid(row=0, column=i, sticky="nsew")
            self.tile_vars[key] = tk.StringVar(value="–")
            lbl = ttk.Label(f, textvariable=self.tile_vars[key], style="Tile.TLabel")
            lbl.pack()
            ttk.Label(f, text=cap, style="TileCap.TLabel").pack()
            self.tile_lbls[key] = lbl

        c1 = self.card(t1, "1 · Verbindung")
        row = ttk.Frame(c1, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Entry(row, textvariable=self.serial).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Prüfen", command=self.check_connection).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="ADB wählen …", command=self.select_adb).pack(side="left", padx=(8, 0))
        ttk.Label(c1, style="CardMuted.TLabel", wraplength=560, justify="left", text=(
            "BlueStacks: Zahnrad → Erweitert → ADB einschalten."
            )).pack(anchor="w", pady=(6, 0))

        c2 = self.card(t1, "2 · Spiel")
        g = ttk.Frame(c2, style="Card.TFrame")
        g.pack(fill="x")
        g.columnconfigure(1, weight=1)
        ttk.Label(g, text="Modus", style="Card.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 16), pady=4)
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
        ttk.Label(g, textvariable=self.pick_hint, style="CardMuted.TLabel").grid(
            row=3, column=1, columnspan=2, sticky="w", pady=(2, 0))

        c3 = self.card(t1, "3 · Verhalten")
        r = ttk.Frame(c3, style="Card.TFrame")
        r.pack(fill="x")
        ttk.Label(r, text="Kampfdistanz", style="Card.TLabel").pack(side="left")
        self.dist_txt = tk.StringVar()
        ttk.Label(r, textvariable=self.dist_txt, style="CardMuted.TLabel").pack(side="right")
        sr = ttk.Frame(c3, style="Card.TFrame")
        sr.pack(fill="x", pady=(2, 8))
        ttk.Label(sr, text="Nah", style="CardMuted.TLabel").pack(side="left")
        ttk.Scale(sr, from_=0.10, to=0.40, variable=self.dist, command=self.on_dist,
                  style="Card.Horizontal.TScale").pack(side="left", fill="x", expand=True, padx=10)
        ttk.Label(sr, text="Fern", style="CardMuted.TLabel").pack(side="left")
        cr = ttk.Frame(c3, style="Card.TFrame")
        cr.pack(fill="x")
        ttk.Checkbutton(cr, text="Super automatisch einsetzen", variable=self.sup,
                        command=self.on_sup, style="Card.TCheckbutton").pack(side="left")
        ttk.Checkbutton(cr, text="Nach „Bereit machen“ losspielen",
                        variable=self.auto_start, style="Card.TCheckbutton").pack(side="left", padx=(18, 0))

        act = ttk.Frame(t1)
        act.pack(fill="x", pady=(0, 10))
        self.btn_ready = ttk.Button(act, text="Bereit machen", style="Accent.TButton", command=self.prepare)
        self.btn_ready.pack(side="left", expand=True, fill="x", padx=(0, 6))
        self.btn_start = ttk.Button(act, text="Start", style="Go.TButton", command=self.toggle)
        self.btn_start.pack(side="left", expand=True, fill="x", padx=6)
        self.btn_pause = ttk.Button(act, text="Pause", command=self.toggle_pause)
        self.btn_pause.pack(side="left", expand=True, fill="x", padx=(6, 0))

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
        info = ttk.Frame(top, style="Card.TFrame")
        info.pack(side="left", fill="x", expand=True)
        self.sel_name = tk.StringVar(value="Kein Brawler gewählt")
        self.sel_cls = tk.StringVar(value="Wähle unten, welchen Brawler du spielst.")
        self.b_status = tk.StringVar(value="")
        ttk.Label(info, textvariable=self.sel_name, style="Big.TLabel").pack(anchor="w")
        ttk.Label(info, textvariable=self.sel_cls, style="CardMuted.TLabel", wraplength=380,
                  justify="left").pack(anchor="w", pady=(2, 0))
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

        group("Allgemein", [("conn", "Verbindung"), ("ping", "Ping (ADB)"), ("bot", "Bot"),
                            ("state", "Zustand"), ("ready", "Bereit")])
        group("Spiel", [("mode", "Modus"), ("brawler", "Brawler"), ("enemies", "Gegner sichtbar"),
                        ("matches", "Matches gespielt"), ("wins", "Siege"), ("losses", "Niederlagen"),
                        ("rate", "Siegquote"), ("unk", "Ergebnis unklar"), ("time", "Laufzeit")])
        group("Details", [("action", "Letzte Aktion"), ("error", "Letzter Fehler"),
                          ("version", "Version")])
        row = ttk.Frame(self.tab_status)
        row.pack(fill="x")
        ttk.Button(row, text="Verbindung prüfen", command=self.check_connection).pack(
            side="left", expand=True, fill="x", padx=(0, 6))
        ttk.Button(row, text="Debug-Screenshot speichern", command=self.debug_screenshot).pack(
            side="left", expand=True, fill="x", padx=(6, 0))
        ttk.Button(self.tab_status, text="Statistik zurücksetzen (Siege / Niederlagen)",
                   command=self.reset_stats).pack(fill="x", pady=(8, 0))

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

        ttk.Label(t3, style="Muted.TLabel", wraplength=560, justify="left", text=(
            "Hinweis: Supercell verbietet Bots in den Nutzungsbedingungen. "
            "Dein Account kann gesperrt werden.")).pack(anchor="w", pady=(4, 0))

    # ---- Hilfsfunktionen -------------------------------------------------
    def log(self, msg):
        tag = "ok" if msg.startswith("✓") or msg.startswith("Bereit!") else \
              "err" if msg.startswith("✗") or "Fehler" in msg or "Nicht bereit" in msg else "info"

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
            self.bot.brawler_class = self.brawler_class
            self.bot.apply_mode(self.mode_var.get())
        self.bot.adb.serial = self.serial.get().strip()
        self.bot.range_frac = self.dist.get()
        self.bot.use_super = self.sup.get()
        return self.bot

    def on_mode(self):
        name = self.mode_var.get()
        self.dist.set(profile_for(name, self.brawler_class)[0])
        self.on_dist()
        self.sup.set(MODES[name]["super"])
        if self.bot:
            self.bot.brawler_class = self.brawler_class
            self.bot.apply_mode(name)
        self.log("Modus: " + name)

    def on_dist(self, _=None):
        if self.bot:
            self.bot.range_frac = self.dist.get()
        v = self.dist.get()
        self.dist_txt.set(f"{v:.2f}  ·  {dist_label(v)}")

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

    def _set_update(self, info):
        self.update_info = info
        if info:
            self.banner_txt.set(f"⬆  Update {info['version']} verfügbar")
            self.banner.pack(fill="x", padx=18, pady=(6, 0), before=self.tabs)
            self.tabs.tab(self.upd_page, text="Updates ●")
            self.upd_text.set(f"⬆ Neue Version {info['version']} ist verfügbar.")
            self.upd_notes.set(info.get("notes", "") or "Verbesserungen und Fehlerbehebungen.")
            self.upd_new.pack(fill="x", before=self.upd_row)
        else:
            self.banner.pack_forget()
            self.tabs.tab(self.upd_page, text="Updates")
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
        if b and b.s.get("connected") and not self.preparing:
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

    def _count_result(self, res):
        if res == "win":
            self.stats["wins"] += 1
            self.log("✓ Match gewonnen")
        elif res == "loss":
            self.stats["losses"] += 1
            self.log("✗ Match verloren")
        else:
            self.stats["unknown"] += 1
            self.log("Match beendet – Ergebnis nicht erkannt (z. B. Showdown)")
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
            txt += "\nAus deiner Liste nicht gefunden (evtl. anderer Name): " + ", ".join(miss[:12])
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

    def select_brawler(self, b):
        self.brawler_id = b["id"]
        self.brawler_name = b["name"]
        self.brawler_class = b.get("cls", "")
        rng, aggr = profile_for(self.mode_var.get(), self.brawler_class)
        self.dist.set(rng)
        self.on_dist()
        if self.bot:
            self.bot.brawler_class = self.brawler_class
            self.bot.apply_mode(self.mode_var.get())
            self.bot.range_frac = rng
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
            self.ctl_cls.set(self.brawler_class or "Klasse unbekannt")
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
        self.ping_lbl.configure(text=f"Ping {ptxt}", foreground=pcol)
        for k, v in (("wins", str(w_)), ("losses", str(l_)), ("rate", rate), ("ping", ptxt)):
            self.tile_vars[k].set(v)
        self.tile_lbls["wins"].configure(foreground=P["ok"] if w_ else P["fg"])
        self.tile_lbls["losses"].configure(foreground=P["err"] if l_ else P["fg"])
        self.tile_lbls["ping"].configure(foreground=pcol if ms is not None else P["fg"])
        st = s.get("started")
        if running and st:
            t = int(time.time() - st)
            put("time", f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}")
        put("action", s.get("action", "–"))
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

        self.btn_start.configure(text="Stop" if running else "Start",
                                 style="Stop.TButton" if running else "Go.TButton")
        self.btn_pause.configure(text="Weiter" if (b and b.paused) else "Pause",
                                 state="normal" if running else "disabled")
        v = self.dist.get()
        self.dist_txt.set(f"{v:.2f}  ·  {dist_label(v)}")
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
                           stats=self.stats))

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
