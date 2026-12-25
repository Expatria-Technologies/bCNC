"""Files of the controller over FTP: the SD card (or flash file system) of a
grblHAL with the networking plugin.

List, upload (the loaded program or any file), download into bCNC, delete,
and run a file on the controller with $F=<file> (grblHAL SD card plugin):
the controller then runs it by itself, bCNC only shows the status.
"""

import ftplib
import io
import os
import posixpath
import re
import tempfile
from tkinter import (
    BOTH,
    END,
    LEFT,
    RIGHT,
    TOP,
    VERTICAL,
    W,
    X,
    Y,
    YES,
    Button,
    Frame,
    Label,
    Toplevel,
    messagebox,
    ttk,
)

import bFileDialog
import Network
import ToolSync

LISTPAT = re.compile(
    r"^(?P<mode>[-dl])\S*\s+\S+\s+\S+\s+\S+\s+(?P<size>\d+)\s+"
    r"\S+\s+\S+\s+\S+\s+(?P<name>.+)$")
GCODE = (".nc", ".ngc", ".gcode", ".gc", ".tap", ".cnc", ".txt")


# -----------------------------------------------------------------------------
def parseList(lines):
    """[(name, is folder, size)] of the lines of LIST (Unix style)"""
    entries = []
    for line in lines:
        m = LISTPAT.match(line.strip())
        if not m:
            continue
        name = m.group("name")
        if name in (".", ".."):
            continue
        if m.group("mode") == "l" and " -> " in name:
            name = name.split(" -> ")[0]
        entries.append((name, m.group("mode") == "d", int(m.group("size"))))
    return entries


def listDir(ftp, path):
    """[(name, is folder, size)] of a folder, folders first"""
    entries = []
    try:
        for name, facts in ftp.mlsd(path, facts=["type", "size"]):
            kind = facts.get("type", "file")
            if kind in ("cdir", "pdir") or name in (".", ".."):
                continue
            entries.append((name, kind == "dir",
                            int(facts.get("size", 0) or 0)))
    except (ftplib.error_perm, ftplib.error_reply):
        lines = []
        ftp.retrlines(f"LIST {path}", lines.append)
        entries = parseList(lines)
        if not entries and lines:  # not Unix style: names only
            entries = [(posixpath.basename(n), False, 0)
                       for n in ftp.nlst(path)]
    return sorted(entries, key=lambda e: (not e[1], e[0].lower()))


def runCommand(path):
    """Run a file of the SD card on the controller"""
    return f"$F={path}"


