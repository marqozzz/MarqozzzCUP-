from Plugins.Plugin import PluginDescriptor
from Screens.Screen import Screen
from Screens.ChoiceBox import ChoiceBox
from Screens.MessageBox import MessageBox
from urllib.request import urlopen, urlretrieve
import zipfile
import os
import shutil
import threading
import uuid
import urllib.request as _urlreq

# Cloudflare blocks the default Python-urllib User-Agent (HTTP 403, error 1010).
# Install a browser-like UA globally so urlopen() and urlretrieve() pass through
# the download Worker.
_opener = _urlreq.build_opener()
_opener.addheaders = [("User-Agent", "Mozilla/5.0 (Linux; Enigma2) MarqozzzCUP")]
_urlreq.install_opener(_opener)

CURRENT_VERSION = "1.7.2"

WORKER = "https://marqozzzcup-dl.marqozzz.workers.dev"
ID_FILE = "/etc/enigma2/marqozzzcup.id"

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
            description="Listy Hotbird, Astra - jednym klikiem", 
            where=PluginDescriptor.WHERE_PLUGINMENU, 
            fnc=main,
            icon="icon.png"
        )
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

    lists = [
        ("Hotbird @marqozzz", WORKER + "/dl?list=HB-marqozzz"),
        ("Hotbird+Astra @marqozzz", WORKER + "/dl?list=HB-ASTRA-marqozzz"),
        ("Hotbird @Bzyk83 mod. Republika", WORKER + "/dl?list=HB-REPUBLIKA"),
        ("Hotbird+Astra @Bzyk83 mod. Republika", WORKER + "/dl?list=HB-ASTRA-REPUBLIKA"),
        ("Hotbird @Bzyk83", WORKER + "/dl?list=HB"),
        ("Hotbird @Bzyk83 nowy układ", WORKER + "/dl?list=HB-NOWY"),
        ("Hotbird+Astra @Bzyk83", WORKER + "/dl?list=HB-ASTRA")
    ]
    
    dates = getDates()
    lists_display = []
    
    if versionTuple(remote_version) > versionTuple(CURRENT_VERSION):
        lists_display.append(("Nowa wersja %s dostepna. Aktualizowac z %s?" % (remote_version, CURRENT_VERSION), "UPDATE", None))
    else:
        lists_display.append(("Plugin aktualny v%s" % CURRENT_VERSION, "CURRENT", None))
    
    for name, url in lists:
        date = dates.get(name, "brak daty")
        display = "%s (%s)" % (name, date)
        lists_display.append((display, url))
    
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
        
        session.openWithCallback(lambda confirmed: restartCallback(session, confirmed),
                                 MessageBox, text="Lista zainstalowana!\n%s\nPlikow: %d\n\nZrestartowac Enigme2 teraz?" % (full_name, files_copied),
                                 type=MessageBox.TYPE_YESNO)

    except Exception as e:
        session.open(MessageBox, text="Blad instalacji!\n%s\n%s" % (full_name, str(e)), type=MessageBox.TYPE_ERROR)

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
