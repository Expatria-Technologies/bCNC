"""grblHAL settings model: $EG/$ES/$ESH/$$ parsing, validation, export,
and how the GRBL1 controller hands the lines over"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "controller_tests"))
import pathfix  # noqa: F401,E402

import Settings  # noqa: E402
from CNC import CNC  # noqa: E402
from controllers import GRBL1  # noqa: E402
from mocks import MockSender  # noqa: E402

# grblHAL 20250101 shapes (report.c), with the flexihal_atc settings
EG = [
    "[SETTINGGROUP:0|0|Root]",
    "[SETTINGGROUP:1|0|General]",
    "[SETTINGGROUP:21|0|Networking]",
    "[SETTINGGROUP:22|21|Ethernet]",
    "[SETTINGGROUP:33|0|Tool change]",
    "[SETTINGGROUP:40|0|Empty]",
]
ES = [
    "[SETTING:0|1|Step pulse time|microseconds|6|#0.0|2.0||0|0]",
    "[SETTING:4|1|Invert stepper enable output(s)||4|||||0|0]",
    "[SETTING:22|1|Homing cycle||2|Enable,Enable single axis commands,"
    "N/A,Set machine origin to 0||||0|0]",
    "[SETTING:300|22|Hostname||7|x(64)||64|1|0]",
    "[SETTING:302|22|IP address||9|||||1|0]",
    "[SETTING:961|33|ATC Flags||1|User Input Enabled, Tool Detect Enabled"
    "||||0|0]",
    "[SETTING:962|33|ATC Number of Pockets|pockets|5|##0|1|9999|0|0]",
]
ESH = [
    "$-Code\tSetting\tUnits\tDatatype\tData format\tSetting Description"
    "\tMin\tMax",
    "0\tStep pulse time\tmicroseconds\tfloat\t#0.0\tStep pulse duration."
    "\t2.0\t\t0\t0",
    "4\tInvert stepper enable output(s)\tmask\tbitfield\taxes\t\t\t\t0\t0",
    "961\tATC Flags\tmask\tbitfield\tUser Input Enabled, Tool Detect "
    "Enabled\tAux input for ATC button is enabled.\\nAux input for tool "
    "clamp sensor is enabled.\t\t\t0\t0",
]
VALUES = ["$0=5.0", "$4=0", "$22=1", "$300=brokenmill", "$302=192.168.5.1",
          "$961=3", "$962=6"]


def loaded(order=(EG, ES, ESH, VALUES)):
    t = Settings.SettingsTable()
    for lines in order:
        for line in lines:
            t.parseLine(line) or t.parseValue(line)
    return t


class TestParse(unittest.TestCase):
    def test_groups(self):
        t = loaded()
        self.assertEqual(t.groups[22].parent, 21)
        self.assertEqual(t.groups[22].name, "Ethernet")
        self.assertEqual([g.name for g in t.roots()],
                         ["Empty", "General", "Networking", "Tool change"])
        self.assertEqual([g.id for g in t.children(21)], [22])
        self.assertTrue(t.hasSettings(21))  # through Ethernet
        self.assertFalse(t.hasSettings(40))

    def test_es(self):
        s = loaded().settings[962]
        self.assertEqual((s.group, s.name, s.unit, s.dtype, s.min, s.max),
                         (33, "ATC Number of Pockets", "pockets",
                          Settings.INTEGER, "1", "9999"))
        self.assertTrue(loaded().settings[300].reboot)

    def test_esh_description_merged(self):
        for order in ((EG, ES, ESH, VALUES), (EG, ESH, ES, VALUES)):
            t = loaded(order)
            s = t.settings[961]
            self.assertEqual(s.group, 33)
            self.assertEqual(s.dtype, Settings.BITFIELD)
            self.assertEqual(s.description, "Aux input for ATC button is "
                             "enabled.\nAux input for tool clamp sensor is "
                             "enabled.")
            self.assertEqual(s.labels(), ["User Input Enabled",
                                          "Tool Detect Enabled"])

    def test_esh_alone(self):
        t = loaded((ESH,))
        s = t.settings[4]
        self.assertEqual((s.dtype, s.unit), (Settings.AXISMASK, ""))
        self.assertEqual(s.labels("XYZA"),
                         ["X axis", "Y axis", "Z axis", "A axis"])
        self.assertEqual(t.groupOf(s), Settings.OTHER)

    def test_values(self):
        t = loaded()
        self.assertEqual(t.values[300], "brokenmill")
        self.assertEqual(t.values[0], "5.0")
        self.assertFalse(t.parseValue("$N0="))

    def test_not_setting_lines(self):
        t = Settings.SettingsTable()
        for line in ("ok", "[MSG:Hello]", "<Idle|MPos:0,0,0>", "$0=1"):
            self.assertFalse(t.parseLine(line), line)

    def test_search(self):
        t = loaded()
        self.assertEqual([s.id for s in t.search("atc")], [961, 962])
        self.assertEqual([s.id for s in t.search("$96")], [961, 962])
        self.assertEqual([s.id for s in t.search("clamp")], [961])


class TestValidate(unittest.TestCase):
    def setUp(self):
        self.t = loaded()

    def check(self, sid, value):
        return self.t.settings[sid].validate(value)

    def test_integer_range(self):
        self.assertIsNone(self.check(962, "12"))
        self.assertIsNotNone(self.check(962, "0"))
        self.assertIsNotNone(self.check(962, "10000"))
        self.assertIsNotNone(self.check(962, "1.5"))
        self.assertIsNotNone(self.check(962, ""))

    def test_float(self):
        self.assertIsNone(self.check(0, "2.5"))
        self.assertIsNotNone(self.check(0, "1.9"))
        self.assertIsNotNone(self.check(0, "abc"))

    def test_ipv4(self):
        self.assertIsNone(self.check(302, "10.0.0.2"))
        self.assertIsNotNone(self.check(302, "10.0.0.256"))
        self.assertIsNotNone(self.check(302, "10.0.0"))

    def test_string_length(self):
        self.assertIsNone(self.check(300, "mill"))
        self.assertIsNotNone(self.check(300, "m" * 65))

    def test_same(self):
        s = self.t.settings[0]
        self.assertTrue(s.same("5", "5.000"))
        self.assertFalse(s.same("5", "5.1"))
        self.assertFalse(self.t.settings[300].same("a", "A"))


class TestExport(unittest.TestCase):
    def test_roundtrip(self):
        t = loaded()
        text = t.export()
        self.assertIn("$962=6  (ATC Number of Pockets)", text)
        self.assertEqual(t.restore(text), {})
        changed = text.replace("$962=6", "$962=8").replace(
            "$0=5.0", "$0=5.000") + "$999=1\n"
        # The same value written differently is no change, unknown dropped
        self.assertEqual(t.restore(changed), {962: "8"})


class TestController(unittest.TestCase):
    def setUp(self):
        self.sender = MockSender()
        self.sender.controller = "mock"
        self.controller = GRBL1.Controller(self.sender)
        Settings.table.clear()
        CNC.vars.pop("axes", None)

    def tearDown(self):
        Settings.table.clear()

    def feed(self, lines):
        for line in lines:
            self.assertTrue(self.controller.parseLine(line, [], []), line)

    def test_descriptions_taken_not_logged(self):
        self.feed(EG + ES + ESH)
        self.assertEqual(len(Settings.table), 7)
        self.assertTrue(self.sender._settingsUpdate)
        self.assertTrue(self.sender.log.empty())

    def test_value_with_ok_is_no_ok(self):
        cline = [5]
        sline = ["$$"]
        self.controller.parseLine("$300=brokenmill", cline, sline)
        self.assertEqual((cline, sline), ([5], ["$$"]))
        self.assertEqual(self.sender._gcount, 0)
        self.assertEqual(Settings.table.values[300], "brokenmill")
        self.assertEqual(CNC.vars["grbl_300"], "brokenmill")
        self.controller.parseLine("$26=250.000", cline, sline)
        self.assertEqual(CNC.vars["grbl_26"], "250.000")

    def test_axes_and_firmware(self):
        self.feed(["[AXS:4:XYZA]", "[FIRMWARE:grblHAL]"])
        self.assertEqual(CNC.vars["axes"], "XYZA")
        self.assertEqual(CNC.vars["firmware"], "grblHAL")


if __name__ == "__main__":
    unittest.main()
