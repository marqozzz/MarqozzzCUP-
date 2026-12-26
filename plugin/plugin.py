from Plugins.Plugin import PluginDescriptor
from Screens.Screen import Screen
from Screens.ChoiceBox import ChoiceBox
from Screens.MessageBox import MessageBox
from urllib.request import Request, urlopen
import io
import json
import os
import shutil
import socket
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
import re

from . import listy
from . import report
from .report import log

CURRENT_VERSION = "2.0"

# Cloudflare blocks the default Python-urllib User-Agent (HTTP 403, error 1010). Sent only with
# our own requests - a global opener would change the User-Agent of every other plugin too.
USER_AGENT = "Mozilla/5.0 (Linux; Enigma2) MarqozzzCUP"

WORKER = "https://marqozzzcup-dl.marqozzz.workers.dev"
ID_FILE = "/etc/enigma2/marqozzzcup.id"
REPO_RAW = "https://raw.githubusercontent.com/marqozzz/MarqozzzCUP-/main/"
PLUGIN_DIR = "/usr/lib/enigma2/python/Plugins/Extensions/MarqozzzCUP/"
PLUGIN_FILE = re.compile(r"^[A-Za-z0-9_]+\.(?:py|png|txt)$")
BACKUP_TITLE = "Kopie listy (przywracanie)"
_list_busy = []                 # name of the running operation on the channel list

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
IPTV_FULL_MIN_MB = 70           # free space needed to offer the full version
IPTV_INSTALL_LIMIT = 900        # seconds; an interrupted opkg needs a cleanup, so be generous
IPTV_PKG = "streamlinksrv"
IPTV_SRV = "/usr/sbin/streamlinksrv"
IPTV_INIT = "/etc/init.d/streamlinksrv"
IPTV_OFFLINE = "/usr/share/offline.mp4"     # shown by streamlinksrv instead of an error
IPTV_LIGHT_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "iptv8088.py")
IPTV_LIGHT_BIN = "/usr/bin/iptv8088.py"
IPTV_LIGHT_CONF = "/etc/iptv8088.conf"
IPTV_MARKER = "/etc/marqozzzcup-iptv.json"
IPTV_TEST_URL = "https://vod.tvp.pl/live,1/tvp-klan,2543049"
IPTV_TEST_LIMIT = 30
OPKG_INFO = "/var/lib/opkg/info"
_iptv_busy = []                 # name of the running operation

# Log and problem reports: nothing is sent without the user's consent, see report.py
REPORT_TITLE = "Zglos problem (log wtyczki)"

# what sendPing() and the address of a download tell the server (statParams)
STATS_INFO = ("Statystyka: przy otwarciu wtyczki i pobieraniu na serwer autora trafia losowy numer dekodera, "
              "wersja wtyczki, kraj i nazwa pobieranej listy lub picon. Numer nie pochodzi z adresu MAC ani z numeru seryjnego.")

try:
    from Components.ActionMap import ActionMap
    from Components.Label import Label
    from Components.Pixmap import Pixmap
    from Components.ScrollLabel import ScrollLabel
    PREVIEW_OK = True
except Exception:
    PREVIEW_OK = False

def httpOpen(url, timeout=15):
    return urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout)

def download(url, limit=180, max_size=64 * 1024 * 1024):
    # whole file in memory: nothing is left in /tmp and nothing old can get mixed in
    end, parts, got = time.time() + limit, [], 0
    try:
        r = httpOpen(url, 20)
        try:
            total = int(r.headers.get("Content-Length") or 0)
            while True:
                chunk = r.read1(65536)     # what has come so far, so that the limit works on a slow line
                if not chunk:
                    break
                parts.append(chunk)
                got += len(chunk)
                if got > max_size:
                    raise Exception("plik jest za duzy")
                if time.time() > end:
                    raise Exception("trwa zbyt dlugo")
        finally:
            r.close()
        if total and got != total:
            raise Exception("polaczenie przerwane")
    except Exception as e:
        raise Exception("Nie udalo sie pobrac pliku: %s." % e)
    return b"".join(parts)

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
        httpOpen("%s/ping?%s" % (WORKER, statParams()), 5).read()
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
        return httpOpen(REPO_RAW + "plugin/version.txt", 8).read().decode().strip()
    except Exception as e:
        log("Nie odczytano numeru najnowszej wersji: %s" % e)
        return "0.0"

def getDates():
    try:
        dates_raw = httpOpen(REPO_RAW + "lists/daty.txt", 8).read().decode()
        dates = {}
        for line in dates_raw.split('\n'):
            if '=' in line:
                name, date = line.split('=', 1)
                dates[name.strip()] = date.strip()
        return dates
    except Exception as e:
        log("Nie odczytano dat list: %s" % e)
        return {}

def readPluginZip(data, version):
    # -> {file name: content}; raises unless it is a complete plugin in the expected version
    files = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for i in z.infolist():
            if PLUGIN_FILE.match(i.filename):
                files[i.filename] = z.read(i)       # checks the CRC
    for name in ("plugin.py", "__init__.py", "icon.png"):
        if name not in files:
            raise Exception("W paczce brakuje pliku %s." % name)
    for name in files:
        if name.endswith(".py"):
            compile(files[name], name, "exec")
    found = re.search(br'(?m)^CURRENT_VERSION = "([^"]+)"', files["plugin.py"])
    found = found.group(1).decode() if found else "?"
    if found != version:
        raise Exception("Na serwerze jest jeszcze wersja %s. Sprobuj za kilka minut." % found)
    return files

def replacePlugin(files):
    # file by file, plugin.py last; after an error the present version comes back
    old = {}
    for name in files:
        if os.path.exists(PLUGIN_DIR + name):
            old[name] = listy.read(PLUGIN_DIR + name)
    done = []
    try:
        for name in sorted(files, key=lambda n: (n == "plugin.py", n)):
            done.append(name)
            listy.write(PLUGIN_DIR + name, files[name])
        os.chmod(PLUGIN_DIR + "plugin.py", 0o755)
    except Exception as e:
        for name in done:
            if name not in old:
                removeQuiet(PLUGIN_DIR + name)
        for name in done:
            if name in old and listy.read(PLUGIN_DIR + name) != old[name]:
                listy.write(PLUGIN_DIR + name, old[name])
        raise Exception("Blad zapisu (%s). Zostala obecna wersja." % e)
    shutil.rmtree(PLUGIN_DIR + "__pycache__", ignore_errors=True)

def updatePlugin(version):
    replacePlugin(readPluginZip(download(REPO_RAW + "MarqozzzCUP-plugin.zip"), version))
    log("Plugin zaktualizowany z v%s do v%s" % (CURRENT_VERSION, version))
    return True

