"""flexihal_atc support: tool table model, $TTLIST/$I/status parsing,
plugin commands, job pre-flight"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "controller_tests"))
import pathfix  # noqa: F401,E402

import ATC  # noqa: E402
from CNC import CNC  # noqa: E402
from controllers import GRBL1  # noqa: E402
from mocks import MockSender  # noqa: E402

# $TTLIST of tooltable.c v0.04 (3 axes)
TTLIST = [
    "[TOOLTABLE: P=pocket T=tool offsets diameter name]",
    "[TOOL: P1 T3 X0.000 Y0.000 Z-45.120 D6.000 ;6mm flat, 2F: alu]",
    "[TOOL: P2 T1 X0.000 Y0.000 Z0.000]",
    "[TOOL: P0 T7 X0.000 Y0.000 Z-30.500 ;ballnose]",
]


class TestToolEntry(unittest.TestCase):
    def test_parse_full(self):
        e = ATC.ToolEntry.parse("P1 T3 X0 Y0 Z-45.12 D6.0 ; 6mm flat")
        self.assertEqual((e.pocket, e.tool, e.z, e.diameter, e.name),
                         (1, 3, -45.12, 6.0, "6mm flat"))
        self.assertTrue(e.inCarousel)
        self.assertTrue(e.measured)

    def test_parse_minimal(self):
        e = ATC.ToolEntry.parse("T5")
        self.assertEqual((e.pocket, e.tool, e.z, e.name), (0, 5, 0.0, ""))
        self.assertFalse(e.inCarousel)
        self.assertFalse(e.measured)

    def test_not_a_tool(self):
        self.assertIsNone(ATC.ToolEntry.parse("table is empty"))
        self.assertIsNone(ATC.ToolEntry.parse("; comment"))

    def test_format_roundtrip(self):
        line = "P2 T4 X0.000 Y0.000 Z-12.345 D3.175 ; 1/8 end mill"
        self.assertEqual(ATC.ToolEntry.parse(line).format(), line)


class TestToolTable(unittest.TestCase):
    def test_ttlist(self):
        t = ATC.ToolTable()
        for line in TTLIST:
            self.assertTrue(t.parseReply(line))
        self.assertEqual(len(t), 3)
        self.assertEqual(t.get(3).name, "6mm flat, 2F: alu")
        # pockets first by pocket, then the others
        self.assertEqual([e.tool for e in t.entries()], [3, 1, 7])
        self.assertEqual(sorted(t.pockets()), [1, 2])
        self.assertEqual(t.freePockets(4), [3, 4])

    def test_new_list_replaces(self):
        t = ATC.ToolTable()
        for line in TTLIST:
            t.parseReply(line)
        t.parseReply(TTLIST[0])
        t.parseReply("[TOOL: P0 T9 X0.000 Y0.000 Z0.000]")
        self.assertEqual(list(t.tools), [9])

    def test_message(self):
        t = ATC.ToolTable()
        t.parseReply(TTLIST[0])
        t.parseReply("[TOOL: table is empty]")
        self.assertEqual(len(t), 0)
        self.assertEqual(t.message, "table is empty")

    def test_other_lines(self):
        self.assertFalse(ATC.ToolTable().parseReply("[MSG:Hello]"))

    def test_file(self):
        text = ("; tool table\nP1 T3 Z-45.12 D6 ; flat\n\n"
                "P0 T7 Z-30.5 ; ball\n")
        entries, headers = ATC.ToolTable.parseFile(text)
        self.assertEqual([e.tool for e in entries], [3, 7])
        self.assertEqual(headers, ["; tool table"])
        out = ATC.ToolTable.formatFile(entries, headers)
        self.assertEqual(out, "; tool table\nP1 T3 Z-45.120 D6.000 ; flat\n"
                         "P0 T7 Z-30.500 ; ball\n")

    def test_merge_machine_wins(self):
        machine = [ATC.ToolEntry.parse("P1 T3 Z-45 ; flat"),
                   ATC.ToolEntry.parse("P0 T7 Z-30")]
        local = [ATC.ToolEntry.parse("P5 T3 Z-1 ; other"),
                 ATC.ToolEntry.parse("P2 T7 Z-2 D3 ; ball"),
                 ATC.ToolEntry.parse("P3 T9 Z-9 D6 ; new")]
        merged, log = ATC.ToolTable.merge(machine, local)
        by = {e.tool: e for e in merged}
        self.assertEqual((by[3].pocket, by[3].z, by[3].name), (1, -45, "flat"))
        self.assertEqual((by[7].pocket, by[7].z, by[7].name,
                          by[7].diameter), (0, -30, "ball", 3))
        # new tool: P0, no offset
        self.assertEqual((by[9].pocket, by[9].z, by[9].name), (0, 0, "new"))
        self.assertTrue(log)


class TestCommands(unittest.TestCase):
    def test_syntax_of_the_plugin_code(self):
        self.assertEqual(ATC.cmdLoad(3), "M6 T3")
        self.assertEqual(ATC.cmdSetCurrent(3), "M61 Q3")
        self.assertEqual(ATC.cmdReturn(), "$TCRETURN")
        self.assertEqual(ATC.cmdAdd(), "$TCADD=")
        self.assertEqual(ATC.cmdAdd(5, "12mm EM"), "$TCADD=T5;12mm EM")
        self.assertEqual(ATC.cmdRemove(5), "$TCRM=T5")
        self.assertEqual(ATC.cmdMeasure(), "$TCMEASURE")
        self.assertEqual(ATC.cmdRemeasure(), "$TCREMEASURE")
        self.assertEqual(ATC.cmdClearOffset(), "$TTCLR=")
        self.assertEqual(ATC.cmdClearOffset(4), "$TTCLR=T4")
        self.assertEqual(ATC.cmdRegister(7, "6mm ballnose"),
                         "$TTREG=T7,6mm ballnose")
        self.assertEqual(ATC.cmdRegister(7), "$TTREG=T7")
        self.assertEqual(ATC.cmdDelete(7), "$TTDEL=T7")
        self.assertEqual(ATC.cmdReload(), "$TTLOAD=")

    def test_names_stay_one_argument(self):
        self.assertEqual(ATC.cmdRegister(1, "a,b;c\nd"), "$TTREG=T1,a b c d")

    def test_bad_tool(self):
        with self.assertRaises(ValueError):
            ATC.cmdLoad(-1)

    def test_starts_macro(self):
        for cmd in ("$TCADD=", "$TCADD=T5;12mm EM", "$TCRETURN\n",
                    "$TCMEASURE", "$TCREMEASURE"):
            self.assertTrue(ATC.startsMacro(cmd), cmd)
        for cmd in ("$TCRM=T5", "$TTLIST=", "M6 T2", "G0 X1"):
            self.assertFalse(ATC.startsMacro(cmd), cmd)

    def test_changes_table(self):
        for cmd in ("$TCADD", "$TTREG=T1", "M6 T2", "T2 M06", "m61 q3",
                    "$TCMEASURE"):
            self.assertTrue(ATC.changesTable(cmd), cmd)
        for cmd in ("$TTLIST", "$TTINDEX", "G0 X1", "M60", "M3 S1000"):
            self.assertFalse(ATC.changesTable(cmd), cmd)


class TestPreflight(unittest.TestCase):
    def test_job_tools(self):
        lines = ["(T9 in a comment)", "T3 M6", "G0 X1", "M6T7 ; T8",
                 "T3 M6"]
        self.assertEqual(ATC.jobTools(lines), [3, 7])

    def test_problems(self):
        t = ATC.ToolTable()
        for line in TTLIST:
            t.parseReply(line)
        problems = dict(ATC.preflight(t, [3, 1, 7, 12, 0]))
        self.assertNotIn(3, problems)
        self.assertIn(1, problems)  # not measured
        self.assertIn(7, problems)  # hand-loaded
        self.assertIn(12, problems)  # unknown


class TestGRBL1Parsing(unittest.TestCase):
    def setUp(self):
        self.sender = MockSender()
        self.controller = GRBL1.Controller(self.sender)
        ATC.table.clear()
        CNC.vars["state"] = ""

    def test_ttlist_lines(self):
        for line in TTLIST:
            self.assertTrue(self.controller.parseBracketSquare(line))
        self.assertEqual(len(ATC.table), 3)
        self.assertTrue(self.sender._atcUpdate)

    def test_plugins(self):
        for line in ("[VER:1.1f.20250101:]", "[PLUGIN:Tool table v0.04]",
                     "[PLUGIN: FlexiHAL ATC v0.03]"):
            self.assertTrue(self.controller.parseBracketSquare(line))
        self.assertEqual(CNC.vars["plugins"],
                         [ATC.PLUGIN_TOOLTABLE, ATC.PLUGIN_ATC])
        self.assertIn("$TTLIST=", self.sender.written)  # table listed
        self.controller.parseBracketSquare("[VER:1.1f.20250101:]")
        self.assertEqual(CNC.vars["plugins"], [])

    def test_banner_asks_build_info(self):
        self.sender.controller = "mock"  # no controller switch
        self.controller.parseLine("GrblHAL 1.1f ['$' or '$HELP' for help]",
                                  [], [])
        self.assertTrue(self.sender._askBuild)

    def test_status_tool(self):
        CNC.vars["tool"] = 0
        self.controller.parseBracketAngle(
            "<Idle|MPos:0.000,0.000,0.000|FS:0,0|T:3>", [])
        self.assertEqual(CNC.vars["tool"], 3)
        self.assertTrue(self.sender._atcUpdate)


if __name__ == "__main__":
    unittest.main()
