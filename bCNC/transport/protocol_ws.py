"""pyserial URL handler for ws://host[:port][/path], the WebSocket stream of
grblHAL (Plugin_networking, e.g. FlexiHAL) as used by ioSender and
FlexiSender.

serial.serial_for_url("ws://192.168.1.50:81") returns a port the Sender
uses like a serial one: the serial thread, the character counting and the
tool change code are unchanged.

Framing as ioSender: every write() goes out as one binary frame, so a line
is one frame and a real-time command (?, !, ~, 0x18, overrides, 0x85, 0xA3)
written alone is a 1-byte frame. Binary frames keep the bytes >= 0x80 as
they are (a text frame would send them UTF-8 encoded, 2 bytes). grblHAL
replies with text frames unless the "arduino" subprotocol is asked for,
both are accepted. grblHAL gives its input stream to one WebSocket session
only: bCNC and another sender cannot drive the machine at the same time.
"""

import threading
import time
import urllib.parse as urlparse

from serial.serialutil import (
    PortNotOpenError,
    SerialBase,
    SerialException,
    Timeout,
)

try:
    import websocket  # websocket-client
except ImportError:
    websocket = None

DEFAULT_PORT = 81  # grblHAL setting $307, WebSocket port
CONNECT_TIMEOUT = 5  # s
PING_INTERVAL = 5  # s without anything received: ping, to find a dead link
PONG_TIMEOUT = 10  # s without anything received after the ping: dead


