from Plugins.Plugin import PluginDescriptor
from Screens.Screen import Screen
from Screens.ChoiceBox import ChoiceBox
from Screens.MessageBox import MessageBox
from urllib.request import urlopen, urlretrieve
import zipfile
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
import urllib.request as _urlreq

# Cloudflare blocks the default Python-urllib User-Agent (HTTP 403, error 1010).
# Install a browser-like UA globally so urlopen() and urlretrieve() pass through
# the download Worker.
_opener = _urlreq.build_opener()
_opener.addheaders = [("User-Agent", "Mozilla/5.0 (Linux; Enigma2) MarqozzzCUP")]
_urlreq.install_opener(_opener)

import re

CURRENT_VERSION = "1.9.2"

WORKER = "https://marqozzzcup-dl.marqozzz.workers.dev"
ID_FILE = "/etc/enigma2/marqozzzcup.id"

# Picon packages: (menu name = daty.txt key, Worker list key). An entry is shown
# only when daty.txt has a date for it (= the package has been published).
PICON_PACKAGES = [
    ("Picony Hotbird", "PICONY-HB"),
    ("Picony Hotbird+Astra", "PICONY-HB-ASTRA"),
]
E2_DIR = "/etc/enigma2/"
MOUNTS_FILE = "/proc/mounts"
# (path, may be created) - /picon is only used when it already exists
PICON_FIXED_DIRS = [("/usr/share/enigma2/picon", True), ("/picon", False)]
PICON_SKIP_FS = ("tmpfs", "devtmpfs", "ramfs", "proc", "sysfs", "squashfs", "autofs", "devpts", "cgroup", "debugfs")
PICON_NAME = re.compile(r"^[A-Za-z0-9_.\-]+\.png$")
PICON_TMP_ZIP = ".marqozzzcup-picons.zip"
# small ZIP with sample picons ("TVP1.png", "Republika.png", ...) + info.txt, shown before installing
PICON_PREVIEW_URL = "https://github.com/marqozzz/MarqozzzCUP-/releases/download/v1-PICONY-HB/marqozzzcup-picons-podglad.zip"
PICON_PREVIEW_DIR = "/tmp/marqozzzcup_podglad"
PICON_PREVIEW_NAME = re.compile(r"^[^/\\:*?\"<>|]{1,60}\.png$", re.IGNORECASE)

# IPTV on port 8088 (experimental)
IPTV_TITLE = "Obsluga kanalow IPTV (w trakcie testow)"
IPTV_PORT = 8088
IPTV_SCOPE = ("Dziala: kanaly TVP VOD i zwykle strumienie.\n"
              "Nie dziala: YouTube, Toya GO, VK, Catcast i czesc kamer.")
IPTV_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "iptv8088.py")
IPTV_BIN = "/usr/bin/iptv8088.py"
IPTV_SRV = "/usr/sbin/streamlinksrv"    # full package from the image feed, never touched
IPTV_TEST_URL = "https://vod.tvp.pl/live,1/tvp-klan,2543049"
IPTV_TEST_LIMIT = 30
_iptv_busy = []                 # name of the running operation

try:
    from Components.ActionMap import ActionMap
    from Components.Label import Label
    from Components.Pixmap import Pixmap
    PREVIEW_OK = True
except Exception:
    PREVIEW_OK = False

def getDeviceId():
    # Anonymous random id, created once per decoder; used only to count unique
    # decoders in the download statistics. Not derived from MAC/serial/anything personal.
    try:
        if os.path.exists(ID_FILE):
            with open(ID_FILE) as f:
                v = f.read().strip()
            if len(v) == 32 and all(c in "0123456789abcdef" for c in v):
                return v
        v = uuid.uuid4().hex
        with open(ID_FILE, "w") as f:
            f.write(v + "\n")
        return v
    except:
        return ""

def statParams():
    dev = getDeviceId()
    return ("id=%s&v=%s" % (dev, CURRENT_VERSION)) if dev else ("v=%s" % CURRENT_VERSION)

def _ping():
    try:
        urlopen("%s/ping?%s" % (WORKER, statParams()), timeout=5).read()
    except:
        pass

def sendPing():
    # "plugin opened" -> active-decoder count; in the background so the menu is not delayed
    try:
        t = threading.Thread(target=_ping)
        t.daemon = True
        t.start()
    except:
        pass

def versionTuple(v):
    # "1.10" -> (1, 10), so 1.10 > 1.9 (a plain string compare gets this wrong)
    try:
        return tuple(int(x) for x in str(v).strip().split('.'))
    except:
        return (0,)

def Plugins(**kwargs):
    return [
        PluginDescriptor(
            name="MarqozzzCUP v%s" % CURRENT_VERSION, 
            description="Listy Hotbird, Astra i picony - jednym klikiem",
            where=PluginDescriptor.WHERE_PLUGINMENU, 
            fnc=main,
            icon="icon.png"
        ),
        PluginDescriptor(name="MarqozzzCUP IPTV", where=PluginDescriptor.WHERE_SESSIONSTART, fnc=iptvSessionStart)
    ]

