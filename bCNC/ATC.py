"""Automatic tool changer of the flexihal_atc grblHAL plugin (dev branch).

The controller does the tool change: M6 runs tc.macro, the plugin moves the
carousel, measures the tool (P394 against G59.3) and keeps the live tool table
/tooltable.tbl. bCNC only shows the table and sends the plugin commands:
it never writes offsets, nor reads the drawbar or sensors.

    $TTLIST     [TOOLTABLE: P=pocket T=tool offsets diameter name]
                [TOOL: P1 T3 X0.000 Y0.000 Z-45.120 D6.000 ;6mm flat]
                ...
                ok

The tool table file and $TTLIST use the LinuxCNC format:
    P<pocket> T<tool> [X<off>] [Y<off>] [Z<off>] [D<dia>] [; name]
P0: known, not in the carousel (hand-loaded or in the spindle). Pn: pocket n.

The file parser/merge follow tooltable_sync.py of the plugin repository, so
bCNC and that tool agree on the file.
"""

import re

# Plugin names in $I ([PLUGIN:...])
PLUGIN_TOOLTABLE = "Tool table"
PLUGIN_ATC = "FlexiHAL ATC"

AXES = "XYZABCUVW"

# One entry of the table, as in the file or a [TOOL:...] line
TOOL_RE = re.compile(
    r"^\s*(?:P(?P<pocket>\d+)\s+)?T(?P<tool>\d+)"
    r"(?P<words>(?:\s+[A-Z][-+\d.]+)*)"
    r"\s*(?:;\s*(?P<name>.*?))?\s*$",
    re.IGNORECASE,
)
WORD_RE = re.compile(r"([A-Z])([-+]?\d*\.?\d+)", re.IGNORECASE)

# [PLUGIN:Tool table v0.04] or [PLUGIN: FlexiHAL ATC v0.03]
PLUGIN_RE = re.compile(r"^\[PLUGIN:\s*(.*?)(?:\s+v[\w.]+)?\s*\]$")


# =============================================================================
class ToolEntry:
    """A tool of the table"""

    __slots__ = ("pocket", "tool", "offset", "diameter", "name")

    def __init__(self, tool, pocket=0, offset=None, diameter=0.0, name=""):
        self.tool = int(tool)
        self.pocket = int(pocket)
        self.offset = dict(offset or {})  # axis letter -> float
        self.diameter = float(diameter)
        self.name = name

    # ----------------------------------------------------------------------
    @property
    def z(self):
        return self.offset.get("Z", 0.0)

    @property
    def inCarousel(self):
        return self.pocket > 0

    @property
    def measured(self):
        """P394 skips a tool with a non-zero Z offset"""
        return self.z != 0.0

    # ----------------------------------------------------------------------
    @classmethod
    def parse(cls, text):
        """Entry of a line "P1 T3 Z-45.12 D6 ;name", None if not one"""
        m = TOOL_RE.match(text)
        if not m:
            return None
        offset = {}
        diameter = 0.0
        for letter, value in WORD_RE.findall(m.group("words") or ""):
            letter = letter.upper()
            if letter == "D":
                diameter = float(value)
            elif letter in AXES:
                offset[letter] = float(value)
        return cls(m.group("tool"), m.group("pocket") or 0, offset,
                   diameter, (m.group("name") or "").strip())

    def format(self):
        """Line of the LinuxCNC tool table"""
        words = [f"P{self.pocket}", f"T{self.tool}"]
        words += [f"{a}{self.offset[a]:.3f}" for a in AXES
                  if a in self.offset]
        if self.diameter:
            words.append(f"D{self.diameter:.3f}")
        line = " ".join(words)
        if self.name:
            line += f" ; {self.name}"
        return line

    def __eq__(self, other):
        return (isinstance(other, ToolEntry)
                and self.format() == other.format())

    def __repr__(self):
        return f"ToolEntry({self.format()!r})"


