# Channel lists: package check, backups, installation with rollback, restoring.
#
# No GUI here. Order of an installation: the package is checked in memory -> the present list
# goes to a backup ZIP -> files are replaced one by one (temporary file + rename) -> on any error
# the previous files come back. A power cut leaves MARKER, see pending().
import hashlib
import io
import json
import os
import re
import time
import zipfile

E2_DIR = "/etc/enigma2/"
BACKUP_DIR = E2_DIR + "marqozzzcup-kopie/"
MARKER = BACKUP_DIR + "w-trakcie.json"      # exists only while files are being replaced
RECORD = BACKUP_DIR + "wgrane.json"         # what the plugin itself wrote into the favourites
KEEP_LAST = 3                               # newest backups; the oldest one is never removed
TMP = ".mqz"
MARGIN = 512 * 1024
MAX_SIZE = 64 * 1024 * 1024

LIST_FILE = re.compile(r"^(?:lamedb5?|blacklist|whitelist|satellites\.xml|bouquets\.(?:tv|radio)|userbouquet\.[^/\\\x00-\x1f]{1,120})$")
NOT_LIST = (".del", ".bak", ".part", TMP)
BACKUP_NAME = re.compile(r"^(\d{4})\.zip$")
FAVOURITES = ("userbouquet.favourites.tv", "userbouquet.favourites.radio")
# version / author of a list; when the new package has none, the old ones would be wrong
LIST_INFO = ("userbouquet.version", "userbouquet.name")


def isListFile(name):
    return bool(LIST_FILE.match(name)) and not name.endswith(NOT_LIST)


def freeBytes(path):
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize


def mb(size):
    return "%.1f MB" % (size / 1048576.0)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    with open(path, "rb") as f:
        return f.read()


def readJson(path):
    try:
        d = json.loads(read(path).decode("utf-8"))
        return d if isinstance(d, dict) else {}
    except (IOError, OSError, ValueError):
        return {}


