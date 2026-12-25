"""Afore three-phase RS485 protocol, section 3.3 (generation records)."""
import struct
from binascii import crc_hqx

_ESCAPE = {2: 0xE7, 3: 0xE8, 27: 0}
_UNESCAPE = {v: k for k, v in _ESCAPE.items()}


def build_request(address: int, token: int) -> bytes:
    """Only request live data. Address zero is broadcast and has no reply."""
    if not (1 <= address <= 65535 and 1 <= token <= 65535):
        raise ValueError("Invalid Afore address or token")
    body = struct.pack(">HHB", address, token, 0x10)
    frame = bytearray([2])
    for byte in body + crc_hqx(body, 0).to_bytes(2, "big"):
        if byte in _ESCAPE:
            frame.extend((27, _ESCAPE[byte]))
        else:
            frame.append(byte)
    frame.append(3)
    return bytes(frame)


def decode_response(frame: bytes, address: int, token: int) -> list[int]:
    """Expose status (6 words), measurements (14) and counters (10) in wire order."""
    if not frame.startswith(b"\x02") or not frame.endswith(b"\x03"):
        raise ValueError("Invalid Afore frame delimiters")
    body = bytearray()
    data = iter(frame[1:-1])
    for byte in data:
        if byte == 27:
            escaped = next(data, None)
            if escaped not in _UNESCAPE:
                raise ValueError("Invalid Afore escape")
            byte = _UNESCAPE[escaped]
        elif byte in (2, 3):
            raise ValueError("Unexpected Afore delimiter")
        body.append(byte)
    if len(body) != 67 or body[:5] != struct.pack(">HHB", address, token, 0x10):
        raise ValueError("Unexpected Afore response length, address, token or command")
    if crc_hqx(body[:-2], 0) != int.from_bytes(body[-2:], "big"):
        raise ValueError("Invalid Afore CRC")
    return list(struct.unpack(">30H", body[5:-2]))
