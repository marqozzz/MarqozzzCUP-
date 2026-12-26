# Log on the decoder and problem reports.
#
# The log stays on the decoder. Nothing here sends anything on its own: send() is called only
# after the user has seen the whole text and answered "Tak" (see reportMenu in plugin.py).
# Every line goes through mask() before it is saved and once more before it is shown or sent.
import glob
import json
import os
import re
import socket
import threading
import time
import traceback
from urllib.request import Request, urlopen

LOG_FILE = "/etc/enigma2/marqozzzcup.log"
LOG_MAX = 100 * 1024            # above this size the oldest entries are dropped...
LOG_KEEP = 60 * 1024            # ...down to this size
LOG_MIN_FREE = 300 * 1024       # do not fill up a small flash
REPORT_MAX = 60 * 1024          # the Worker accepts 100 KB
CRASH_DAYS = 30
CRASH_LINES = 45
CRASH_FILES = ("/home/root/logs/*crash*.log", "/home/root/*crash*.log", "/media/hdd/*crash*.log",
               "/media/hdd/logs/*crash*.log", "/media/usb/logs/*crash*.log", "/tmp/*crash*.log")
INFO_FILE = "/usr/lib/enigma.info"
IPTV_LOG = "/tmp/iptv8088.log"
_lock = threading.Lock()

# ── privacy ─────────────────────────────────────────────────────────────────────

SAFE_HOSTS = ("github.com", "raw.githubusercontent.com", "marqozzzcup-dl.marqozzz.workers.dev", "vod.tvp.pl")
_URL = re.compile(r"[a-z][a-z0-9+.\-]{1,15}(?::|%3a)//[^\s\"'<>|]+", re.I)
_URL_PARTS = re.compile(r"([a-z0-9+.\-]+)://(?:([^/@]*)@)?([^/:?#]+)(:\d+)?([^?#]*)", re.I)
_AUTH = re.compile(r"\b((?:proxy-)?authorization|(?:set-)?cookie)\b[\"']?\s*[=:].*", re.I)
_VALUE = r"([\"']?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)"
_SECRET = re.compile(r"([\w.\-]*(?:passw|passwd|haslo|has\u0142o|token|secret|api_?key)\w*|\b(?:pass|user|username|login|pin)\b)" + _VALUE, re.I)
_MAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
_MAC = re.compile(r"(?<![\w:\-])(?:[0-9a-f]{2}[:\-]){5}[0-9a-f]{2}(?![\w:\-])", re.I)
_IP4 = re.compile(r"(?<![\w.])(?!127\.0\.0\.1\b)\d{1,3}(?:\.\d{1,3}){3}(?![\w.]*\w)(?::\d+)?(?:/\S*)?")
_IP6 = re.compile(r"(?<![\w:])[0-9a-f:]*:[0-9a-f:]+(?![\w:])", re.I)
_HEX = re.compile(r"\b[0-9a-f]{24,}\b", re.I)
_NET = re.compile(r"(/media/(?:net|autofs)/)(?:[^/\n]+(?=/)|[^/\s]+)")


def _maskUrl(m):
    url = re.sub("%3a", ":", m.group(0), flags=re.I)
    p = _URL_PARTS.match(url)
    if p and not p.group(2):
        host = p.group(3).lower()
        if host in SAFE_HOSTS:
            return "%s://%s%s" % (p.group(1), p.group(3), p.group(5))
        if host == "127.0.0.1":         # http://127.0.0.1:8088/<real address>
            inner = url[p.end(4) if p.group(4) else p.end(3):].lstrip("/")
            return "%s://127.0.0.1%s/%s" % (p.group(1), p.group(4) or "", _URL.sub(_maskUrl, inner) if _URL.match(inner) else "")
    return "<adres>"


def _maskIp6(m):
    # service references (1:0:1:4:A44A:2268:...) and hours look similar, but are not valid addresses
    try:
        socket.inet_pton(socket.AF_INET6, m.group(0))
        return "<ip>"
    except (OSError, ValueError, AttributeError):
        return m.group(0)


