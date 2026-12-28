"""End-to-end: the ATC support against the real flexihal_atc plugin, compiled
into the grblHAL simulator. Skipped unless GRBLHAL_ATC_SIM is its build
directory:

    git clone --recursive \
        https://github.com/Expatria-Technologies/grblhal_simulator
    cmake -S grblhal_simulator/flexihal -B grblhal_simulator/build-flexihal
    cmake --build grblhal_simulator/build-flexihal --target grblHAL_sim
    GRBLHAL_ATC_SIM=$PWD/grblhal_simulator/build-flexihal python -m unittest \
        discover -s unittests/integration -p test_atc_grblhal.py -v

The macros are the test ones of the plugin: no carousel nor toolsetter, a tool
measures -50."""
import os
import shlex
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import test_streaming as ts  # noqa: E402

import ATC  # noqa: E402
import Settings  # noqa: E402
from CNC import CNC  # noqa: E402

SIM_DIR = os.environ.get("GRBLHAL_ATC_SIM")
TABLE = """P1 T1 Z-40.500 D6.000 ;6MM FLAT
P2 T2 Z-38.250 D3.000 ;3MM BALL
P0 T3 ;DRILL
"""


@unittest.skipUnless(SIM_DIR, "GRBLHAL_ATC_SIM not set")
class GrblHalAtcTest(ts.SimulatorTestCase):
    def simulator(self):
        # Its own SD card and settings for every test
        self.card = tempfile.TemporaryDirectory()
        self.addCleanup(self.card.cleanup)
        sd = os.path.join(self.card.name, "sd")
        shutil.copytree(os.path.join(SIM_DIR, "sd"), sd)
        with open(os.path.join(sd, "tooltable.tbl"), "w") as f:
            f.write(TABLE)
        return "exec " + shlex.join([
            os.path.join(os.path.abspath(SIM_DIR), "grblHAL_sim"),
            "-n", "-b", os.devnull, "-d", sd,
            "-e", os.path.join(self.card.name, "EEPROM.DAT")])

    def setUp(self):
        self.addCleanup(self._resetAtc)
        self.addCleanup(setattr, CNC, "toolPolicy", CNC.toolPolicy)
        CNC.toolPolicy = 0  # Send M6 commands
        self._resetAtc()
        super().setUp()
        self.connect()
        self.assertTrue(self.s.waitFor(lambda: len(ATC.table) == 3, 10),
                        f"no tool table, rx={self.s.received[-9:]}")
        # Homing without switches: $H only sets the position
        for line in ("$22=33", "$44=0", "$45=0", "$46=0", "$H",
                     "G21 G90 G54"):
            self.s.sendGCode(line)
        self.idle()
        self.s.errors.clear()  # a new EEPROM: error:7
        self.s.sent.clear()

    def _resetAtc(self):
        # Leave no plugins behind: they turn off bCNC's manual tool change
        CNC.vars["plugins"] = []
        CNC.vars["tool"] = 0
        ATC.table.clear()
        ATC.status.reset()
        Settings.table.clear()

    def idle(self, timeout=10):
        self.assertTrue(self.s.waitFor(
            lambda: self.s.queue.empty() and not self.s.sline, timeout),
            self.s.sline)
        self.s.waitFor(lambda: False, 0.4)  # a status after the last ok
        self.assertTrue(self.s.waitFor(
            lambda: CNC.vars["state"] == "Idle", 10), CNC.vars["state"])

    def refresh(self):
        """What the ATC page does once Idle after a change"""
        self.idle()
        ATC.table.clear()
        self.s.sendGCode(ATC.cmdList())
        self.assertTrue(self.s.waitFor(lambda: len(ATC.table), 10),
                        self.s.received[-5:])
        self.idle()

    def wait_run_end(self):
        self.assertTrue(self.s.waitFor(lambda: not self.s.running, 30),
                        "run did not end")

    def wait_tool(self, tool):
        self.assertTrue(self.s.waitFor(
            lambda: CNC.vars["tool"] == tool, 10), CNC.vars["tool"])

    def test_plugins_and_table(self):
        self.assertTrue(ATC.controllerChanges())
        self.assertEqual(CNC.vars["firmware"], "grblHAL")
        tool = ATC.table.get(2)
        self.assertEqual((tool.pocket, tool.z, tool.diameter, tool.name),
                         (2, -38.25, 3.0, "3MM BALL"))

    # The simulated button input reads low, as if pressed, and is not enabled
    def test_drawbar_stays_closed_at_startup(self):
        self.s.waitFor(lambda: False, 1.5)
        self.assertNotIn("Drawbar Open", "\n".join(self.s.received))

    def test_first_change_to_a_tool_not_in_the_table(self):
        self.s.sendGCode(ATC.cmdLoad(9))
        self.assertTrue(self.s.waitFor(lambda: ATC.status.operator, 10),
                        self.s.received[-5:])
        self.s.pause()
        self.wait_tool(9)

    def test_carousel_change_in_a_program(self):
        self.load_program(["G21 G90 G54", "G0 X2", "M6 T2", "G0 X4",
                           "M6 T1", "G0 X5"])
        self.s.runProgram()
        self.wait_run_end()
        self.assertEqual(self.s.errors, [])
        self.assertEqual(self.s.toolAcks, 0)  # no manual protocol
        self.assertEqual(self.motions(), ["G0X2", "G0X4", "G0X5"])
        self.wait_tool(1)
        self.idle()
        self.assertEqual(self.machine_position()[0], 5.0)
        text = "\n".join(self.s.received)
        self.assertIn("returning T2.000 to pocket 2.000", text)
        self.refresh()
        # Unlike a tool table of LinuxCNC, a tool keeps its pocket
        self.assertEqual(ATC.table.get(1).pocket, 1)
        self.assertEqual(ATC.table.get(2).pocket, 2)

    # The policy of bCNC.ini, and of settings saved with it
    def test_default_policy_sends_m6(self):
        CNC.toolPolicy = 1
        self.load_program(["G21 G90 G54", "M6 T2", "G0 X4"])
        self.s.runProgram()
        self.wait_run_end()
        self.assertEqual(self.s.errors, [])
        self.assertIn("M6T2", self.s.sent)
        self.wait_tool(2)

    # The offset before the run, of another tool, was set again
    def test_stop_keeps_the_offset_of_the_new_tool(self):
        self.s.sendGCode(ATC.cmdLoad(1))
        self.wait_tool(1)
        self.idle()
        self.s.sendGCode("$#")
        self.idle()
        self.assertEqual(float(CNC.vars["TLO"]), -40.5)
        self.load_program(["G21 G90 G54", "M6 T2"]
                          + [f"G1 X{i % 2 * 50} F600" for i in range(50)])
        self.s.received.clear()
        self.s.runProgram()
        self.assertTrue(self.s.waitFor(
            lambda: "tool change complete" in "\n".join(self.s.received), 10))
        self.assertTrue(self.s.waitFor(
            lambda: CNC.vars["state"] == "Run" and CNC.vars["mx"] > 0, 10))
        self.s.waitFor(lambda: False, 0.5)
        z = CNC.vars["wz"]
        self.s.stopRun()
        self.idle()
        self.s.sendGCode("$#")
        self.idle()
        self.assertEqual(float(CNC.vars["TLO"]), -38.25)
        self.assertEqual(CNC.vars["wz"], z)
        self.assertFalse([x for x in self.s.sent if "G43.1" in x.upper()])
        self.assertEqual(self.s.errors, [])

    # The old tool is put away, else the next change would return it again
    def test_failed_fetch_leaves_t0(self):
        with open(os.path.join(self.card.name, "sd", "P390.macro"), "w") as f:
            f.write("G1 X1 F0\nM99\n")
        for tool in (1, 3):  # from a pocket, by hand
            self.s.sendGCode(ATC.cmdSetCurrent(tool))
            self.wait_tool(tool)
            self.s.sendGCode(ATC.cmdLoad(2))
            if tool == 3:
                self.assertTrue(self.s.waitFor(
                    lambda: ATC.status.operator, 10), self.s.received[-5:])
                self.s.pause()
            self.assertTrue(self.s.waitFor(lambda: self.s.errors, 10))
            self.wait_tool(0)
            self.idle()
            self.s.errors.clear()
            self.s.sendGCode("$G")  # else G-code is refused after an error

    # After a restart the tool is known, but its offset is not active
    def test_startup_macro_activates_the_offset(self):
        self.s.sendGCode(ATC.cmdSetCurrent(1))
        self.wait_tool(1)
        self.idle()
        self.assertIn("G49", self.modes())
        self.s.sendGCode("G65 P200")
        self.idle()
        self.assertIn("G43", self.modes())
        self.s.received.clear()
        self.s.sendGCode("$#")
        self.idle()
        self.assertIn("[TLO:0.000,0.000,-40.500]", self.s.received)
        self.assertEqual(self.s.errors, [])

    def test_hand_loaded_tool_asks_operator(self):
        self.load_program(["G21 G90 G54", "M6 T3", "G0 X5"])
        self.s.runProgram()
        self.assertTrue(self.s.waitFor(lambda: ATC.status.operator, 10),
                        self.s.received[-5:])
        self.assertIn("install tool 3", ATC.status.operator.lower())
        self.assertTrue(self.s.waitFor(
            lambda: CNC.vars["state"].startswith("Hold"), 5),
            CNC.vars["state"])
        self.assertEqual(self.motions(), [])  # held during the change
        self.s.pause()  # Pause/Resume button: cycle start, not feed hold
        self.wait_run_end()
        self.assertEqual(self.s.errors, [])
        self.assertEqual(self.motions(), ["G0X5"])
        self.assertTrue(self.s.waitFor(
            lambda: not ATC.status.operator, 5), ATC.status.operator)
        self.wait_tool(3)
        self.refresh()
        self.assertEqual(ATC.table.get(3).z, -50.0)  # measured

    def test_register_rename_delete(self):
        self.s.sendGCode(ATC.cmdRegister(9, "Engraver V"))
        self.refresh()
        self.assertEqual(ATC.table.get(9).name, "Engraver V")  # as typed
        self.s.sendGCode(ATC.cmdDelete(9))
        self.s.sendGCode(ATC.cmdClearOffset(1))
        self.s.sendGCode(ATC.cmdReload())
        self.refresh()
        self.assertNotIn(9, ATC.table)
        self.assertEqual(ATC.table.get(1).z, 0.0)
        self.assertEqual(self.s.errors, [])

    def test_add_and_remove(self):
        for cmd in (ATC.cmdAdd(), ATC.cmdAdd(3, "Big Drill")):
            self.s.sendGCode(ATC.cmdSetCurrent(3))
            self.wait_tool(3)
            self.s.sendGCode(cmd)
            # A line at once behind it: it waits, else the plugin's macro
            # fails and the tool stays in the spindle
            self.s.sendGCode(ATC.cmdList())
            self.wait_tool(0)
            self.refresh()
            self.assertEqual(ATC.table.get(3).pocket, 3)
            self.s.sendGCode(ATC.cmdRemove(3))
            self.refresh()
            self.assertEqual(ATC.table.get(3).pocket, 0)
        self.assertEqual(ATC.table.get(3).name, "Big Drill")
        self.assertEqual(self.s.errors, [])

    def test_measure(self):
        self.s.sendGCode(ATC.cmdSetCurrent(2))
        self.wait_tool(2)
        self.s.sendGCode(ATC.cmdMeasure())  # has an offset: kept
        self.refresh()
        self.assertEqual(ATC.table.get(2).z, -38.25)
        self.s.sendGCode(ATC.cmdRemeasure())
        self.refresh()
        self.assertEqual(ATC.table.get(2).z, -50.0)
        self.assertEqual(self.s.errors, [])

    def test_return(self):
        self.s.sendGCode(ATC.cmdLoad(2))
        self.wait_tool(2)
        self.s.sendGCode(ATC.cmdReturn())
        self.wait_tool(0)
        self.refresh()
        self.assertEqual(self.s.errors, [])
        self.assertIn("returning T2.000 to pocket 2.000",
                      "\n".join(self.s.received))
        self.assertEqual(ATC.table.get(2).pocket, 2)

    def test_m6_t0_empties_the_spindle(self):
        self.s.sendGCode(ATC.cmdLoad(1))
        self.wait_tool(1)
        self.s.sendGCode(ATC.cmdLoad(0))
        self.wait_tool(0)
        self.idle()
        self.assertEqual(self.s.errors, [])
        self.assertIn("returning T1.000 to pocket 1.000",
                      "\n".join(self.s.received))

    def keepout(self):
        """Last state the ATCi plugin told, as it changes"""
        text = "\n".join(self.s.received)
        return text.rpartition("ATCi keepout ")[2][:7]

    def test_keepout_is_back_on(self):
        self.s.sendGCode(ATC.cmdSetCurrent(1))
        self.wait_tool(1)
        for cmd in (ATC.cmdRemeasure(), ATC.cmdReturn()):
            self.s.received.clear()
            self.s.sendGCode(cmd)
            self.assertTrue(self.s.waitFor(
                lambda: "ATCi keepout enabled" in "\n".join(self.s.received),
                10), self.s.received)
        # Also when a macro fails half way
        with open(os.path.join(self.card.name, "sd", "P391.macro"), "w") as f:
            f.write("G1 X1 F0\nM99\n")
        self.s.sendGCode(ATC.cmdSetCurrent(1))
        self.wait_tool(1)
        for cmd in (ATC.cmdReturn(), ATC.cmdLoad(2)):
            self.s.received.clear()
            self.s.sendGCode(cmd)
            self.assertTrue(self.s.waitFor(lambda: self.s.errors, 10))
            self.assertTrue(self.s.waitFor(
                lambda: self.keepout() == "enabled", 5), self.s.received)
            self.idle()
            self.s.errors.clear()
            self.s.sendGCode("$G")  # else G-code is refused after an error

    # As typed by the user, bCNC itself adds a "="
    def test_commands_without_argument(self):
        self.s.sendGCode(ATC.cmdSetCurrent(1))
        self.wait_tool(1)
        for cmd in ("$TTLOAD", "$TTCLR", "$TCRM", "$TTLIST"):
            self.s.sendGCode(cmd)
        self.refresh()
        self.assertEqual(self.s.errors, [])
        self.assertEqual(ATC.table.get(1).z, 0.0)
        self.assertEqual(ATC.table.get(1).pocket, 0)

    def modes(self):
        CNC.vars["G"] = []
        self.s.mcontrol.viewState()
        self.assertTrue(self.s.waitFor(lambda: CNC.vars["G"], 5))
        return CNC.vars["G"]

    # The spindle stays off, the program needs its own M3
    def test_spindle_and_coolant_after_the_change(self):
        for line in ("M3 S1000", "M8"):
            self.s.sendGCode(line)
        self.s.sendGCode(ATC.cmdLoad(1))
        self.wait_tool(1)
        self.idle()
        modes = self.modes()
        self.assertIn("M5", modes)
        self.assertIn("M8", modes)
        self.s.sendGCode(ATC.cmdLoad(0))  # empty spindle: no coolant
        self.wait_tool(0)
        self.idle()
        self.assertIn("M9", self.modes())

    def test_settings(self):
        for cmd in Settings.loadCommands():
            self.s.sendGCode(cmd)
        self.idle(30)  # long lists, 8 to 9 s on the CI runner
        t = Settings.table
        self.assertGreater(len(t), 90)
        self.assertEqual(t.settings[961].dtype, Settings.BITFIELD)
        self.assertEqual(t.values[962], "12")
        # The plugin has the tool number kept over a restart
        self.assertEqual(t.values[485], "1")
        self.s.sendGCode(Settings.writeCommand(962, "8"))
        self.s.sendGCode(Settings.writeCommand(962, "0"))  # refused
        self.s.sendGCode("$$")
        self.idle()
        self.assertEqual(t.values[962], "8")
        self.assertEqual(len(self.s.errors), 1, self.s.errors)


if __name__ == "__main__":
    unittest.main()
