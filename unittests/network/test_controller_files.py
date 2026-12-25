"""Files of the controller over FTP: listings"""
import ftplib
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import ControllerFiles  # noqa: E402

LIST = [
    "drwxr-xr-x 1 owner group 0 Jan 1 00:00 jobs",
    "-rw-r--r-- 1 owner group 12345 Jan 1 00:00 part one.nc",
    "-rw-r--r-- 1 owner group 99 Jan 1 2025 tooltable.tbl",
    "drwxr-xr-x 1 owner group 0 Jan 1 00:00 .",
    "total 3",
]


class FakeFTP:
    def __init__(self, mlsd=None, lines=LIST):
        self._mlsd = mlsd
        self.lines = lines

    def mlsd(self, path, facts=()):
        if self._mlsd is None:
            raise ftplib.error_perm("500 Unknown command")
        return iter(self._mlsd)

    def retrlines(self, cmd, callback):
        for line in self.lines:
            callback(line)

    def nlst(self, path):
        return ["/a.nc", "/b.nc"]


class TestListing(unittest.TestCase):
    def test_parse_list(self):
        self.assertEqual(ControllerFiles.parseList(LIST), [
            ("jobs", True, 0), ("part one.nc", False, 12345),
            ("tooltable.tbl", False, 99)])

    def test_list_without_mlsd(self):
        self.assertEqual(ControllerFiles.listDir(FakeFTP(), "/"), [
            ("jobs", True, 0), ("part one.nc", False, 12345),
            ("tooltable.tbl", False, 99)])

    def test_mlsd_folders_first(self):
        ftp = FakeFTP(mlsd=[("z.nc", {"type": "file", "size": "5"}),
                            (".", {"type": "cdir"}),
                            ("sub", {"type": "dir"})])
        self.assertEqual(ControllerFiles.listDir(ftp, "/"),
                         [("sub", True, 0), ("z.nc", False, 5)])

    def test_names_only(self):
        ftp = FakeFTP(lines=["a.nc", "b.nc"])
        self.assertEqual(ControllerFiles.listDir(ftp, "/"),
                         [("a.nc", False, 0), ("b.nc", False, 0)])

    def test_run(self):
        self.assertEqual(ControllerFiles.runCommand("/jobs/a.nc"),
                         "$F=/jobs/a.nc")


if __name__ == "__main__":
    unittest.main()