# =============================================================================
class ToolTable:
    """Tool table of the controller, as $TTLIST last told it"""

    def __init__(self):
        self.tools = {}  # tool number -> ToolEntry
        self.loading = False  # [TOOLTABLE:] seen, entries coming
        self.message = ""  # "table is empty", "file not accessible"...
        self.serial = 0  # changed on every update, for the UI

    # ----------------------------------------------------------------------
    def clear(self):
        self.tools.clear()
        self.message = ""
        self.serial += 1

    def add(self, entry):
        self.tools[entry.tool] = entry
        self.serial += 1

    def get(self, tool):
        return self.tools.get(int(tool))

    def __len__(self):
        return len(self.tools)

    def __contains__(self, tool):
        return int(tool) in self.tools

    def entries(self):
        """Carousel pockets first (by pocket), then the others (by tool),
        as FlexiSender shows them"""
        return sorted(self.tools.values(),
                      key=lambda e: (e.pocket == 0, e.pocket, e.tool))

    def pockets(self):
        return {e.pocket: e for e in self.tools.values() if e.pocket > 0}

    def freePockets(self, count):
        used = self.pockets()
        return [p for p in range(1, count + 1) if p not in used]

    # ----------------------------------------------------------------------
    # $TTLIST replies, called by the controller parser
    # ----------------------------------------------------------------------
    def parseReply(self, line):
        """Take a [TOOLTABLE:...] or [TOOL:...] line, True if it was one"""
        if line.startswith("[TOOLTABLE:"):
            self.clear()
            self.loading = True
            return True
        if not line.startswith("[TOOL:"):
            return False
        body = line[6:-1].strip() if line.endswith("]") else line[6:].strip()
        entry = ToolEntry.parse(body)
        if entry is None:
            self.message = body  # "table is empty", "file not accessible"
            self.serial += 1
        else:
            self.add(entry)
        return True

    # ----------------------------------------------------------------------
    # Tool table file (FTP), the format of tooltable_sync.py
    # ----------------------------------------------------------------------
    @staticmethod
    def parseFile(text):
        """(entries, header lines) of the file"""
        entries = []
        headers = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith(";"):
                headers.append(line)
                continue
            entry = ToolEntry.parse(stripped)
            if entry is None:
                headers.append(line)
            else:
                entries.append(entry)
        return entries, headers

    @staticmethod
    def formatFile(entries, headers=()):
        lines = list(headers)
        lines += [e.format() for e in sorted(entries, key=lambda e: e.tool)]
        return "\n".join(lines) + "\n"

    # ----------------------------------------------------------------------
    @staticmethod
    def merge(machine, local):
        """Merge the entries of the machine and of bCNC by the rules of
        tooltable_sync.py: the machine always wins on offsets and pockets,
        tools only in bCNC go to the machine as P0 with no offset, tools
        only on the machine come to bCNC. A name only in bCNC is kept.
        Return (merged entries, log lines)"""
        log = []
        result = {e.tool: ToolEntry(e.tool, e.pocket, e.offset, e.diameter,
                                    e.name) for e in machine}
        for e in local:
            m = result.get(e.tool)
            if m is None:
                result[e.tool] = ToolEntry(e.tool, 0, {}, e.diameter, e.name)
                log.append(f"T{e.tool}: new, added to the machine as P0")
            else:
                if not m.name and e.name:
                    m.name = e.name
                    log.append(f"T{e.tool}: name '{e.name}' from bCNC")
                if not m.diameter and e.diameter:
                    m.diameter = e.diameter
                    log.append(f"T{e.tool}: diameter {e.diameter:g} "
                               "from bCNC")
        localTools = {e.tool for e in local}
        for e in machine:
            if e.tool not in localTools:
                log.append(f"T{e.tool}: only on the machine")
        return sorted(result.values(), key=lambda e: e.tool), log


# =============================================================================
# Plugin commands: one string per action, the syntax of the plugin code
# ($CMD=args, as grblHAL passes the arguments after the "=")
# =============================================================================
def _tool(tool):
    tool = int(tool)
    if tool < 0:
        raise ValueError(f"bad tool number {tool}")
    return tool


def _name(name):
    # One line, no characters ending the argument or the line
    return " ".join(str(name).replace(";", " ").replace("\n", " ").split())


def cmdLoad(tool):
    """Tool change by the controller (tc.macro)"""
    return f"M6 T{_tool(tool)}"


def cmdSetCurrent(tool):
    """Tell the controller the tool in the spindle, no motion"""
    return f"M61 Q{_tool(tool)}"


def cmdReturn():
    return "$TCRETURN"


# The "=" without argument: since build 20261204 grblHAL refuses a command that
# can take an argument sent without one (error:3), unless the plugin flags it.
# Every build accepts the "=".
def cmdAdd(tool=None, name=""):
    """Deposit the spindle tool (or tool) into the next free pocket"""
    if tool is None:
        return "$TCADD="
    cmd = f"$TCADD=T{_tool(tool)}"
    if name:
        cmd += f";{_name(name)}"
    return cmd


def cmdRemove(tool=None):
    """Clear the pocket assignment, no motion"""
    return "$TCRM=" if tool is None else f"$TCRM=T{_tool(tool)}"


def cmdMeasure():
    return "$TCMEASURE"


def cmdRemeasure():
    return "$TCREMEASURE"


