"""Tool table sync over FTP and the EndMill database link"""
import ftplib
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "controller_tests"))
import pathfix  # noqa: F401,E402

import ATC  # noqa: E402
import ToolSync  # noqa: E402

MACHINE = """; tooltable of the FlexiHAL
P1 T1 X0.000 Y0.000 Z-40.500 D6.000 ; 6MM FLAT
P2 T2 X0.000 Y0.000 Z-38.250
P0 T5 Z0.000 ; DRILL
"""


class FakeFTP:
    """ftplib.FTP with one file system for all instances"""

    files = {}
    calls = []

    def connect(self, host, port, timeout=None):
        self.calls.append(("connect", host, port))

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def set_pasv(self, on):
        pass

    def retrbinary(self, cmd, callback):
        path = cmd.split(" ", 1)[1]
        if path not in self.files:
            raise ftplib.error_perm("550 No such file")
        callback(self.files[path].encode())

    def storbinary(self, cmd, f):
        self.files[cmd.split(" ", 1)[1]] = f.read().decode()
        self.calls.append(("stor", cmd))

    def quit(self):
        pass

    def close(self):
        pass


class FakeEndMills:
    """The values of ToolsPage.EndMill"""

    variables = [("endmill", "db", "", ""), ("number", "int", 0, ""),
                 ("name", "str", "", ""), ("", "sep", "", ""),
                 ("diameter", "mm", 3.175, ""), ("flutes", "int", 2, "")]

    def __init__(self, tools=()):
        self.values = {}
        self.n = 0
        self.current = None
        for number, name, diameter in tools:
            i = self.n
            self.values.update({f"number.{i}": number, f"name.{i}": name,
                                f"diameter.{i}": diameter})
            self.n += 1
            self.current = 0


class TestEndMills(unittest.TestCase):
    def test_entries(self):
        db = FakeEndMills([(1, "6mm flat", 6.0), (7, "V-bit; 60", 6.35)])
        entries = ToolSync.endmills(db)
        self.assertEqual([(e.tool, e.name, e.diameter, e.pocket)
                          for e in entries],
                         [(1, "6mm flat", 6.0, 0), (7, "V-bit 60", 6.35, 0)])

    def test_import(self):
        db = FakeEndMills([(1, "", 0), (2, "mine", 3.0)])
        table = ATC.ToolTable()
        for line in ("[TOOL: P1 T1 Z-40.5 D6 ;6MM FLAT]",
                     "[TOOL: P2 T2 Z-38 ;3MM BALL]", "[TOOL: P0 T5 Z0]"):
            table.parseReply(line)
        changed = ToolSync.importTools(db, table.entries())
        self.assertEqual(sorted(changed), [1, 5])
        self.assertEqual(db.values["name.0"], "6MM FLAT")  # was empty
        self.assertEqual(db.values["diameter.0"], 6.0)
        self.assertEqual(db.values["name.1"], "mine")  # bCNC kept
        self.assertEqual((db.n, db.values["number.2"], db.values["name.2"],
                          db.values["flutes.2"]), (3, 5, "T5", 2))
        self.assertEqual(ToolSync.importTools(db, table.entries()), [])

    def test_missing(self):
        db = FakeEndMills([(1, "a", 1.0), (9, "new", 2.0)])
        table = ATC.ToolTable()
        table.parseReply("[TOOL: P1 T1 Z-1]")
        self.assertEqual([e.tool for e in ToolSync.missing(db, table)], [9])


class TestSync(unittest.TestCase):
    def setUp(self):
        self._ftp = ToolSync.ftplib.FTP
        ToolSync.ftplib.FTP = FakeFTP
        FakeFTP.files = {"/tooltable.tbl": MACHINE}
        FakeFTP.calls = []
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = {"ftpport": 2121, "ftpuser": "anonymous", "ftppass": "",
                    "tooltable": "/tooltable.tbl"}

    def tearDown(self):
        ToolSync.ftplib.FTP = self._ftp
        self.tmp.cleanup()

    def sync(self, local):
        return ToolSync.sync("10.0.0.5", self.cfg, local,
                             backupFolder=self.tmp.name)

    def test_machine_wins_new_tools_go_as_p0(self):
        local = [ATC.ToolEntry(1, 3, {"Z": -1.0}, 6.0, "other name"),
                 ATC.ToolEntry(2, 0, {}, 3.0, "3mm ball"),
                 ATC.ToolEntry(9, 0, {}, 2.0, "engraver")]
        merged, log, saved = self.sync(local)
        self.assertIn(("connect", "10.0.0.5", 2121), FakeFTP.calls)
        by = {e.tool: e for e in merged}
        self.assertEqual((by[1].pocket, by[1].z, by[1].name),
                         (1, -40.5, "6MM FLAT"))
        self.assertEqual((by[2].name, by[2].diameter, by[2].z),
                         ("3mm ball", 3.0, -38.25))  # name from bCNC
        self.assertEqual((by[9].pocket, by[9].z), (0, 0.0))
        self.assertIn(5, by)  # only on the machine, kept
        text = FakeFTP.files["/tooltable.tbl"]
        self.assertTrue(text.startswith("; tooltable of the FlexiHAL"))
        self.assertIn("P0 T9 D2.000 ; engraver", text)
        self.assertIn("P1 T1 X0.000 Y0.000 Z-40.500 D6.000 ; 6MM FLAT", text)
        with open(saved) as f:
            self.assertEqual(f.read(), MACHINE)  # backup of the old file

    def test_nothing_new_nothing_written(self):
        local = [ATC.ToolEntry(1, 0, {}, 6.0, "x")]
        merged, log, saved = self.sync(local)
        self.assertIsNone(saved)
        self.assertFalse([c for c in FakeFTP.calls if c[0] == "stor"])
        self.assertEqual(FakeFTP.files["/tooltable.tbl"], MACHINE)

    def test_no_file_on_the_machine(self):
        FakeFTP.files = {}
        merged, log, saved = self.sync([ATC.ToolEntry(3, 0, {}, 1.0, "a")])
        self.assertIsNone(saved)  # nothing to back up
        self.assertEqual(FakeFTP.files["/tooltable.tbl"], "P0 T3 D1.000 ; a\n")

    def test_backups_kept(self):
        for i in range(ToolSync.KEEP + 3):
            ToolSync.backup("10.0.0.5", f"{i}\n", self.tmp.name)
        self.assertEqual(len(os.listdir(self.tmp.name)), ToolSync.KEEP)


if __name__ == "__main__":
    unittest.main()