# =============================================================================
class FilesDialog(Toplevel):
    def __init__(self, app):
        Toplevel.__init__(self, app)
        self.app = app
        self.title(_("Controller files"))
        self.transient(app)
        self.cfg = Network.config()
        port = getattr(app.serial, "port", None) if app.serial else None
        self.host = Network.hostOf(port) or self.cfg["nethost"]
        self.path = "/"
        self.ftp = None

        top = Frame(self)
        top.pack(side=TOP, fill=X)
        self.where = Label(top, anchor=W)
        self.where.pack(side=LEFT, fill=X, expand=YES, padx=4)
        Button(top, text=_("Up"), command=self.up).pack(side=RIGHT)
        Button(top, text=_("Refresh"), command=self.refresh).pack(side=RIGHT)

        frame = Frame(self)
        frame.pack(side=TOP, fill=BOTH, expand=YES)
        self.tree = ttk.Treeview(frame, columns=("size",), height=14,
                                 selectmode="browse")
        self.tree.heading("#0", text=_("Name"))
        self.tree.heading("size", text=_("Size"))
        self.tree.column("#0", width=280)
        self.tree.column("size", width=90, anchor="e")
        sb = ttk.Scrollbar(frame, orient=VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side=RIGHT, fill=Y)
        self.tree.pack(side=LEFT, fill=BOTH, expand=YES)
        self.tree.bind("<Double-1>", self.open)

        buttons = Frame(self)
        buttons.pack(side=TOP, fill=X)
        for text, command in ((_("Upload program"), self.uploadProgram),
                              (_("Upload file..."), self.uploadFile),
                              (_("Open in bCNC"), self.download),
                              (_("Run on controller"), self.run),
                              (_("Delete"), self.delete),
                              (_("Close"), self.close)):
            Button(buttons, text=text, command=command).pack(
                side=LEFT, fill=X, expand=YES, padx=1, pady=2)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(50, self.refresh)

    # ----------------------------------------------------------------------
    def _ftp(self):
        if self.ftp is not None:
            try:
                self.ftp.voidcmd("NOOP")
                return self.ftp
            except Exception:
                self.ftp = None
        self.ftp = ToolSync.connect(self.host, self.cfg)
        return self.ftp

    def _do(self, what, func):
        if not self.host:
            messagebox.showwarning(
                _("Controller files"),
                _("No network host: connect over the network (File > "
                  "Serial > Network)"), parent=self)
            return None
        self.config(cursor="watch")
        self.update_idletasks()
        try:
            return func(self._ftp())
        except Exception as e:
            self.ftp = None
            messagebox.showerror(_("Controller files"),
                                 f"{what}: {type(e).__name__}: {e}",
                                 parent=self)
            return None
        finally:
            self.config(cursor="")

    def selected(self):
        sel = self.tree.selection()
        if not sel:
            return None, False
        return sel[0], "dir" in self.tree.item(sel[0], "tags")

    # ----------------------------------------------------------------------
    def refresh(self):
        self.where.config(text=f"ftp://{self.host}{self.path}")
        entries = self._do(_("List"), lambda f: listDir(f, self.path))
        self.tree.delete(*self.tree.get_children())
        for name, isdir, size in entries or ():
            self.tree.insert(
                "", END, iid=posixpath.join(self.path, name),
                text=name + ("/" if isdir else ""),
                values=("" if isdir else f"{size:,}",),
                tags=("dir",) if isdir else ())

    def up(self):
        if self.path != "/":
            self.path = posixpath.dirname(self.path.rstrip("/")) or "/"
            self.refresh()

    def open(self, event=None):
        path, isdir = self.selected()
        if path and isdir:
            self.path = path
            self.refresh()
        elif path:
            self.download()

    def _upload(self, local, name):
        remote = posixpath.join(self.path, name)
        with open(local, "rb") as f:
            data = f.read()
        if self._do(_("Upload"), lambda ftp: ftp.storbinary(
                f"STOR {remote}", io.BytesIO(data))) is not None:
            self.refresh()

    def uploadProgram(self):
        gcode = self.app.gcode
        if not gcode.filename:
            messagebox.showwarning(_("Controller files"),
                                   _("No program loaded"), parent=self)
            return
        if gcode.isModified() and not messagebox.askokcancel(
                _("Controller files"),
                _("The program is modified: upload the saved file?"),
                parent=self):
            return
        name = os.path.basename(gcode.filename)
        if os.path.splitext(name)[1].lower() not in GCODE:  # a drawing
            messagebox.showwarning(
                _("Controller files"),
                _("Save the program as G-code first"), parent=self)
            return
        self._upload(gcode.filename, name)

    def uploadFile(self):
        filename = bFileDialog.askopenfilename(
            master=self, title=_("Upload to the controller"))
        if filename:
            self._upload(filename, os.path.basename(filename))

    def download(self):
        path, isdir = self.selected()
        if not path or isdir:
            return
        buf = io.BytesIO()
        if self._do(_("Download"), lambda ftp: ftp.retrbinary(
                f"RETR {path}", buf.write)) is None:
            return
        if self.app.running:
            return
        folder = tempfile.mkdtemp(prefix="bCNC-")
        local = os.path.join(folder, posixpath.basename(path))
        with open(local, "wb") as f:
            f.write(buf.getvalue())
        self.app.load(local)

    def run(self):
        path, isdir = self.selected()
        if not path or isdir:
            return
        if self.app.serial is None or self.app.running:
            messagebox.showwarning(_("Controller files"),
                                   _("Not connected, or a program runs"),
                                   parent=self)
            return
        if not messagebox.askokcancel(
                _("Controller files"),
                _("Run {} on the controller (SD card)? bCNC does not "
                  "stream it, it shows the status.").format(path),
                parent=self):
            return
        self.app.sendGCode(runCommand(path))

    def delete(self):
        path, isdir = self.selected()
        if not path:
            return
        if not messagebox.askokcancel(
                _("Controller files"), _("Delete {}?").format(path),
                parent=self):
            return
        if self._do(_("Delete"), lambda ftp: ftp.rmd(path) if isdir
                    else ftp.delete(path)) is not None:
            self.refresh()

    def close(self):
        if self.ftp is not None:
            try:
                self.ftp.quit()
            except Exception:
                pass
        self.destroy()

