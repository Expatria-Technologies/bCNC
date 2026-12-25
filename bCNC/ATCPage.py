"""ATC page: tool table and tool changer of the flexihal_atc grblHAL plugin.

Each button sends one plugin command (ATC.py); the controller does the motion,
measures the tools and keeps the table. The page lists the table again with
$TTLIST once the machine is Idle after anything that can change it.
"""

import threading
from tkinter import (
    BOTH,
    END,
    LEFT,
    RIGHT,
    TOP,
    W,
    X,
    YES,
    Button,
    Frame,
    Label,
    Listbox,
    messagebox,
    simpledialog,
    ttk,
)

import ATC
import CNCRibbon
import Network
import Ribbon
import Theme
import tkExtra
import ToolSync
import Utils
from CNC import CNC
from Utils import N_

GREEN = "#c8f0c8"
POCKET = "#ffe4cc"
WARN = "#ffd27f"


# =============================================================================
def _frame():
    return CNCRibbon.Page.frames["ATCTable"]


def _button(group, icon, text, command, tooltip):
    b = Ribbon.LabelButton(
        group.frame,
        image=Utils.icons[icon],
        text=text,
        compound=TOP,
        width=50,
        command=command,
        background=Ribbon._BACKGROUND,
    )
    b.pack(side=LEFT, fill=BOTH, expand=YES)
    tkExtra.Balloon.set(b, tooltip)
    group.addWidget(b)
    return b


# =============================================================================
# Tool change: the controller moves
# =============================================================================
class ATCGroup(CNCRibbon.ButtonGroup):
    def __init__(self, master, app):
        CNCRibbon.ButtonGroup.__init__(self, master, N_("ATC"), app)
        self.label["background"] = Ribbon._BACKGROUND_GROUP2
        _button(self, "endmill32", _("Load"),
                lambda: _frame().load(),
                _("Change to the selected tool (M6): the controller "
                  "returns the spindle tool and fetches this one"))
        _button(self, "home32", _("Return"),
                lambda: _frame().command(
                    ATC.cmdReturn(), _("Return the spindle tool to its "
                                       "carousel pocket?")),
                _("Return the spindle tool to its carousel pocket "
                  "($TCRETURN)"))
        _button(self, "probe32", _("Measure"),
                lambda: _frame().command(
                    ATC.cmdMeasure(), _("Measure the spindle tool on the "
                                        "toolsetter?")),
                _("Measure the spindle tool on the G59.3 toolsetter, "
                  "skipped if already measured ($TCMEASURE)"))
        _button(self, "probed32", _("Re-measure"),
                lambda: _frame().command(
                    ATC.cmdRemeasure(), _("Clear the offset of the spindle "
                                          "tool and measure it again?")),
                _("Clear the offset of the spindle tool and measure it "
                  "again ($TCREMEASURE)"))


# =============================================================================
# Tool table administration
# =============================================================================
class ToolTableGroup(CNCRibbon.ButtonGroup):
    def __init__(self, master, app):
        CNCRibbon.ButtonGroup.__init__(self, master, N_("ToolTable"), app)
        self.label["text"] = _("Tool table")
        self.label["background"] = Ribbon._BACKGROUND_GROUP2
        _button(self, "gear32", _("Refresh"), lambda: _frame().refresh(),
                _("List the tool table of the controller ($TTLIST)"))
        _button(self, "import32", _("Add"), lambda: _frame().add(),
                _("Deposit the spindle tool into the next free pocket "
                  "($TCADD)"))
        _button(self, "toolbit32", _("Register"),
                lambda: _frame().register(),
                _("Register a tool at P0 or rename it ($TTREG)"))
        _button(self, "clean32", _("Unpocket"), lambda: _frame().remove(),
                _("Clear the pocket of the selected tool, no motion: take "
                  "the tool out first ($TCRM)"))
        _button(self, "offset32", _("Clear offset"),
                lambda: _frame().clearOffset(),
                _("Clear the length offset of the selected tool ($TTCLR)"))
        _button(self, "cut32", _("Delete"), lambda: _frame().delete(),
                _("Delete the selected P0 tool from the table ($TTDEL)"))
        _button(self, "open32", _("Reload"),
                lambda: _frame().command(ATC.cmdReload()),
                _("Reload the tool table from the controller's file "
                  "($TTLOAD)"))


