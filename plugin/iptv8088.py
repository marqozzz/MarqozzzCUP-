#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Lekki zamiennik streamlinksrv dla dekoderow z mala pamiecia flash (wersja testowa).

Slucha na 127.0.0.1:8088 i obsluguje adresy z listy: http://127.0.0.1:8088/<adres>
  - https://vod.tvp.pl/live,...  -> pobiera aktualny adres transmisji TVP
  - zwykle strumienie (.m3u8, .ts, .mp4, .mpd) -> podaje je dalej
Nie obsluguje YouTube, Toya GO, VK, Catcast itp. (do tego potrzebny jest streamlink).

Uzycie:  python3 iptv8088.py install | uninstall | start | stop | status | test
Tylko biblioteka standardowa Pythona 3.
"""
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import urljoin

VERSION = "0.1"
HOST = "127.0.0.1"
PORT = 8088
MAX_HEIGHT = 1080
TIMEOUT = 12
USER_AGENT = "Enigma2-HLS-helper/0.1"

BIN = "/usr/bin/iptv8088.py"
INIT = "/etc/init.d/iptv8088"
RC_LINKS = ("/etc/rc3.d/S50iptv8088", "/etc/rc4.d/S50iptv8088")
CONF = "/etc/iptv8088.conf"
PID = "/var/run/iptv8088.pid"
LOG = "/tmp/iptv8088.log"
STREAMLINKSRV = "/usr/sbin/streamlinksrv"

TVP_LIVE = re.compile(r"https?://vod\.tvp\.pl/live,\d+/[^,]+,(\d+)")
DIRECT = re.compile(r"\.(m3u8|mpd|ts|mp4)(\?|$)", re.I)
TEST_URL = "https://vod.tvp.pl/live,1/tvp-klan,2543049"

INIT_SCRIPT = """#!/bin/sh
case "$1" in
  start|stop|status) exec /usr/bin/python3 %s "$1" ;;
  restart) /usr/bin/python3 %s stop; exec /usr/bin/python3 %s start ;;
  *) echo "Uzycie: $0 start|stop|restart|status"; exit 1 ;;
esac
""" % (BIN, BIN, BIN)


class Refused(Exception):
    """Powod, dla ktorego kanalu nie da sie otworzyc (code = odpowiedz HTTP)."""

    def __init__(self, code, text):
        Exception.__init__(self, text)
        self.code = code


def log(text):
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 200000:
            os.unlink(LOG)
        with open(LOG, "a") as f:
            f.write("%s %s\n" % (time.strftime("%d.%m %H:%M:%S"), text))
    except (IOError, OSError):
        pass


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.geturl(), r.read(2000000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body = e.read(300).decode("utf-8", "replace")
        if "GEOIP" in body:
            raise Refused(403, "transmisja niedostepna w tym kraju")
        raise Refused(502, "serwer odpowiedzial HTTP %d %s" % (e.code, body[:80].strip()))
    except (urllib.error.URLError, socket.timeout, OSError) as e:
        raise Refused(504, "brak polaczenia: %s" % e)


def target_of(path):
    """Adres z zapytania; przed nim moga stac opcje streamlinka, np. q=720p/."""
    m = re.search(r"https?://.+", path.lstrip("/"))
    return m.group(0) if m else None


def tvp_master(channel_id):
    text = fetch("https://vod.tvp.pl/api/products/%s/videos/playlist"
                 "?platform=BROWSER&videoType=LIVE" % channel_id)[1]
    try:
        return json.loads(text)["sources"]["HLS"][0]["src"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise Refused(502, "TVP nie podalo adresu transmisji")


def attrs(line):
    pairs = re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line.split(":", 1)[1])
    return dict((k, v.strip('"')) for k, v in pairs)


def single_quality(base, text, max_height=MAX_HEIGHT):
    """Playlista z jedna, najlepsza jakoscia i jej dzwiekiem, z pelnymi adresami."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    variants, media = [], []
    for i, l in enumerate(lines):
        if l.startswith("#EXT-X-STREAM-INF:") and i + 1 < len(lines):
            a = attrs(l)
            height = int((a.get("RESOLUTION") or "0x0").split("x")[1])
            variants.append((height, int(a.get("BANDWIDTH") or 0), l, lines[i + 1], a))
        elif l.startswith("#EXT-X-MEDIA:") and "TYPE=AUDIO" in l:
            media.append((attrs(l), l))
    if not variants:
        return None
    fitting = [v for v in variants if v[0] <= max_height] or [min(variants)[:5]]
    best = max(fitting, key=lambda v: v[:2])
    out = ["#EXTM3U", "#EXT-X-VERSION:7"]
    for a, l in media:
        if a.get("GROUP-ID") == best[4].get("AUDIO"):
            if a.get("URI"):
                l = l.replace('URI="%s"' % a["URI"], 'URI="%s"' % urljoin(base, a["URI"]))
            out.append(l)
    # Napisy sa pominiete, wiec odwolanie do ich grupy tez musi zniknac.
    out.append(re.sub(r',SUBTITLES="[^"]*"', "", best[2]))
    out.append(urljoin(base, best[3]))
    return "\n".join(out) + "\n"


def mode():
    """'ts' = ffmpeg sklada MPEG-TS, 'hls' = odtwarzacz dostaje sama playliste."""
    try:
        with open(CONF) as f:
            m = re.search(r"^mode=(ts|hls)\s*$", f.read(), re.M)
            if m:
                return m.group(1)
    except (IOError, OSError):
        pass
    return "ts" if shutil.which("ffmpeg") else "hls"


