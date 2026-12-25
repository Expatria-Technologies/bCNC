"""Settings of a grblHAL controller, as the controller describes them.

grblHAL lists its setting groups with $EG, every setting with its group,
datatype, format, range and flags with $ES, the same with the description
with $ESH, and the values with $$. The settings editor (SettingsPage.py) is
built from this, so plugin settings (the ATC's $953-$962...) appear with no
change here. The replies are recognized by their shape, in any order:

  [SETTINGGROUP:id|parent|name]                                       $EG
  [SETTING:id|group|name|unit|datatype|format|min|max|reboot|null]    $ES
  id<TAB>name<TAB>unit<TAB>datatype<TAB>format<TAB>description<TAB>min<TAB>max
                                                                      $ESH
  $id=value                                                           $$

Plain Grbl 1.1 answers $EG with an error: then nothing is known and the
fixed list of CAM > Config > Controller is used instead.
"""

import re

# Datatypes, numbered as in $ES (setting_datatype_to_external of grblHAL)
BOOL = 0
BITFIELD = 1
XBITFIELD = 2
RADIO = 3
AXISMASK = 4
INTEGER = 5
FLOAT = 6
STRING = 7
PASSWORD = 8
IPV4 = 9

# $ESH names them
ESH_TYPES = {
    "bool": BOOL,
    "boolean": BOOL,
    "bitfield": BITFIELD,
    "xbitfield": XBITFIELD,
    "radiobuttons": RADIO,
    "axismask": AXISMASK,
    "integer": INTEGER,
    "float": FLOAT,
    "decimal": FLOAT,
    "string": STRING,
    "password": PASSWORD,
    "ipv4": IPV4,
}

MASKS = (BITFIELD, XBITFIELD, AXISMASK)
NUMERIC = (BOOL, BITFIELD, XBITFIELD, RADIO, AXISMASK, INTEGER, FLOAT)
OTHER = -1  # group of the settings of no listed group

VALUEPAT = re.compile(r"^\$(\d+)=(.*)$")
IPV4PAT = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")
AXES = "XYZABCUVW"


# =============================================================================
class Group:
    def __init__(self, gid, parent, name):
        self.id = gid
        self.parent = parent
        self.name = name

    def __repr__(self):
        return f"Group({self.id}, {self.parent}, {self.name!r})"


# =============================================================================
class Setting:
    def __init__(self, sid):
        self.id = sid
        self.group = OTHER
        self.name = f"${sid}"
        self.unit = ""
        self.dtype = STRING
        self.format = ""
        self.description = ""
        self.min = ""
        self.max = ""
        self.reboot = False
        self.nullok = False

    # ----------------------------------------------------------------------
    def labels(self, axes=None):
        """Labels of the bits or choices, "N/A" for a bit with no use. An
        axis mask lists the axes of the machine"""
        if self.dtype == AXISMASK:
            if self.format and self.format != "axes":
                return [s.strip() for s in self.format.split(",")]
            return [f"{a} axis" for a in (axes or "XYZ")]
        if self.dtype in (BITFIELD, XBITFIELD, RADIO) and self.format:
            return [s.strip() for s in self.format.split(",")]
        return []

    # ----------------------------------------------------------------------
    def validate(self, value):
        """None if value can be written, else why not"""
        value = value.strip()
        if value == "":
            if self.nullok or self.dtype in (STRING, PASSWORD):
                return self._length(value)
            return _("A value is needed")
        if self.dtype in (INTEGER, FLOAT, RADIO, BOOL) or self.dtype in MASKS:
            try:
                number = float(value) if self.dtype == FLOAT else int(value)
            except ValueError:
                return (_("Not a number") if self.dtype == FLOAT
                        else _("Not a whole number"))
            for limit, bad in ((self.min, lambda m: number < m),
                               (self.max, lambda m: number > m)):
                try:
                    if limit != "" and bad(float(limit)):
                        return _("Out of range {} - {}").format(
                            self.min or "...", self.max or "...")
                except ValueError:
                    pass
            if self.dtype == BOOL and number not in (0, 1):
                return _("0 or 1")
            if self.dtype == RADIO and not (
                    0 <= number < max(1, len(self.labels()))):
                return _("Not one of the choices")
            return None
        if self.dtype == IPV4:
            m = IPV4PAT.match(value)
            if not m or any(int(b) > 255 for b in m.groups()):
                return _("Not an IPv4 address")
            return None
        return self._length(value)

    def _length(self, value):
        """String and password settings: min and max are lengths"""
        try:
            if self.max != "" and len(value) > int(float(self.max)):
                return _("At most {} characters").format(self.max)
            if self.min != "" and len(value) < int(float(self.min)):
                return _("At least {} characters").format(self.min)
        except ValueError:
            pass
        return None

    # ----------------------------------------------------------------------
    def same(self, a, b):
        """Two values are the same setting: "5" and "5.000" are"""
        if a is None or b is None:
            return a is b
        a = a.strip()
        b = b.strip()
        if a == b:
            return True
        if self.dtype in NUMERIC:
            try:
                return float(a) == float(b)
            except ValueError:
                return False
        return False

    def __repr__(self):
        return f"Setting({self.id}, {self.name!r})"