def cmdClearOffset(tool=None):
    return "$TTCLR=" if tool is None else f"$TTCLR=T{_tool(tool)}"


def cmdRegister(tool, name=""):
    """Register at P0 or rename"""
    cmd = f"$TTREG=T{_tool(tool)}"
    name = _name(name).replace(",", " ")
    if name:
        cmd += f",{name}"
    return cmd


def cmdDelete(tool):
    return f"$TTDEL=T{_tool(tool)}"


def cmdReload():
    return "$TTLOAD="


def cmdList():
    return "$TTLIST="


# Commands after which the table may have changed: list it again
M6PAT = re.compile(r"(?<![A-Z\d.])M0*6(?![\d.])|(?<![A-Z\d.])M61(?![\d.])",
                   re.IGNORECASE)


# Commands answered with ok before their macro starts (G65 P391, P394): a line
# received meanwhile breaks the macro, the tool stays in the spindle while the
# table already has it in the pocket
MACROPAT = re.compile(r"^\$TC(ADD|RETURN|MEASURE|REMEASURE)\b", re.IGNORECASE)


def startsMacro(cmd):
    return MACROPAT.match(cmd.strip()) is not None


def changesTable(cmd):
    cmd = cmd.strip().upper()
    if cmd.startswith(("$TC", "$TT")):
        return not cmd.startswith(("$TTLIST", "$TTINDEX"))
    return bool(M6PAT.search(cmd))


# =============================================================================
class Status:
    """What the controller tells about the tool change in progress"""

    OPERATOR = re.compile(r"cycle\s*start", re.IGNORECASE)

    def __init__(self):
        self.reset()

    def reset(self):
        self.state = ""  # main state of the last status report
        self.changing = False  # Tool state: the controller changes a tool
        self.last = ""  # last ATC: message of the macros
        self.operator = ""  # message asking the operator, until resumed
        self._held = False

    def message(self, text):
        self.last = text
        if self.OPERATOR.search(text):
            self.operator = text
            self._held = False

    def update(self, state):
        """Main state of a status report, True if it changed what to show"""
        changed = False
        if state == "Hold":
            self._held = True
        elif self.operator and self._held:
            # cycle start after the operator action
            self.operator = ""
            self._held = False
            changed = True
        changing = state == "Tool"
        if changing != self.changing:
            self.changing = changing
            changed = True
        if state != self.state:
            self.state = state
        return changed

    def resumed(self):
        self.operator = ""
        self._held = False

    def ownsMessage(self, msg):
        """msg is one this status put in the state box"""
        return msg is not None and (msg == _("ATC tool change")
                                    or (msg.startswith("ATC:")
                                        and not self.operator))


def controllerChanges(plugins=None):
    """True when the flexihal_atc plugin does the tool changes"""
    if plugins is None:
        from CNC import CNC
        plugins = CNC.vars.get("plugins") or []
    return PLUGIN_ATC in plugins or PLUGIN_TOOLTABLE in plugins


def toolPolicy(policy):
    """Tool policy to use for a program. "Ignore M6 commands" is the default
    and also what older settings hold, but with the tool changer the program
    would go on with the wrong tool: send M6"""
    from CNC import CNC
    plugins = CNC.vars.get("plugins") or []
    # Both: only then M6 runs tc.macro
    if policy == 1 and PLUGIN_ATC in plugins and PLUGIN_TOOLTABLE in plugins:
        return 0
    return policy


# The table of the controller, filled by the parser of the controller
table = ToolTable()
status = Status()


# =============================================================================
def jobTools(lines):
    """Tool numbers selected by T words of a program, in order of use"""
    tools = []
    pat = re.compile(r"T\s*(\d+)", re.IGNORECASE)
    for line in lines:
        code = re.sub(r"\(.*?\)|;.*", "", line)
        for m in pat.finditer(code):
            t = int(m.group(1))
            if t not in tools:
                tools.append(t)
    return tools


def preflight(table, tools):
    """Problems of the tools of a job: list of (tool, message)"""
    problems = []
    for t in tools:
        if t == 0:
            continue
        e = table.get(t)
        if e is None:
            problems.append((t, _("not in the tool table")))
            continue
        if not e.inCarousel:
            problems.append((t, _("hand-loaded: the job stops for the "
                                  "operator")))
        if not e.measured:
            problems.append((t, _("not measured: it is probed at the "
                                  "change")))
    return problems


def pluginName(line):
    """Plugin name of a [PLUGIN:...] line of $I, None if not one"""
    m = PLUGIN_RE.match(line.strip())
    return m.group(1).strip() if m else None
