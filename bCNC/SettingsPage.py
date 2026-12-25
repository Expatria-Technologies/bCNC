"""Settings page: the settings editor of a grblHAL controller.

Built from what the controller says about its settings ($EG, $ES, $ESH, $$,
see Settings.py): a tree of the setting groups, and for the group picked a
form with the name, unit, range, description and a widget for the datatype
of every setting. Changed rows are highlighted until they are written, then
$$ is read again: a row the controller did not take stays marked.

Plain Grbl 1.1 does not describe its settings: CAM > Config > Controller,
the fixed list of bCNC, is used for it.
"""

import time
from tkinter import (
    BOTH,
    DISABLED,
    END,
    LEFT,
    NORMAL,
    NSEW,
    RIGHT,
    TOP,
    VERTICAL,
    W,
    X,
    Y,
    YES,
    Button,
    Canvas,
    Checkbutton,
    Entry,
    Frame,
    IntVar,
    Label,
    Radiobutton,
    StringVar,
    messagebox,
    ttk,
)

import bFileDialog
import ControllerFiles
import CNCRibbon
import Ribbon
import Settings
import Theme
import tkExtra
import Utils
from CNC import CNC
from Utils import N_

DIRTY = "#fff2b3"  # changed, not written
REFUSED = "#ffc8c8"  # written, the controller kept its value
ROW = "#f4f4f4"
DESC = "#404040"
SETTLE = 0.3  # s without replies before the view is drawn again


# =============================================================================
def _row():
    return Theme.color(ROW)


def _frame():
    return CNCRibbon.Page.frames["SettingsEditor"]


def _button(group, icon, text, command, tooltip):
    b = Ribbon.LabelButton(
        group.frame,
        image=Utils.icons[icon],
        text=text,
        compound=TOP,
        width=56,
        command=command,
        background=Ribbon._BACKGROUND,
    )
    b.pack(side=LEFT, fill=BOTH, expand=YES)
    tkExtra.Balloon.set(b, tooltip)
    group.addWidget(b)
    return b


# =============================================================================
class SettingsGroup(CNCRibbon.ButtonGroup):
    def __init__(self, master, app):
        CNCRibbon.ButtonGroup.__init__(self, master, N_("Settings"), app)
        self.label["background"] = Ribbon._BACKGROUND_GROUP2
        _button(self, "refresh", _("Read"), lambda: _frame().load(),
                _("Read the settings, their descriptions and values from "
                  "the controller ($EG, $ES, $ESH, $$)"))
        _button(self, "save32", _("Write"), lambda: _frame().writeAll(),
                _("Write all changed settings to the controller"))
        _button(self, "clean32", _("Revert"), lambda: _frame().revert(),
                _("Forget the changes not written"))


class SettingsFileGroup(CNCRibbon.ButtonGroup):
    def __init__(self, master, app):
        CNCRibbon.ButtonGroup.__init__(self, master, N_("SettingsFile"), app)
        self.label["text"] = _("Backup")
        self.label["background"] = Ribbon._BACKGROUND_GROUP2
        _button(self, "import32", _("Export"), lambda: _frame().export(),
                _("Save the values of all settings to a file"))
        _button(self, "open32", _("Restore"), lambda: _frame().restore(),
                _("Load the values of a file: the settings that differ are "
                  "marked as changed, check them, then Write"))


class ControllerFilesGroup(CNCRibbon.ButtonGroup):
    def __init__(self, master, app):
        CNCRibbon.ButtonGroup.__init__(self, master, N_("ControllerFiles"),
                                       app)
        self.label["text"] = _("Controller")
        self.label["background"] = Ribbon._BACKGROUND_GROUP2
        _button(self, "load", _("Files"),
                lambda: ControllerFiles.FilesDialog(app),
                _("Files of the controller (SD card) over FTP: upload the "
                  "program, open, run on the controller, delete"))