def fetchInfo():
    # version and dates at the same time, so that a slow connection does not add up
    out = {}
    t = threading.Thread(target=lambda: out.update(dates=getDates()))
    t.daemon = True
    t.start()
    version = getRemoteVersion()
    t.join(20)
    return version, out.get("dates") or {}

def main(session, **kwargs):
    if _list_busy:
        session.open(MessageBox, text="Trwa jeszcze: %s\nPoczekaj na zakonczenie." % _list_busy[0],
                     type=MessageBox.TYPE_INFO, timeout=5)
        return
    if listy.pending() is not None:
        listInterrupted(session)
        return
    sendPing()
    runInBackground(session, "Sprawdzanie aktualizacji...", lambda job: fetchInfo(),
                    lambda res, err: showMenu(session, *(res or ("0.0", {}))), 100)

def showMenu(session, remote_version, dates):
    log("Otwarto plugin v%s (na serwerze v%s)" % (CURRENT_VERSION, remote_version))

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

    lists_display = []

    if versionTuple(remote_version) > versionTuple(CURRENT_VERSION):
        lists_display.append(("Nowa wersja %s dostepna. Aktualizowac z %s?" % (remote_version, CURRENT_VERSION), "UPDATE:" + remote_version, None))
    elif remote_version == "0.0":
        lists_display.append(("Plugin v%s - nie udalo sie sprawdzic aktualizacji" % CURRENT_VERSION, "OFFLINE", None))
    else:
        lists_display.append(("Plugin aktualny v%s" % CURRENT_VERSION, "CURRENT", None))
    
    interrupted = iptvMarker().get("state") == "installing" and not _iptv_busy
    lists_display.append((IPTV_TITLE + (" - instalacja przerwana" if interrupted else ""), "IPTV"))
    lists_display.append((REPORT_TITLE, "REPORT"))
    if listy.backups():
        lists_display.append((BACKUP_TITLE, "BACKUP"))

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
        if choice[1].startswith("UPDATE:"):
            version = choice[1][7:]
            session.openWithCallback(lambda confirmed: updateConfirm(session, confirmed, version), 
                                   MessageBox, text="Zaktualizowac plugin do v%s?" % version, 
                                   type=MessageBox.TYPE_YESNO)
        elif choice[1] == "CURRENT":
            session.open(MessageBox, text="Masz najnowsza wersje pluginu v%s!\n\n%s" % (CURRENT_VERSION, STATS_INFO), type=MessageBox.TYPE_INFO, timeout=15)
        elif choice[1] == "OFFLINE":
            session.open(MessageBox, text="Nie udalo sie polaczyc z serwerem GitHub.\nSprawdz internet oraz date i godzine w dekoderze.",
                         type=MessageBox.TYPE_INFO, timeout=8)
        elif choice[1] == "BACKUP":
            backupMenu(session)
        elif choice[1].startswith("PICONS:"):
            piconPreviewStart(session, choice[1][7:], choice[0])
        elif choice[1] == "IPTV":
            iptvMenu(session)
        elif choice[1] == "REPORT":
            reportMenu(session)
        else:
            url = choice[1]
            full_name = choice[0]
            session.openWithCallback(lambda confirmed: confirmCallback(session, confirmed, url, full_name), 
                                   MessageBox, text="Zainstalowac liste?\n\n%s" % full_name, 
                                   type=MessageBox.TYPE_YESNO)

def updateConfirm(session, confirmed, version):
    if confirmed:
        runInBackground(session, "Aktualizowanie wtyczki do v%s..." % version, lambda job: updatePlugin(version),
                        lambda res, err: updateDone(session, err))

def updateDone(session, err):
    if err:
        session.open(MessageBox, text="Blad aktualizacji pluginu!\n%s" % err, type=MessageBox.TYPE_ERROR)
        return
    session.open(MessageBox, text="Plugin zaktualizowany!\nInterfejs zostanie zrestartowany za 5 sekund...",
                 type=MessageBox.TYPE_INFO, timeout=5)
    os.system("(sleep 5 && killall -9 enigma2) &")

def confirmCallback(session, confirmed, url, full_name):
    if confirmed:
        installList(session, url, full_name)

# ── Channel lists (files: listy.py) ─────────────────────────────────────────────

def listJob(session, name, work, done):
    # one operation on the list at a time, also when the progress window was closed with OK
    if _list_busy:
        return
    _list_busy.append(name)

    def finished(res, err):
        del _list_busy[:]
        done(res, err)
    runInBackground(session, name + "...", lambda job: work(), finished)

def installList(session, url, full_name):
    # Downloads are counted by the Cloudflare Worker behind `url` (/dl?list=KEY).
    log("Instalacja listy: %s, pakiet %s" % (full_name, url.split("list=")[-1]))

    def fetch():
        # left by versions up to 1.9.2
        removeQuiet("/tmp/list.zip")
        shutil.rmtree("/tmp/list_unpack", ignore_errors=True)
        files, other = listy.readPackage(download(url + "&" + statParams()))
        if other:
            log("Pominiete pliki z paczki: %s" % ", ".join(other[:10]))
        return files, listy.ownFavourites(files)

    def fetched(res, err):
        if err:
            listFailed(session, full_name, err)
            return
        files, own = res
        if not own:
            writeList(session, files, full_name, ())
            return
        names = ["- %s (%s, kanalow: %d)" % (title or name, "radio" if name.endswith(".radio") else "TV", count) for name, title, count in own]
        session.openWithCallback(lambda keep: writeList(session, files, full_name, [o[0] for o in own] if keep else ()),
            MessageBox, text="Ulubione na dekoderze sa inne niz w nowej liscie:\n%s\n\nZostawic obecne?\n(Nie = wgrac Ulubione z nowej listy)" % "\n".join(names),
            type=MessageBox.TYPE_YESNO)
    listJob(session, "Pobieranie listy", fetch, fetched)

def listFailed(session, full_name, err):
    session.open(MessageBox, text="Blad instalacji!\n%s\n%s" % (full_name, err), type=MessageBox.TYPE_ERROR)

def writeList(session, files, full_name, keep):
    if keep:
        log("Zostaja obecne Ulubione: %s" % ", ".join(keep))
    listJob(session, "Zapisywanie listy", lambda: listy.install(files, full_name, keep),
            lambda count, err: listFailed(session, full_name, err) if err else listInstalled(session, full_name, count))