def mask(text):
    text = _AUTH.sub(r"\1: ***", text)
    text = _URL.sub(_maskUrl, text)
    text = _SECRET.sub(r"\1\2***", text)
    text = _MAIL.sub("<e-mail>", text)
    text = _MAC.sub("<mac>", text)
    text = _IP4.sub("<ip>", text)
    text = _IP6.sub(_maskIp6, text)
    text = _HEX.sub("<id>", text)
    return _NET.sub(r"\1<nazwa>", text)

# ── log ─────────────────────────────────────────────────────────────────────────


def _free(path):
    try:
        st = os.statvfs(path)
        return st.f_bavail * st.f_frsize
    except Exception:
        return 0


def tail(path, size):
    # last <size> bytes, whole lines only
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            cut = f.tell() > size
            f.seek(max(0, f.tell() - size))
            data = f.read()
        if cut:
            data = data[data.find(b"\n") + 1:]
        return data.decode("utf-8", "replace")
    except (IOError, OSError):
        return ""


def log(text, trace=False):
    # never raises: a problem with the log must not break an installation
    try:
        text = str(text)
        if trace:
            text += "\n" + traceback.format_exc().strip()
        text = mask(text).replace("\r", "")
        print("MarqozzzCUP: %s" % text)
        lines = text.split("\n")
        entry = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), "\n    ".join(lines))
        with _lock:
            if _free(os.path.dirname(LOG_FILE)) < LOG_MIN_FREE:
                return
            if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) + len(entry) > LOG_MAX:
                kept = tail(LOG_FILE, LOG_KEEP)
                tmp = LOG_FILE + ".part"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(kept)
                os.replace(tmp, LOG_FILE)
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(entry)
    except Exception:
        pass


def readLog():
    return mask(tail(LOG_FILE, LOG_MAX))


def clearLog():
    with _lock:
        if os.path.exists(LOG_FILE):
            os.unlink(LOG_FILE)

# ── what the report contains ────────────────────────────────────────────────────


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except (IOError, OSError):
        return ""


def boxInfo():
    # -> (decoder, system), e.g. ("Zgemma H9.2S", "EGAMI 11.0 (20261006)")
    info = {}
    for line in _read(INFO_FILE).splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k.strip()] = v.strip().strip("'\"").strip()
    box = " ".join(x for x in (info.get("displaybrand"), info.get("displaymodel")) if x)
    if not box:
        for n in ("vumodel", "boxtype", "model"):
            box = _read("/proc/stb/info/" + n).strip()
            if box:
                break
    system = " ".join(x for x in (info.get("displaydistro"), info.get("imageversion")) if x)
    if not system:
        system = re.sub(r"\\\w|\s+", " ", _read("/etc/issue").strip().split("\n")[-1]).strip()
    date = info.get("compiledate") or info.get("imagebuild")
    return box[:60] or "?", ((system or "?") + (" (%s)" % date if date else ""))[:60]


def lastCrash():
    # -> (path, time) of the newest Enigma2 crash log, not older than CRASH_DAYS
    best = None
    for pattern in CRASH_FILES:
        for path in glob.glob(pattern):
            try:
                t = os.path.getmtime(path)
            except OSError:
                continue
            if t > time.time() - CRASH_DAYS * 86400 and (best is None or t > best[1]):
                best = (path, t)
    return best


def crashExcerpt(path):
    # only the error itself: such a log also holds a lot of data about the decoder
    lines = tail(path, 400 * 1024).splitlines()
    starts = [i for i, l in enumerate(lines) if "Traceback (most recent call last)" in l]
    part = lines[starts[-1]:starts[-1] + CRASH_LINES] if starts else lines[-CRASH_LINES:]
    return "\n".join(l[:300] for l in part)