def getRemoteVersion():
    try:
        return urlopen("https://raw.githubusercontent.com/marqozzz/MarqozzzCUP-/main/plugin/version.txt").read().decode().strip()
    except:
        return "0.0"

def getDates():
    try:
        dates_raw = urlopen("https://raw.githubusercontent.com/marqozzz/MarqozzzCUP-/main/lists/daty.txt").read().decode()
        dates = {}
        for line in dates_raw.split('\n'):
            if '=' in line:
                name, date = line.split('=', 1)
                dates[name.strip()] = date.strip()
        return dates
    except:
        return {}

def updatePlugin(session):
    try:
        plugin_path = "/usr/lib/enigma2/python/Plugins/Extensions/MarqozzzCUP/"
        urlretrieve("https://raw.githubusercontent.com/marqozzz/MarqozzzCUP-/main/MarqozzzCUP-plugin.zip", "/tmp/plugin.zip")
        
        with zipfile.ZipFile("/tmp/plugin.zip", 'r') as z:
            z.extractall(plugin_path)
        
        os.unlink("/tmp/plugin.zip")
        os.chmod(os.path.join(plugin_path, "plugin.py"), 0o755)
        return True
    except:
        return False

def main(session, **kwargs):
    sendPing()
    remote_version = getRemoteVersion()

    # (menu name, daty.txt key, address)
    lists = [
        ("Hotbird @marqozzz", "Hotbird @marqozzz", WORKER + "/dl?list=HB-marqozzz"),
        ("Hotbird+Astra @marqozzz", "Hotbird+Astra @marqozzz", WORKER + "/dl?list=HB-ASTRA-marqozzz"),
        # the "Hotbird @Bzyk83" key in daty.txt is the older list, no longer offered here
        ("Hotbird @Bzyk83", "Hotbird @Bzyk83 nowy układ", WORKER + "/dl?list=HB-NOWY"),
        ("Hotbird @Bzyk83 mod. Republika", "Hotbird @Bzyk83 mod. Republika", WORKER + "/dl?list=HB-REPUBLIKA"),
        ("Hotbird+Astra @Bzyk83", "Hotbird+Astra @Bzyk83", WORKER + "/dl?list=HB-ASTRA"),
        ("Hotbird+Astra @Bzyk83 mod. Republika", "Hotbird+Astra @Bzyk83 mod. Republika", WORKER + "/dl?list=HB-ASTRA-REPUBLIKA")
    ]

    dates = getDates()
    lists_display = []
    
    if versionTuple(remote_version) > versionTuple(CURRENT_VERSION):
        lists_display.append(("Nowa wersja %s dostepna. Aktualizowac z %s?" % (remote_version, CURRENT_VERSION), "UPDATE", None))
    else:
        lists_display.append(("Plugin aktualny v%s" % CURRENT_VERSION, "CURRENT", None))
    
    lists_display.append((IPTV_TITLE, "IPTV"))

    for name, key, url in lists:
        date = dates.get(key, "brak daty")
        display = "%s (%s)" % (name, date)
        lists_display.append((display, url))

    for name, key in PICON_PACKAGES:
        if dates.get(name):
            lists_display.append(("%s (%s)" % (name, dates[name]), "PICONS:" + key))

    session.openWithCallback(lambda choice: choiceCallback(session, choice), 
                            ChoiceBox, title="MarqozzzCUP v%s" % CURRENT_VERSION, list=lists_display)

def choiceCallback(session, choice):
    if choice and choice[1]:
        if choice[1] == "UPDATE":
            session.openWithCallback(lambda confirmed: updateConfirm(session, confirmed), 
                                   MessageBox, text="Zaktualizowac plugin do v%s?" % getRemoteVersion(), 
                                   type=MessageBox.TYPE_YESNO)
        elif choice[1] == "CURRENT":
            session.open(MessageBox, text="Masz najnowsza wersja pluginu v%s!" % CURRENT_VERSION, type=MessageBox.TYPE_INFO, timeout=2)
        elif choice[1].startswith("PICONS:"):
            piconPreviewStart(session, choice[1][7:], choice[0])
        elif choice[1] == "IPTV":
            iptvMenu(session)
        else:
            url = choice[1]
            full_name = choice[0]
            session.openWithCallback(lambda confirmed: confirmCallback(session, confirmed, url, full_name), 
                                   MessageBox, text="Zainstalowac liste?\n\n%s" % full_name, 
                                   type=MessageBox.TYPE_YESNO)

def updateConfirm(session, confirmed):
    if confirmed:
        if updatePlugin(session):
            session.open(MessageBox, text="Plugin zaktualizowany!\nInterfejs zostanie zrestartowany za 5 sekund...", 
                        type=MessageBox.TYPE_INFO, timeout=5)
            os.system("(sleep 5 && killall -9 enigma2) &")
        else:
            session.open(MessageBox, text="Blad aktualizacji pluginu!", type=MessageBox.TYPE_ERROR)