def listInstalled(session, full_name, files_copied):
    left = bouquetLeftovers()
    log("Lista wgrana, plikow: %d, bukietow spoza listy: %d, kopii: %d" % (files_copied, len(left), len(listy.backups())))
    if not left:
        askRestart(session, full_name, files_copied)
        return
    names = ["- " + name for _, name in left[:8]]
    if len(left) > 8:
        names.append("i %d innych" % (len(left) - 8))
    session.openWithCallback(lambda hide: leftoversCallback(session, hide, left, full_name, files_copied),
                             MessageBox, text="Lista wgrana. Na dekoderze sa jeszcze bukiety, ktorych w niej nie ma (%d):\n%s\n\nUkryc je? Jesli nie, zostana na liscie bukietow.\nUkryte przywrocisz w menu listy bukietow." % (len(left), "\n".join(names)),
                             type=MessageBox.TYPE_YESNO)

def listInterrupted(session):
    path = listy.pending()
    if not path:
        listy.forgetPending()
        session.openWithCallback(lambda *a: main(session), MessageBox, type=MessageBox.TYPE_INFO,
                                 text="Poprzednia instalacja listy zostala przerwana i nie ma jej kopii.\nWgraj liste jeszcze raz.")
        return

    def answer(yes):
        if yes:
            restoreStart(session, path, False)
        else:
            listy.forgetPending()
            main(session)
    session.openWithCallback(answer, MessageBox, type=MessageBox.TYPE_YESNO,
        text="Poprzednia instalacja listy zostala przerwana i lista moze byc niekompletna.\n\nPrzywrocic liste sprzed instalacji?")

def backupMenu(session):
    found = listy.backups()
    choices = [("%s - %s" % (b["time"], b["label"]), b["path"]) for b in reversed(found)]
    if len(choices) > 1:
        choices[-1] = (choices[-1][0] + " (najstarsza)", choices[-1][1])
    session.openWithCallback(lambda c: backupChosen(session, c), ChoiceBox, title=BACKUP_TITLE, list=choices)

def backupChosen(session, choice):
    if choice and choice[1]:
        session.openWithCallback(lambda yes: restoreStart(session, choice[1], True, choice[0]) if yes else backupMenu(session), MessageBox,
            text="Przywrocic liste z tej kopii?\n\n%s\n\nObecna lista zostanie najpierw zapisana jako kolejna kopia." % choice[0],
            type=MessageBox.TYPE_YESNO)

def restoreStart(session, path, save, name="Lista sprzed przerwanej instalacji"):
    def done(count, err):
        if err:
            session.open(MessageBox, text="Nie udalo sie przywrocic listy.\n%s" % err, type=MessageBox.TYPE_ERROR)
            return
        log("Przywrocono kopie listy %s, plikow: %d" % (os.path.basename(path), count))
        askRestart(session, name, count, 0, "Lista przywrocona z kopii!")
    listJob(session, "Przywracanie listy", lambda: listy.restore(path, save), done)

def askRestart(session, full_name, files_copied, hidden=0, title="Lista zainstalowana!"):
    info = "\nUkryte bukiety: %d" % hidden if hidden else ""
    session.openWithCallback(lambda confirmed: restartCallback(session, confirmed),
                             MessageBox, text="%s\n%s\nPlikow: %d%s\n\nZrestartowac Enigme2 teraz?" % (title, full_name, files_copied, info),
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
        log("Blad sprawdzania bukietow: %s" % e, True)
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
                log("Nie ukryto bukietu %s: %s" % (name, e))
    log("Ukryte bukiety: %d z %d" % (hidden, len(left)))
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
        log("Blad wczytywania listy bez restartu: %s" % e, True)
        return False

def restartCallback(session, confirmed):
    log("Restart po liscie: %s" % ("tak" if confirmed else "nie"))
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
    r = httpOpen(PICON_PREVIEW_URL, 15)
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
        log("Podglad picon: %s" % e)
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
                    log("Podglad picon: %s" % e)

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
    log("Picony %s -> %s (jest %d, wolne %s)" % (key, target, countPicons(target), humanSize(freeBytes(os.path.dirname(target)))))
    # temporary ZIP next to the (real) picon folder: same disk, not the small flash/RAM /tmp
    tmp_zip = os.path.join(os.path.dirname(os.path.realpath(target)), PICON_TMP_ZIP)
    url = "%s/dl?list=%s&%s" % (WORKER, key, statParams())
    runInBackground(session, "Pobieranie picon...\n%s\n\nTo moze potrwac minute." % full_name,
                    lambda job: piconDownload(url, tmp_zip),
                    lambda res, err: piconDownloaded(session, full_name, target, tmp_zip, err))

def piconDownload(url, dest):
    r = httpOpen(url, 30)
    total = int(r.headers.get("Content-Length") or 0)
    free = freeBytes(os.path.dirname(dest))
    if total and free < total * 2 + 5 * 1024 * 1024:
        raise Exception("Za malo miejsca: potrzeba ok. %s, wolne %s" % (humanSize(total * 2), humanSize(free)))
    with open(dest, "wb") as f:
        shutil.copyfileobj(r, f, 65536)
    log("Pobrano paczke picon: %d B" % os.path.getsize(dest))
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
        log("Uszkodzona paczka picon: %s" % e)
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
    log("Picony zainstalowane w %s: nowe %d, nadpisane %d, pominiete %d" % (target, added, replaced, skipped))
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
# About 500 entries of the lists point to http://127.0.0.1:8088/<url>. Something must
# answer there: the full "streamlinksrv" package from the image feed, or the light
# iptv8088.py shipped with this plugin.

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
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(p.pid, sig)
                    p.wait(5)
                    break
                except (OSError, subprocess.TimeoutExpired):
                    pass
        out.seek(0)
        text = out.read().decode("utf-8", "replace").strip()
    log("IPTV: %s -> %s%s" % (" ".join(args)[:200], rc, "" if rc == 0 or quiet else "\n" + text[-600:]))
    return rc, text

def iptvReason(rc, text):
    if rc is None:
        return "przekroczony limit czasu"
    if re.search(r"no space left|only have \d+", text, re.I):
        return "zabraklo miejsca w pamieci dekodera"
    lines = [l.strip(" *") for l in text.splitlines() if l.strip(" *")]
    errors = [l for l in lines if re.search(r"error|fail|couldn't|cannot|no space|only have|blad|zajmuje", l, re.I)]
    return ((errors or lines or ["kod %s" % rc])[-1])[:160]

def iptvProcesses():
    # -> [(pid, [arguments])]
    out = []
    for p in os.listdir("/proc"):
        if p.isdigit() and int(p) != os.getpid():
            try:
                with open("/proc/%s/cmdline" % p, "rb") as f:
                    out.append((int(p), f.read().decode("utf-8", "replace").split("\0")))
            except (IOError, OSError):
                pass
    return out

def iptvPids(name):
    # processes started from a script called <name>
    return [pid for pid, args in iptvProcesses()
            if any("/" in a and os.path.basename(a) == name for a in args[:5])]

def iptvOpkgBusy():
    return any(os.path.basename(a) in ("opkg", "opkg-cl") for pid, args in iptvProcesses() for a in args[:3])

def iptvPortOpen():
    s = socket.socket()
    s.settimeout(1)
    try:
        return s.connect_ex(("127.0.0.1", IPTV_PORT)) == 0
    finally:
        s.close()

def iptvWait(condition, seconds):
    end = time.time() + seconds
    while not condition():
        if time.time() > end:
            return False
        time.sleep(0.3)
    return True

def iptvLightVersion(path):
    try:
        with open(path, encoding="utf-8") as f:
            m = re.search(r'^VERSION = "([\d.]+)"', f.read(), re.M)
        return m.group(1) if m else "0"
    except (IOError, OSError):
        return None

def iptvMarker():
    # what the plugin installed itself: {"state": "installing"/"installed", "streamlink": bool, ...}
    try:
        with open(IPTV_MARKER) as f:
            m = json.load(f)
        return m if isinstance(m, dict) else {}
    except (IOError, OSError, ValueError):
        return {}

def iptvSetMarker(data):
    if data is None:
        removeQuiet(IPTV_MARKER)
        return
    tmp = IPTV_MARKER + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, IPTV_MARKER)

