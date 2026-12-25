"""Offline regression tests using serial captures from a BNT006KTL T4."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from custom_components.solarman.device import Device
from custom_components.solarman.provider import ConfigurationProvider

from custom_components.solarman.pysolarman import Solarman
from custom_components.solarman.pysolarman.afore import build_request, decode_response


class AforeTest(unittest.TestCase):
    def test_production_request(self):
        self.assertEqual(build_request(1, 1), bytes.fromhex("02 00 01 00 01 10 57 b4 03"))

    def test_corrupt_or_unrelated_response(self):
        for frame in (CAPTURE[:-3] + b"\x00\x00\x03", CAPTURE[:-4], b"\x05\x00",
                      CAPTURE.replace(b"\x1b\xe7", b"\x1b\xff")):
            with self.assertRaises(ValueError):
                decode_response(frame, 1, 1)
        for address, token in ((2, 1), (1, 2)):
            with self.assertRaises(ValueError):
                decode_response(CAPTURE, address, token)

    def test_decoded_capture(self):
        self.assertEqual(decode_response(CAPTURE, 1, 1), [
            0, 0, 0, 0, 0, 0x04a7, 2370, 2373, 2380, 6, 6, 6,
            3051, 8, 3350, 7, 500, 501, 348, 348, 0, 298, 0, 455,
            0, 420, 0, 11645, 0x02da, 0xcec1,
        ])


CAPTURE = bytes.fromhex(
    "02 0001 0001 10 0000 0000 0000 0000 0000 04a7 "
    "0942 0945 094c 0006 0006 0006 0beb 0008 0d16 0007 01f4 01f5 015c 015c "
    "0000012a 000001c7 000001a4 00002d7d 1be7dacec1 ae99 03"
)


class DeviceTest(unittest.IsolatedAsyncioTestCase):
    async def start_logger(self, payload, split=False):
        requests = []

        async def logger(reader, writer):
            try:
                header = await reader.readexactly(11)
                packet = header + await reader.readexactly(int.from_bytes(header[1:3], "little") + 2)
                requests.append(packet)
                reply = bytes([165, 14 + len(payload), 0, 16, 21]) + header[5:11] + b"\x02\x01" + bytes(12) + payload
                if split:
                    writer.write(reply[:15])
                    await writer.drain()
                    await asyncio.sleep(0.02)
                writer.write(reply[15 if split else 0:] + bytes([sum(reply[1:]) % 256, 21]))
                await writer.drain()
                await reader.read()
            finally:
                writer.close()

        server = await asyncio.start_server(logger, "127.0.0.1", 0)
        return server, requests

    async def test_modbus_read_still_works(self):
        server, requests = await self.start_logger(bytes.fromhex("01 04 02 0942 3f51"))
        client = Solarman("127.0.0.1", server.sockets[0].getsockname()[1], "tcp", 1700000001, 1, 2)
        async with server, asyncio.timeout(4):
            try:
                self.assertEqual(await client.execute(4, 1, count=1), [2370])
            finally:
                await client.close()
        self.assertEqual(requests[0][26:-2], bytes.fromhex("01 04 0001 0001 600a"))

    async def test_poll_through_logger(self):
        async def discovery(hass, host):
            async def responses():
                yield {"ip": host, "serial": 1700000001, "mac": "000000000001"}
            return responses()

        server, requests = await self.start_logger(CAPTURE, split=True)
        hass = SimpleNamespace(config=SimpleNamespace(path=lambda path: path))
        entry = SimpleNamespace(title="Afore", options={
            "host": "127.0.0.1", "port": server.sockets[0].getsockname()[1],
            "lookup_file": "afore_t4_rs485.yaml",
        })
        device = Device(ConfigurationProvider(hass, entry))
        async with server, asyncio.timeout(4):
            with patch("custom_components.solarman.provider.discover", discovery), \
                 patch("custom_components.solarman.provider.request") as http:
                try:
                    await device.setup()
                    http.assert_not_called()
                    values = await device.get(0)
                    parser = device.profile.parser
                    self.assertEqual(len(parser.get_entity_descriptions("sensor")), 20)
                    self.assertEqual(len(parser.get_entity_descriptions("binary_sensor")), 8)
                    for token, capture, power, energy in EXTRA_READINGS:
                        words = decode_response(capture, 1, token)
                        parser.schedule_requests(10)
                        reading = parser.process({(0x10, 0): words})
                        self.assertEqual(reading["production_power_sensor"][0], power)
                        self.assertEqual(reading["total_production_sensor"][0], energy)
                    self.assertEqual(await device.get(5), {None: None})
                    with self.assertRaises(NotImplementedError):
                        await device.execute(6, 0, data=1)
                finally:
                    await device.shutdown()
        self.assertEqual(len(requests), 1)
        req = requests[0]
        self.assertEqual(req[:5], bytes.fromhex("a5 18 00 10 45"))
        self.assertEqual(req[7:11], (1700000001).to_bytes(4, "little"))
        self.assertEqual(req[26:-2], bytes.fromhex("02 00 01 00 01 10 57 b4 03"))
        self.assertEqual(req[-2:], bytes([sum(req[1:-2]) % 256, 21]))
        for key, expected in {
            "production_power_sensor": 420, "daily_production_sensor": 0.298,
            "total_production_sensor": 47894.209, "peak_power_sensor": 455,
            "grid_l1_voltage_sensor": 237, "grid_frequency_sensor": 50,
            "pv1_power_sensor": 244.08, "pv2_voltage_sensor": 335,
            "module_temperature_sensor": 50.1, "housing_temperature_sensor": 34.8,
            "daily_runtime_sensor": 11645, "generating_binary_sensor": 1,
        }.items():
            self.assertEqual(values[key][0], expected, key)


EXTRA_READINGS = [
    (4, bytes.fromhex(
        "02 0001 0004 10 0000 0000 0000 0000 0000 04a7 "
        "0942 0945 094f 0006 0006 0006 0bc5 0008 0d0d 0007 01f4 01f5 015c 015c "
        "0000012b 000001c7 000001c2 00002d8c 1be7dacec2 3ed7 03"
    ), 450, 47894.210),
    (5, bytes.fromhex(
        "02 0001 0005 10 0000 0000 0000 0000 0000 04a7 "
        "0945 0945 094c 0006 0006 0006 0bd0 0008 0d1d 0007 01f4 01f5 015c 015c "
        "0000012c 000001c7 000001c3 00002d91 1be7dacec3 8c3b 03"
    ), 451, 47894.211),
]