def remove(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def syncDir(path):
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def write(path, data):
    # the old file stays complete until the new one is on the disk
    path = os.path.realpath(path)
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        mode = 0o644
    try:
        with open(path + TMP, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(path + TMP, mode)
        os.rename(path + TMP, path)
    except Exception:
        remove(path + TMP)
        raise

# ── package ─────────────────────────────────────────────────────────────────────


def bouquetLinks(data):
    return re.findall(r'FROM BOUQUET "([^"]+)"', data.decode("utf-8", "replace"))


def readPackage(data):
    # -> ({file name: content}, [names that do not belong to a list]); raises when it is not a complete list
    files, other, total = {}, [], 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for i in z.infolist():
                name = i.filename.replace("\\", "/").split("/")[-1]
                if not name:
                    continue
                if not isListFile(name):
                    other.append(name)
                    continue
                if name in files:
                    raise Exception("Paczka z lista jest bledna (dwa pliki %s)." % name)
                total += i.file_size
                if total > MAX_SIZE:
                    raise Exception("Paczka z lista jest za duza.")
                files[name] = z.read(i)     # checks the CRC
    except (zipfile.BadZipFile, EOFError, ValueError, RuntimeError, NotImplementedError) as e:
        raise Exception("Pobrana paczka jest uszkodzona. Sprobuj ponownie. (%s)" % e)
    except Exception as e:
        if type(e).__name__ == "error":     # zlib.error
            raise Exception("Pobrana paczka jest uszkodzona. Sprobuj ponownie. (%s)" % e)
        raise
    if not files.get("bouquets.tv", b"").startswith(b"#NAME") or not bouquetLinks(files["bouquets.tv"]):
        raise Exception("Paczka nie zawiera listy bukietow (bouquets.tv).")
    if not files.get("lamedb", b"").startswith(b"eDVB services"):
        raise Exception("Paczka nie zawiera listy kanalow (lamedb).")
    return files, other


def currentNames():
    return sorted(n for n in os.listdir(E2_DIR) if isListFile(n) and os.path.isfile(E2_DIR + n))


def currentFiles():
    return dict((n, read(E2_DIR + n)) for n in currentNames())


def bouquetInfo(data):
    # (bouquet name, number of channels)
    title = re.match(r"#NAME[ :]*([^\r\n]*)", data.decode("utf-8", "replace"))
    return title.group(1).strip() if title else "", len(re.findall(br"(?m)^#SERVICE ", data))


def ownFavourites(files):
    # favourites on the decoder which the plugin did not write itself -> [(file, bouquet name, channels)]
    record, out = readJson(RECORD), []
    for name in FAVOURITES:
        if name in files and os.path.isfile(E2_DIR + name):
            old = read(E2_DIR + name)
            title, count = bouquetInfo(old)
            if count and old != files[name] and sha(old) != record.get(name):
                out.append((name, title, count))
    return out


def mergeBlacklist(old, new):
    # parental control: channels locked by the user stay locked, the new list adds its own
    lines = [l.strip() for l in old.splitlines() if l.strip()]
    have = set(lines)
    lines += [l.strip() for l in new.splitlines() if l.strip() and l.strip() not in have]
    return b"\n".join(lines) + b"\n"

# ── backups ─────────────────────────────────────────────────────────────────────


def backups():
    # oldest first: [{"path", "nr", "label", "time", "sha"}]
    out = []
    try:
        names = sorted(os.listdir(BACKUP_DIR))
    except OSError:
        return out
    for n in names:
        m = BACKUP_NAME.match(n)
        if not m:
            continue
        try:
            with zipfile.ZipFile(BACKUP_DIR + n) as z:
                info = json.loads(z.comment.decode("utf-8"))
            out.append({"path": BACKUP_DIR + n, "nr": int(m.group(1)), "label": str(info["label"]),
                        "time": str(info["time"]), "sha": str(info["sha"])})
        except Exception:
            continue                        # damaged or not ours: neither offered nor removed
    return out


def filesSha(files):
    return sha("\n".join("%s %s" % (n, sha(files[n])) for n in sorted(files)).encode("utf-8"))


def makeRoom(need, protect):
    # drops the backups which would go anyway sooner or later: never the oldest, the newest or <protect>
    b = backups()
    for x in b[1:-1]:
        if freeBytes(E2_DIR) >= need:
            break
        if x["path"] != protect:
            remove(x["path"])
    free = freeBytes(E2_DIR)
    if free < need:
        raise Exception("Za malo miejsca w pamieci dekodera: wolne %s, potrzeba %s. Nic nie zostalo zmienione." % (mb(free), mb(need)))


def backup(files, label, need=0, protect=None):
    # -> path; the same content is not stored twice. <need> = room which must be left for the installation
    digest = filesSha(files)
    for b in backups():
        if b["sha"] == digest:
            makeRoom(need, b["path"])
            return b["path"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n in sorted(files):
            z.writestr(n, files[n])
        z.comment = json.dumps({"label": label[:80], "time": time.strftime("%d.%m.%Y %H:%M"), "sha": digest}).encode("utf-8")
    data = buf.getvalue()
    makeRoom(need + len(data) + MARGIN, protect)
    if not os.path.isdir(BACKUP_DIR):
        os.makedirs(BACKUP_DIR)
    used = [int(m.group(1)) for m in map(BACKUP_NAME.match, os.listdir(BACKUP_DIR)) if m]
    path = BACKUP_DIR + "%04d.zip" % (max(used or [0]) + 1)
    write(path, data)
    syncDir(BACKUP_DIR)
    if read(path) != data:
        remove(path)
        raise Exception("Nie udalo sie zapisac kopii obecnej listy. Nic nie zostalo zmienione.")
    return path


def prune():
    b = backups()
    for x in b[1:-KEEP_LAST]:
        remove(x["path"])


def pending():
    # path of the backup made before an installation that did not finish, "" when the backup is gone
    if not os.path.exists(MARKER):
        return None
    path = readJson(MARKER).get("backup") or ""
    return path if path and os.path.exists(path) else ""


def forgetPending():
    remove(MARKER)

# ── changing the files ──────────────────────────────────────────────────────────


def order(name):
    # the bouquet index last: until then the old one still points to complete files
    return (name.startswith("bouquets."), name.startswith("userbouquet."), name)


def roomFor(files, old):
    grow = sum(max(0, len(d) - len(old.get(n, b""))) for n, d in files.items())
    return grow + max([len(d) for d in files.values()] or [0]) + MARGIN


def apply(files, drop, old, saved):
    # writes <files>, removes <drop>; <old> = content before, used to undo everything after an error
    for n in os.listdir(E2_DIR):
        if n.endswith(TMP):
            remove(E2_DIR + n)
    if not os.path.isdir(BACKUP_DIR):
        os.makedirs(BACKUP_DIR)
    write(MARKER, json.dumps({"backup": saved}).encode("utf-8"))
    syncDir(BACKUP_DIR)
    touched = []
    try:
        for n in sorted(files, key=order):
            if old.get(n) != files[n]:
                touched.append(n)
                write(E2_DIR + n, files[n])
        for n in sorted(drop):
            touched.append(n)
            os.unlink(E2_DIR + n)
        syncDir(E2_DIR)
    except Exception as e:
        try:
            for n in touched:
                if n not in old:            # new files first, to get the room back
                    remove(E2_DIR + n)
            for n in touched:
                if n in old:
                    write(E2_DIR + n, old[n])
            syncDir(E2_DIR)
        except Exception as e2:
            raise Exception("Blad zapisu (%s), a potem blad cofania zmian (%s). Wejdz do wtyczki ponownie i przywroc kopie." % (e, e2))
        remove(MARKER)
        raise Exception("Blad zapisu (%s). Poprzednia lista zostala przywrocona." % e)
    remove(MARKER)
    syncDir(BACKUP_DIR)
    return len(touched)


def install(files, label, keep=()):
    # <keep> = names from ownFavourites() which the user wants to keep; -> number of files of the list
    files = dict(files)
    package = dict((n, sha(files[n])) for n in FAVOURITES if n in files and n not in keep)
    for n in keep:
        files.pop(n, None)
    old = currentFiles()
    if "blacklist" in files and old.get("blacklist", b"").strip():
        files["blacklist"] = mergeBlacklist(old["blacklist"], files["blacklist"])
    drop = [n for n in LIST_INFO if n in old and n not in files]
    saved = backup(old, "przed: " + label, roomFor(files, old)) if old else ""
    if not old:
        makeRoom(roomFor(files, old), None)
    apply(files, drop, old, saved)
    try:
        record = readJson(RECORD)
        record.update(package)
        write(RECORD, json.dumps(record).encode("utf-8"))
        prune()
    except Exception:
        pass                                # the list is complete, this is only for next time
    return len(files)


def restore(path, save=True):
    # the list exactly as it was; <save>=False after an interrupted installation (a mixture is not worth a backup)
    with zipfile.ZipFile(path) as z:
        files = dict((n, z.read(n)) for n in z.namelist() if isListFile(n))
    if not files:
        raise Exception("Kopia jest pusta.")
    old = currentFiles()
    if save:
        backup(old, "przed przywroceniem kopii", roomFor(files, old), path)
    else:
        makeRoom(roomFor(files, old), path)
    apply(files, [n for n in old if n not in files], old, path)
    for n in files:                         # hidden after the installation, now back under the proper name
        hidden = E2_DIR + n + ".del"
        if os.path.isfile(hidden) and read(hidden) == files[n]:
            remove(hidden)
    prune()
    return len(files)