def iptvState():
    # -> (kind: ""/"light"/"full", running, text)
    if os.path.exists(IPTV_SRV):
        kind, name, script = "full", "pelna", "streamlinksrv"
    elif os.path.exists(IPTV_LIGHT_BIN):
        kind, name, script = "light", "lekka v%s" % iptvLightVersion(IPTV_LIGHT_BIN), "iptv8088.py"
    else:
        return "", False, "brak"
    running = bool(iptvPids(script)) and iptvPortOpen()
    return kind, running, "%s, %s" % (name, "dziala" if running else "NIE dziala")

def iptvMenu(session):
    if _iptv_busy:
        session.open(MessageBox, text="Trwa jeszcze: %s\nPoczekaj na zakonczenie." % _iptv_busy[0],
                     type=MessageBox.TYPE_INFO, timeout=5)
        return
    if iptvMarker().get("state") == "installing":
        if iptvOpkgBusy():
            session.open(MessageBox, text="Instalacja pakietu trwa w tle. Zajrzyj tu za kilka minut.",
                         type=MessageBox.TYPE_INFO, timeout=8)
            return
        session.openWithCallback(lambda yes: yes and iptvJob(session, "porzadkowanie po przerwanej instalacji", iptvRecover),
            MessageBox, text="Poprzednia instalacja pelnej wersji zostala przerwana.\n\nUporzadkowac to teraz?",
            type=MessageBox.TYPE_YESNO)
        return
    session.openWithCallback(lambda c: iptvChosen(session, c), ChoiceBox, title=IPTV_TITLE, list=[
        ("Stan: %s; wolne %s" % (iptvState()[2], humanSize(freeBytes("/"))), "INFO"),
        ("Zainstaluj", "INSTALL"),
        ("Sprawdz dzialanie", "TEST"),
        ("Odinstaluj", "REMOVE")])

def iptvShow(session, text, error=False):
    session.openWithCallback(lambda *a: iptvMenu(session), MessageBox, text=text,
                             type=MessageBox.TYPE_ERROR if error else MessageBox.TYPE_INFO)

def iptvJob(session, name, work, done=None):
    # one operation at a time, also when the progress window was closed with OK
    if _iptv_busy:
        iptvMenu(session)
        return
    _iptv_busy.append(name)

    def finished(res, err):
        del _iptv_busy[:]
        if err:
            iptvShow(session, "Nie udalo sie: %s\n\n%s" % (name, err), True)
        elif done:
            done(res)
        else:
            iptvShow(session, res)
    runInBackground(session, "%s: %s...\n\nTo moze potrwac kilka minut.\nNie wylaczaj dekodera." % (IPTV_TITLE, name),
                    lambda job: work(), finished)

def iptvChosen(session, choice):
    what = choice and choice[1]
    if not what:
        return
    kind, running, state = iptvState()
    if what == "INFO":
        iptvShow(session, "Czesc kanalow z listy (TVP VOD, YouTube itp.) wymaga programu, ktory dziala w dekoderze "
                 "na porcie %d. Bez niego jest czarny ekran.\n\n"
                 "Lekka: 12 KB, TVP VOD i zwykle strumienie, bez YouTube, Toya GO, VK i Catcast.\n"
                 "Pelna: streamlink (pakiet streamlinksrv), ok. 30-50 MB, takze YouTube. Wtyczka sama pobierze go z serwera Twojego systemu.\n\n"
                 "Teraz: %s." % (IPTV_PORT, state))
    elif what == "INSTALL":
        iptvInstallAsk(session, kind)
    elif not kind:
        iptvShow(session, "Obsluga kanalow IPTV nie jest zainstalowana.")
    elif what == "TEST":
        iptvJob(session, "sprawdzanie dzialania", iptvTest)
    elif kind == "light":
        session.openWithCallback(lambda yes: yes and iptvJob(session, "usuwanie wersji lekkiej", iptvRemoveLight),
            MessageBox, text="Odinstalowac wersje lekka?\n\nKanaly IPTV z listy przestana dzialac.", type=MessageBox.TYPE_YESNO)
    elif iptvMarker().get("state") != "installed":
        iptvShow(session, "Pakiet streamlinksrv nie zostal zainstalowany przez te wtyczke, wiec go nie usuwam.")
    else:
        session.openWithCallback(
            lambda yes: yes and iptvJob(session, "usuwanie wersji pelnej", iptvRemoveFull, lambda res: iptvRebootAsk(session, res)),
            MessageBox, text="Odinstalowac wersje pelna (streamlinksrv)?\n\nKanaly IPTV z listy przestana dzialac.",
            type=MessageBox.TYPE_YESNO)

def iptvInstallAsk(session, kind):
    if kind == "full":
        iptvShow(session, "Wersja pelna jest juz zainstalowana.\nAby przejsc na lekka, najpierw odinstaluj pelna.")
        return
    if not kind and iptvPortOpen():
        iptvShow(session, "Port %d zajmuje inny program, wiec obsluga kanalow IPTV nie moze sie uruchomic." % IPTV_PORT, True)
        return
    free = freeBytes("/")
    if free < IPTV_FULL_MIN_MB * 1024 * 1024:
        iptvLightAsk(session, kind, "Na wersje pelna jest za malo miejsca: wolne %s, potrzeba %d MB."
                     % (humanSize(free), IPTV_FULL_MIN_MB))
        return
    iptvJob(session, "sprawdzanie pakietu w feedzie", iptvFeedCheck, lambda why: iptvVersionAsk(session, kind, why))