# =============================================================================
# Sync with the EndMill database of bCNC
# =============================================================================
class ToolSyncGroup(CNCRibbon.ButtonGroup):
    def __init__(self, master, app):
        CNCRibbon.ButtonGroup.__init__(self, master, N_("ToolSync"), app)
        self.label["text"] = _("EndMill")
        self.label["background"] = Ribbon._BACKGROUND_GROUP2
        for row, (icon, text, command, tip) in enumerate((
                ("rapid", _("Sync"), lambda: _frame().sync(),
                 _("Sync the tool table file of the controller (FTP) with "
                   "the EndMill database: the machine wins on offsets and "
                   "pockets, new end mills go to it as P0, its tools come "
                   "to bCNC")),
                ("add", _("Push new"), lambda: _frame().pushNew(),
                 _("Register the end mills the controller does not know, "
                   "with their name ($TTREG), without FTP")),
                ("load", _("Import"), lambda: _frame().importTools(),
                 _("Add the tools of the controller missing in the EndMill "
                   "database")))):
            b = Ribbon.LabelButton(
                self.frame, image=Utils.icons[icon], text=text,
                compound=LEFT, anchor=W, command=command,
                background=Ribbon._BACKGROUND)
            b.grid(row=row, column=0, padx=0, pady=0, sticky="nsew")
            tkExtra.Balloon.set(b, tip)
            self.addWidget(b)


