"""Tool table sync between bCNC and a FlexiHAL, and the EndMill link.

The tool table file of flexihal_atc (/tooltable.tbl) is live on the
controller and is read and written over FTP. Sync follows the rules of
flexihal_atc/tooltable_sync/tooltable_sync.py (ATC.ToolTable.merge): the
machine always wins on offsets and pockets, end mills of bCNC missing on the
machine are added to it as P0 with no offset, tools only on the machine are
imported into the EndMill database. The file of the machine is backed up
before it is written.

No Tk here: the ATC page runs sync() in a thread and shows its result.
"""

import ftplib
import io
import os
import time

import ATC

BACKUPS = os.path.join(os.path.expanduser("~"), ".bCNC-tooltables")
KEEP = 20  # backups kept per host
TIMEOUT = 10  # s


# -----------------------------------------------------------------------------
# FTP
# -----------------------------------------------------------------------------
def connect(host, cfg):
    ftp = ftplib.FTP()
    ftp.connect(host, int(cfg.get("ftpport") or 21), timeout=TIMEOUT)
    ftp.login(cfg.get("ftpuser") or "anonymous", cfg.get("ftppass") or "")
    ftp.set_pasv(True)
    return ftp


def read(ftp, path):
    buf = io.BytesIO()
    try:
        ftp.retrbinary(f"RETR {path}", buf.write)
    except ftplib.error_perm as e:
        if str(e)[:3] == "550":  # no such file: an empty table
            return ""
        raise
    return buf.getvalue().decode("utf-8", errors="replace")


def write(ftp, path, text):
    ftp.storbinary(f"STOR {path}", io.BytesIO(text.encode("utf-8")))


# -----------------------------------------------------------------------------
def backup(host, text, folder=None):
    """Keep a copy of the machine file, the last KEEP ones. Its path"""
    folder = folder or BACKUPS
    os.makedirs(folder, exist_ok=True)
    safe = "".join(c if c.isalnum() or c in ".-" else "_" for c in host)
    path = os.path.join(folder, f"{safe}-{time.strftime('%Y%m%d-%H%M%S')}"
                                f".tbl")
    n = 1
    while os.path.exists(path):  # two syncs in one second
        n += 1
        path = path[:-4].rsplit("~", 1)[0] + f"~{n}.tbl"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    old = sorted(p for p in os.listdir(folder) if p.startswith(safe + "-"))
    for p in old[:-KEEP]:
        try:
            os.remove(os.path.join(folder, p))
        except OSError:
            pass
    return path


# -----------------------------------------------------------------------------
# EndMill database (CAM > EndMill): T number, name, diameter in mm
# -----------------------------------------------------------------------------
def endmills(db):
    """ToolEntry of every end mill of bCNC"""
    entries = []
    for i in range(db.n):
        try:
            tool = int(db.values.get(f"number.{i}") or 0)
        except (TypeError, ValueError):
            continue
        if tool < 1:
            continue
        try:
            diameter = float(db.values.get(f"diameter.{i}") or 0.0)
        except (TypeError, ValueError):
            diameter = 0.0
        entries.append(ATC.ToolEntry(
            tool, 0, {}, diameter,
            ATC._name(str(db.values.get(f"name.{i}") or ""))))
    return entries


def importTools(db, entries):
    """Add the tools missing in the EndMill database, fill an empty name or
    diameter. The T numbers changed"""
    changed = []
    for e in entries:
        if e.tool < 1:
            continue
        i = None
        for j in range(db.n):
            if str(db.values.get(f"number.{j}")) == str(e.tool):
                i = j
                break
        if i is None:
            i = db.n
            for var in db.variables:  # the defaults, like DataBase.add
                if var[0]:
                    db.values.setdefault(f"{var[0]}.{i}", var[2])
            db.values[f"number.{i}"] = e.tool
            db.values[f"name.{i}"] = e.name or f"T{e.tool}"
            if e.diameter:
                db.values[f"diameter.{i}"] = e.diameter
            db.n += 1
            changed.append(e.tool)
            continue
        old = (db.values.get(f"name.{i}"), db.values.get(f"diameter.{i}"))
        if e.name and not str(db.values.get(f"name.{i}") or "").strip():
            db.values[f"name.{i}"] = e.name
        if e.diameter and not float(db.values.get(f"diameter.{i}") or 0):
            db.values[f"diameter.{i}"] = e.diameter
        if old != (db.values.get(f"name.{i}"),
                   db.values.get(f"diameter.{i}")):
            changed.append(e.tool)
    if changed and db.current is None:
        db.current = 0
    return changed


def missing(db, table):
    """End mills of bCNC the controller does not know, to register"""
    return [e for e in endmills(db) if e.tool not in table]


# -----------------------------------------------------------------------------
def sync(host, cfg, local, upload=True, backupFolder=None):
    """Merge the tool table of the machine and the end mills of bCNC.
    Return (merged entries, log lines, backup path or None). Writes the
    machine file only when something is new for it"""
    path = cfg.get("tooltable") or "/tooltable.tbl"
    log = [f"{host}:{path}"]
    ftp = connect(host, cfg)
    try:
        text = read(ftp, path)
        machine, headers = ATC.ToolTable.parseFile(text)
        log.append(f"machine: {len(machine)} tools, bCNC: {len(local)} "
                   "end mills")
        merged, mlog = ATC.ToolTable.merge(machine, local)
        log += mlog
        saved = None
        if upload and merged != sorted(machine, key=lambda e: e.tool):
            saved = backup(host, text, backupFolder) if text else None
            write(ftp, path, ATC.ToolTable.formatFile(merged, headers))
            log.append(f"wrote {len(merged)} tools to the machine")
            if saved:
                log.append(f"backup: {saved}")
        else:
            log.append("nothing new for the machine")
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()
    return merged, log, saved