def iptvFeedCheck():
    # -> "" when the package can be installed, otherwise the reason
    if iptvOpkgBusy():
        raise Exception("Trwa inna instalacja pakietow. Sprobuj za chwile.")
    rc, text = iptvRun(["opkg", "update"], 120)
    if rc != 0:
        return "Nie udalo sie sprawdzic pakietow (brak internetu?), wiec wersja pelna jest teraz niedostepna."
    rc, text = iptvRun(["opkg", "list", IPTV_PKG], 60)
    if rc != 0 or not re.search(r"^%s - " % IPTV_PKG, text, re.M):
        return "W feedzie tego systemu nie ma pakietu %s, wiec wersja pelna jest niedostepna." % IPTV_PKG
    return ""

def iptvVersionAsk(session, kind, why):
    if why:
        iptvLightAsk(session, kind, why)
        return
    session.openWithCallback(lambda c: c and (iptvFullAsk(session, kind) if c[1] == "FULL" else iptvLightAsk(session, kind, "")),
        ChoiceBox, title="Ktora wersje zainstalowac?", list=[
            ("Lekka - TVP VOD i zwykle strumienie, 12 KB", "LIGHT"),
            ("Pelna - streamlink, takze YouTube, ok. 30-50 MB", "FULL")])

def iptvFullAsk(session, kind):
    session.openWithCallback(lambda yes: yes and iptvJob(session, "instalowanie wersji pelnej", iptvInstallFull),
        MessageBox, text="Zainstalowac wersje pelna (streamlink)?%s\n\nPobieranie i instalacja odbeda sie automatycznie, zwykle kilka minut.\nTa funkcja jest jeszcze W TRAKCIE TESTOW."
        % ("\nZastapi wersje lekka." if kind == "light" else ""), type=MessageBox.TYPE_YESNO)

def iptvLightAsk(session, kind, why):
    session.openWithCallback(lambda yes: yes and iptvJob(session, "instalowanie wersji lekkiej", iptvInstallLight),
        MessageBox, text="%s%s wersje lekka?\nDziala: TVP VOD i zwykle strumienie.\nNie dziala: YouTube, Toya GO, VK, Catcast.\n\n"
        "Ta funkcja jest jeszcze W TRAKCIE TESTOW." % (why + "\n\n" if why else "", "Zainstalowac ponownie" if kind == "light" else "Zainstalowac"),
        type=MessageBox.TYPE_YESNO)

# -- light version

def iptvInstallLight(conf=None):
    if not os.path.exists(IPTV_LIGHT_SRC):
        raise Exception("Brak pliku iptv8088.py we wtyczce. Zainstaluj wtyczke ponownie.")
    if freeBytes("/") < 512 * 1024:
        raise Exception("Brak miejsca w pamieci dekodera.")
    if conf:
        with open(IPTV_LIGHT_CONF, "w") as f:
            f.write(conf)
    rc, text = iptvRun(["python3", IPTV_LIGHT_SRC, "install"], 60)
    if rc != 0:
        raise Exception(iptvReason(rc, text))
    if not iptvWait(iptvPortOpen, 10):
        raise Exception("Program sie nie uruchomil.")
    return "Wersja lekka zainstalowana i uruchomiona.\nWybierz \"Sprawdz dzialanie\", aby ja przetestowac."

def iptvRemoveLight():
    script = IPTV_LIGHT_SRC if os.path.exists(IPTV_LIGHT_SRC) else IPTV_LIGHT_BIN
    rc, text = iptvRun(["python3", script, "uninstall"], 60)
    if rc != 0 or os.path.exists(IPTV_LIGHT_BIN):
        raise Exception(iptvReason(rc, text))
    return "Wersja lekka odinstalowana."

def iptvUpdateLight():
    # after a plugin update: replace an installed older iptv8088.py; its settings file is kept
    old, new = iptvLightVersion(IPTV_LIGHT_BIN), iptvLightVersion(IPTV_LIGHT_SRC)
    if not old or not new or versionTuple(new) <= versionTuple(old) or os.path.exists(IPTV_SRV):
        return False
    with open(IPTV_LIGHT_BIN, "rb") as f:
        backup = f.read()
    try:
        iptvInstallLight()
        log("IPTV: zaktualizowano %s -> %s" % (old, new))
        return True
    except Exception as e:
        log("IPTV: aktualizacja nieudana: %s" % e)
        with open(IPTV_LIGHT_BIN, "wb") as f:
            f.write(backup)
        iptvRun(["python3", IPTV_LIGHT_BIN, "start"], 30, quiet=True)
        return False

def iptvSessionStart(*args, **kwargs):
    # runs once after every start of Enigma2, so also right after a plugin update
    def work():
        if _iptv_busy or iptvMarker().get("state") == "installing":
            return
        _iptv_busy.append("aktualizacja wersji lekkiej")
        try:
            iptvUpdateLight()
        except Exception as e:
            log("IPTV: %s" % e, True)
        finally:
            del _iptv_busy[:]
    try:
        if os.path.exists(IPTV_LIGHT_BIN):
            t = threading.Thread(target=work)
            t.daemon = True
            t.start()
    except Exception:
        pass

# -- full version

def opkgRegistered():
    rc, text = iptvRun(["opkg", "list-installed"], 60)
    names = set(l.split(" ")[0] for l in text.splitlines() if re.match(r"^\S+ - ", l))
    if rc != 0 or len(names) < 20:
        raise Exception("Nie udalo sie odczytac listy pakietow (opkg).")
    return names

def opkgOnDisk():
    return set(n[:-8] for n in os.listdir(OPKG_INFO) if n.endswith(".control"))

def opkgFiles(name):
    try:
        with open(os.path.join(OPKG_INFO, name + ".list"), encoding="utf-8", errors="surrogateescape") as f:
            return [l.rstrip("\n").split("\t")[0] for l in f if l.startswith("/")]
    except (IOError, OSError):
        return []