class Handler(BaseHTTPRequestHandler):
    server_version = "iptv8088/" + VERSION
    sys_version = ""

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t" if mode() == "ts" else
                         "application/vnd.apple.mpegurl")
        self.end_headers()

    def do_GET(self):
        # Wewnetrzna playlista dla ffmpeg: /_hls/<adres>
        inner = self.path.startswith("/_hls/")
        url = target_of(self.path[5:] if inner else self.path)
        try:
            if not url:
                raise Refused(404, "brak adresu")
            tvp = TVP_LIVE.match(url)
            if not tvp and not DIRECT.search(url):
                raise Refused(501, "wymaga pelnego streamlinksrv")
            if not inner:
                log("%s %s" % (mode(), url[:150]))
            if inner or mode() == "hls":
                self.send_playlist(url, tvp)
            else:
                self.send_ts(url, tvp)
        except Refused as e:
            log("BLAD %s: %s" % ((url or self.path)[:150], e))
            self.send_error(e.code, "iptv8088")
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_playlist(self, url, tvp):
        if tvp:
            base, text = fetch(tvp_master(tvp.group(1)))
            body = single_quality(base, text)
            if body is None:
                raise Refused(502, "nieznany format playlisty TVP")
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_response(302)
            self.send_header("Location", url)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def send_ts(self, url, tvp):
        source = "http://%s:%d/_hls/%s" % (HOST, PORT, url) if tvp else url
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-user_agent", USER_AGENT,
               "-i", source, "-map", "0:v:0?", "-map", "0:a:0?", "-c", "copy",
               "-f", "mpegts", "-mpegts_flags", "+resend_headers", "-flush_packets", "1", "pipe:1"]
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, close_fds=True)
        try:
            first = proc.stdout.read(188 * 7)
            if not first:
                raise Refused(502, "ffmpeg nie otworzyl strumienia")
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.end_headers()
            self.wfile.write(first)
            while True:
                chunk = proc.stdout.read1(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        finally:
            # Zmiana kanalu zamyka polaczenie: ffmpeg nie moze zostac w tle.
            proc.kill()
            proc.wait()


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 16

    def handle_error(self, request, client_address):
        log("BLAD polaczenia: %s" % (sys.exc_info()[1],))


def running_pid():
    try:
        with open(PID) as f:
            pid = int(f.read())
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return pid if b"iptv8088" in f.read() else None
    except (IOError, OSError, ValueError):
        return None


def port_busy():
    s = socket.socket()
    s.settimeout(1)
    try:
        return s.connect_ex((HOST, PORT)) == 0
    finally:
        s.close()


def start():
    if running_pid():
        print("Juz dziala.")
        return 0
    if port_busy():
        print("Port %d zajmuje inny program (np. streamlinksrv)." % PORT)
        return 1
    server = Server((HOST, PORT), Handler)
    if os.fork():
        time.sleep(0.5)
        print("Uruchomiony, tryb: %s." % mode())
        return 0
    os.setsid()
    if os.fork():
        os._exit(0)
    os.chdir("/")
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    with open(PID, "w") as f:
        f.write(str(os.getpid()))
    signal.signal(signal.SIGTERM, lambda *a: os._exit(0))
    log("start v%s, tryb %s" % (VERSION, mode()))
    server.serve_forever()


def stop():
    pid = running_pid()
    if pid:
        os.kill(pid, signal.SIGTERM)
        for _ in range(30):
            if not running_pid():
                break
            time.sleep(0.1)
    if os.path.exists(PID):
        os.unlink(PID)
    print("Zatrzymany." if pid else "Nie dzialal.")
    return 0


def status():
    pid = running_pid()
    print("Dziala (pid %d), tryb: %s." % (pid, mode()) if pid else "Nie dziala.")
    return 0 if pid else 1


def install():
    if os.path.exists(STREAMLINKSRV):
        print("Jest juz pelny streamlinksrv, wersja lekka nie jest potrzebna.")
        return 1
    if running_pid():
        stop()
    if port_busy():
        print("Port %d zajmuje inny program, przerywam." % PORT)
        return 1
    if os.path.abspath(__file__) != BIN:
        shutil.copyfile(os.path.abspath(__file__), BIN)
    os.chmod(BIN, 0o755)
    with open(INIT, "w") as f:
        f.write(INIT_SCRIPT)
    os.chmod(INIT, 0o755)
    for link in RC_LINKS:
        if os.path.isdir(os.path.dirname(link)) and not os.path.islink(link):
            os.symlink("../init.d/iptv8088", link)
    print("Zainstalowany.")
    return subprocess.call([INIT, "start"])


def uninstall():
    stop()
    for path in RC_LINKS + (INIT, CONF, LOG, BIN):
        if os.path.lexists(path):
            os.unlink(path)
    print("Odinstalowany.")
    return 0


def test():
    print("Kanal testowy: TVP Klan, tryb: %s" % mode())
    began = time.time()
    try:
        with urllib.request.urlopen("http://%s:%d/%s" % (HOST, PORT, TEST_URL), timeout=40) as r:
            data = r.read(400000 if mode() == "ts" else 200)
    except (urllib.error.URLError, OSError) as e:
        print("BLAD: %s (szczegoly w %s)" % (e, LOG))
        return 1
    ok = data[:1] == b"\x47" if mode() == "ts" else data.startswith(b"#EXTM3U")
    print("%s, %d bajtow po %.1f s" % ("OK" if ok else "BLAD: zly format", len(data),
                                       time.time() - began))
    return 0 if ok else 1


if __name__ == "__main__":
    commands = {"install": install, "uninstall": uninstall, "start": start,
                "stop": stop, "status": status, "test": test}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print(__doc__)
        sys.exit(2)
    sys.exit(commands[sys.argv[1]]())
