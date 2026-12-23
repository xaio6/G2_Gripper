"""离线回归测试。所有串口通信都在内存中完成。"""

import io
import json
import struct
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import demo
from pro_gripper import GripperPositionSettings, ZDTGripperSDK
from pro_gripper import _ucp


EXAMPLE = Path(__file__).resolve().with_name("gripper.example.json")


def encoder(ticks):
    return struct.pack(">BI", int(ticks < 0), abs(ticks))


def response_frame(seq, data, status=0, error=0):
    payload = (struct.pack("<BHB", 0x80, 1, status) + struct.pack("<BHH", 0x81, 2, error)
               + struct.pack("<BH", 0x82, len(data)) + data)
    body = struct.pack("<BBHH", 1, 0x81, seq, len(payload)) + payload
    return b"\x55\xaa" + body + struct.pack("<H", _ucp.crc16_ibm(body))


class VirtualPort:
    """仅模拟控制器应答和编码器，不模拟负载和机械行程。"""

    def __init__(self):
        self.is_open = True
        self.buffer = bytearray()
        self.frames = []
        self.ops = []
        self.targets = []
        self.position = self.target = -115
        self.direction = 1
        self.flags = 2
        self.probe = (b"\xcb\x01", 0, 0)
        self.ack = b"\x02"
        self.moving = True
        self.errors = {}
        self.fragment = None
        self.prefix = b""

    def reset_input_buffer(self):
        self.buffer.clear()

    def reset_output_buffer(self):
        pass

    def flush(self):
        pass

    def close(self):
        self.is_open = False

    @property
    def in_waiting(self):
        return len(self.buffer)

    def read(self, count):
        n = min(count, self.fragment or count)
        part = bytes(self.buffer[:n])
        del self.buffer[:n]
        return part

    def write(self, frame):
        self.frames.append(frame)
        assert frame[:4] == b"\x55\xaa\x01\x01"
        seq, length = struct.unpack_from("<HH", frame, 4)
        assert len(frame) == length + 10
        assert int.from_bytes(frame[-2:], "little") == _ucp.crc16_ibm(frame[2:-2])
        fields = {}
        i = 8
        while i < len(frame) - 2:
            tag, size = struct.unpack_from("<BH", frame, i)
            fields[tag] = frame[i + 3:i + 3 + size]
            i += size + 3
        assert fields[1] == bytes([getattr(self, "expected_id", 7)]) and fields[2] == b"\x01"
        op, args = fields[3][0], fields[0x10]
        self.ops.append((op, args))
        data, status, error = b"\x02", 0, 0
        if self.errors.get(op):
            data, status, error = self.errors[op].pop(0)
        elif op == 0x14 and not args:
            data, status, error = self.probe
        elif op == 0x14:
            value = struct.unpack("<iHH", args)
            self.targets.append(value)
            data = self.ack
            if data == b"\x02":
                self.target = value[0] * self.direction
                if self.moving:
                    self.position = self.target
        elif op == 1:
            self.flags = (self.flags & ~1) | args[0]
        elif op == 0x20:
            data = encoder(self.position)
        elif op == 0x29:
            data = encoder(self.target)
        elif op == 0x23:
            data = bytes([self.flags])
        elif op in (0x25, 0x26, 0x27):
            data = struct.pack(">H", {0x25: 24000, 0x26: 110, 0x27: 285}[op])
        else:
            assert op in (2, 0x45)
        self.buffer.extend(self.prefix + response_frame(seq, data, status, error))
        return len(frame)