# =============================================================================
# One setting
# =============================================================================
class SettingRow(Frame):
    def __init__(self, master, editor, setting):
        Frame.__init__(self, master, background=_row(), borderwidth=1,
                       relief="groove", padx=6, pady=4)
        self.editor = editor
        self.setting = s = setting
        self._busy = False  # setting the widgets, not the user
        self.columnconfigure(0, weight=1)

        meta = Frame(self, background=_row())
        meta.grid(row=0, column=0, columnspan=2, sticky=NSEW)
        self._bg = [self, meta]
        title = Label(meta, text=s.name, font="TkDefaultFont 10 bold",
                      background=_row(), anchor=W, justify=LEFT)
        title.pack(side=TOP, fill=X)
        info = f"${s.id}"
        if s.unit:
            info += f"  \u00b7  {s.unit}"
        if s.min or s.max:
            if s.dtype in (Settings.STRING, Settings.PASSWORD):
                info += "  \u00b7  " + _("length {} - {}").format(
                    s.min or "0", s.max or "...")
            elif s.dtype in (Settings.INTEGER, Settings.FLOAT):
                info += f"  \u00b7  {s.min or '...'} - {s.max or '...'}"
        if s.reboot:
            info += "  \u00b7  " + _("needs a reset")
        sub = Label(meta, text=info, foreground=Theme.color("DarkBlue"),
                    background=_row(),
                    anchor=W)
        sub.pack(side=TOP, fill=X)
        self._bg += [title, sub]
        if s.description:
            d = Label(meta, text=s.description, foreground=Theme.color(DESC),
                      background=_row(), anchor=W, justify=LEFT,
                      wraplength=300)
            d.pack(side=TOP, fill=X)
            self._bg.append(d)
        self.note = Label(meta, text="", foreground=Theme.color("DarkRed"),
                          background=_row(), anchor=W, justify=LEFT)
        self._bg.append(self.note)

        self.control = Frame(self, background=_row())
        self.control.grid(row=1, column=0, sticky=W, pady=(2, 0))
        self._bg.append(self.control)
        self._build()

        self.write = Button(self, text=_("Write"), padx=4, pady=0,
                            command=lambda: editor.write([s.id]))
        self.write.grid(row=1, column=1, sticky="se")
        tkExtra.Balloon.set(self.write, _("Write ${}").format(s.id))
        self.show()

    # ----------------------------------------------------------------------
    def _build(self):
        s = self.setting
        c = self.control
        self.bits = {}
        self.var = None
        if s.dtype == Settings.BOOL:
            self.var = IntVar()
            b = Checkbutton(c, text=_("Enabled"), variable=self.var,
                            background=_row(), command=self._changed)
            b.pack(side=TOP, anchor=W)
            self._bg.append(b)
        elif s.dtype in Settings.MASKS:
            labels = s.labels(CNC.vars.get("axes"))
            cols = 3 if s.dtype == Settings.AXISMASK else 1
            n = 0
            for bit, label in enumerate(labels):
                if label == "N/A" or not label:
                    continue
                v = IntVar()
                b = Checkbutton(c, text=label, variable=v, background=_row(),
                                anchor=W, command=self._changed)
                b.grid(row=n // cols, column=n % cols, sticky=W)
                self._bg.append(b)
                self.bits[bit] = (v, b)
                n += 1
        elif s.dtype == Settings.RADIO and len(s.labels()) <= 4:
            self.var = IntVar()
            for i, label in enumerate(s.labels()):
                if label == "N/A":
                    continue
                b = Radiobutton(c, text=label, value=i, variable=self.var,
                                background=_row(), anchor=W,
                                command=self._changed)
                b.pack(side=TOP, anchor=W)
                self._bg.append(b)
        elif s.dtype == Settings.RADIO:
            self.choices = s.labels()
            self.var = StringVar()
            cb = ttk.Combobox(c, textvariable=self.var, state="readonly",
                              values=[x for x in self.choices if x != "N/A"],
                              width=28)
            cb.pack(side=TOP)
            cb.bind("<<ComboboxSelected>>", lambda e: self._changed())
        else:
            self.var = StringVar()
            e = Entry(c, textvariable=self.var, width=22,
                      show="*" if s.dtype == Settings.PASSWORD else "")
            e.pack(side=TOP)
            e.bind("<Return>", lambda ev: self.editor.write([s.id]))
            self.var.trace_add("write", lambda *a: self._changed())
            self.entry = e

    # ----------------------------------------------------------------------
    def get(self):
        """Value of the widgets, as written to the controller"""
        s = self.setting
        if s.dtype in Settings.MASKS:
            # Keep the bits that are not shown
            v = Settings.mask(self.editor.value(s.id))
            for bit, (var, _b) in self.bits.items():
                if var.get():
                    v |= 1 << bit
                else:
                    v &= ~(1 << bit)
            return str(v)
        if s.dtype == Settings.RADIO and isinstance(self.var, StringVar):
            label = self.var.get()
            return str(self.choices.index(label)) if label in \
                self.choices else self.editor.value(s.id)
        return str(self.var.get()).strip()

    def set(self, value):
        s = self.setting
        self._busy = True
        try:
            if s.dtype in Settings.MASKS:
                v = Settings.mask(value)
                for bit, (var, _b) in self.bits.items():
                    var.set(1 if v >> bit & 1 else 0)
                self._xbits()
            elif s.dtype == Settings.BOOL:
                self.var.set(Settings.mask(value) & 1)
            elif s.dtype == Settings.RADIO:
                i = Settings.mask(value)
                if isinstance(self.var, StringVar):
                    self.var.set(self.choices[i] if 0 <= i < len(
                        self.choices) else "")
                else:
                    self.var.set(i)
            else:
                self.var.set(value or "")
        finally:
            self._busy = False

    def _xbits(self):
        """Exclusive bitfield: bit 0 enables the others"""
        if self.setting.dtype != Settings.XBITFIELD or 0 not in self.bits:
            return
        on = self.bits[0][0].get()
        for bit, (var, b) in self.bits.items():
            if bit:
                if not on:
                    var.set(0)
                b.config(state=NORMAL if on else DISABLED)

    def _changed(self):
        if self._busy:
            return
        self._xbits()
        self.editor.edit(self.setting.id, self.get())
        self.show()

    # ----------------------------------------------------------------------
    def show(self, values=True):
        """Draw the value (unless being changed) and the marks"""
        editor = self.editor
        sid = self.setting.id
        edited = sid in editor.edits
        if values and not edited:
            self.set(editor.value(sid))
        refused = sid in editor.refused
        bg = Theme.color(REFUSED if refused else DIRTY if edited else ROW)
        for w in self._bg:
            try:
                w.config(background=bg)
            except Exception:
                pass
        note = editor.error.get(sid, "")
        if not note and refused:
            note = _("The controller kept {}").format(
                editor.value(sid) or _("its value"))
        self.note.config(text=note)
        if note:
            self.note.pack(side=TOP, fill=X)
        else:
            self.note.pack_forget()


# =============================================================================
# Editor
# =============================================================================
class SettingsFrame(CNCRibbon.PageFrame):
    def __init__(self, master, app):
        CNCRibbon.PageFrame.__init__(self, master, "SettingsEditor", app)
        self.edits = {}  # id: value changed, not written
        self.refused = set()  # written, the controller kept its value
        self.written = set()  # written, waiting for $$
        self.error = {}  # id: why the value can't be written
        self.rows = {}  # id: SettingRow of the form
        self.showing = None  # group id, or a search
        self._changed = None  # time of the last reply
        self._signature = None
        self.loading = False
        self._autoloaded = None  # connection read when the page was shown

        # Search and status
        top = Frame(self)
        top.pack(side=TOP, fill=X)
        Label(top, text=_("Search:")).pack(side=LEFT)
        self.search = StringVar()
        e = Entry(top, textvariable=self.search, width=14)
        e.pack(side=LEFT, padx=2)
        tkExtra.Balloon.set(e, _("Find settings by number, name or "
                                 "description"))
        self.search.trace_add("write", lambda *a: self._search())
        self.status = Label(top, text="", anchor=W)
        self.status.pack(side=LEFT, fill=X, expand=YES, padx=6)

        # Plain Grbl
        self.fallback = Frame(self)
        Label(self.fallback, justify=LEFT, wraplength=300, text=_(
            "The settings are read from a grblHAL controller: connect, "
            "then Read. Plain Grbl does not describe its settings: use the "
            "Grbl settings list of bCNC.")).pack(side=TOP, padx=10, pady=10)
        Button(self.fallback, text=_("Grbl settings list"),
               command=self.grblList).pack(side=TOP)

        # Groups and the form
        self.pane = ttk.PanedWindow(self, orient=VERTICAL)
        left = Frame(self.pane)
        self.tree = ttk.Treeview(left, show="tree", selectmode="browse",
                                 height=7)
        sb = ttk.Scrollbar(left, orient=VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side=RIGHT, fill=Y)
        self.tree.pack(side=LEFT, fill=BOTH, expand=YES)
        self.tree.bind("<<TreeviewSelect>>", self._selectGroup)
        self.pane.add(left, weight=1)

        right = Frame(self.pane)
        self.canvas = Canvas(right, highlightthickness=0)
        sb = ttk.Scrollbar(right, orient=VERTICAL,
                           command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=RIGHT, fill=Y)
        self.canvas.pack(side=LEFT, fill=BOTH, expand=YES)
        self.form = Frame(self.canvas)
        self._window = self.canvas.create_window(0, 0, anchor="nw",
                                                 window=self.form)
        self.form.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(
            self._window, width=e.width))
        for w in (self.canvas, self.form):
            w.bind("<Enter>", lambda e: self._wheel(True))
            w.bind("<Leave>", lambda e: self._wheel(False))
        self.pane.add(right, weight=5)
        self.refreshView()

    # ----------------------------------------------------------------------
    def _wheel(self, on):
        if on:
            self.canvas.bind_all("<MouseWheel>", lambda e: self._scroll(
                -1 if e.delta > 0 else 1))
            self.canvas.bind_all("<Button-4>", lambda e: self._scroll(-1))
            self.canvas.bind_all("<Button-5>", lambda e: self._scroll(1))
        else:
            for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.canvas.unbind_all(ev)

    def _scroll(self, n):
        self.canvas.yview_scroll(n * 3, "units")

    # ----------------------------------------------------------------------
    def value(self, sid):
        return Settings.table.values.get(sid, "")

    def edit(self, sid, value):
        s = Settings.table.settings[sid]
        self.refused.discard(sid)
        if s.same(value, self.value(sid)):
            self.edits.pop(sid, None)
        else:
            self.edits[sid] = value
        err = s.validate(value)
        if err and sid in self.edits:
            self.error[sid] = err
        else:
            self.error.pop(sid, None)
        self._status()

    # ----------------------------------------------------------------------
    # Commands
    # ----------------------------------------------------------------------
    def _ready(self):
        if self.app.serial is None:
            messagebox.showwarning(_("Settings"), _("Not connected"),
                                   parent=self.winfo_toplevel())
            return False
        if self.app.running:
            messagebox.showwarning(_("Settings"),
                                   _("Not while a program runs"),
                                   parent=self.winfo_toplevel())
            return False
        return True

    def load(self):
        if not self._ready():
            return
        Settings.table.clear()
        self.edits.clear()
        self.refused.clear()
        self.written.clear()
        self.error.clear()
        self.loading = True
        self._signature = None
        for cmd in Settings.loadCommands():
            self.app.sendGCode(cmd)
        self.refreshView()

    def autoload(self):
        """Page shown: read the settings of a grblHAL once a connection"""
        if (self.app.serial is not None and not self.app.running
                and self._autoloaded is not self.app.serial
                and not Settings.table.described() and not self.loading
                and (CNC.vars.get("firmware", "").lower() == "grblhal"
                     or CNC.vars.get("plugins"))):
            self._autoloaded = self.app.serial
            self.load()

    def write(self, ids):
        if not self._ready():
            return
        table = Settings.table
        bad = [sid for sid in ids if sid in self.error]
        if bad:
            messagebox.showwarning(
                _("Settings"),
                _("Not written, the value is wrong:") + "\n" + "\n".join(
                    f"${sid} {table.settings[sid].name}: {self.error[sid]}"
                    for sid in bad),
                parent=self.winfo_toplevel())
        ids = [sid for sid in ids if sid in self.edits and sid not in bad]
        if not ids:
            return
        reboot = [sid for sid in ids if table.settings[sid].reboot]
        for sid in ids:
            self.app.sendGCode(Settings.writeCommand(sid, self.edits[sid]))
            self.written.add(sid)
        self.app.sendGCode("$$")  # what the controller took
        self.status.config(text=_("Writing {} setting(s)...").format(
            len(ids)))
        if reboot:
            messagebox.showinfo(
                _("Settings"),
                _("A reset of the controller is needed for:") + "\n" +
                "\n".join(f"${sid} {table.settings[sid].name}"
                          for sid in reboot),
                parent=self.winfo_toplevel())

    def writeAll(self):
        self.write(sorted(self.edits))

    def revert(self):
        self.edits.clear()
        self.error.clear()
        self.refused.clear()
        for row in self.rows.values():
            row.show()
        self._status()

    def export(self):
        if not Settings.table.values:
            messagebox.showwarning(_("Settings"), _("Read the settings "
                                   "first"), parent=self.winfo_toplevel())
            return
        filename = bFileDialog.asksaveasfilename(
            master=self, title=_("Export settings"),
            initialfile="settings.txt",
            filetypes=[(_("Settings"), ("*.txt", "*.nc")),
                       (_("All"), "*")])
        if not filename:
            return
        with open(filename, "w") as f:
            f.write(Settings.table.export())
        self.status.config(text=_("{} settings saved to {}").format(
            len(Settings.table.values), filename))

    def restore(self):
        if not Settings.table.described():
            messagebox.showwarning(_("Settings"), _("Read the settings "
                                   "first"), parent=self.winfo_toplevel())
            return
        filename = bFileDialog.askopenfilename(
            master=self, title=_("Restore settings"),
            filetypes=[(_("Settings"), ("*.txt", "*.nc")),
                       (_("All"), "*")])
        if not filename:
            return
        with open(filename) as f:
            changes = Settings.table.restore(f.read())
        for sid, value in changes.items():
            self.edit(sid, value)
        self._signature = None
        self.refreshView()
        self.status.config(text=_(
            "{} setting(s) of the file differ: marked, Write to apply"
        ).format(len(changes)))

    def grblList(self):
        self.app.ribbon.changePage("CAM")
        self.app.tools.setActive("Controller")

    # ----------------------------------------------------------------------
    # View
    # ----------------------------------------------------------------------
    def _status(self):
        table = Settings.table
        if self.loading:
            text = _("Reading the settings...")
        elif not table.described():
            text = ""
        else:
            text = _("{} settings").format(len(table))
            if self.edits:
                text += "  \u00b7  " + _("{} changed").format(len(self.edits))
            if self.refused:
                text += "  \u00b7  " + _("{} not taken").format(
                    len(self.refused))
        self.status.config(text=text)

    def refreshView(self):
        table = Settings.table
        if not table.described():
            self.pane.pack_forget()
            self.fallback.pack(side=TOP, fill=BOTH, expand=YES)
            self._status()
            return
        self.fallback.pack_forget()
        self.pane.pack(side=TOP, fill=BOTH, expand=YES)

        signature = (tuple(sorted(table.groups)), tuple(sorted(
            (s.id, s.group) for s in table.settings.values())))
        if signature != self._signature:
            self._signature = signature
            self._fillTree()
            self._fillForm(force=True)
        else:
            for row in self.rows.values():
                row.show()
        self._status()

    def _fillTree(self):
        table = Settings.table
        keep = self.tree.selection()
        self.tree.delete(*self.tree.get_children())

        def add(parent, group, seen):
            if group.id in seen or not table.hasSettings(group.id):
                return
            seen.add(group.id)
            iid = str(group.id)
            self.tree.insert(parent, END, iid=iid, text=group.name,
                             open=parent == "")
            for child in table.children(group.id):
                add(iid, child, seen)

        seen = set()
        for g in table.roots():
            add("", g, seen)
        if table.inGroup(Settings.OTHER):
            self.tree.insert("", END, iid=str(Settings.OTHER),
                             text=_("Other"))
        if keep and self.tree.exists(keep[0]):
            self.tree.selection_set(keep[0])
        elif self.tree.get_children():
            self.tree.selection_set(self.tree.get_children()[0])

    def _selectGroup(self, event=None):
        sel = self.tree.selection()
        if sel and not self.search.get().strip():
            self.showing = int(sel[0])
            self._fillForm()

    def _search(self):
        text = self.search.get().strip()
        if text:
            self.showing = ("search", text)
            self._fillForm()
        else:
            self._selectGroup()

    def _fillForm(self, force=False):
        table = Settings.table
        if isinstance(self.showing, tuple):
            settings = table.search(self.showing[1])
            title = _("Search: {}").format(self.showing[1])
        else:
            if self.showing is None or (
                    self.showing not in table.groups
                    and self.showing != Settings.OTHER):
                sel = self.tree.selection()
                self.showing = int(sel[0]) if sel else Settings.OTHER
            settings = table.inGroup(self.showing)
            g = table.groups.get(self.showing)
            title = g.name if g else _("Other")
        ids = [s.id for s in settings]
        if not force and ids == list(self.rows) and \
                getattr(self, "_title", None) == title:
            for row in self.rows.values():
                row.show()
            return
        for w in self.form.winfo_children():
            w.destroy()
        self.rows = {}
        self._title = title
        Label(self.form, text=title, font="TkDefaultFont 12 bold",
              anchor=W).pack(side=TOP, fill=X, padx=4, pady=(4, 2))
        if not settings:
            Label(self.form, text=_("No settings")).pack(side=TOP)
        for s in settings:
            row = SettingRow(self.form, self, s)
            row.pack(side=TOP, fill=X, padx=4, pady=2)
            self.rows[s.id] = row
        self.canvas.yview_moveto(0)

    # ----------------------------------------------------------------------
    def _settle(self):
        """The replies stopped: done reading or writing"""
        table = Settings.table
        if self.written:
            # $$ came again: what is still different was not taken
            for sid in list(self.written):
                if sid in self.edits and not table.settings[sid].same(
                        self.edits[sid], self.value(sid)):
                    self.refused.add(sid)
                else:
                    self.edits.pop(sid, None)
                    self.refused.discard(sid)
            self.written.clear()
        for sid in list(self.edits):
            if table.settings[sid].same(self.edits[sid], self.value(sid)):
                del self.edits[sid]
        if table.values:
            self.loading = False
        self.refreshView()

    def poll(self):
        app = self.app
        if (not Settings.table.described() and not self.loading
                and app.serial is not None and self.winfo_ismapped()):
            self.autoload()
        if app._settingsUpdate:
            app._settingsUpdate = False
            self._changed = time.monotonic()
        if self._changed is not None and (
                time.monotonic() - self._changed > SETTLE
                and app.queue.empty()):
            self._changed = None
            self._settle()


# =============================================================================
class SettingsPage(CNCRibbon.Page):
    __doc__ = _("Controller settings, as the controller describes them")
    _name_ = N_("Settings")
    _icon_ = "grbl_settings"

    def register(self):
        self._register((SettingsGroup, SettingsFileGroup,
                        ControllerFilesGroup), (SettingsFrame,))

    def activate(self):
        _frame().autoload()