class Serial(SerialBase):
    """WebSocket client looking like a serial port"""

    BAUDRATES = (9600, 19200, 38400, 57600, 115200, 230400, 250000,
                 500000, 1000000, 2000000)
    SCHEME = "ws"

    # ----------------------------------------------------------------------
    def open(self):
        if websocket is None:
            raise SerialException(
                "WebSocket support needs the websocket-client package: "
                "pip install websocket-client")
        if self._port is None:
            raise SerialException(
                "Port must be configured before it can be used.")
        if self.is_open:
            raise SerialException("Port is already open.")
        self._buffer = bytearray()
        self._cond = threading.Condition()
        self._error = None
        self._closing = False
        url = self.from_url(self.portstr)
        try:
            self._ws = websocket.create_connection(
                url, timeout=CONNECT_TIMEOUT, enable_multithread=True)
        except Exception as e:
            self._ws = None
            raise SerialException(
                f"Could not open port {self.portstr}: {e}") from e
        self._ws.settimeout(PING_INTERVAL)
        self.is_open = True
        self._thread = threading.Thread(
            target=self._reader, name="ws-reader", daemon=True)
        self._thread.start()

    # ----------------------------------------------------------------------
    def from_url(self, url):
        """Check the URL, return it for websocket-client with the
        default port of grblHAL when none is given"""
        parts = urlparse.urlsplit(url)
        if parts.scheme != self.SCHEME:
            raise SerialException(
                f'expected a string in the form "{self.SCHEME}://<host>'
                f'[:<port>][/<path>]": not starting with {self.SCHEME}:// '
                f'({parts.scheme!r})')
        if not parts.hostname:
            raise SerialException(f"no host in {url!r}")
        try:
            port = parts.port
        except ValueError as e:
            raise SerialException(f"bad port in {url!r}: {e}") from e
        if port is None:
            port = DEFAULT_PORT
        host = parts.hostname
        if ":" in host:  # IPv6
            host = f"[{host}]"
        return urlparse.urlunsplit(
            (parts.scheme, f"{host}:{port}", parts.path or "/",
             parts.query, ""))

    # ----------------------------------------------------------------------
    def _reconfigure_port(self):
        """Nothing to configure, the baud rate is ignored"""

    def _update_dtr_state(self):
        pass

    def _update_rts_state(self):
        pass

    def _update_break_state(self):
        pass

    # ----------------------------------------------------------------------
    # Thread receiving the frames into the buffer, pings an idle link
    # ----------------------------------------------------------------------
    def _reader(self):
        ws = self._ws
        last = time.monotonic()
        pinged = False
        while not self._closing:
            try:
                opcode, data = ws.recv_data()
            except websocket.WebSocketTimeoutException:
                now = time.monotonic()
                if pinged and now - last > PONG_TIMEOUT:
                    self._fail("WebSocket: no reply from the controller")
                    return
                if not pinged:
                    try:
                        ws.ping()
                    except Exception as e:
                        self._fail(f"WebSocket: {e}")
                        return
                    pinged = True
                continue
            except Exception as e:
                self._fail(f"WebSocket: {e}" if str(e)
                           else "WebSocket: connection closed")
                return
            last = time.monotonic()
            pinged = False
            if opcode == websocket.ABNF.OPCODE_CLOSE:
                self._fail("WebSocket: closed by the controller")
                return
            if opcode in (websocket.ABNF.OPCODE_TEXT,
                          websocket.ABNF.OPCODE_BINARY) and data:
                if isinstance(data, str):
                    data = data.encode("latin-1", "replace")
                with self._cond:
                    self._buffer.extend(data)
                    self._cond.notify_all()
            # pong and other control frames: only alive

    def _fail(self, msg):
        with self._cond:
            if self._error is None and not self._closing:
                self._error = msg
            self._cond.notify_all()

    def _check(self):
        """Raise once the link is dead and all received is read"""
        if not self.is_open:
            raise PortNotOpenError()
        if self._error is not None and not self._buffer:
            raise SerialException(self._error)

    # ----------------------------------------------------------------------
    def close(self):
        if not self.is_open:
            return
        self._closing = True
        self.is_open = False
        ws = self._ws
        self._ws = None
        if ws is not None:
            try:
                ws.close(timeout=1)
            except Exception:
                pass
        with self._cond:
            self._cond.notify_all()

    # ----------------------------------------------------------------------
    @property
    def in_waiting(self):
        if not self.is_open:
            raise PortNotOpenError()
        with self._cond:
            if self._error is not None and not self._buffer:
                # make the next read() report the dead link
                return 1
            return len(self._buffer)

    # ----------------------------------------------------------------------
    def _wait(self, ready):
        """Wait, up to the timeout, until ready() or the link is dead.
        Called with the condition held"""
        timeout = Timeout(self._timeout)
        while not ready() and self._error is None and self.is_open:
            left = timeout.time_left()
            if left is not None and left <= 0:
                break
            self._cond.wait(left)

    def read(self, size=1):
        with self._cond:
            self._check()
            self._wait(lambda: len(self._buffer) >= size)
            self._check()
            data = bytes(self._buffer[:size])
            del self._buffer[:size]
            return data

    def readline(self, size=-1):
        """A line up to the newline, or what came in until the timeout:
        not byte per byte as the generic readline() of io"""
        with self._cond:
            self._check()
            self._wait(lambda: b"\n" in self._buffer
                       or 0 <= size <= len(self._buffer))
            self._check()
            n = self._buffer.find(b"\n") + 1 or len(self._buffer)
            if size >= 0:
                n = min(n, size)
            data = bytes(self._buffer[:n])
            del self._buffer[:n]
            return data

    # ----------------------------------------------------------------------
    def write(self, data):
        if not self.is_open:
            raise PortNotOpenError()
        if self._error is not None:
            raise SerialException(self._error)
        data = bytes(data)
        if not data:
            return 0
        try:
            self._ws.send_binary(data)
        except Exception as e:
            self._fail(f"WebSocket: {e}")
            raise SerialException(f"WebSocket: {e}") from e
        return len(data)

    def flush(self):
        """Every write() is sent at once"""

    def reset_input_buffer(self):
        if not self.is_open:
            raise PortNotOpenError()
        with self._cond:
            self._buffer.clear()

    def reset_output_buffer(self):
        """Nothing kept to send"""