def opkgForgetPending(before):
    # A failed "opkg install" leaves "to be installed" entries: every later opkg command would try to
    # install those packages again. Drop the ones which came after <before>.
    path = os.path.join(os.path.dirname(OPKG_INFO), "status")
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
        parts = f.read().split("\n\n")

    def pending(p):
        m = re.match(r"\s*Package: (\S+)", p)
        return bool(m and before and m.group(1) not in before and re.search(r"^Status: .* not-installed$", p, re.M))
    keep = [p for p in parts if not pending(p)]
    if len(keep) != len(parts):
        with open(path + ".mq", "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write("\n\n".join(keep))
            f.flush()
            os.fsync(f.fileno())
        shutil.copymode(path, path + ".mq")
        os.replace(path + ".mq", path)

def opkgRemoveAuto(before):
    # A failed "opkg install" (e.g. full disk) can leave some of the libraries registered. Remove those
    # which came after <before> as dependencies; opkg itself refuses when another package needs them.
    left = None
    while before:
        with open(os.path.join(os.path.dirname(OPKG_INFO), "status"), encoding="utf-8", errors="replace") as f:
            auto = set(re.findall(r"^Package: (\S+)", p, re.M)[0] for p in f.read().split("\n\n")
                       if "\nAuto-Installed: yes" in p and p.startswith("Package: "))
        now = (opkgRegistered() - set(before)) & auto
        if not now or now == left:
            break
        left = now
        iptvRun(["opkg", "remove"] + sorted(left), 180)

def pythonPackages():
    # {site-packages folder: names in it}
    base = "/usr/lib"
    dirs = [os.path.join(base, n, "site-packages") for n in os.listdir(base) if n.startswith("python3")]
    return dict((p, sorted(os.listdir(p))) for p in dirs if os.path.isdir(p))

def opkgRemoveUnregistered(before, site, compare):
    # An interrupted "opkg install" (power cut, time limit) leaves unpacked files which opkg does
    # not know about, so "opkg remove" cannot delete them. Delete the files of packages which
    # appeared after <before> and are not registered, unless another package owns the file too.
    # The package being unpacked at that moment has no file list yet, and with a full disk the lists
    # can be incomplete (<compare>): then also compare the Python libraries with <site>.
    registered = opkgRegistered()
    lost = opkgOnDisk() - set(before or []) - registered
    if not before or not (lost or compare):
        return 0
    owned = set()
    for name in registered:
        owned.update(opkgFiles(name))
    dirs, count, unknown = set(), 0, compare
    for name in lost:
        files = opkgFiles(name)
        unknown = unknown or not files
        for path in files:
            if path in owned:
                continue
            if os.path.isdir(path) and not os.path.islink(path):
                dirs.add(path)
            elif os.path.lexists(path):
                removeQuiet(path)
                count += 1
    for path in sorted(dirs, key=len, reverse=True):
        try:
            os.rmdir(path)      # only empty ones
        except OSError:
            pass
    for folder, names in (pythonPackages().items() if unknown and site else ()):
        for name in set(os.listdir(folder)) - set(site.get(folder, os.listdir(folder))):
            path = os.path.join(folder, name)
            if path in owned or name == "__pycache__":
                continue
            count += 1
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path, ignore_errors=True)
            else:
                removeQuiet(path)
    for f in os.listdir(OPKG_INFO):
        if f.rsplit(".", 1)[0] in lost:
            removeQuiet(os.path.join(OPKG_INFO, f))
    log("IPTV: usuniete pliki po przerwanej instalacji: %d" % count)
    return count

def iptvStartFull():
    if not (iptvPids("streamlinksrv") and iptvPortOpen()):
        iptvRun([IPTV_INIT, "start"], 40, quiet=True)
    return iptvWait(iptvPortOpen, 30) and bool(iptvPids("streamlinksrv"))

def iptvMissingModule():
    # OpenPLi 9.2: the package in the feed needs a Python module which that image does not have
    m = re.search(r"No module named '([^']+)'", iptvRun(["python3", IPTV_SRV], 30)[1])
    return ": pakiet w feedzie tego systemu jest niekompletny (brak modulu %s)" % m.group(1) if m else ""

def iptvStopFull():
    if os.path.exists(IPTV_INIT):
        iptvRun([IPTV_INIT, "stop"], 40, quiet=True)
    for sig in (signal.SIGTERM, signal.SIGKILL):    # when "stop" did not end the process
        for pid in iptvPids("streamlinksrv"):
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        if iptvWait(lambda: not iptvPids("streamlinksrv"), 5):
            break

def iptvRemovePackages(had_streamlink):
    # streamlink and its libraries go too, but only when they came with our installation
    registered = opkgRegistered()
    for name in (IPTV_PKG, "streamlink"):
        if name in registered and (name == IPTV_PKG or not had_streamlink):
            iptvRun(["opkg", "remove", name] if had_streamlink else ["opkg", "--autoremove", "remove", name], 180)
            registered = opkgRegistered()
    iptvRun(["opkg", "clean"], 30)
    return IPTV_PKG not in registered and not os.path.exists(IPTV_SRV)

def iptvInstallFull():
    if iptvOpkgBusy():
        raise Exception("Trwa inna instalacja pakietow. Sprobuj za chwile.")
    registered = opkgRegistered()
    if IPTV_PKG in registered or os.path.exists(IPTV_SRV):
        raise Exception("Pakiet %s jest juz zainstalowany." % IPTV_PKG)
    light = os.path.exists(IPTV_LIGHT_BIN)
    conf = ""
    if light and os.path.exists(IPTV_LIGHT_CONF):
        with open(IPTV_LIGHT_CONF) as f:
            conf = f.read()
    info = {"state": "installing", "streamlink": "streamlink" in registered, "light": light, "conf": conf,
            "before": sorted(opkgOnDisk()), "site": pythonPackages()}
    iptvSetMarker(info)     # first of all: lets iptvRecover() clean up after a power cut
    try:
        if light:
            iptvRemoveLight()
        if iptvPortOpen():
            raise Exception("Port %d zajmuje inny program." % IPTV_PORT)
        rc, text = iptvRun(["opkg", "install", IPTV_PKG], IPTV_INSTALL_LIMIT)
        if rc != 0 or not os.path.exists(IPTV_SRV):
            raise Exception("Instalacja pakietu: %s" % iptvReason(rc, text))
        iptvRun(["opkg", "clean"], 30)
        if not iptvStartFull():
            raise Exception("Program streamlinksrv sie nie uruchomil%s." % iptvMissingModule())
    except Exception as e:
        raise Exception("%s\n\n%s" % (str(e), iptvRollback(info, True)))
    iptvSetMarker({"state": "installed", "streamlink": info["streamlink"]})
    return "Wersja pelna zainstalowana i uruchomiona.\nWybierz \"Sprawdz dzialanie\", aby ja przetestowac."