def confirmCallback(session, confirmed, url, full_name):
    if confirmed:
        installList(session, url, full_name)

def installList(session, url, full_name):
    # Downloads are counted by the Cloudflare Worker behind `url` (/dl?list=KEY).
    try:
        print("MarqozzzCUP: %s" % full_name)
        
        if os.path.exists("/etc/enigma2/bouquets.tv"):
            shutil.copy2("/etc/enigma2/bouquets.tv", "/etc/enigma2/bouquets.tv.bak")
        
        urlretrieve(url + "&" + statParams(), "/tmp/list.zip")
        os.makedirs("/tmp/list_unpack", exist_ok=True)
        
        with zipfile.ZipFile("/tmp/list.zip", 'r') as z:
            z.extractall("/tmp/list_unpack/")
        
        files_copied = 0
        for root, dirs, files in os.walk("/tmp/list_unpack"):
            for file in files:
                src = os.path.join(root, file)
                dst = "/etc/enigma2/" + file
                if os.path.isfile(src):
                    shutil.copy2(src, dst)
                    files_copied += 1
        
        os.unlink("/tmp/list.zip")
        shutil.rmtree("/tmp/list_unpack")
        
        left = bouquetLeftovers()
        if left:
            names = ["- " + name for _, name in left[:8]]
            if len(left) > 8:
                names.append("i %d innych" % (len(left) - 8))
            session.openWithCallback(lambda hide: leftoversCallback(session, hide, left, full_name, files_copied),
                                     MessageBox, text="Lista wgrana. Na dekoderze sa jeszcze bukiety, ktorych w niej nie ma (%d):\n%s\n\nUkryc je? Jesli nie, zostana na liscie bukietow.\nUkryte przywrocisz w menu listy bukietow." % (len(left), "\n".join(names)),
                                     type=MessageBox.TYPE_YESNO)
        else:
            askRestart(session, full_name, files_copied)

    except Exception as e:
        session.open(MessageBox, text="Blad instalacji!\n%s\n%s" % (full_name, str(e)), type=MessageBox.TYPE_ERROR)

def askRestart(session, full_name, files_copied, hidden=0):
    info = "\nUkryte bukiety: %d" % hidden if hidden else ""
    session.openWithCallback(lambda confirmed: restartCallback(session, confirmed),
                             MessageBox, text="Lista zainstalowana!\n%s\nPlikow: %d%s\n\nZrestartowac Enigme2 teraz?" % (full_name, files_copied, info),
                             type=MessageBox.TYPE_YESNO)

def unlinkedBouquetsShown():
    # OpenPLi (default) and others (option) add every userbouquet file to the bouquet
    # list, also files not named in bouquets.tv. With the option off Enigma2 itself
    # renames such files to *.del, so there is nothing to do here.
    try:
        from Components.config import config
        return str(config.misc.load_unlinked_userbouquets.value).lower() not in ("0", "false", "")
    except Exception:
        return False