def build(facts, crash=None):
    # facts: ready lines from plugin.py; crash: path chosen by the user or None
    parts = ["\n".join(facts)]
    if crash:
        parts.append("== AWARIA ENIGMY %s ==\n%s" % (
            time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(crash))), crashExcerpt(crash)))
    iptv = tail(IPTV_LOG, 4096).strip()
    if iptv:
        parts.append("== OBSLUGA IPTV ==\n" + iptv)
    head = mask("\n\n".join(parts))
    logs = readLog().strip() or "(pusty)"
    room = max(2000, REPORT_MAX - len(head.encode("utf-8")) - 100)
    raw = logs.encode("utf-8")
    if len(raw) > room:
        logs = "(starsze wpisy pominiete)\n" + raw[-room:].decode("utf-8", "ignore").split("\n", 1)[-1]
    return "%s\n\n== LOG WTYCZKI ==\n%s\n" % (head, logs)

# ── picon check ─────────────────────────────────────────────────────────────────


def piconLookup(ref):
    # The image's own search, only watched: -> (path or "", names it asked for)
    from Components.Renderer import Picon as mod
    tried = []
    owner = mod if hasattr(mod, "findPicon") else getattr(mod, "piconLocator", None)
    original = getattr(owner, "findPicon", None)

    def watched(name, *a, **k):
        res = original(name, *a, **k)
        if name and name not in tried:
            tried.append(name)
        return res
    if original:
        owner.findPicon = watched
    try:
        path = mod.getPiconName(ref) or ""
    finally:
        if original:
            if owner is mod:
                owner.findPicon = original
            else:
                del owner.findPicon     # back to the method of the class
    if os.path.basename(path).startswith("picon_default"):
        path = ""
    return path, tried


def similarPicons(ref, folders):
    # files made for the same service, but under another name
    f = ref.split(":")
    if len(f) < 7:
        return []
    key = "_%s_%s_%s_" % tuple(x.upper() for x in f[3:6])
    out = []
    for folder in folders:
        try:
            out += [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if key in n.upper()]
        except OSError:
            pass
    return out


def piconText(ref, name, folders):
    # the address of an IPTV channel is not needed here, so it is not even read
    short = ":".join(ref.split(":")[:10])
    path, tried = piconLookup(ref)
    out = ["Kanal: %s" % name, "Referencja: %s" % short]
    if path:
        out.append("Logo: %s" % path)
    else:
        out.append("BRAK LOGO. Dekoder szukal plikow:")
        out += ["  %s.png" % (t[:-4] if t.endswith(".png") else t) for t in tried]
        found = similarPicons(ref, folders)
        out.append("Pliki dla tego kanalu pod inna nazwa: %s" % (", ".join(found[:4]) if found else "nie ma"))
    return "\n".join(out)

# ── sending ─────────────────────────────────────────────────────────────────────


def send(worker, version, text):
    # -> report number, e.g. "K7F3"
    box, system = boxInfo()
    body = json.dumps({"version": version, "box": box, "image": system, "text": text}).encode("utf-8")
    req = Request(worker + "/report", data=body, headers={
        "Content-Type": "application/json", "User-Agent": "Mozilla/5.0 (Linux; Enigma2) MarqozzzCUP"})
    try:
        r = urlopen(req, timeout=20)
        try:
            code = json.loads(r.read().decode("utf-8")).get("code", "")
        finally:
            r.close()
    except Exception as e:
        why = {404: "Serwer nie przyjmuje jeszcze zgloszen.",
               429: "Za duzo zgloszen. Sprobuj ponownie jutro.",
               413: "Log jest za duzy.",
               503: "Serwer nie przyjmuje jeszcze zgloszen."}.get(getattr(e, "code", None))
        if not why:
            why = "Blad serwera (HTTP %s). Sprobuj pozniej." % e.code if getattr(e, "code", None) else "Brak polaczenia z serwerem (%s)." % mask(str(e))
        raise Exception(why)
    if not re.match(r"^[A-Z0-9]{4,8}$", code):
        raise Exception("Serwer nie podal numeru zgloszenia.")
    return code