# =============================================================================
# Table, operator prompt and job check
# =============================================================================
class ATCFrame(CNCRibbon.PageFrame):
    COLUMNS = (
        ("pocket", N_("Pocket"), 50),
        ("tool", N_("Tool"), 40),
        ("name", N_("Name"), 120),
        ("z", N_("Z offset"), 70),
        ("dia", N_("Diameter"), 60),
        ("status", N_("Status"), 110),
        ("endmill", N_("EndMill"), 150),
    )

    def __init__(self, master, app):
        CNCRibbon.PageFrame.__init__(self, master, "ATCTable", app)
        self._serial = None
        self._tool = None
        self._plugins = None
        self._sync = None  # result of the FTP sync thread

        # --- header
        self.info = Label(self, anchor=W, justify=LEFT, foreground="DarkBlue")
        self.info.pack(side=TOP, fill=X, padx=2, pady=2)

        # --- operator prompt of the tool change macros (M0)
        self.prompt = Frame(self, background=WARN)
        self.promptText = Label(self.prompt, background=WARN, anchor=W,
                                justify=LEFT, font=("Sans", 12, "bold"))
        self.promptText.pack(side=LEFT, fill=X, expand=YES, padx=4, pady=4)
        b = Button(self.prompt, text=_("Cycle start"),
                   command=self.cycleStart, background="LightGreen",
                   activebackground="LightGreen")
        b.pack(side=RIGHT, padx=4, pady=4)

        # --- table
        frame = Frame(self)
        frame.pack(side=TOP, fill=BOTH, expand=YES)
        self.tree = ttk.Treeview(frame, columns=[c[0] for c in self.COLUMNS],
                                 show="headings", selectmode="browse",
                                 height=12)
        for key, title, width in self.COLUMNS:
            self.tree.heading(key, text=_(title))
            self.tree.column(key, width=width, stretch=key == "name",
                             anchor=W if key in ("name", "status", "endmill")
                             else "e")
        self.tree.tag_configure("current", background=Theme.color(GREEN))
        self.tree.tag_configure("pocket", background=Theme.color(POCKET))
        self.tree.tag_configure("local", foreground="Gray50")
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        hb = ttk.Scrollbar(frame, orient="horizontal",
                           command=self.tree.xview)
        self.tree.configure(yscrollcommand=sb.set, xscrollcommand=hb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        hb.grid(row=1, column=0, sticky="ew")
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)
        self.tree.bind("<Double-1>", lambda e: self.register())

        # --- job pre-flight
        jf = Frame(self)
        jf.pack(side=TOP, fill=X)
        Label(jf, text=_("Tools of the job:"), anchor=W).pack(side=LEFT)
        b = Button(jf, text=_("Check job"), command=self.checkJob)
        b.pack(side=RIGHT)
        tkExtra.Balloon.set(b, _("Check the tools used by the loaded "
                                 "program against the tool table"))
        self.job = Listbox(self, height=4)
        self.job.pack(side=TOP, fill=X)

        self.refreshView()

    # ----------------------------------------------------------------------
    # Selection
    # ----------------------------------------------------------------------
    def selectedTool(self, ask=True, title=None):
        sel = self.tree.selection()
        if sel:
            return int(sel[0])
        if not ask:
            return None
        return simpledialog.askinteger(
            title or _("Tool"), _("Tool number:"), minvalue=0,
            parent=self.winfo_toplevel())

    # ----------------------------------------------------------------------
    # Commands
    # ----------------------------------------------------------------------
    def _ready(self):
        if self.app.serial is None:
            messagebox.showwarning(_("ATC"), _("Not connected"),
                                   parent=self.winfo_toplevel())
            return False
        if self.app.running:
            return False
        return True

    def command(self, cmd, confirm=None):
        if not self._ready():
            return
        if confirm and not messagebox.askokcancel(
                _("ATC"), confirm, parent=self.winfo_toplevel()):
            return
        self.app.sendGCode(cmd)
        self.app._atcRefresh = True

    def refresh(self):
        if self._ready():
            self.app.sendGCode(ATC.cmdList())

    def load(self):
        tool = self.selectedTool(title=_("Load tool"))
        if tool is None:
            return
        entry = ATC.table.get(tool)
        where = (_("from pocket {}").format(entry.pocket)
                 if entry is not None and entry.inCarousel
                 else _("hand-loaded: the controller will ask for it"))
        self.command(ATC.cmdLoad(tool),
                     _("Change to T{} ({})?").format(tool, where))

    def add(self):
        tool = CNC.vars.get("tool", 0)
        if not tool:
            messagebox.showwarning(_("ATC"), _("No tool in the spindle"),
                                   parent=self.winfo_toplevel())
            return
        entry = ATC.table.get(tool)
        name = simpledialog.askstring(
            _("Add to carousel"),
            _("Deposit T{} into the next free pocket.\nName (optional):")
            .format(tool),
            initialvalue=entry.name if entry else "",
            parent=self.winfo_toplevel())
        if name is None:
            return
        self.command(ATC.cmdAdd(tool, name) if name else ATC.cmdAdd())

    def register(self):
        tool = self.selectedTool(title=_("Register tool"))
        if tool is None:
            return
        entry = ATC.table.get(tool)
        name = simpledialog.askstring(
            _("Register tool"), _("Name of T{}:").format(tool),
            initialvalue=(entry.name if entry and entry.name
                          else self.endmillName(tool)),
            parent=self.winfo_toplevel())
        if name is None:
            return
        self.command(ATC.cmdRegister(tool, name))

    def remove(self):
        tool = self.selectedTool(title=_("Unpocket tool"))
        if tool is None:
            return
        self.command(ATC.cmdRemove(tool),
                     _("Clear the pocket of T{}? Take the tool out of the "
                       "carousel first.").format(tool))

    def clearOffset(self):
        tool = self.selectedTool(title=_("Clear offset"))
        if tool is None:
            return
        self.command(ATC.cmdClearOffset(tool),
                     _("Clear the length offset of T{}? It is measured "
                       "again at its next change.").format(tool))

    def delete(self):
        tool = self.selectedTool(title=_("Delete tool"))
        if tool is None:
            return
        self.command(ATC.cmdDelete(tool),
                     _("Delete T{} from the tool table?").format(tool))

    def cycleStart(self):
        self.app.resume()
        self.refreshView()

    # ----------------------------------------------------------------------
    # EndMill database link (CAM > EndMill), by T number
    # ----------------------------------------------------------------------
    def endmillName(self, tool):
        try:
            endmill = self.app.tools["EndMill"]
            return endmill.get(tool, "name") or ""
        except (AttributeError, KeyError, TypeError):
            return ""

    def _endmills(self):
        try:
            return self.app.tools["EndMill"]
        except (AttributeError, KeyError, TypeError):
            return None

    def _endmillsChanged(self):
        db = self._endmills()
        try:
            db.save()
            if self.app.tools.getActive() is db:
                db.populate()
        except Exception:
            pass
        self._serial = None  # draw the table again

    # ----------------------------------------------------------------------
    def sync(self):
        """FTP: merge the file of the machine with the end mills"""
        if not self._ready() or self._sync is not None:
            return
        if not ATC.controllerChanges():
            messagebox.showwarning(_("ATC"), _(
                "The controller reports no flexihal_atc tool table"),
                parent=self.winfo_toplevel())
            return
        db = self._endmills()
        cfg = Network.config()
        host = Network.hostOf(self.app.serial.port) or cfg["nethost"]
        if not host:
            messagebox.showwarning(_("ATC"), _(
                "No network host: connect over the network (File > Serial "
                "> Network)"), parent=self.winfo_toplevel())
            return
        local = ToolSync.endmills(db) if db else []
        self.info.config(text=_("Sync with {}...").format(host))
        self._sync = {}

        def work(result=self._sync):
            try:
                result["merged"], result["log"], result["backup"] = \
                    ToolSync.sync(host, cfg, local)
            except Exception as e:
                result["error"] = f"{type(e).__name__}: {e}"

        threading.Thread(target=work, daemon=True).start()

    def _syncDone(self, result):
        if "error" in result:
            messagebox.showerror(_("Tool table sync"), _(
                "FTP failed: {}").format(result["error"]),
                parent=self.winfo_toplevel())
            return
        db = self._endmills()
        imported = ToolSync.importTools(db, result["merged"]) if db else []
        if imported:
            self._endmillsChanged()
            result["log"].append(_("EndMill database: {} added or "
                                   "completed").format(len(imported)))
        self.app._atcRefresh = True  # list the live table again
        messagebox.showinfo(_("Tool table sync"), "\n".join(result["log"]),
                            parent=self.winfo_toplevel())

    def pushNew(self):
        """Register the end mills missing on the controller, no FTP"""
        if not self._ready():
            return
        db = self._endmills()
        new = ToolSync.missing(db, ATC.table) if db else []
        if not new:
            messagebox.showinfo(_("ATC"), _(
                "The controller knows all end mills"),
                parent=self.winfo_toplevel())
            return
        if not messagebox.askokcancel(_("ATC"), _(
                "Register {} end mill(s) at P0?\n").format(len(new)) +
                "\n".join(f"T{e.tool} {e.name}" for e in new),
                parent=self.winfo_toplevel()):
            return
        for e in new:
            self.app.sendGCode(ATC.cmdRegister(e.tool, e.name))
        self.app._atcRefresh = True

    def importTools(self):
        db = self._endmills()
        if db is None:
            return
        changed = ToolSync.importTools(db, ATC.table.entries())
        if changed:
            self._endmillsChanged()
        messagebox.showinfo(_("ATC"), _(
            "EndMill database: {} tool(s) added or completed").format(
            len(changed)), parent=self.winfo_toplevel())

    def endmillLabel(self, tool):
        try:
            endmill = self.app.tools["EndMill"]
            return endmill.label(tool) or ""
        except (AttributeError, KeyError, TypeError):
            return ""

    # ----------------------------------------------------------------------
    # Display
    # ----------------------------------------------------------------------
    def refreshView(self):
        tool = CNC.vars.get("tool", 0)
        plugins = tuple(CNC.vars.get("plugins") or ())
        if (self._serial != ATC.table.serial or self._tool != tool
                or self._plugins != plugins):
            self._serial = ATC.table.serial
            self._tool = tool
            self._plugins = plugins
            self._fill(tool)
        self._info(tool, plugins)
        self._prompt()

    def _fill(self, tool):
        sel = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for e in ATC.table.entries():
            if e.tool == tool and tool:
                status, tag = _("Active"), "current"
            elif e.inCarousel:
                status, tag = _("Pocket {}").format(e.pocket), "pocket"
            else:
                status, tag = _("Stored"), ""
            if not e.measured:
                status += " · " + _("unmeasured")
            self.tree.insert(
                "", END, iid=str(e.tool), tags=(tag,),
                values=(
                    f"P{e.pocket}", f"T{e.tool}", e.name,
                    f"{e.z:.3f}", f"{e.diameter:g}" if e.diameter else "",
                    status, self.endmillLabel(e.tool),
                ))
        if ATC.controllerChanges():
            db = self._endmills()
            for e in ToolSync.missing(db, ATC.table) if db else ():
                self.tree.insert(
                    "", END, iid=str(e.tool), tags=("local",),
                    values=("", f"T{e.tool}", e.name, "",
                            f"{e.diameter:g}" if e.diameter else "",
                            _("only in bCNC"), self.endmillLabel(e.tool)))
        for iid in sel:
            if self.tree.exists(iid):
                self.tree.selection_set(iid)

    def _info(self, tool, plugins):
        if not ATC.controllerChanges(plugins):
            text = _("No flexihal_atc tool table reported by the controller "
                     "($I). Connect to a FlexiHAL with the ATC plugin.")
        else:
            n = len(ATC.table)
            text = _("Spindle: T{}   ·   {} tools, {} in the carousel").format(
                tool, n, len(ATC.table.pockets()))
            if ATC.table.message:
                text += "   ·   " + ATC.table.message
            if ATC.status.changing:
                text += "   ·   " + _("tool change in progress")
            elif ATC.status.last and not ATC.status.operator:
                text += "\n" + ATC.status.last
        self.info.config(text=text)

    def _prompt(self):
        if ATC.status.operator:
            self.promptText.config(text=ATC.status.operator)
            if not self.prompt.winfo_ismapped():
                self.prompt.pack(side=TOP, fill=X, after=self.info)
        elif self.prompt.winfo_ismapped():
            self.prompt.pack_forget()

    # ----------------------------------------------------------------------
    def checkJob(self):
        lines = []
        for block in self.app.gcode.blocks:
            lines.extend(block)
        tools = ATC.jobTools(lines)
        self.job.delete(0, END)
        if not tools:
            self.job.insert(END, _("The program selects no tool"))
            return
        problems = ATC.preflight(ATC.table, tools)
        bad = {t for t, _m in problems}
        for t, msg in problems:
            self.job.insert(END, f"T{t}: {msg}")
            self.job.itemconfig(END, background=Theme.color(WARN))
        for t in tools:
            if t not in bad:
                e = ATC.table.get(t)
                where = (_("pocket {}").format(e.pocket) if e and e.pocket
                         else _("spindle"))
                self.job.insert(END, f"T{t}: " + _("ready ({})").format(where))

    # ----------------------------------------------------------------------
    # Called from the main loop
    # ----------------------------------------------------------------------
    def poll(self):
        app = self.app
        if (app._atcRefresh and app.serial is not None and not app.running
                and CNC.vars["state"] == "Idle" and app.queue.empty()):
            app._atcRefresh = False
            if ATC.controllerChanges():
                app.sendGCode(ATC.cmdList())
        if app._atcUpdate:
            app._atcUpdate = False
            self.refreshView()
        if self._sync and ("log" in self._sync or "error" in self._sync):
            result, self._sync = self._sync, None
            self._syncDone(result)
            self.refreshView()


# =============================================================================
class ATCPage(CNCRibbon.Page):
    __doc__ = _("Automatic tool changer: flexihal_atc tool table")
    _name_ = N_("ATC")
    _icon_ = "endmill"

    def register(self):
        self._register((ATCGroup, ToolTableGroup, ToolSyncGroup),
                       (ATCFrame,))
