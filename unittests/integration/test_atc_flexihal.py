"""End-to-end: the ATC support against tests/fake-grbl.py emulating the
flexihal_atc plugin (FAKE_GRBL_ATC=1): plugin detection, tool table listing,
tool changes done by the controller (no manual tool change protocol), the
operator prompt of a hand-loaded tool, plugin commands. And the settings
that grblHAL describes ($EG, $ES, $ESH, $$) for the settings editor."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import test_streaming as ts  # noqa: E402

import ATC  # noqa: E402
import Settings  # noqa: E402
from CNC import CNC  # noqa: E402


@unittest.skipUnless(hasattr(os, "openpty"), "pty not available")
class FlexiHalCase(ts.SimulatorTestCase):
    """Connected to a fake FlexiHAL, its tool table listed"""

    def setUp(self):
        self._env = os.environ.get("FAKE_GRBL_ATC")
        os.environ["FAKE_GRBL_ATC"] = "1"
        self.addCleanup(self._restoreEnv)
        self.addCleanup(self._resetAtc)
        self.addCleanup(setattr, CNC, "toolPolicy", CNC.toolPolicy)
        CNC.toolPolicy = 0  # Send M6 commands
        ATC.table.clear()
        ATC.status.reset()
        CNC.vars["plugins"] = []
        CNC.vars["tool"] = 0
        super().setUp()
        self.connect()
        self.assertTrue(self.s.waitFor(lambda: len(ATC.table) == 3, 10),
                        f"no tool table, plugins={CNC.vars.get('plugins')}")

    def _resetAtc(self):
        # Leave no plugins behind: they turn off bCNC's manual tool change
        CNC.vars["plugins"] = []
        ATC.table.clear()
        ATC.status.reset()

    def _restoreEnv(self):
        if self._env is None:
            os.environ.pop("FAKE_GRBL_ATC", None)
        else:
            os.environ["FAKE_GRBL_ATC"] = self._env

    def refresh(self):
        """What the ATC page does once Idle after a change"""
        self.s.waitFor(lambda: CNC.vars["state"] == "Idle"
                       and self.s.queue.empty(), 10)
        ATC.table.serial = 0
        self.s.sendGCode(ATC.cmdList())
        self.assertTrue(self.s.waitFor(lambda: ATC.table.serial > 3, 10))
        self.s.waitFor(lambda: False, 0.3)


@unittest.skipUnless(hasattr(os, "openpty"), "pty not available")
class FlexiHalAtcTest(FlexiHalCase):
    def test_plugins_detected(self):
        self.assertTrue(ATC.controllerChanges())
        self.assertEqual(ATC.table.get(1).pocket, 1)
        self.assertEqual(ATC.table.get(2).name, "3MM BALL")

    def test_carousel_change_in_a_program(self):
        self.load_program(["G21 G90 G54", "G0 X10", "M6 T2", "G0 X20",
                           "G0 X30"])
        self.s.runProgram()
        self.assertTrue(self.s.waitFor(lambda: not self.s.running,
                                       ts.RUN_TIMEOUT), "run did not end")
        self.assertEqual(self.s.errors, [])
        self.assertEqual(self.s.toolAcks, 0)  # no manual protocol
        self.assertFalse(self.s._toolChange)
        self.assertEqual(self.motions(), ["G0X10", "G0X20", "G0X30"])
        self.assertTrue(self.s.waitFor(lambda: CNC.vars["tool"] == 2, 5))
        self.assertTrue(self.s._atcRefresh)  # the page lists it again
        self.refresh()
        self.assertEqual(ATC.table.get(2).pocket, 2)  # keeps its pocket

    def test_hand_loaded_tool_asks_operator(self):
        self.load_program(["G21 G90 G54", "M6 T3", "G0 X5"])
        self.s.runProgram()
        self.assertTrue(self.s.waitFor(lambda: ATC.status.operator, 10),
                        self.s.received[-5:])
        self.assertIn("install tool 3", ATC.status.operator.lower())
        self.assertEqual(self.s._msg, ATC.status.operator)
        self.assertTrue(self.s.running)
        self.s.waitFor(lambda: False, 0.5)
        self.assertEqual(self.motions(), [])  # held during the change
        self.s.pause()  # Pause/Resume button: cycle start, not feed hold
        self.assertTrue(self.s.waitFor(lambda: not self.s.running,
                                       ts.RUN_TIMEOUT), "run did not end")
        self.assertEqual(self.s.errors, [])
        self.assertEqual(self.motions(), ["G0X5"])
        self.assertEqual(ATC.status.operator, "")
        self.assertTrue(self.s.waitFor(lambda: CNC.vars["tool"] == 3, 5))

    def test_register_and_delete(self):
        self.s.sendGCode(ATC.cmdRegister(9, "engraver"))
        self.assertTrue(self.s._atcRefresh)
        self.refresh()
        self.assertEqual(ATC.table.get(9).name, "engraver")  # as typed
        self.s.sendGCode(ATC.cmdDelete(9))
        self.refresh()
        self.assertNotIn(9, ATC.table)
        self.assertEqual(self.s.errors, [])

    def test_mdi_load_and_add(self):
        self.s.sendGCode(ATC.cmdSetCurrent(3))
        self.s.sendGCode(ATC.cmdAdd())
        self.refresh()
        self.assertEqual(ATC.table.get(3).pocket, 3)
        self.s.sendGCode(ATC.cmdLoad(1))
        self.assertTrue(self.s.waitFor(lambda: CNC.vars["tool"] == 1, 10))
        self.refresh()
        self.assertEqual(ATC.table.get(1).pocket, 1)
        self.assertEqual(self.s.errors, [])


@unittest.skipUnless(hasattr(os, "openpty"), "pty not available")
class GrblHalSettingsTest(FlexiHalCase):
    def setUp(self):
        Settings.table.clear()
        self.addCleanup(Settings.table.clear)
        super().setUp()

    def idle(self):
        self.assertTrue(self.s.waitFor(
            lambda: self.s.queue.empty() and not self.s.sline
            and CNC.vars["state"] == "Idle", 10))

    def read(self):
        """What the Read button sends"""
        for cmd in Settings.loadCommands():
            self.s.sendGCode(cmd)
        self.idle()

    def test_read_settings(self):
        self.read()
        t = Settings.table
        self.assertEqual(len(t), 11)
        self.assertEqual(t.groups[22].parent, 21)
        s = t.settings[961]
        self.assertEqual((s.group, s.dtype), (33, Settings.BITFIELD))
        self.assertIn("\n", s.description)
        self.assertEqual(t.settings[4].labels(CNC.vars.get("axes")),
                         ["X axis", "Y axis", "Z axis"])
        self.assertEqual(t.values[962], "6")
        self.assertEqual(CNC.vars["firmware"], "grblHAL")
        self.assertEqual(self.s.errors, [])

    def test_write_and_read_back(self):
        self.read()
        # A hostname holding "ok" is a value, not the ok of a line
        for cmd in (Settings.writeCommand(962, "8"),
                    Settings.writeCommand(300, "brokenmill"),
                    Settings.writeCommand(953, "-1x"), "$$"):
            self.s.sendGCode(cmd)
        self.idle()
        self.assertEqual(Settings.table.values[962], "8")
        self.assertEqual(Settings.table.values[300], "brokenmill")
        self.assertEqual(Settings.table.values[953], "250")
        self.assertEqual(len(self.s.errors), 1, self.s.errors)
        # The stream is still in step: a program runs
        self.s.errors.clear()
        self.load_program(["G21 G90 G54", "G0 X10"])
        self.s.runProgram()
        self.assertTrue(self.s.waitFor(lambda: not self.s.running,
                                       ts.RUN_TIMEOUT), "run did not end")
        self.assertEqual(self.motions(), ["G0X10"])

    def test_out_of_range_refused(self):
        self.read()
        self.s.sendGCode(Settings.writeCommand(962, "0"))
        self.s.sendGCode("$$")
        self.idle()
        self.assertEqual(Settings.table.values[962], "6")
        self.assertEqual(len(self.s.errors), 1, self.s.errors)


if __name__ == "__main__":
    unittest.main()
