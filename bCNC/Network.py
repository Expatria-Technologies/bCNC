"""Network connection to a grblHAL controller (FlexiHAL): WebSocket for the
stream (transport/protocol_ws.py) and FTP for files such as the tool table.

The controller can't be asked anything before the connection is open, so the
user enters the host; the ports and the FTP login have the usual grblHAL
defaults and are kept in bCNC.ini [Connection]. Once connected, $NETIF (or
$307/$308) tells the ports in use, netifPorts() reads its line.
"""

import re
import urllib.parse as urlparse

from tkinter import (
    E,
    EW,
    LEFT,
    RIGHT,
    W,
    X,
    Button,
    Entry,
    Frame,
    Label,
    Toplevel,
)

import tkExtra
import Utils

SECTION = "Connection"
DEFAULTS = {
    "nethost": "",
    "wsport": 81,  # grblHAL $307
    "ftpport": 21,  # grblHAL $308
    "ftpuser": "anonymous",
    "ftppass": "",
    "tooltable": "/tooltable.tbl",
}
MAX_RECENT = 8


# -----------------------------------------------------------------------------
def config():
    """Network settings as a dict"""
    cfg = {}
    for key, default in DEFAULTS.items():
        if isinstance(default, int):
            cfg[key] = Utils.getInt(SECTION, key, default)
        else:
            cfg[key] = Utils.getStr(SECTION, key, default)
    return cfg


def saveConfig(cfg):
    for key, default in DEFAULTS.items():
        value = cfg.get(key, default)
        if isinstance(default, int):
            Utils.setStr(SECTION, key, str(int(value)))
        else:
            Utils.setStr(SECTION, key, str(value))
    addRecent(cfg.get("nethost", ""))


# -----------------------------------------------------------------------------
def wsUrl(host, port=DEFAULTS["wsport"]):
    """ws:// URL of a host (an IPv6 address in brackets)"""
    host = host.strip()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"ws://{host}:{int(port)}"


def hostOf(url):
    """Host of a ws:// or wss:// URL, None for any other port"""
    parts = urlparse.urlsplit(str(url))
    if parts.scheme.lower() not in ("ws", "wss"):
        return None
    return parts.hostname


# -----------------------------------------------------------------------------
def recentHosts():
    hosts = Utils.getStr(SECTION, "nethosts", "")
    return [h for h in hosts.split(",") if h]


def addRecent(host):
    host = host.strip()
    if not host:
        return
    hosts = [host] + [h for h in recentHosts() if h != host]
    Utils.setStr(SECTION, "nethosts", ",".join(hosts[:MAX_RECENT]))


def recentUrls():
    """ws:// URLs of the hosts used last, for the port list"""
    port = config()["wsport"]
    return [wsUrl(h, port) for h in recentHosts()]


# -----------------------------------------------------------------------------
NETIF_PORTS = re.compile(r"Listening=([\d,]+)")


def netifPorts(line):
    """Ports of a $NETIF line, e.g.
    'IF=ETH0 IP=192.168.1.50 MAC=... Listening=21,23,80,81' -> [21,23,80,81]
    """
    m = NETIF_PORTS.search(line)
    if not m:
        return []
    return [int(p) for p in m.group(1).split(",") if p]


# =============================================================================
# Dialog: host, ports and FTP login of the controller
# =============================================================================
class NetworkDialog(Toplevel):
    FIELDS = (
        ("nethost", "str", _("Host (IP or name):")),
        ("wsport", "int", _("WebSocket port ($307):")),
        ("ftpport", "int", _("FTP port ($308):")),
        ("ftpuser", "str", _("FTP user:")),
        ("ftppass", "password", _("FTP password:")),
        ("tooltable", "str", _("Tool table file:")),
    )

    def __init__(self, master, cfg=None):
        Toplevel.__init__(self, master)
        self.title(_("Network connection"))
        self.transient(master)
        self.cfg = dict(cfg or config())
        self.result = None
        self.entries = {}

        Label(self, text=_(
            "Controller on the network (grblHAL WebSocket and FTP).\n"
            "The defaults are grblHAL's; after connecting $NETIF "
            "lists the ports in use."),
            justify=LEFT).grid(row=0, column=0, columnspan=2, sticky=W,
                               padx=5, pady=5)

        for row, (key, kind, label) in enumerate(self.FIELDS, 1):
            Label(self, text=label).grid(row=row, column=0, sticky=E, padx=5)
            if kind == "int":
                w = tkExtra.IntegerEntry(self, width=8)
            elif kind == "password":
                w = Entry(self, show="*")
            else:
                w = Entry(self)
            w.insert(0, str(self.cfg.get(key, DEFAULTS[key])))
            w.grid(row=row, column=1, sticky=EW, padx=5, pady=1)
            self.entries[key] = w
        self.grid_columnconfigure(1, weight=1)

        frame = Frame(self)
        Button(frame, text=_("Cancel"), command=self.cancel).pack(
            side=RIGHT, padx=5, pady=5)
        Button(frame, text=_("Ok"), command=self.ok).pack(
            side=RIGHT, pady=5)
        frame.grid(row=len(self.FIELDS) + 1, column=0, columnspan=2,
                   sticky=EW)

        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)
        self.entries["nethost"].focus_set()

    # ----------------------------------------------------------------------
    def ok(self, event=None):
        cfg = {}
        for key, kind, _label in self.FIELDS:
            value = self.entries[key].get().strip()
            if kind == "int":
                try:
                    value = int(value)
                except ValueError:
                    value = DEFAULTS[key]
                if not 0 < value < 65536:
                    value = DEFAULTS[key]
            cfg[key] = value
        if not cfg["nethost"]:
            self.entries["nethost"].focus_set()
            return
        self.result = cfg
        self.destroy()

    def cancel(self, event=None):
        self.destroy()

    # ----------------------------------------------------------------------
    def show(self):
        """Wait for the dialog, return the settings or None"""
        self.wait_visibility()
        self.grab_set()
        self.wait_window()
        return self.result