# =============================================================================
class SettingsTable:
    def __init__(self):
        self.clear()

    def clear(self):
        self.groups = {}  # id: Group
        self.settings = {}  # id: Setting
        self.values = {}  # id: value as the controller reports it
        self.serial = 0  # changes with any reply, to redraw

    def __len__(self):
        return len(self.settings)

    def described(self):
        """The controller described its settings: grblHAL"""
        return bool(self.settings)

    # ----------------------------------------------------------------------
    def setting(self, sid):
        s = self.settings.get(sid)
        if s is None:
            s = self.settings[sid] = Setting(sid)
        return s

    # ----------------------------------------------------------------------
    # Replies
    # ----------------------------------------------------------------------
    def parseLine(self, line):
        """A line of $EG, $ES or $ESH: True when taken. Values ($$) are taken
        by parseValue(), they are logged and also kept in CNC.vars"""
        if line.startswith("[SETTINGGROUP:"):
            return self.parseGroup(line)
        if line.startswith("[SETTING:"):
            return self.parseES(line)
        if "\t" in line:
            return self.parseESH(line)
        return False

    def parseGroup(self, line):
        p = line[14:].rstrip("]").split("|")
        try:
            gid = int(p[0])
            parent = int(p[1])
        except (ValueError, IndexError):
            return False
        self.groups[gid] = Group(gid, parent, p[2] if len(p) > 2 else str(gid))
        self.serial += 1
        return True

    def parseES(self, line):
        p = line[9:].rstrip("]").split("|")
        try:
            s = self.setting(int(p[0]))
            s.group = int(p[1])
        except (ValueError, IndexError):
            return False
        p += [""] * (10 - len(p))
        s.name = p[2] or s.name
        s.unit = p[3]
        try:
            s.dtype = int(p[4])
        except ValueError:
            pass
        s.format = p[5]
        s.min = p[6]
        s.max = p[7]
        s.reboot = p[8] == "1"
        s.nullok = p[9] == "1"
        self.serial += 1
        return True

    def parseESH(self, line):
        p = line.split("\t")
        if p[0] == "$-Code":
            return True  # header
        try:
            sid = int(p[0])
        except ValueError:
            return False
        p += [""] * (10 - len(p))
        known = sid in self.settings
        s = self.setting(sid)
        s.description = p[5].replace("\\n", "\n").strip()
        if not known:
            # $ES not (yet) seen: what $ESH tells. $ES is more exact: an
            # axis mask is a bitfield here, the unit of a mask is "mask"
            s.name = p[1] or s.name
            s.unit = "" if p[2] in ("mask", "boolean") else p[2]
            s.dtype = ESH_TYPES.get(p[3].lower(), STRING)
            if s.dtype == BITFIELD and p[4] == "axes":
                s.dtype = AXISMASK
            s.format = p[4]
            s.min = p[6]
            s.max = p[7]
            s.reboot = p[8] == "1"
            s.nullok = p[9] == "1"
        self.serial += 1
        return True

    def parseValue(self, line):
        m = VALUEPAT.match(line)
        if not m:
            return False
        self.values[int(m.group(1))] = m.group(2).strip()
        self.serial += 1
        return True

    # ----------------------------------------------------------------------
    # Views
    # ----------------------------------------------------------------------
    def groupOf(self, s):
        return s.group if s.group in self.groups else OTHER

    def inGroup(self, gid):
        return sorted((s for s in self.settings.values()
                       if self.groupOf(s) == gid), key=lambda s: s.id)

    def children(self, gid):
        """Groups under gid, by name. The root (0) is its own parent"""
        return sorted((g for g in self.groups.values()
                       if g.parent == gid and g.id != gid),
                      key=lambda g: g.name.lower())

    def hasSettings(self, gid, _seen=None):
        """gid or a group under it has settings"""
        seen = _seen or set()
        if gid in seen:
            return False
        seen.add(gid)
        if self.inGroup(gid):
            return True
        return any(self.hasSettings(g.id, seen) for g in self.children(gid))

    def roots(self):
        """Top groups: children of the root (0) or of an unknown parent.
        The root itself only when it holds settings"""
        top = [g for g in self.groups.values() if g.id != 0 and (
               g.parent == 0 or g.parent == g.id
               or g.parent not in self.groups)]
        top.sort(key=lambda g: g.name.lower())
        if 0 in self.groups and self.inGroup(0):
            top.insert(0, self.groups[0])
        return top

    def search(self, text):
        text = text.strip().lower().lstrip("$")
        if not text:
            return []
        return sorted((s for s in self.settings.values()
                       if text in s.name.lower()
                       or text.isdigit() and str(s.id).startswith(text)
                       or text in s.description.lower()),
                      key=lambda s: s.id)

    # ----------------------------------------------------------------------
    # Export and restore
    # ----------------------------------------------------------------------
    def export(self):
        """$id=value lines, with the name as a comment"""
        lines = []
        for sid in sorted(self.values):
            s = self.settings.get(sid)
            if s is not None and s.dtype == PASSWORD:
                continue  # the controller does not tell it
            name = f"  ({s.name})" if s is not None else ""
            lines.append(f"${sid}={self.values[sid]}{name}")
        return "\n".join(lines) + "\n"

    def restore(self, text):
        """{id: value} of an export that differ from the controller.
        Unknown settings are left out"""
        changes = {}
        for line in text.splitlines():
            line = line.strip()
            if "  (" in line:
                line = line[: line.index("  (")]
            m = VALUEPAT.match(line)
            if not m:
                continue
            sid = int(m.group(1))
            value = m.group(2).strip()
            s = self.settings.get(sid)
            if s is None or s.dtype == PASSWORD:
                continue
            if not s.same(value, self.values.get(sid)):
                changes[sid] = value
        return changes


def mask(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def axesOf(line):
    """[AXS:4:XYZA] of $I: the axis letters"""
    p = line[1:-1].split(":")
    return p[2] if len(p) > 2 and p[2] else None


def loadCommands():
    return ("$EG", "$ES", "$ESH", "$$")


def writeCommand(sid, value):
    return f"${sid}={value.strip()}"


table = SettingsTable()