class GripperTests(unittest.TestCase):
    def setUp(self):
        self.port = VirtualPort()
        serial = patch("pro_gripper._ucp.serial.Serial", return_value=self.port)
        self.serial = serial.start()
        self.addCleanup(serial.stop)
        self.sdk = ZDTGripperSDK.from_config("TEST", EXAMPLE)
        self.settings = self.sdk.get_position_settings()
        self.addCleanup(self.sdk.disconnect)

    def test_config_does_not_connect(self):
        self.serial.assert_not_called()
        self.assertEqual(self.settings, GripperPositionSettings(-11.5, 1920.4, 180, 1, 500, 500))
        self.assertEqual(self.sdk.close_timeout_s, 360)
        with self.sdk:
            self.assertTrue(self.sdk.is_connected())
            self.assertEqual(self.port.ops, [])
        self.assertFalse(self.sdk.is_connected())

    def test_s1_manual_wire_bytes(self):
        with self.sdk as g:
            g.clamp(position_settings=self.settings)
            self.assertEqual([f.hex() for f in self.port.frames], [
                "55aa010101001400010100070201000103010014040200f4011000005b50",
                "55aa0101020014000101000702010001030100200402002c01100000f97d",
                "55aa010103001600010100070201000103010001040200f401100200010034fd",
                "55aa010104001c00010100070201000103010014040200f401100800044b00000807f40156aa",
            ])
            self.assertTrue(g.observe_endpoint(self.settings, closed=True))
            self.assertEqual(g.read_physical_state()["state"], "closed")
            g.open(position_settings=self.settings)
            self.assertEqual(g.read_physical_state()["state"], "open")
            self.assertEqual(self.port.targets, [(19204, 1800, 500), (-115, 1800, 500)])
            self.assertFalse(g.release_if_clamped())

    def test_custom_angles_speed_current_and_reverse(self):
        custom = replace(self.settings, open_deg=12.3, closed_deg=-701.1, direction=-1,
                         speed_rpm=86.5, open_ma=381, close_ma=646)
        self.port.direction = -1
        with self.sdk as g:
            g.close(position_settings=custom)
            self.assertEqual(g.read_position(), -701.1)
            g.open(position_settings=custom)
            self.assertEqual(g.read_position(), 12.3)
            self.assertEqual(self.port.targets, [(7011, 865, 646), (-123, 865, 381)])

    def test_repeated_auto_control_and_override(self):
        with self.sdk as g:
            for current in (450, 520):
                g.clamp(current_ma=current)
                self.assertTrue(g.observe_endpoint(self.settings, closed=True))
                g.open(current_ma=301)
            self.assertEqual([t[2] for t in self.port.targets], [450, 301, 520, 301])
            self.assertIn((0x45, b""), self.port.ops)
            self.assertEqual(self.settings.open_ma, 500)

    def test_feedback_and_units_without_motion(self):
        with self.sdk as g:
            self.assertTrue(g.check_support())
            self.assertEqual(g.read_target_deg(), -11.5)
            self.assertEqual(g.read_physical_state()["state"], "open")
            self.assertEqual(g.read_electrical_parameters(),
                             dict(phase_ma=285, bus_ma=110, bus_mv=24000))
            self.assertTrue(all((op >= 0x20 or op == 0x14) and not args for op, args in self.port.ops))

    def test_missing_or_unknown_capability_never_enables(self):
        with self.sdk as g:
            for probe in [(b"", 2, 0x4fff), (b"", 3, 0), (b"\x02", 0, 0)]:
                self.port.probe = probe
                with self.assertRaises(RuntimeError):
                    g.clamp()
            self.assertEqual(self.port.ops, [(0x14, b"")] * 3)

    def test_bad_ack_stops_and_disables(self):
        self.port.ack = b""
        with self.sdk as g:
            with self.assertRaises(RuntimeError):
                g.clamp(position_settings=self.settings)
            self.assertEqual(self.port.ops[-2:], [(2, b"\x00"), (1, b"\x00\x00")])
            self.assertFalse(g.release_if_clamped())

    def test_obstruction_is_not_an_endpoint(self):
        self.port.position = 8100
        self.port.moving = False
        with self.sdk as g:
            g.clamp()
            self.assertEqual(g.read_physical_state()["state"], "unknown")
            self.assertFalse(g.observe_endpoint(self.settings, closed=True))
            with self.assertRaisesRegex(RuntimeError, "尚未确认"):
                g.open()
            self.assertEqual(self.port.ops[-2:], [(2, b"\x00"), (1, b"\x00\x00")])

    def test_feedback_tolerance_requires_matching_target(self):
        self.port.position, self.port.target = 19201, 19203
        with self.sdk as g:
            self.assertEqual(g.read_physical_state()["state"], "closed")
            for bad_flags in (0, 6, 10):
                self.port.flags = bad_flags
                self.assertEqual(g.read_physical_state()["state"], "unknown")
            self.port.flags, self.port.target = 2, 19204
            self.assertEqual(g.read_physical_state()["state"], "unknown")

    def test_timeout_only_releases_once(self):
        done = threading.Event()
        result = []
        def callback(ok, error):
            result.append((ok, error))
            done.set()
        with self.sdk as g:
            g.set_close_timeout_callback(callback)
            g.clamp(position_settings=replace(self.settings, open_ma=420))
            g.set_close_timeout(0.02)
            self.assertTrue(done.wait(2))
            self.assertEqual(result, [(True, "")])
            self.assertEqual(self.port.targets, [(19204, 1800, 500), (-115, 1800, 420)])
            self.assertFalse(g.release_if_clamped())

    def test_stop_disable_and_stale_timers(self):
        with self.sdk as g:
            g.enable_idle()
            self.assertTrue(g.read_physical_state()["enabled"])
            g.clamp()
            generation = g._close_timeout_generation
            g.stop()
            self.assertTrue(g.read_physical_state()["enabled"])
            g._handle_close_timeout(generation, self.settings)
            g.disable()
            self.assertFalse(g.read_physical_state()["enabled"])
            self.assertEqual(len(self.port.targets), 1)

    def test_fault_retry_partial_frame_and_bad_crc(self):
        self.port.fragment = 7
        self.port.errors[0x20] = [(b"", 3, 0), (b"", 4, 0)]
        broken = bytearray(response_frame(1, encoder(1)))
        broken[-1] ^= 1
        self.port.prefix = b"\x00" + bytes(broken) + response_frame(999, encoder(9))
        with self.sdk as g:
            self.assertEqual(g.read_position(), -11.5)
            self.assertEqual(len(self.port.ops), 3)
            self.port.errors[0x20] = [(b"\x00\x00", 0, 0)]
            with self.assertRaises(RuntimeError):
                g.clamp()
            self.assertFalse(self.port.targets)

    def test_invalid_parameters_do_not_move(self):
        for key, value in [("close_ma", 0), ("open_ma", 2001), ("direction", 0),
                           ("open_deg", 1920.4), ("speed_rpm", 10.01), ("closed_deg", float("nan")),
                           ("control_mode", "current")]:
            with self.assertRaises(ValueError):
                replace(self.settings, **{key: value})
        for invalid in (0, -1, 256, True):
            with self.assertRaises(ValueError):
                ZDTGripperSDK(port="TEST", motor_id=invalid)
        with self.sdk as g:
            with self.assertRaises(ValueError):
                g.clamp(current_ma=500.5)
            self.port.position = 30000
            with self.assertRaises(ValueError):
                g.clamp()
            self.assertFalse(self.port.targets)

    def test_demo_status_and_custom_cycle(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            path = Path(tmp) / "夹爪 参数.json"
            config = json.loads(EXAMPLE.read_text(encoding="utf-8"))
            config["position_settings"].update(open_ma=392, close_ma=615)
            path.write_text(json.dumps(config), encoding="utf-8-sig")
            self.assertEqual(demo.main(["status", "--port", "TEST"]), 0)
            self.assertFalse(self.port.targets)
            self.port.is_open = True
            self.assertEqual(demo.main(["cycle", "--port", "TEST", "--config", str(path)]), 0)
            self.assertEqual(self.port.targets, [(19204, 1800, 615), (-115, 1800, 392)])

    def test_config_required_for_motion(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            demo.main(["close", "--port", "TEST"])
        self.serial.assert_not_called()
        with ZDTGripperSDK(port="TEST") as g:
            with self.assertRaises(ValueError):
                g.clamp()
            self.assertFalse(self.port.ops)

    def test_cli_timeout_and_manual_interrupt(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            path = Path(tmp) / "example.json"
            config = json.loads(EXAMPLE.read_text(encoding="utf-8"))
            config["close_timeout_s"] = 0.05
            path.write_text(json.dumps(config), encoding="utf-8")
            self.assertEqual(demo.main(["close", "--port", "TEST", "--config", str(path)]), 0)
            self.assertEqual([cmd[0] for cmd in self.port.targets], [19204, -115])
            self.port.is_open = True
            with patch.object(ZDTGripperSDK, "observe_endpoint", side_effect=KeyboardInterrupt):
                self.assertEqual(demo.main(["cycle", "--port", "TEST", "--config", str(EXAMPLE)]), 130)
            self.assertEqual(self.port.ops[-1], (2, b"\x00"))
            self.assertFalse(self.port.is_open)

    def test_timeout_rejection_attempts_stop_disable_and_reports_failure(self):
        results = []
        with self.sdk as g, self.assertLogs("pro_gripper.gripper_sdk", level="ERROR"):
            g.set_close_timeout_callback(lambda ok, error: results.append((ok, error)))
            g.clamp()
            self.port.probe = (b"", 2, 0x4fff)
            g._close_timeout_timer.cancel()
            g._handle_close_timeout(g._close_timeout_generation, self.settings)
            self.assertFalse(results[0][0])
            self.assertIn("不支持", results[0][1])
            self.assertEqual(self.port.ops[-2:], [(2, b"\x00"), (1, b"\x00\x00")])

    def test_stop_not_acknowledged_and_reconnect(self):
        with self.sdk as g:
            g.clamp()
            self.port.errors[2] = [(b"", 3, 0x4034)]
            with self.assertRaises(RuntimeError):
                g.stop()
            self.assertTrue(g.release_if_clamped())
        self.port.is_open = True
        with self.sdk as g:
            self.assertTrue(g.is_connected())
            self.assertEqual(g.read_position(), -11.5)
            g.stop()
        self.assertFalse(self.port.is_open)

    def test_missing_port_and_invalid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "missing.json"
            with self.assertRaises(ValueError):
                ZDTGripperSDK.from_config("TEST", path)
            for contents in ("{", "[]", '{"position_settings": {}}'):
                path.write_text(contents, encoding="utf-8")
                with self.assertRaises(ValueError):
                    ZDTGripperSDK.from_config("TEST", path)
        self.serial.assert_not_called()
        self.serial.side_effect = OSError("busy")
        with self.assertRaisesRegex(RuntimeError, "串口"):
            self.sdk.connect()
        self.assertFalse(self.sdk.is_connected())


if __name__ == "__main__":
    unittest.main()