def iptvRollback(info, compare=False):
    # back to the state from before iptvInstallFull(); the marker stays when this fails
    try:
        iptvStopFull()
        opkgForgetPending(info.get("before"))
        removed = iptvRemovePackages(info.get("streamlink"))
        opkgRemoveAuto(info.get("before"))
        opkgRemoveUnregistered(info.get("before"), info.get("site"), compare)
        if not removed and os.path.exists(IPTV_SRV):
            raise Exception("nie udalo sie usunac pakietu")
        if info.get("light"):
            iptvInstallLight(info.get("conf"))
        iptvSetMarker(None)
    except Exception as e:
        return "Uwaga: przywracanie poprzedniego stanu tez sie nie udalo (%s). Wejdz tu ponownie, aby sprobowac jeszcze raz." % str(e)
    return "Przywrocono wersje lekka." if info.get("light") else "Usunieto to, co zdazylo sie zainstalowac."

def iptvRecover():
    info = iptvMarker()
    if IPTV_PKG in opkgRegistered() and iptvStartFull():
        # the package manager finished its job after the plugin was closed
        iptvRun(["opkg", "clean"], 30)
        iptvSetMarker({"state": "installed", "streamlink": info.get("streamlink")})
        return "Wersja pelna jest zainstalowana i dziala."
    text = iptvRollback(info)
    if iptvMarker():
        raise Exception(text)
    return text

def iptvRemoveFull():
    if iptvOpkgBusy():
        raise Exception("Trwa inna instalacja pakietow. Sprobuj za chwile.")
    iptvStopFull()
    if not iptvRemovePackages(iptvMarker().get("streamlink")):
        iptvStartFull()
        raise Exception("Nie udalo sie usunac pakietu %s." % IPTV_PKG)
    iptvSetMarker(None)
    return "Wersja pelna odinstalowana."

def iptvRebootAsk(session, text):
    def answer(yes):
        if yes:
            from Screens.Standby import TryQuitMainloop
            session.open(TryQuitMainloop, 2)    # 2 = restart of the whole receiver
        else:
            iptvMenu(session)
    session.openWithCallback(answer, MessageBox, text=text + "\n\nZalecany jest restart dekodera. Zrestartowac teraz?",
                             type=MessageBox.TYPE_YESNO)

# -- test

def iptvOnline():
    try:
        httpOpen("https://vod.tvp.pl/", 8).close()
        return True
    except Exception as e:
        return hasattr(e, "code")   # an HTTP error is an answer too

def iptvTest():
    kind, running, state = iptvState()
    note = ""
    if not running:
        if kind == "full":
            iptvStartFull()
        else:
            iptvRun(["python3", IPTV_LIGHT_BIN, "start"], 30, quiet=True)
            iptvWait(iptvPortOpen, 10)
        if not iptvState()[1]:
            raise Exception("Program nie dziala i nie daje sie uruchomic.")
        note = "Program nie dzialal, zostal teraz uruchomiony.\n"
    began, data = time.time(), b""
    try:
        r = httpOpen("http://127.0.0.1:%d/%s" % (IPTV_PORT, IPTV_TEST_URL), IPTV_TEST_LIMIT)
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
    ok, text = iptvJudge(data)
    text = "%s%s\n(wersja %s; TVP Klan, %.0f s)" % (note, text, "pelna" if kind == "full" else "lekka", time.time() - began)
    if not ok:
        raise Exception(text)
    return text

def iptvJudge(data):
    # first bytes of the test channel -> (ok, text)
    if data[:1] == b"\x47":
        return True, "OK: kanal testowy nadaje (MPEG-TS)."
    if data[:7] == b"#EXTM3U":
        return True, "OK: kanal testowy nadaje (playlista HLS)."
    if data[4:8] == b"ftyp":
        try:
            with open(IPTV_OFFLINE, "rb") as f:
                offline = f.read(len(data)) == data
        except (IOError, OSError):
            offline = False
        if offline:
            return False, "Program dziala, ale zamiast kanalu podal plansze bledu."
        return True, "Program odpowiada, ale podaje obraz jako MP4. Odtwarzanie jest niepewne, sprawdz na kanale TVP z listy."
    return False, "Program podal nieznane dane." if data else "Program nie podal zadnych danych."

# ── Log and problem reports ─────────────────────────────────────────────────────
# Order: (crash log? Tak/Nie) -> the whole text on the screen -> "Wyslac?" (default: Nie) -> number.

def reportFacts():
    box, system = report.boxInfo()
    out = ["== MarqozzzCUP v%s ==" % CURRENT_VERSION,
           "Data: %s" % time.strftime("%Y-%m-%d %H:%M"),
           "Dekoder: %s" % box,
           "System: %s, Python %s" % (system, sys.version.split()[0])]
    try:
        from Components.config import config
        out.append("Skorka: %s" % config.skin.primary_skin.value)
    except Exception:
        pass
    out.append("Wolne: / %s, /tmp %s" % (humanSize(freeBytes("/")), humanSize(freeBytes("/tmp"))))
    try:
        st = os.stat(E2_DIR + "lamedb")
        out.append("lamedb: %d B, %s" % (st.st_size, time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))))
    except OSError:
        out.append("lamedb: brak")
    out.append("Bukiety TV: %d" % len(readBouquet("bouquets.tv")[1]))
    out.append("Kopie listy: %d%s" % (len(listy.backups()), ", instalacja przerwana" if listy.pending() is not None else ""))
    for path, exists, count, free in piconLocations():
        out.append("Picony: %s - %s, wolne %s" % (path, "%d plikow" % count if exists else "brak folderu", humanSize(free)))
    try:
        out.append("Obsluga IPTV: %s" % iptvState()[2])
    except Exception as e:
        out.append("Obsluga IPTV: %s" % e)
    return out

def reportMenu(session):
    session.openWithCallback(lambda c: reportChosen(session, c), ChoiceBox, title=REPORT_TITLE, list=[
        ("Wyslij log do autora (najpierw podglad)", "SEND"),
        ("Sprawdz logo wybranego kanalu", "PICON"),
        ("Pokaz log", "SHOW"),
        ("Usun log", "CLEAR")])

def reportShow(session, text, error=False):
    session.openWithCallback(lambda *a: reportMenu(session), MessageBox, text=text,
                             type=MessageBox.TYPE_ERROR if error else MessageBox.TYPE_INFO)

