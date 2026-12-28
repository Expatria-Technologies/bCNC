# GRBL 1.0+ motion controller plugin

import time

from ._GenericController import SPLITPAT, VARPAT
from ._GenericGRBL import _GenericGRBL
import ATC
import Settings
from CNC import CNC
import Utils

OV_FEED_100 = b"\x90"  # Extended override commands
OV_FEED_i10 = b"\x91"
OV_FEED_d10 = b"\x92"
OV_FEED_i1 = b"\x93"
OV_FEED_d1 = b"\x94"

OV_RAPID_100 = b"\x95"
OV_RAPID_50 = b"\x96"
OV_RAPID_25 = b"\x97"

OV_SPINDLE_100 = b"\x99"
OV_SPINDLE_i10 = b"\x9a"
OV_SPINDLE_d10 = b"\x9b"
OV_SPINDLE_i1 = b"\x9c"
OV_SPINDLE_d1 = b"\x9d"

OV_SPINDLE_STOP = b"\x9e"

OV_FLOOD_TOGGLE = b"\xa0"
OV_MIST_TOGGLE = b"\xa1"

JOG_CANCEL = b"\x85"
TOOL_ACK = b"\xa3"  # grblHAL: tool change acknowledged (realtime command)


class Controller(_GenericGRBL):
    def __init__(self, master):
        self.gcode_case = 0
        self.has_override = True
        self.master = master
        self._ovWait = (None, 0)  # Ov reported when stepping, until when

    def initController(self):
        # Until a status report (Bf) tells the size of its buffer
        self.rx_buffer_size = type(self).rx_buffer_size
        # Maybe another controller than before, $I tells
        CNC.vars["firmware"] = ""
        CNC.vars["plugins"] = []
        super().initController()
        # $I lists the plugins (flexihal_atc tool table), the banner may
        # have come before the port opened
        self.master._askBuild = True

    def jog(self, direction):
        # GRBL limits the feed to the max rate of each axis
        feed = Utils.getFloat("Control", "jograte", 100000)
        self.master.sendGCode(
            f"$J=G91 {self.units()} {direction} {CNC.fmt('F', feed)}")

    # The jog moving is cancelled, with the ones planned
    def jogStop(self):
        self.master.serial_write(JOG_CANCEL)

    def blocksReceive(self, line):
        return super().blocksReceive(line) or ATC.startsMacro(line)

    # grblHAL only clears it at power-up. GRBL clears it with every reset
    def keepsTLO(self):
        return CNC.vars.get("firmware", "").lower() == "grblhal"

    def toolChangeAck(self):
        # grblHAL puts aside the lines after M6 and accepts commands of the
        # user (jog, $TPW...) until the cycle start of the tool change
        self.master.serial_write(TOOL_ACK)

    def overrideSet(self):
        # The Ov of the status report lags the steps written: the next step
        # waits for it to change (5 s at most, FluidNC reports it rarely),
        # a step decided from a stale value overshot (160% instead of 150%)
        reported = (CNC.vars["OvFeed"], CNC.vars["OvRapid"],
                    CNC.vars["OvSpindle"])
        if reported == self._ovWait[0] and time.time() < self._ovWait[1]:
            return
        # Check feed
        diff = CNC.vars["_OvFeed"] - CNC.vars["OvFeed"]
        if diff == 0:
            pass
        elif CNC.vars["_OvFeed"] == 100:
            self.master.serial_write(OV_FEED_100)
        elif diff >= 10:
            self.master.serial_write(OV_FEED_i10)
        elif diff <= -10:
            self.master.serial_write(OV_FEED_d10)
        elif diff >= 1:
            self.master.serial_write(OV_FEED_i1)
        elif diff <= -1:
            self.master.serial_write(OV_FEED_d1)
        # Check rapid
        target = CNC.vars["_OvRapid"]
        current = CNC.vars["OvRapid"]
        if target == current:
            pass
        elif target == 100:
            self.master.serial_write(OV_RAPID_100)
        # FIXME: GRBL protocol does not specify 75% override command at all
        elif target == 75:
            self.master.serial_write(
                OV_RAPID_50
            )
        elif target == 50:
            self.master.serial_write(OV_RAPID_50)
        elif target == 25:
            self.master.serial_write(OV_RAPID_25)
        # Check Spindle
        diff = CNC.vars["_OvSpindle"] - CNC.vars["OvSpindle"]
        if diff == 0:
            pass
        elif CNC.vars["_OvSpindle"] == 100:
            self.master.serial_write(OV_SPINDLE_100)
        elif diff >= 10:
            self.master.serial_write(OV_SPINDLE_i10)
        elif diff <= -10:
            self.master.serial_write(OV_SPINDLE_d10)
        elif diff >= 1:
            self.master.serial_write(OV_SPINDLE_i1)
        elif diff <= -1:
            self.master.serial_write(OV_SPINDLE_d1)
        # Again after the next report until feed and spindle are reached
        # (rapid has a single step, its 75% is never reached)
        CNC.vars["_OvChanged"] = (
            CNC.vars["_OvFeed"] != CNC.vars["OvFeed"]
            or CNC.vars["_OvSpindle"] != CNC.vars["OvSpindle"])
        self._ovWait = (reported if CNC.vars["_OvChanged"] else None,
                        time.time() + 5.0)

    def parseBracketAngle(self, line, cline):
        self.master.sio_status = False
        fields = line[1:-1].split("|")
        CNC.vars["pins"] = ""

        # Report if state has changed
        if (
            CNC.vars["state"] != fields[0]
            or self.master.runningPrev != self.master.running
        ):
            self.master.controllerStateChange(fields[0])
        self.master.runningPrev = self.master.running

        self.displayState(fields[0])

        pos = None
        for field in fields[1:]:
            word = SPLITPAT.split(field)
            try:
                if word[0] in ("MPos", "WPos"):
                    # After the loop, a WCO may follow in the same report
                    pos = word[0], [float(x) for x in word[1:]]
                elif word[0] == "F":
                    CNC.vars["curfeed"] = float(word[1])
                elif word[0] == "FS":
                    CNC.vars["curfeed"] = float(word[1])
                    CNC.vars["curspindle"] = float(word[2])
                elif word[0] == "Bf":
                    CNC.vars["planner"] = int(word[1])
                    CNC.vars["rxbytes"] = int(word[2])
                    # Nothing sent waits for its ok: the free bytes are
                    # the size of the buffer (1023 on grblHAL, not 128)
                    if not cline and CNC.vars["rxbytes"] > 0:
                        self.rx_buffer_size = CNC.vars["rxbytes"]
                elif word[0] == "Ov":
                    CNC.vars["OvFeed"] = int(word[1])
                    CNC.vars["OvRapid"] = int(word[2])
                    CNC.vars["OvSpindle"] = int(word[3])
                elif word[0] == "WCO":
                    for axis, value in zip("xyzabc", word[1:]):
                        CNC.vars["wco" + axis] = float(value)
                elif word[0] == "T":
                    # grblHAL: tool in the spindle, after a change
                    tool = int(word[1])
                    if tool != CNC.vars.get("tool"):
                        CNC.vars["tool"] = tool
                        self.master._atcUpdate = True
                elif word[0] == "Pn":
                    CNC.vars["pins"] = word[1]
                    if "S" in word[1]:
                        if (CNC.vars["state"] == "Idle"
                                and not self.master.running):
                            print("Stream requested by CYCLE START "
                                  + "machine button")
                            self.master._cycleStartRun = True
                        else:
                            print(
                                "Ignoring machine stream request, "
                                + "because of state: ",
                                CNC.vars["state"],
                                self.master.running,
                            )
            except (ValueError, IndexError):
                CNC.vars["state"] = f"Garbage receive {word[0]}: {line}"
                self.master.log.put(
                    (self.master.MSG_RECEIVE, CNC.vars["state"]))
                pos = None
                break

        # The machine position, or the work one with $10=0 or 2 (#1687)
        if pos:
            kind, values = pos
            for axis, value in zip("xyzabc", values):
                wco = CNC.vars["wco" + axis]
                if kind == "MPos":
                    CNC.vars["m" + axis] = value
                    CNC.vars["w" + axis] = round(value - wco, CNC.digits)
                else:
                    CNC.vars["w" + axis] = value
                    CNC.vars["m" + axis] = round(value + wco, CNC.digits)
            self.master._posUpdate = True

        # grblHAL waits in the Tool state for a manual tool change (#1602).
        # Jogging (or its feed hold) of the user during it reports Jog (Hold),
        # the change ends with any other state (cycle start, reset, alarm)
        main_state = fields[0].split(":")[0]
        if ATC.controllerChanges():
            # flexihal_atc: the controller changes the tool (tc.macro), the
            # Tool state is no manual change: no 0xA3, nothing held back,
            # wait for it to go back to Run or Idle
            self.master._toolChange = False
            if ATC.status.update(main_state):
                self.master._atcUpdate = True
                if main_state == "Tool" and self.master._msg is None:
                    self.master._msg = _("ATC tool change")
                elif ATC.status.ownsMessage(self.master._msg):
                    self.master._msg = None
        elif main_state == "Tool":
            self.master._toolChange = True
        elif main_state not in ("Jog", "Hold"):
            self.master._toolChange = False

        # Machine is Idle buffer is empty stop waiting and go on
        if (
            self.master.sio_wait
            and not cline
            and main_state not in ("Run", "Jog", "Hold", "Tool")
        ):
            self.master.sio_wait = False
            self.master._gcount += 1

    def parseLine(self, line, cline, sline):
        # Setting descriptions of grblHAL ($EG, $ES, $ESH): hundreds of
        # lines, kept for the settings editor and not logged
        if line and Settings.table.parseLine(line):
            self.master._settingsUpdate = True
            return True
        if line[:1] == "$" and Settings.table.parseValue(line):
            # Also a value holding "ok" (a hostname...): not an ok
            self.master._settingsUpdate = True
            self.master.log.put((self.master.MSG_RECEIVE, line))
            sid, _, value = line[1:].partition("=")
            pat = VARPAT.match(line)
            CNC.vars[f"grbl_{sid}"] = (pat.group(2) if pat and pat.group(2)
                                       else value.strip())
            return True
        ok = super().parseLine(line, cline, sline)
        # Banner after connecting or a reset: $I lists the plugins, the
        # tool table of flexihal_atc is listed when one reports it
        if line.startswith("Grbl"):
            self.master._askBuild = True
            if line.startswith("GrblHAL"):
                CNC.vars["firmware"] = "grblHAL"
        return ok

    def parseBracketSquare(self, line):
        # flexihal_atc: $TTLIST replies and the plugins of $I. Before the
        # split: a tool name may hold ":" or ","
        if line.startswith("[TOOL"):
            if ATC.table.parseReply(line):
                self.master._atcUpdate = True
                return True
        elif line.startswith("[VER:"):
            CNC.vars["plugins"] = []  # $I starts: list them again
        elif line.startswith("[AXS:"):
            axes = Settings.axesOf(line)
            if axes:
                CNC.vars["axes"] = axes
            return True
        elif line.startswith("[FIRMWARE:"):
            CNC.vars["firmware"] = line[10:-1]
            return True
        elif line.startswith("[PLUGIN:"):
            name = ATC.pluginName(line)
            plugins = CNC.vars.setdefault("plugins", [])
            if name and name not in plugins:
                plugins.append(name)
                self.master._atcUpdate = True
                if name == ATC.PLUGIN_TOOLTABLE:
                    self.master.sendGCode(ATC.cmdList())
            CNC.vars["PLUGIN"] = [name or ""]
            return True
        try:
            word = SPLITPAT.split(line[1:-1])
            # [PRB:x,y,z:0] is the stale position of a failed probe
            if word[0] == "PRB" and word[-1] != "0":
                CNC.vars["prbx"] = float(word[1])
                CNC.vars["prby"] = float(word[2])
                CNC.vars["prbz"] = float(word[3])
                self.master.gcode.probe.add(
                    CNC.vars["prbx"] - CNC.vars["wcox"],
                    CNC.vars["prby"] - CNC.vars["wcoy"],
                    CNC.vars["prbz"] - CNC.vars["wcoz"],
                )
                self.master._probeUpdate = True
                CNC.vars[word[0]] = word[1:]
            if word[0] == "G92":
                CNC.vars["G92X"] = float(word[1])
                CNC.vars["G92Y"] = float(word[2])
                CNC.vars["G92Z"] = float(word[3])
                if len(word) > 4:
                    CNC.vars["G92A"] = float(word[4])
                if len(word) > 5:
                    CNC.vars["G92B"] = float(word[5])
                if len(word) > 6:
                    CNC.vars["G92C"] = float(word[6])
                CNC.vars[word[0]] = word[1:]
                self.master._gUpdate = True
            if word[0] == "G28":
                CNC.vars["G28X"] = float(word[1])
                CNC.vars["G28Y"] = float(word[2])
                CNC.vars["G28Z"] = float(word[3])
                CNC.vars[word[0]] = word[1:]
                self.master._gUpdate = True
            if word[0] == "G30":
                CNC.vars["G30X"] = float(word[1])
                CNC.vars["G30Y"] = float(word[2])
                CNC.vars["G30Z"] = float(word[3])
                CNC.vars[word[0]] = word[1:]
                self.master._gUpdate = True
            elif word[0] == "GC":
                CNC.vars["G"] = word[1].split()
                CNC.updateG()
                self.master._gUpdate = True
            elif word[0] == "TLO":
                # [TLO:z] or [TLO:x,y,z,...] (grblHAL, FluidNC)
                CNC.vars[word[0]] = word[3] if len(word) > 3 else word[-1]
                self.master._probeUpdate = True
                self.master._gUpdate = True
            elif word[0] == "MSG" and line[5:].lstrip().startswith("ATC:"):
                # (print, ATC: ...) of the tool change macros: "install
                # tool 5 and press cycle start" asks for the operator
                text = line[5:-1].strip()
                ATC.status.message(text)
                if ATC.status.operator:
                    self.master._msg = text
                self.master._atcUpdate = True
                CNC.vars[word[0]] = word[1:]
            elif word[0] == "MSG" and self.master._toolChange:
                # Show what grblHAL says during the tool change, e.g. on a
                # cycle start before the touch off: "Perform a probe with
                # $TPW first!"
                self.master._msg = line[5:-1].strip()
                CNC.vars[word[0]] = word[1:]
            else:
                CNC.vars[word[0]] = word[1:]
        except (ValueError, IndexError):
            return False
        return True
