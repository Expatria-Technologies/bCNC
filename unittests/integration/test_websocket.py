"""End-to-end tests over the WebSocket transport (ws://, transport/
protocol_ws.py): the streaming tests again, the simulated GRBL now behind a
minimal WebSocket server, like grblHAL's Plugin_networking.

    bCNC Sender --ws://--> WsBridge <--pty--> tests/fake-grbl.py

The bridge sends the replies as text frames (grblHAL without the "arduino"
subprotocol) and records the frames bCNC sends.
"""
import base64
import hashlib
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import tty
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import test_streaming as ts  # noqa: E402
import test_atc_flexihal as ta  # noqa: E402

try:
    import websocket  # noqa: F401
except ImportError:
    websocket = None

WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WsBridge:
    """One-client WebSocket server forwarding to/from a file descriptor"""

    def __init__(self, fd):
        self.fd = fd
        self.frames = []  # (opcode, payload) received from bCNC
        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(1)
        self.port = self.server.getsockname()[1]
        self.conn = None
        self.closed = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _recvn(self, n):
        data = b""
        while len(data) < n:
            chunk = self.conn.recv(n - len(data))
            if not chunk:
                raise ConnectionError
            data += chunk
        return data

    def _send(self, opcode, payload):
        n = len(payload)
        if n < 126:
            hdr = struct.pack("!BB", 0x80 | opcode, n)
        elif n < 65536:
            hdr = struct.pack("!BBH", 0x80 | opcode, 126, n)
        else:
            hdr = struct.pack("!BBQ", 0x80 | opcode, 127, n)
        self.conn.sendall(hdr + payload)

    def _serve(self):
        try:
            self.conn, _ = self.server.accept()
            request = b""
            while b"\r\n\r\n" not in request:
                request += self.conn.recv(1024)
            key = next(line.split(b":", 1)[1].strip()
                       for line in request.split(b"\r\n")
                       if line.lower().startswith(b"sec-websocket-key"))
            accept = base64.b64encode(hashlib.sha1(key + WS_GUID).digest())
            self.conn.sendall(
                b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                b"Connection: Upgrade\r\nSec-WebSocket-Accept: "
                + accept + b"\r\n\r\n")
            threading.Thread(target=self._upstream, daemon=True).start()
            while True:
                b0, b1 = self._recvn(2)
                opcode, n = b0 & 0x0F, b1 & 0x7F
                if n == 126:
                    n = struct.unpack("!H", self._recvn(2))[0]
                elif n == 127:
                    n = struct.unpack("!Q", self._recvn(8))[0]
                mask = self._recvn(4) if b1 & 0x80 else b"\0\0\0\0"
                payload = bytes(c ^ mask[i % 4]
                                for i, c in enumerate(self._recvn(n)))
                if opcode == 0x8:  # close
                    self._send(0x8, b"")
                    break
                if opcode == 0x9:  # ping
                    self._send(0xA, payload)
                    continue
                self.frames.append((opcode, payload))
                os.write(self.fd, payload)
        except (OSError, ConnectionError, StopIteration):
            pass
        finally:
            self.closed.set()

    def _upstream(self):
        try:
            while not self.closed.is_set():
                data = os.read(self.fd, 1024)
                if not data:
                    break
                self._send(0x1, data)  # text frame, as grblHAL
        except OSError:
            pass

    def close(self):
        for s in (self.conn, self.server):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass


class OverWebSocket(ts.SimulatorTestCase):
    """The simulator behind the WebSocket bridge, not a pty. Listed after
    the test class, whose setUp() calls this one through super()"""

    def setUp(self):
        import tempfile
        self.dir = tempfile.TemporaryDirectory()
        master, slave = os.openpty()
        tty.setraw(slave)
        self.sim = subprocess.Popen(
            self.simulator(), shell=True, stdin=master, stdout=master,
            stderr=subprocess.DEVNULL, start_new_session=True,
        )
        os.close(master)
        self.slave = slave
        self.bridge = WsBridge(slave)
        self.s = ts.HeadlessSender()
        self.s.controllerSet(self.CONTROLLER)
        self.s.open(f"ws://127.0.0.1:{self.bridge.port}", 115200)

    def tearDown(self):
        self.s.close()
        self.bridge.close()
        os.close(self.slave)
        try:
            os.killpg(self.sim.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            self.sim.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(self.sim.pid, signal.SIGKILL)
            self.sim.wait(timeout=5)
        self.dir.cleanup()


def _ws(cls):
    return unittest.skipUnless(hasattr(os, "openpty"), "pty not available")(
        unittest.skipIf(websocket is None, "websocket-client not installed")(
            cls))


@_ws
class WsRunErrorTest(ts.RunErrorTest, OverWebSocket):
    pass


@_ws
class WsEverydaySessionTest(ts.EverydaySessionTest, OverWebSocket):
    pass


@_ws
class WsToolChangeTest(ts.ToolChangeTest, OverWebSocket):
    pass


@_ws
class WsStreamingTest(ts.StreamingTest, OverWebSocket):
    """The streaming tests over ws://, and the WebSocket specific ones"""

    def test_frames_binary_realtime_alone(self):
        """Lines and real-time commands as binary frames, a real-time
        command alone in its 1-byte frame (as ioSender)"""
        self.connect()
        self.s.mcontrol.viewStatusReport()
        self.s.waitFor(lambda: False, 0.3)
        frames = list(self.bridge.frames)
        self.assertTrue(frames)
        self.assertTrue(all(op == 0x2 for op, _ in frames), frames[:5])
        self.assertIn((0x2, b"?"), frames)

    def test_controller_gone(self):
        """The link dying closes the port like a dead serial one"""
        self.connect()
        self.bridge.close()
        self.assertTrue(self.s.waitFor(lambda: self.s.serial is None, 15),
                        "port still open after the link died")




@_ws
class WsFlexiHalAtcTest(ta.FlexiHalAtcTest, OverWebSocket):
    """The ATC tests over ws://: the banner comes after the connection"""


if __name__ == "__main__":
    unittest.main()