def readBouquet(name):
    # (bouquet name, files it links to)
    try:
        with open(E2_DIR + name, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except (IOError, OSError):
        return "", []
    title = re.match(r"#NAME[ :]*([^\r\n]*)", text)
    return (title.group(1).strip() if title else ""), re.findall(r'FROM BOUQUET "([^"]+)"', text)

def bouquetLeftovers():
    # [(file, bouquet name)] - bouquets on the decoder that the new list does not link to
    out = []
    try:
        if not unlinkedBouquetsShown():
            return out
        for ext in (".tv", ".radio"):
            todo = readBouquet("bouquets" + ext)[1]
            if not todo:                    # no usable index: do not touch anything
                continue
            linked = set()
            while todo:
                name = todo.pop()
                if name not in linked:
                    linked.add(name)
                    todo.extend(readBouquet(name)[1])
            for name in sorted(os.listdir(E2_DIR)):
                if (name.startswith("userbouquet.") and name.endswith(ext) and name not in linked
                        and name != "userbouquet.LastScanned.tv" and os.path.isfile(E2_DIR + name)):
                    out.append((name, readBouquet(name)[0] or name))
    except Exception as e:
        print("MarqozzzCUP bouquets: %s" % str(e))
    return out

def leftoversCallback(session, hide, left, full_name, files_copied):
    # "*.del" is Enigma2's own name for a removed bouquet: "Restore deleted user bouquets"
    # in the bouquet list menu brings it back.
    hidden = 0
    if hide:
        for name, _ in left:
            try:
                os.rename(E2_DIR + name, E2_DIR + name + ".del")
                hidden += 1
            except OSError as e:
                print("MarqozzzCUP hide %s: %s" % (name, str(e)))
    askRestart(session, full_name, files_copied, hidden)

def reloadServices():
    # Load the new lamedb + bouquets into the running Enigma2 so that a later
    # normal shutdown does not overwrite the freshly installed files with the
    # old in-memory list.
    try:
        from enigma import eDVBDB
        db = eDVBDB.getInstance()
        db.reloadServicelist()
        db.reloadBouquets()
        return True
    except Exception as e:
        print("MarqozzzCUP reload FAIL: %s" % str(e))
        return False

def restartCallback(session, confirmed):
    if confirmed:
        session.open(MessageBox, text="Interfejs zostanie zrestartowany za 5 sekund...",
                     type=MessageBox.TYPE_INFO, timeout=5)
        os.system("(sleep 5 && killall -9 enigma2) &")
    else:
        if reloadServices():
            session.open(MessageBox, text="Lista wczytana bez restartu.", type=MessageBox.TYPE_INFO, timeout=3)
        else:
            session.open(MessageBox, text="Lista zostanie wczytana po restarcie Enigma2.", type=MessageBox.TYPE_INFO, timeout=5)

# ── Picons ──────────────────────────────────────────────────────────────────────

def humanSize(b):
    if b >= 1024 ** 3:
        return "%.1f GB" % (b / 1024.0 ** 3)
    return "%d MB" % (b // (1024 ** 2))

def freeBytes(path):
    try:
        st = os.statvfs(path)
        return st.f_bavail * st.f_frsize
    except:
        return 0

def countPicons(path):
    try:
        return len([n for n in os.listdir(path) if n.endswith(".png")])
    except:
        return 0

def mediaMounts():
    # writable real file systems mounted under /media (hdd, usb, mmc, net shares)
    out = []
    try:
        with open(MOUNTS_FILE) as f:
            for line in f:
                p = line.split()
                if len(p) < 4:
                    continue
                mp = p[1].replace("\\040", " ")
                if not mp.startswith("/media/") or len(mp) <= 7:
                    continue
                if p[2] in PICON_SKIP_FS or "ro" in p[3].split(","):
                    continue
                if mp not in out:
                    out.append(mp)
    except:
        pass
    return out

def piconLocations():
    # [(path, exists, picon_count, free_bytes)], folders that already hold the most picons first
    cands = [(os.path.join(mp, "picon"), True) for mp in mediaMounts()] + PICON_FIXED_DIRS
    res, seen = [], set()
    for path, creatable in cands:
        exists = os.path.isdir(path)
        if not exists and not creatable:
            continue
        base = path if exists else os.path.dirname(path)
        if not os.path.isdir(base):
            continue
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        res.append((path, exists, countPicons(path) if exists else 0, freeBytes(base)))
    res.sort(key=lambda r: (-r[2], not r[0].startswith("/media/")))
    return res

def piconPreviewFetch():
    # -> ([(caption, local png path)], {info key: value}); captions come from the file names
    shutil.rmtree(PICON_PREVIEW_DIR, ignore_errors=True)
    os.makedirs(PICON_PREVIEW_DIR)
    tmp = PICON_PREVIEW_DIR + ".zip"
    r = urlopen(PICON_PREVIEW_URL, timeout=15)
    with open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, 65536)
    items, info = [], {}
    try:
        with zipfile.ZipFile(tmp) as z:
            for n in sorted(z.namelist()):
                if n == "info.txt":
                    for line in z.read(n).decode("utf-8", "replace").splitlines():
                        if "=" in line:
                            k, v = line.split("=", 1)
                            info[k.strip()] = v.strip()
                elif PICON_PREVIEW_NAME.match(n) and len(items) < 6:
                    dst = os.path.join(PICON_PREVIEW_DIR, "%d.png" % len(items))
                    with open(dst, "wb") as out:
                        out.write(z.read(n))
                    caption = re.sub(r"^\d+[_ ]", "", os.path.splitext(n)[0])
                    items.append((caption, dst))
    finally:
        removeQuiet(tmp)
    return items, info

def piconPreviewStart(session, key, full_name):
    name = next((n for n, k in PICON_PACKAGES if k == key), full_name)
    if not PREVIEW_OK:
        piconStart(session, key, full_name)
        return
    runInBackground(session, "Wczytywanie podgladu picon...",
                    lambda job: piconPreviewFetch(),
                    lambda res, err: piconPreviewShow(session, key, full_name, name, res, err))

def piconPreviewShow(session, key, full_name, name, res, err):
    if err or not res or not res[0]:
        # no preview published (or offline) -> go straight to the location choice
        piconStart(session, key, full_name)
        return
    items, info = res
    text = name
    if info.get(name):
        text += ": " + info[name]
    if info.get("credits"):
        text += "\n" + info["credits"]
    session.openWithCallback(lambda go: go and piconStart(session, key, full_name),
                             PiconPreview, name, items, text)

def scaledPixmap(path, w, h):
    try:
        from enigma import ePicLoad
        pl = ePicLoad()
        pl.setPara((w, h, 1, 1, False, 1, "#00000000"))
        if pl.startDecode(path, 0, 0, False) == 0:
            ptr = pl.getData()
            if ptr:
                return ptr, True
    except Exception as e:
        print("MarqozzzCUP picload: %s" % str(e))
    try:
        from Tools.LoadPixmap import LoadPixmap
        return LoadPixmap(path), False
    except Exception:
        return None, False

if PREVIEW_OK:
    class PiconPreview(Screen):
        # 6 slots (3 x 2), picons 400x240 shown at 220x132 (same 5:3 ratio)
        skin = """<screen name="MarqozzzCUPPiconPreview" position="center,center" size="760,530" title="Picony">""" + "".join(
            """<widget name="p%d" position="%d,%d" size="220,132" alphatest="blend" />
               <widget name="c%d" position="%d,%d" size="220,30" font="Regular;20" halign="center" />"""
            % (i, 20 + (i % 3) * 245, 15 + (i // 3) * 180, i, 20 + (i % 3) * 245, 150 + (i // 3) * 180)
            for i in range(6)) + """
            <widget name="info" position="20,375" size="720,110" font="Regular;18" />
            <widget name="keys" position="20,490" size="720,30" font="Regular;20" />
            </screen>"""

        def __init__(self, session, title, items, text):
            Screen.__init__(self, session)
            # Screen is a dict: never name an attribute items/keys/values/get/...
            # (Enigma calls self.items() when it closes the screen)
            self.picons = items[:6]
            self.title_text = "Podglad: %s" % title
            for i in range(6):
                self["p%d" % i] = Pixmap()
                self["c%d" % i] = Label(self.picons[i][0] if i < len(self.picons) else "")
            self["info"] = Label(text)
            self["keys"] = Label("OK = dalej (wybor miejsca)        EXIT = anuluj")
            self["actions"] = ActionMap(["OkCancelActions"],
                                        {"ok": self.go, "cancel": self.cancel}, -1)
            self.onLayoutFinish.append(self.load)

        def go(self):
            self.close(True)

        def cancel(self):
            self.close(False)

        def load(self):
            try:
                self.setTitle(self.title_text)
            except Exception:
                pass
            for i in range(6):
                w = self["p%d" % i]
                if i >= len(self.picons):
                    w.hide()
                    continue
                pix, scaled = scaledPixmap(self.picons[i][1], 220, 132)
                try:
                    if pix and w.instance:
                        if not scaled:
                            try:
                                w.instance.setScale(1)
                            except Exception:
                                pass
                        w.instance.setPixmap(pix)
                except Exception as e:
                    print("MarqozzzCUP preview: %s" % str(e))

def piconStart(session, key, full_name):
    locs = piconLocations()
    if not locs:
        session.open(MessageBox, text="Nie znaleziono miejsca na picony (brak dysku /media/... i folderu picon).",
                     type=MessageBox.TYPE_ERROR)
        return
    choices = []
    for path, exists, count, free in locs:
        if exists:
            label = "%s - %d picon, wolne %s" % (path, count, humanSize(free))
        else:
            label = "%s (nowy folder) - wolne %s" % (path, humanSize(free))
        choices.append((label, path))
    session.openWithCallback(lambda c: piconLocationChosen(session, key, full_name, c),
                             ChoiceBox, title="Gdzie zapisac picony? - %s" % full_name, list=choices)

def piconLocationChosen(session, key, full_name, choice):
    if not choice or not choice[1]:
        return
    target = choice[1]
    # temporary ZIP next to the (real) picon folder: same disk, not the small flash/RAM /tmp
    tmp_zip = os.path.join(os.path.dirname(os.path.realpath(target)), PICON_TMP_ZIP)
    url = "%s/dl?list=%s&%s" % (WORKER, key, statParams())
    runInBackground(session, "Pobieranie picon...\n%s\n\nTo moze potrwac minute." % full_name,
                    lambda job: piconDownload(url, tmp_zip),
                    lambda res, err: piconDownloaded(session, full_name, target, tmp_zip, err))

def piconDownload(url, dest):
    r = urlopen(url, timeout=30)
    total = int(r.headers.get("Content-Length") or 0)
    free = freeBytes(os.path.dirname(dest))
    if total and free < total * 2 + 5 * 1024 * 1024:
        raise Exception("Za malo miejsca: potrzeba ok. %s, wolne %s" % (humanSize(total * 2), humanSize(free)))
    with open(dest, "wb") as f:
        shutil.copyfileobj(r, f, 65536)
    return True

def removeQuiet(path):
    try:
        os.unlink(path)
    except:
        pass

def piconNames(zf):
    # only flat, safe picon file names (no paths -> nothing can land outside the folder)
    return [n for n in zf.namelist() if PICON_NAME.match(n)]

def piconDownloaded(session, full_name, target, tmp_zip, err):
    if err:
        removeQuiet(tmp_zip)
        session.open(MessageBox, text="Blad pobierania picon!\n%s\n%s" % (full_name, str(err)), type=MessageBox.TYPE_ERROR)
        return
    try:
        with zipfile.ZipFile(tmp_zip) as z:
            names = piconNames(z)
    except Exception as e:
        removeQuiet(tmp_zip)
        session.open(MessageBox, text="Uszkodzona paczka picon!\n%s" % str(e), type=MessageBox.TYPE_ERROR)
        return
    existing = [n for n in names if os.path.exists(os.path.join(target, n))]
    if existing:
        session.openWithCallback(lambda yes: piconInstall(session, full_name, target, tmp_zip, bool(yes)),
            MessageBox, text="W folderze %s jest juz %d z %d picon z tej paczki.\n\nNadpisac je?\n(Nie = dograc tylko brakujace: %d)"
            % (target, len(existing), len(names), len(names) - len(existing)), type=MessageBox.TYPE_YESNO)
    else:
        piconInstall(session, full_name, target, tmp_zip, False)

def piconExtract(tmp_zip, target, overwrite):
    added = replaced = skipped = 0
    with zipfile.ZipFile(tmp_zip) as z:
        names = piconNames(z)
        todo = [n for n in names if overwrite or not os.path.exists(os.path.join(target, n))]
        need = sum(z.getinfo(n).file_size for n in todo)
        if not os.path.isdir(target):
            os.makedirs(target)
        if freeBytes(target) < need + 1024 * 1024:
            raise Exception("Za malo miejsca w %s: potrzeba %s, wolne %s" % (target, humanSize(need), humanSize(freeBytes(target))))
        for n in names:
            dst = os.path.join(target, n)
            had = os.path.exists(dst)
            if had and not overwrite:
                skipped += 1
                continue
            tmp = dst + ".part"
            with z.open(n) as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out, 65536)
            os.replace(tmp, dst)
            if had:
                replaced += 1
            else:
                added += 1
    return added, replaced, skipped

def piconInstall(session, full_name, target, tmp_zip, overwrite):
    runInBackground(session, "Instalowanie picon...\n%s" % target,
                    lambda job: piconExtract(tmp_zip, target, overwrite),
                    lambda res, err: piconInstalled(session, full_name, target, tmp_zip, res, err))

def piconInstalled(session, full_name, target, tmp_zip, res, err):
    removeQuiet(tmp_zip)
    if err:
        session.open(MessageBox, text="Blad instalacji picon!\n%s\n%s" % (full_name, str(err)), type=MessageBox.TYPE_ERROR)
        return
    added, replaced, skipped = res
    session.openWithCallback(lambda yes: piconRestart(session, yes), MessageBox,
        text="Picony zainstalowane!\n%s\nFolder: %s\nNowe: %d, nadpisane: %d, pominiete: %d\n\nZrestartowac interfejs teraz, aby je zobaczyc?"
        % (full_name, target, added, replaced, skipped), type=MessageBox.TYPE_YESNO)

def piconRestart(session, confirmed):
    if confirmed:
        session.open(MessageBox, text="Interfejs zostanie zrestartowany za 5 sekund...",
                     type=MessageBox.TYPE_INFO, timeout=5)
        os.system("(sleep 5 && killall -9 enigma2) &")
    else:
        session.open(MessageBox, text="Picony pojawia sie po restarcie interfejsu.", type=MessageBox.TYPE_INFO, timeout=4)

# ── IPTV on port 8088 (experimental) ────────────────────────────────────────────
# About 500 entries of the lists point to http://127.0.0.1:8088/<url>, so something must
# answer there. The plugin installs the light iptv8088.py: Polish TVP channels and plain
# streams, no YouTube etc. A streamlinksrv installed by the user is detected and left alone.

def iptvRun(args, timeout, quiet=False):
    # -> (exit code or None after the time limit, output). The output goes to a file, never
    # to a pipe: a daemon started on the way would keep the pipe open and block us.
    env = dict(os.environ)
    env.pop("LD_PRELOAD", None)     # set by enigma2.sh, only meant for enigma2 itself
    env["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    with tempfile.TemporaryFile() as out:
        dst = subprocess.DEVNULL if quiet else out
        try:
            p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=dst, stderr=dst,
                                 env=env, cwd="/", start_new_session=True)
        except OSError as e:
            return 127, str(e)
        try:
            rc = p.wait(timeout)
        except subprocess.TimeoutExpired:
            rc = None
            p.kill()
            p.wait()
        out.seek(0)
        text = out.read().decode("utf-8", "replace").strip()
    print("MarqozzzCUP iptv: %s -> %s" % (" ".join(args), rc))
    return rc, text

def iptvReason(rc, text):
    if rc is None:
        return "przekroczony limit czasu"
    if "No space left" in text:
        return "zabraklo miejsca w pamieci dekodera"
    return (text.splitlines() or ["kod %s" % rc])[-1][:160]

def iptvRunning(name):
    # is there a process started from a script called <name>?
    for p in os.listdir("/proc"):
        if p.isdigit() and int(p) != os.getpid():
            try:
                with open("/proc/%s/cmdline" % p, "rb") as f:
                    args = f.read().decode("utf-8", "replace").split("\0")
            except (IOError, OSError):
                continue
            if any("/" in a and os.path.basename(a) == name for a in args[:5]):
                return True
    return False

def iptvPortOpen():
    s = socket.socket()
    s.settimeout(1)
    try:
        return s.connect_ex(("127.0.0.1", IPTV_PORT)) == 0
    finally:
        s.close()

def iptvWaitPort(seconds):
    end = time.time() + seconds
    while not iptvPortOpen():
        if time.time() > end:
            return False
        time.sleep(0.3)
    return True

def iptvVersion(path):
    try:
        with open(path, encoding="utf-8") as f:
            m = re.search(r'^VERSION = "([\d.]+)"', f.read(), re.M)
        return m.group(1) if m else "0"
    except (IOError, OSError):
        return None

def iptvState():
    # -> (kind: ""/"light"/"full", running, text)
    if os.path.exists(IPTV_SRV):
        kind, name, script = "full", "streamlinksrv", "streamlinksrv"
    elif os.path.exists(IPTV_BIN):
        kind, name, script = "light", "zainstalowana v%s" % iptvVersion(IPTV_BIN), "iptv8088.py"
    else:
        return "", False, "brak"
    running = iptvRunning(script) and iptvPortOpen()
    return kind, running, "%s, %s" % (name, "dziala" if running else "NIE dziala")

def iptvMenu(session):
    if _iptv_busy:
        session.open(MessageBox, text="Trwa jeszcze: %s\nPoczekaj na zakonczenie." % _iptv_busy[0],
                     type=MessageBox.TYPE_INFO, timeout=5)
        return
    session.openWithCallback(lambda c: iptvChosen(session, c), ChoiceBox, title=IPTV_TITLE, list=[
        ("Stan: %s; wolne %s" % (iptvState()[2], humanSize(freeBytes("/"))), "INFO"),
        ("Zainstaluj", "INSTALL"),
        ("Sprawdz dzialanie", "TEST"),
        ("Odinstaluj", "REMOVE")])

def iptvShow(session, text, error=False):
    session.openWithCallback(lambda *a: iptvMenu(session), MessageBox, text=text,
                             type=MessageBox.TYPE_ERROR if error else MessageBox.TYPE_INFO)

def iptvJob(session, name, work):
    # one operation at a time, also when the progress window was closed with OK
    if _iptv_busy:
        iptvMenu(session)
        return
    _iptv_busy.append(name)

    def finished(res, err):
        del _iptv_busy[:]
        iptvShow(session, "Nie udalo sie: %s\n\n%s" % (name, err) if err else res, bool(err))
    runInBackground(session, "%s\n%s..." % (IPTV_TITLE, name), lambda job: work(), finished)

def iptvChosen(session, choice):
    what = choice and choice[1]
    if not what:
        return
    kind, running, state = iptvState()
    if what == "INFO":
        iptvShow(session, "Czesc kanalow z listy (np. TVP VOD) potrzebuje programu, ktory dziala w dekoderze "
                 "na porcie %d. Bez niego jest czarny ekran.\n\n%s\n\nTeraz: %s." % (IPTV_PORT, IPTV_SCOPE, state))
    elif what == "TEST" and kind:
        iptvJob(session, "sprawdzanie dzialania", iptvTest)
    elif what != "INSTALL" and not kind:
        iptvShow(session, "Obsluga kanalow IPTV nie jest zainstalowana.")
    elif kind == "full":
        iptvShow(session, "W dekoderze jest juz pakiet streamlinksrv, ktory obsluguje te kanaly.\nWtyczka go nie zmienia ani nie usuwa.")
    elif what == "REMOVE":
        session.openWithCallback(lambda yes: yes and iptvJob(session, "odinstalowanie", iptvRemove),
            MessageBox, text="Odinstalowac obsluge kanalow IPTV?\n\nTe kanaly z listy przestana dzialac.", type=MessageBox.TYPE_YESNO)
    elif not kind and iptvPortOpen():
        iptvShow(session, "Port %d zajmuje inny program, wiec obsluga kanalow IPTV nie moze sie uruchomic." % IPTV_PORT, True)
    else:
        session.openWithCallback(lambda yes: yes and iptvJob(session, "instalowanie", iptvInstall),
            MessageBox, text="%s obsluge kanalow IPTV (12 KB)?\n\n%s\n\nTa funkcja jest jeszcze W TRAKCIE TESTOW."
            % ("Zainstalowac ponownie" if kind else "Zainstalowac", IPTV_SCOPE), type=MessageBox.TYPE_YESNO)

def iptvInstall():
    if not os.path.exists(IPTV_SRC):
        raise Exception("Brak pliku iptv8088.py we wtyczce. Zainstaluj wtyczke ponownie.")
    if freeBytes("/") < 512 * 1024:
        raise Exception("Brak miejsca w pamieci dekodera.")
    rc, text = iptvRun(["python3", IPTV_SRC, "install"], 60)
    if rc != 0:
        raise Exception(iptvReason(rc, text))
    if not iptvWaitPort(10):
        raise Exception("Program sie nie uruchomil.")
    return "Obsluga kanalow IPTV zainstalowana i uruchomiona.\nWybierz \"Sprawdz dzialanie\", aby ja przetestowac."

def iptvRemove():
    rc, text = iptvRun(["python3", IPTV_SRC if os.path.exists(IPTV_SRC) else IPTV_BIN, "uninstall"], 60)
    if rc != 0 or os.path.exists(IPTV_BIN):
        raise Exception(iptvReason(rc, text))
    return "Obsluga kanalow IPTV odinstalowana."

def iptvUpdate():
    # after a plugin update: replace an installed older iptv8088.py; its settings file is kept
    old, new = iptvVersion(IPTV_BIN), iptvVersion(IPTV_SRC)
    if not old or not new or versionTuple(new) <= versionTuple(old) or os.path.exists(IPTV_SRV):
        return
    with open(IPTV_BIN, "rb") as f:
        backup = f.read()
    try:
        iptvInstall()
        print("MarqozzzCUP iptv: %s -> %s" % (old, new))
    except Exception as e:
        print("MarqozzzCUP iptv: aktualizacja nieudana: %s" % str(e))
        with open(IPTV_BIN, "wb") as f:
            f.write(backup)
        iptvRun(["python3", IPTV_BIN, "start"], 30, quiet=True)

def iptvSessionStart(*args, **kwargs):
    # runs once after every start of Enigma2, so also right after a plugin update
    def work():
        if _iptv_busy:
            return
        _iptv_busy.append("aktualizacja obslugi IPTV")
        try:
            iptvUpdate()
        except Exception as e:
            print("MarqozzzCUP iptv: %s" % str(e))
        finally:
            del _iptv_busy[:]
    try:
        if os.path.exists(IPTV_BIN):
            t = threading.Thread(target=work)
            t.daemon = True
            t.start()
    except Exception:
        pass

def iptvOnline():
    try:
        urlopen("https://vod.tvp.pl/", timeout=8).close()
        return True
    except Exception as e:
        return hasattr(e, "code")   # an HTTP error is an answer too

def iptvTest():
    kind, running, state = iptvState()
    note = ""
    if not running and kind == "light":
        iptvRun(["python3", IPTV_BIN, "start"], 30, quiet=True)
        iptvWaitPort(10)
        running = iptvState()[1]
        note = "Program nie dzialal, zostal teraz uruchomiony.\n"
    if not running:
        raise Exception("Program nie dziala.")
    began, data = time.time(), b""
    try:
        r = urlopen("http://127.0.0.1:%d/%s" % (IPTV_PORT, IPTV_TEST_URL), timeout=IPTV_TEST_LIMIT)
        try:
            while len(data) < 2048 and time.time() - began < IPTV_TEST_LIMIT:
                chunk = r.read(2048 - len(data))
                if not chunk:
                    break
                data += chunk
        finally:
            r.close()
    except Exception as e:
        if getattr(e, "code", None) == 403:
            why = "TVP nie udostepnia transmisji w tym kraju"
        elif not iptvOnline():
            why = "brak polaczenia z internetem"
        else:
            why = str(e)
        raise Exception("%sKanal testowy TVP Klan nie odpowiada: %s." % (note, why))
    # 0x47 = MPEG-TS, #EXTM3U = playlist; streamlinksrv may also send MP4 ("ftyp")
    if data[:1] == b"\x47" or data[:7] == b"#EXTM3U":
        return "%sOK: kanal testowy TVP Klan nadaje (%.0f s)." % (note, time.time() - began)
    if data[4:8] == b"ftyp":
        return "Program odpowiada, ale podaje obraz jako MP4.\nSprawdz na kanale TVP z listy, czy widac obraz."
    raise Exception("%sProgram nie podal obrazu kanalu testowego." % note)

# Long jobs (30 MB download, unpacking ~2000 files) run in a thread so the GUI does
# not freeze; an eTimer in the GUI thread waits for the result. The progress box is
# closed only if it is still the top dialog (the user may have closed it with OK),
# and the result is shown one tick later, after Enigma2 has finished closing it.
_bg_jobs = []

def runInBackground(session, text, work, done):
    from enigma import eTimer
    job = {"done": False, "result": None, "error": None, "dlg_open": True, "closing": False}

    def dlgClosed(*args):
        job["dlg_open"] = False

    dlg = session.openWithCallback(dlgClosed, MessageBox, text=text, type=MessageBox.TYPE_INFO)

    def target():
        try:
            job["result"] = work(job)
        except Exception as e:
            job["error"] = e
        job["done"] = True

    th = threading.Thread(target=target)
    th.daemon = True
    th.start()

    timer = eTimer()
    holder = [timer]

    def poll():
        if not job["done"]:
            return
        if job["dlg_open"] and not job["closing"]:
            job["closing"] = True
            try:
                if session.current_dialog is dlg:
                    dlg.close()
            except:
                pass
            return
        timer.stop()
        if holder in _bg_jobs:
            _bg_jobs.remove(holder)
        done(job["result"], job["error"])

    try:
        timer.callback.append(poll)
    except AttributeError:
        holder.append(timer.timeout.connect(poll))
    _bg_jobs.append(holder)
    timer.start(400, False)
