"""pyserial URL handler for wss://, WebSocket over TLS (grblHAL with
LWIP_ALTCP_TLS), see protocol_ws"""

from transport import protocol_ws


class Serial(protocol_ws.Serial):
    SCHEME = "wss"