def reportChosen(session, choice):
    what = choice and choice[1]
    if what == "SEND":
        crash = report.lastCrash()
        if crash:
            session.openWithCallback(lambda yes: reportPreview(session, crash[0] if yes else None), MessageBox,
                text="Na dekoderze jest raport awarii Enigmy z %s.\n\nDolaczyc jego fragment z opisem bledu?"
                % time.strftime("%d.%m.%Y %H:%M", time.localtime(crash[1])), type=MessageBox.TYPE_YESNO, default=False)
        else:
            reportPreview(session, None)
    elif what == "PICON":
        try:
            from Screens.ChannelSelection import SimpleChannelSelection
            session.openWithCallback(lambda *a: reportPicon(session, a[0] if a else None),
                                     SimpleChannelSelection, "Wybierz kanal bez logo")
        except Exception as e:
            log("Wybor kanalu: %s" % e, True)
            reportShow(session, "Nie mozna otworzyc listy kanalow.\n%s" % e, True)
    elif what == "SHOW":
        reportText(session, "Log wtyczki", report.readLog() or "Log jest pusty.", False, lambda *a: reportMenu(session))
    elif what == "CLEAR":
        session.openWithCallback(lambda yes: reportClear(session, yes), MessageBox,
                                 text="Usunac log wtyczki z dekodera?", type=MessageBox.TYPE_YESNO, default=False)

def reportClear(session, yes):
    if not yes:
        reportMenu(session)
        return
    try:
        report.clearLog()
        reportShow(session, "Log usuniety.")
    except Exception as e:
        reportShow(session, "Nie udalo sie usunac logu.\n%s" % e, True)

def reportPicon(session, ref):
    if ref is None:
        reportMenu(session)
        return
    try:
        from ServiceReference import ServiceReference
        text = ref.toString() if hasattr(ref, "toString") else str(ref)
        name = ServiceReference(ref).getServiceName()
        res = report.piconText(text, name, [p[0] for p in piconLocations() if p[1]])
    except Exception as e:
        log("Sprawdzanie logo: %s" % e, True)
        reportShow(session, "Nie udalo sie sprawdzic logo.\n%s" % e, True)
        return
    log("Sprawdzanie logo\n" + res)
    reportShow(session, res + "\n\nWynik jest zapisany w logu.")

def reportText(session, title, text, send, done):
    if PREVIEW_OK:
        session.openWithCallback(done, ReportView, title, text, send)
    else:
        session.openWithCallback(done, MessageBox, text=text[-1500:], type=MessageBox.TYPE_INFO)

def reportPreview(session, crash):
    try:
        text = report.build(reportFacts(), crash)
    except Exception as e:
        log("Przygotowanie zgloszenia: %s" % e, True)
        reportShow(session, "Nie udalo sie przygotowac zgloszenia.\n%s" % e, True)
        return
    if not PREVIEW_OK:              # no preview = no sending
        reportShow(session, "Na tym systemie nie mozna pokazac podgladu, wiec log nie zostanie wyslany.\nPlik: %s" % report.LOG_FILE, True)
        return
    reportText(session, "To zostanie wyslane", text, True, lambda go=False, *a: reportAsk(session, text, go))

def reportAsk(session, text, go):
    if go is not True:
        reportMenu(session)
        return
    session.openWithCallback(lambda yes: reportSend(session, text, yes), MessageBox,
        text="Wyslac ten log do autora wtyczki (marqozzz)?\n\nTrafi na jego serwer, zobaczy go tylko autor, "
             "a po 30 dniach zostanie usuniety.\nHasla, adresy IP i adresy strumieni sa zamazane.",
        type=MessageBox.TYPE_YESNO, default=False)

def reportSend(session, text, yes):
    if yes is not True:
        reportShow(session, "Nic nie wyslano.")
        return

    def finished(code, err):
        if err:
            reportShow(session, "Nie wyslano logu.\n%s" % err, True)
            return
        log("Wyslano zgloszenie %s" % code)
        reportShow(session, "Wyslano. Numer zgloszenia:\n\n%s\n\nPodaj go autorowi na Telegramie i napisz, co nie dziala.\n"
                   "Numer jest tez zapisany w logu." % code)
    runInBackground(session, "Wysylanie logu...", lambda job: report.send(WORKER, CURRENT_VERSION, text), finished)

def reportSkin():
    # same proportions on HD and Full HD skins
    k = 1.0
    try:
        from enigma import getDesktop
        k = max(1.0, getDesktop(0).size().width() / 1280.0)
    except Exception:
        pass
    n = tuple(int(x * k) for x in (1000, 560, 20, 15, 960, 480, 18, 20, 510, 960, 35, 22))
    return """<screen name="MarqozzzCUPReport" position="center,center" size="%d,%d" title="Log">
        <widget name="text" position="%d,%d" size="%d,%d" font="Regular;%d" />
        <widget name="keys" position="%d,%d" size="%d,%d" font="Regular;%d" />
        </screen>""" % n

if PREVIEW_OK:
    class ReportView(Screen):
        def __init__(self, session, title, text, send):
            self.skin = reportSkin()
            Screen.__init__(self, session)
            self.title_text = title
            self["text"] = ScrollLabel(text)
            self["keys"] = Label(("ZIELONY = dalej (pytanie o zgode)     " if send else "") + "GORA / DOL = przewijanie     EXIT = " + ("nie wysylaj" if send else "zamknij"))
            acts = {"cancel": self.cancel, "red": self.cancel,
                    "up": self["text"].pageUp, "down": self["text"].pageDown,
                    "left": self["text"].pageUp, "right": self["text"].pageDown}
            if send:
                acts["green"] = self.go
            else:
                acts["ok"] = self.cancel
            self["actions"] = ActionMap(["OkCancelActions", "ColorActions", "DirectionActions"], acts, -1)
            self.onLayoutFinish.append(self.showTitle)

        def showTitle(self):
            try:
                self.setTitle(self.title_text)
            except Exception:
                pass

        def go(self):
            self.close(True)

        def cancel(self):
            self.close(False)

# Long jobs (30 MB download, unpacking ~2000 files) run in a thread so the GUI does
# not freeze; an eTimer in the GUI thread waits for the result. The progress box is
# closed only if it is still the top dialog (the user may have closed it with OK),
# and the result is shown one tick later, after Enigma2 has finished closing it.
_bg_jobs = []

def runInBackground(session, text, work, done, every=400):
    from enigma import eTimer
    job = {"done": False, "result": None, "error": None, "dlg_open": True, "closing": False}

    def dlgClosed(*args):
        job["dlg_open"] = False

    dlg = session.openWithCallback(dlgClosed, MessageBox, text=text, type=MessageBox.TYPE_INFO)

    def target():
        try:
            job["result"] = work(job)
        except Exception as e:
            log("Blad (%s): %s" % (text.split("\n")[0], e), True)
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
    timer.start(every, False)
