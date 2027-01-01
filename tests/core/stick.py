"""Simulated LSW-5 logger: real UDP (AT commands) and TCP (Modbus RTU or Solarman V5) on loopback."""
import time
import struct
import asyncio

from solarman_core.pysolarman.umodbus.client.serial.redundancy_check import get_crc

SERIAL = 3100000001

def rtu_response(req: bytes) -> bytes:
    if req[1] in (3, 4):
        start, count = struct.unpack(">HH", req[2:6])
        body = req[:2] + bytes([count * 2]) + b"".join(struct.pack(">H", (start + i) & 0xFFFF) for i in range(count))
    else:
        body = req[:6]
    return body + get_crc(body)

def v5_response(req: bytes, payload: bytes) -> bytes:
    frame = b"\xa5" + struct.pack("<H", len(payload)) + b"\x10\x15" + req[5:7] + struct.pack("<I", SERIAL) + payload
    return frame + bytes([sum(frame[1:]) & 0xFF]) + b"\x15"

class Stick(asyncio.DatagramProtocol):
    def __init__(self, ip: str, port: int = 8899, flip: float = 20, mode: str = "throughput"):
        self.ip, self.port, self.flip, self.mode = ip, port, flip, mode
        self.netp = "UDP,Server,8899,0.0.0.0"
        self.uart = "+ok=9600,8,1,NONE,NFC"
        self.netp_reply = b"+ok\r\n"
        self.discovery = True
        self.mute = False
        self.replies = []  # one-off replacements: callable(request) -> list of TCP chunks
        self.at_mode = set()
        self.log: list[tuple[float, str]] = []
        self.writers: list[asyncio.StreamWriter] = []
        self.requests = 0
        self.connect_errors = 0
        self._flip = None
        self._tasks = set()

    async def __aenter__(self):
        self.udp, _ = await asyncio.get_running_loop().create_datagram_endpoint(lambda: self, local_addr = (self.ip, 48899))
        self.tcp = await asyncio.start_server(self._on_tcp, self.ip, self.port)
        return self

    async def __aexit__(self, *_):
        self.udp.close()
        self.tcp.close()
        self.drop()
        if self._flip:
            self._flip.cancel()
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions = True)

    def drop(self):
        for w in self.writers:
            w.close()
        self.writers.clear()

    def sent(self, prefix: str):
        return [t for t, m in self.log if m.startswith(prefix)]

    def datagram_received(self, data, addr):
        message = data.decode().strip()
        self.log.append((time.monotonic(), message))
        if message == "WIFIKIT-214028-READ":
            if self.discovery:
                self.udp.sendto(f"{self.ip},AABBCCDDEEFF,{SERIAL}".encode(), addr)
        elif message == "+ok":
            self.at_mode.add(addr)
        elif message == "AT+Q":
            self.at_mode.discard(addr)
        elif addr in self.at_mode and message == "AT+UART":
            self.udp.sendto(self.uart.encode(), addr)
        elif addr in self.at_mode and message.startswith("AT+NETP="):
            if self.netp_reply:
                self.udp.sendto(self.netp_reply, addr)
            if self.netp_reply == b"+ok\r\n":
                self.netp = message.removeprefix("AT+NETP=")
                if self._flip:
                    self._flip.cancel()
                self._flip = asyncio.get_running_loop().call_later(self.flip, self._to_udp)
                if self.netp.startswith("TCP,Client"):
                    self._spawn(self._dial())

    def _spawn(self, coro):
        self._tasks.add(t := asyncio.create_task(coro))
        t.add_done_callback(self._tasks.discard)

    def _to_udp(self):
        self.netp = "UDP,Server,8899,0.0.0.0"

    async def _dial(self):
        _, _, port, host = self.netp.split(",")
        try:
            reader, writer = await asyncio.open_connection(host, int(port), local_addr = (self.ip, 0))
        except OSError:
            self.connect_errors += 1
            return
        await self._serve(reader, writer, True)

    async def _on_tcp(self, reader, writer):
        self._tasks.add(t := asyncio.current_task())
        t.add_done_callback(self._tasks.discard)
        await self._serve(reader, writer, self.mode == "cmd" or self.netp.startswith("TCP,Server"))

    async def _serve(self, reader, writer, alive: bool):
        self.writers.append(writer)
        try:
            while req := await reader.read(1024):
                if not alive or self.mute:
                    continue
                if self.mode == "cmd":
                    if req[:1] == b"\xa5":
                        writer.write(v5_response(req, b"\x05\x00"))
                    continue
                self.requests += 1
                for chunk in self.replies.pop(0)(req) if self.replies else [rtu_response(req)]:
                    writer.write(chunk)
                    await writer.drain()
                    await asyncio.sleep(0.03)
        except OSError:
            pass
        finally:
            writer.close()
