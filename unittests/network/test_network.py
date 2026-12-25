import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pathfix  # noqa: F401,E402

import serial  # noqa: E402
from serial.serialutil import SerialException  # noqa: E402

import Network  # noqa: E402

Network.Utils.loadConfiguration(True)  # system bCNC.ini only
import Sender  # noqa: E402,F401  registers the ws:// handler
from transport import protocol_ws, protocol_wss  # noqa: E402


class TestUrls(unittest.TestCase):
    def setUp(self):
        self.port = protocol_ws.Serial.__new__(protocol_ws.Serial)

    def test_default_port(self):
        self.assertEqual(self.port.from_url("ws://192.168.1.50"),
                         "ws://192.168.1.50:81/")

    def test_port_and_path(self):
        self.assertEqual(self.port.from_url("ws://flexihal.local:8081/x"),
                         "ws://flexihal.local:8081/x")

    def test_ipv6(self):
        self.assertEqual(self.port.from_url("ws://[fe80::1]:81"),
                         "ws://[fe80::1]:81/")

    def test_wrong_scheme(self):
        with self.assertRaises(SerialException):
            self.port.from_url("socket://localhost:23")

    def test_wss(self):
        port = protocol_wss.Serial.__new__(protocol_wss.Serial)
        self.assertEqual(port.from_url("wss://h:443"), "wss://h:443/")

    def test_handler_registered(self):
        self.assertIn("transport", serial.protocol_handler_packages)

    def test_refused(self):
        # nothing listens there: a clean SerialException, like a bad port
        with self.assertRaises(SerialException):
            serial.serial_for_url("ws://127.0.0.1:1", timeout=0.1)


class TestNetworkHelpers(unittest.TestCase):
    def test_ws_url(self):
        self.assertEqual(Network.wsUrl("10.0.0.2", 81), "ws://10.0.0.2:81")
        self.assertEqual(Network.wsUrl("fe80::1", 81), "ws://[fe80::1]:81")

    def test_host_of(self):
        self.assertEqual(Network.hostOf("ws://10.0.0.2:81"), "10.0.0.2")
        self.assertIsNone(Network.hostOf("/dev/ttyACM0"))

    def test_netif_ports(self):
        line = ("IF=ETH0 IP=192.168.1.50 MAC=02:00:00:00:00:01 "
                "Listening=21,23,80,81")
        self.assertEqual(Network.netifPorts(line), [21, 23, 80, 81])
        self.assertEqual(Network.netifPorts("IF=ETH0 IP=1.2.3.4"), [])

    def test_recent_hosts(self):
        saved = Network.Utils.getStr("Connection", "nethosts", "")
        self.addCleanup(Network.Utils.setStr, "Connection", "nethosts", saved)
        Network.Utils.setStr("Connection", "nethosts", "")
        Network.addRecent("a")
        Network.addRecent("b")
        Network.addRecent("a")
        self.assertEqual(Network.recentHosts(), ["a", "b"])


if __name__ == "__main__":
    unittest.main()
