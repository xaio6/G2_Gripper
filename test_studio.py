"""界面端到端离线测试。虚拟串口下在 Qt 事件循环中点击真实控件。"""
from pathlib import Path
import os
import struct
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gripper_gui import configure_qt
configure_qt()

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog, QMessageBox, QLineEdit

from test_gripper import VirtualPort
from studio.controls import Editor, STYLE
from studio.profile import Profile, example
from studio.window import Console


class Bench(VirtualPort):
    def __init__(self):
        super().__init__()
        self.stuck_at = None
        self.custom_current = None
        self.can_rate = 500
        self.rate_calls = []
        self.old_bridge = False
        self.ignore_rate = False

    def write(self, frame):
        # 只模拟实际运动和反馈值，指令始终由交付 SDK 自行组帧与校验。
        if frame[19] == 0x7D:
            from test_gripper import response_frame
            args = frame[28:-2]
            self.rate_calls.append(args)
            if args and not self.ignore_rate:
                self.can_rate = int.from_bytes(args, "little")
            result = args or struct.pack("<H", self.can_rate)
            self.buffer.extend(response_frame(int.from_bytes(frame[4:6], "little"),
                               result, 2 if self.old_bridge else 0, 0x4fff if self.old_bridge else 0))
            return len(frame)
        cur = self.custom_current
        if cur is not None and frame[19] == 0x27:
            self.errors[0x27] = [(struct.pack(">H", cur), 0, 0)]
        n = super().write(frame)
        op, args = self.ops[-1]
        if op == 0x14 and args and self.ack == b"\x02":
            if self.stuck_at is not None and self.target > 0:
                self.position = self.stuck_at
                self.flags &= ~2
                self.custom_current = self.targets[-1][-1]
            elif self.moving:
                self.flags |= 2
                self.custom_current = 83
        return n


def wait_for(check, why, seconds=4):
    limit = time.monotonic() + seconds
    while not check():
        QTest.qWait(10)
        if time.monotonic() > limit:
            raise AssertionError(why)


def hidden_show(d):
    d.setAttribute(Qt.WA_DontShowOnScreen)
    QDialog.show(d)


class ConsoleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet(STYLE)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.port = Bench()
        self.serial = self.mock("pro_gripper._ucp.serial.Serial", side_effect=self.get_port)
        self.mock("studio.session.list_ports.comports", return_value=[
            SimpleNamespace(device="TEST", description="模拟设备")])
        self.mock("studio.window.config_path", side_effect=self.path)
        self.mock("studio.controls.Editor.show", new=hidden_show)
        self.confirm = self.mock("studio.window.CalibrationDialog.exec_",return_value=QDialog.Accepted)
        self.ask = self.mock("studio.window.QMessageBox.question", return_value=QMessageBox.Yes)
        self.win = Console()
        self.addCleanup(self.shutdown)
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.resize(1120, 745)
        self.win.show()
        wait_for(lambda: self.win.scan is None, "扫描未结束")
        self.assertEqual(self.win.port, "TEST")
        self.win.select_id(7)

    def mock(self, target, **kwargs):
        p = patch(target, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def path(self, port="TEST"):
        return self.folder / (port+".json")

    def get_port(self, **kw):
        self.assertEqual(kw["port"], "TEST")
        self.port.is_open = True
        return self.port

    def shutdown(self):
        w = self.win
        if w.editor:
            w.editor.reject()
        if w.session:
            w.session.submit("force")
            wait_for(lambda: w.session is None, "测试串口线程没有退出")
        w.close()
        w.deleteLater()
        QTest.qWait(10)

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text()+" 不可用")
        QTest.mouseClick(button, Qt.LeftButton)
        QApplication.processEvents()

    def save(self, **settings):
        self.click(self.win.settings)
        editor = self.win.editor
        for key, value in settings.items():
            if key == "direction":
                editor.fields[key].setCurrentIndex(editor.fields[key].findData(value))
            else:
                editor.fields[key].setText(str(value))
        self.click(editor.accept_btn)
        self.assertIsNone(self.win.editor)

    def connect(self):
        self.click(self.win.connect_btn)
        wait_for(lambda: self.win.connected and self.win.latest, "没有连接")

    def done(self):
        wait_for(lambda: self.win.command is None and self.win.pending is None, "动作尚未结束")

    def address_bus(self, ids):
        from test_gripper import response_frame
        orig = self.port.write
        def write(frame):
            address, op = frame[11], frame[19]
            self.port.expected_id = address
            if op == 0x7D: return orig(frame)
            if address not in ids:
                self.port.buffer.extend(response_frame(int.from_bytes(frame[4:6],"little"),b"",3,0x3002))
                return len(frame)
            if op == 0x52:
                assert frame[28] == 1
                ids.remove(address)
                ids.add(frame[29])
                self.port.buffer.extend(response_frame(int.from_bytes(frame[4:6],"little"),b"",3,0x3002))
                return len(frame)
            return orig(frame)
        self.port.write = write

    def test_bus_failure_is_not_reported_as_missing_address(self):
        from pro_gripper import discover_ids
        from pro_gripper._ucp import UcpResponse
        failed = UcpResponse(3,0x3002,b"",bytes.fromhex("01018000bf0500000000000007010000"))
        self.mock("pro_gripper._ucp.GripperMotor.request",return_value=failed)
        with self.assertRaisesRegex(RuntimeError,"CAN 发送异常"):
            discover_ids("TEST")
        self.assertFalse(self.port.targets)

    def test_auto_edit_without_address_dialog(self):
        w = self.win
        self.mock("studio.window.QInputDialog.getInt",side_effect=AssertionError("unexpected address dialog"))
        w.id_tag.setCurrentIndex(0)
        self.save(close_ma=613)
        self.click(w.settings)
        self.assertEqual(w.editor.read().motor_id,0)
        self.assertEqual(w.editor.read().position_settings.close_ma,613)
        w.editor.reject()
        self.assertFalse(self.path().exists())
        self.serial.assert_not_called()
        self.address_bus({12})
        self.connect()
        self.assertEqual(w.profile.motor_id,12)
        self.assertEqual(w.profile.position_settings.close_ma,613)
        self.assertFalse(self.port.targets)

    def test_auto_single_motion(self):
        self.address_bus({12})
        w=self.win
        w.select_id(0)
        self.connect()
        self.assertEqual(w.address,12)
        self.assertFalse(self.port.targets)
        self.save(close_ma=540)
        self.assertEqual(Profile.load(w.profile_path()).motor_id,12)
        self.assertFalse(self.path().exists())
        self.click(w.close_btn)
        self.done()
        self.click(w.open_btn)
        self.done()
        self.assertEqual([t[-1] for t in self.port.targets],[540,500])
        self.assertTrue(all(p[11]==12 for p in self.port.frames if p[19]==0x14))

    def calibration_drive(self, polarity=1, encoder=1, jam=False, mismatch=False, status=0):
        from test_gripper import response_frame
        self.port.position = 125
        writes = []
        orig = self.port.write
        def write(frame):
            if frame[19]!=0x11:
                return orig(frame)
            current, slope, sync = struct.unpack("<hHB",frame[28:-2])
            self.assertEqual((slope,sync),(1000,0))
            self.assertLessEqual(abs(current),500)
            writes.append(current)
            if not jam:
                travel = 15432 if not mismatch or len(writes)<4 else 10800
                self.port.position=125+(encoder*travel if current*polarity>0 else 0)
            self.port.buffer.extend(response_frame(int.from_bytes(frame[4:6],"little"),b"",status,0))
            return len(frame)
        self.port.write=write
        return writes

    def test_calibration_cancel_dialog(self):
        drive=self.calibration_drive()
        self.connect()
        self.confirm.return_value=QDialog.Rejected
        self.click(self.win.calibrate_btn)
        self.assertFalse(drive)
        self.assertIsNone(self.win.pending)

    def test_calibration_torque_timeout(self):
        drive=self.calibration_drive(status=3)
        self.connect()
        self.click(self.win.calibrate_btn)
        self.done()
        self.assertEqual(len(drive),1)
        self.assertIn("超时",self.win.cal_result.text())
        self.assertFalse(self.path().exists())
        self.assertIn((2,b"\x00"),self.port.ops)

    def test_auto_calibration_forward(self):
        drive=self.calibration_drive()
        w=self.win
        self.connect()
        self.click(w.calibrate_btn)
        wait_for(lambda: w.pending is None,"校准未完成",8)
        self.assertTrue(w.calibrated,w.bottom.text())
        self.assertEqual(drive,[500,-500,-500,500,-500,-500])
        s=Profile.load(self.path()).position_settings
        self.assertEqual((s.open_deg,s.closed_deg,s.direction),(12.5,1555.7,1))
        self.assertFalse(self.port.targets)
        self.click(w.close_btn)
        self.done()
        self.assertEqual(self.port.targets[-1],(15557,1800,500))

    def test_calibrate_reverse_and_save(self):
        drive=self.calibration_drive(polarity=-1)
        w=self.win
        self.save(open_ma=400,close_ma=470,speed_rpm=125,close_timeout_s=35)
        self.connect()
        self.click(w.calibrate_btn)
        wait_for(lambda:w.pending is None,"反向校准未完成",8)
        self.assertEqual(drive,[470,-470,400,400,-470,400,400])
        cfg=Profile.load(self.path())
        self.assertEqual(cfg.close_timeout_s,35)
        self.assertEqual(cfg.position_settings.direction,-1)
        self.assertEqual(cfg.position_settings.speed_rpm,125)
        self.assertEqual(cfg.position_settings.closed_deg,1555.7)
        self.assertEqual(self.port.position,125)

    def test_calibration_abort_preserves_profile(self):
        drive=self.calibration_drive()
        self.save()
        before=self.path().read_bytes()
        self.connect()
        w=self.win
        self.click(w.calibrate_btn)
        wait_for(lambda:len(drive)>0,"没有起动")
        self.click(w.stop_btn)
        self.done()
        self.assertEqual(len(drive),1)
        self.assertNotEqual(w.source.text(),"正在停止")
        self.assertEqual(self.path().read_bytes(),before)
        self.assertIn((2,b"\x00"),self.port.ops)

    def test_calibration_refuse_unstable(self):
        self.calibration_drive(mismatch=True)
        self.save()
        before=self.path().read_bytes()
        self.connect()
        self.click(self.win.calibrate_btn)
        wait_for(lambda:self.win.pending is None,"复测未结束",8)
        self.assertEqual(self.path().read_bytes(),before)
        self.assertIn("不一致",self.win.bottom.text())

    def test_calibration_jam(self):
        self.calibration_drive(jam=True)
        self.connect()
        self.click(self.win.calibrate_btn)
        self.done()
        self.assertFalse(self.path().exists())
        self.assertIn("没有明显位移",self.win.bottom.text())

    def test_rate_auto_and_session(self):
        self.address_bus({15})
        self.win.select_id(0)
        self.win.can_rate.setCurrentIndex(self.win.can_rate.findData(1000))
        self.connect()
        self.assertEqual(self.port.rate_calls,[b"",struct.pack("<H",1000),b"",b""])
        self.assertEqual(self.win.address,15)
        self.assertFalse(self.win.can_rate.isEnabled())
        self.assertFalse(self.port.targets)

    def test_wrong_rate_readback(self):
        self.port.ignore_rate=True
        self.win.can_rate.setCurrentIndex(1)
        self.click(self.win.connect_btn)
        wait_for(lambda:self.win.session is None,"速率错误未退出")
        self.assertIn("回读不一致", self.win.bottom.text())
        self.assertFalse(self.port.targets)

    def test_old_fixed_bridge(self):
        self.port.old_bridge=True
        self.win.can_rate.setCurrentIndex(1)
        self.click(self.win.connect_btn)
        wait_for(lambda:self.win.session is None,"旧版未退出")
        self.assertIn("2.4.1", self.win.bottom.text())
        self.win.can_rate.setCurrentIndex(0)
        self.connect()

    def test_fast_scan_and_fallback(self):
        from pro_gripper import discover_ids
        ids = {16, 255}
        self.address_bus(ids)
        seen = []
        self.assertEqual(discover_ids("TEST",preferred=16,progress=seen.append),[16])
        self.assertEqual(seen,[16])
        ids.remove(16)
        ids.add(15)
        seen.clear()
        self.assertEqual(discover_ids("TEST",preferred=16,progress=seen.append),[15])
        self.assertEqual(sorted(seen),list(range(1,21)))
        self.win.select_id(255)
        self.connect()
        self.assertEqual(self.win.address,255)

    def test_auto_many(self):
        self.address_bus({1,7,20,255})
        self.mock("studio.window.QInputDialog.getItem",return_value=("20",True))
        self.win.select_id(0)
        self.connect()
        self.assertEqual(self.win.address,20)
        self.assertFalse(self.port.targets)

    def test_change_address(self):
        ids={1,15}
        self.address_bus(ids)
        w=self.win
        w.select_id(1)
        self.mock("studio.window.QInputDialog.getInt",return_value=(15,True))
        self.click(w.change_btn)
        wait_for(lambda:not w.scan,"冲突检查")
        self.assertEqual(ids,{1,15})
        ids.remove(15)
        self.click(w.change_btn)
        wait_for(lambda:not w.scan,"修改地址")
        self.assertEqual(ids,{15})
        self.assertEqual(w.address,15)
        self.assertFalse(self.port.targets)

    def test_first_open_requests_calibration(self):
        w = self.win
        self.assertFalse(w.findChildren(QLineEdit))
        self.serial.assert_not_called()
        self.connect()
        self.click(w.open_btn)
        self.assertIsNone(w.editor)
        self.assertIn("校准",w.bottom.text())
        self.click(w.settings)
        self.assertIsNotNone(w.editor)
        self.assertFalse(self.port.targets)
        self.click(w.editor.accept_btn)
        self.assertFalse(self.port.targets)
        self.assertEqual(Profile.load(self.path()), example())
        self.click(w.open_btn)
        self.done()
        self.assertEqual(self.port.targets, [(-115, 1800, 500)])

    def test_complete_commands_current_and_feedback(self):
        w = self.win
        self.save(close_ma=612, open_ma=387, speed_rpm=91.5, open_deg=-10.3)
        self.connect()
        self.assertFalse(self.port.targets)
        self.click(w.close_btn)
        self.done()
        self.assertIsNotNone(w.deadline)
        self.assertEqual(w.monitor.note, "已全闭")
        self.assertEqual(w.limit, 612)
        self.click(w.open_btn)
        self.done()
        self.assertEqual(w.monitor.aperture, 1.0)
        self.assertEqual(w.limit, 387)
        self.assertIsNone(w.deadline)
        self.assertEqual(self.port.targets, [(19204, 915, 612), (-103, 915, 387)])
        self.assertEqual(w.latest["readings"]["bus_mv"], 24000)
        self.click(w.tabs[1])
        self.assertTrue(w.chart.mode)
        self.assertTrue(w.chart.points)
        self.click(w.tabs[0])
        self.assertFalse(w.chart.mode)
        self.assertIsNone(w.editor)

    def test_realistic_incomplete_close_and_release(self):
        w = self.win
        self.save(close_ma=800, open_ma=1000, open_deg=-10.3)
        self.port.stuck_at = 19171
        self.connect()
        self.click(w.close_btn)
        self.done()
        self.assertIn("3.3°", w.bottom.text())
        self.assertNotIn("已全闭", w.monitor.note)
        self.assertEqual(w.latest["readings"]["phase_ma"], 800)
        self.assertIsNotNone(w.deadline)
        self.click(w.open_btn)
        self.done()
        self.assertEqual(w.monitor.note, "已张开")
        self.assertEqual([v[2] for v in self.port.targets], [800, 1000])

    def test_timer_switches_curve_limit_and_does_not_open_twice(self):
        w = self.win
        self.save(close_ma=600, open_ma=441, close_timeout_s=0.25)
        self.connect()
        self.click(w.close_btn)
        wait_for(lambda: w.limit==441 and w.command is None, "保护未张开")
        self.assertIsNone(w.deadline)
        self.assertEqual(self.port.targets, [(19204, 1800, 600), (-115, 1800, 441)])
        self.assertEqual(w.monitor.note, "已张开")

    def test_saving_does_not_change_armed_protection(self):
        w = self.win
        self.save(close_timeout_s=1.0, open_ma=442, open_deg=-11.5)
        self.connect()
        self.click(w.close_btn)
        self.done()
        deadline = w.deadline
        self.save(close_timeout_s=45, open_ma=531, open_deg=-7.8)
        self.assertEqual(w.deadline, deadline)
        wait_for(lambda: w.limit==442 and w.command is None, "旧保护参数未生效")
        self.assertEqual(self.port.targets[-1], (-115, 1800, 442))
        self.assertNotIn((1,b"\x00\x00"), self.port.ops)
        self.click(w.open_btn)
        self.done()
        self.assertEqual(self.port.targets[-1], (-78, 1800, 531))

    def test_serial_read_recovery_no_replayed_action(self):
        w = self.win
        self.save()
        self.connect()
        self.port.errors[0x20] = [(b"", 2, 0)]*5
        wait_for(lambda: not w.latest["valid"], "没有清空失联数据")
        self.assertFalse(w.open_btn.isEnabled())
        self.assertTrue(w.stop_btn.isEnabled())
        self.assertIsNone(w.monitor.aperture)
        wait_for(lambda: w.latest["valid"], "未恢复位置")
        self.assertTrue(w.open_btn.isEnabled())
        self.assertFalse(self.port.targets)

    def test_signed_positions_bad_ack_and_recovery(self):
        w = self.win
        self.save(direction=-1, open_deg=19.6, closed_deg=-993.2, speed_rpm=86.5)
        self.port.position = 196
        self.port.direction = -1
        self.connect()
        self.port.ack = b""
        self.click(w.close_btn)
        self.done()
        self.assertIsNone(w.deadline)
        self.assertIn("未确认", w.bottom.text())
        self.assertIn((1,b"\x00\x00"), self.port.ops)
        self.port.ack = b"\x02"
        self.click(w.close_btn)
        self.done()
        self.assertEqual(w.monitor.aperture, 0.0)
        self.click(w.open_btn)
        self.done()
        self.assertEqual(self.port.targets[-2:], [(9932,865,500),(-196,865,500)])

    def test_profile_export_import_and_cancel(self):
        self.save(close_ma=460)
        path = self.folder/"夹爪 配置.json"
        self.click(self.win.settings)
        ed = self.win.editor
        self.mock("studio.controls.QFileDialog.getSaveFileName", return_value=(str(path),""))
        self.mock("studio.controls.QFileDialog.getOpenFileName", return_value=(str(path),""))
        ed.fields["open_ma"].setText("420")
        ed.export_cfg()
        self.assertEqual(Profile.load(path).position_settings.open_ma, 420)
        ed.reset_fields()
        ed.import_cfg()
        self.assertEqual(ed.read().position_settings.open_ma, 420)
        ed.reject()
        self.assertEqual(Profile.load(self.path()).position_settings.open_ma, 500)
        self.assertFalse(self.port.targets)

    def test_close_window_with_motion(self):
        self.save()
        self.port.moving = False
        self.connect()
        self.click(self.win.close_btn)
        wait_for(lambda: self.win.deadline is not None, "未进入闭合")
        self.win.close()
        wait_for(lambda: self.win.session is None and not self.win.isVisible(), "退出未释放串口")
        self.assertEqual(self.port.ops[-1], (2, b"\x00"))
        self.assertFalse(self.port.is_open)

    def test_refresh_capture_and_reset_are_read_only(self):
        w = self.win
        self.save(close_ma=470)
        self.connect()
        self.click(w.read_btn)
        self.done()
        self.assertIsNone(w.editor)
        self.assertFalse(isinstance(self.app.focusWidget(), QLineEdit))
        self.port.position = -112
        wait_for(lambda: w.latest["state"]["position_deg"]==-11.2, "位置未更新")
        self.click(w.settings)
        ed = w.editor
        self.click(ed.capture[1])
        self.assertEqual(ed.fields["open_deg"].text(), "-11.2")
        ed.fields["close_ma"].setText("0")
        self.click(ed.accept_btn)
        self.assertIsNotNone(w.editor)
        self.assertEqual(Profile.load(self.path()).position_settings.close_ma, 470)
        self.click(ed.restore)
        self.assertEqual(ed.read(), example())
        self.click(ed.accept_btn)
        self.assertEqual(Profile.load(self.path()), example())
        self.assertTrue(all(not args for _, args in self.port.ops))
        self.assertFalse(self.port.targets)

    def test_stop_interrupts_watch_and_cancels_timer(self):
        w = self.win
        self.save(close_timeout_s=0.3)
        self.port.moving = False
        self.connect()
        self.click(w.close_btn)
        wait_for(lambda: w.command=="close", "没有收到闭合应答")
        self.click(w.stop_btn)
        self.done()
        QTest.qWait(360)
        self.assertIsNone(w.deadline)
        self.assertIn((2, b"\x00"), self.port.ops)
        self.assertEqual(len(self.port.targets), 1)
        self.assertIsNone(w.editor)

    def test_enabled_disable_reconnect(self):
        w = self.win
        self.connect()
        self.click(w.power_btn)
        wait_for(lambda: w.latest["state"]["enabled"] is True, "未使能")
        self.click(w.power_btn)
        wait_for(lambda: w.latest["state"]["enabled"] is False, "未失能")
        self.click(w.connect_btn)
        wait_for(lambda: w.session is None, "未断开")
        self.assertFalse(self.port.is_open)
        self.connect()
        self.assertTrue(w.connected)
        self.assertFalse(self.port.targets)

    def test_unsupported_rejects_no_motion_then_reconnect(self):
        w = self.win
        self.port.probe=(b"", 2, 0x4fff)
        self.click(w.connect_btn)
        wait_for(lambda:w.session is None, "不支持时未退出")
        self.assertIn("不支持", w.bottom.text())
        self.assertEqual(self.port.ops, [(0x14,b"")])
        self.port.probe=(b"\xcb\x01", 0, 0)
        self.connect()
        self.assertFalse(self.port.targets)

    def test_delayed_connect_and_cancel_do_not_block_window(self):
        w=self.win
        waiting=threading.Event()
        gate=threading.Event()
        def slow(**kwargs):
            waiting.set()
            gate.wait(3)
            return self.get_port(**kwargs)
        self.serial.side_effect=slow
        self.click(w.connect_btn)
        wait_for(waiting.is_set, "串口未打开")
        painted=[]
        QTimer.singleShot(0, lambda: painted.append(True))
        self.click(w.tabs[1])
        self.click(w.connect_btn)
        wait_for(lambda:painted, "界面未响应")
        self.assertTrue(w.leaving and w.chart.mode==1)
        gate.set()
        wait_for(lambda:w.session is None, "取消连接未结束")
        self.assertFalse(self.port.ops)

    def test_disconnect_during_close_requires_stop_ack(self):
        w=self.win
        self.save()
        self.connect()
        self.click(w.close_btn)
        self.done()
        self.port.errors[2] = [(b"",3,0x4034)]
        self.ask.side_effect = [QMessageBox.Yes, QMessageBox.No, QMessageBox.Yes]
        self.click(w.connect_btn)
        wait_for(lambda:not w.leaving, "停止失败没有保留会话")
        self.assertIsNotNone(w.deadline)
        self.assertTrue(w.connected)
        self.click(w.connect_btn)
        wait_for(lambda:w.session is None, "未退出")
        self.assertIsNone(w.deadline)
        self.assertEqual(self.port.ops.count((2,b"\x00")),2)
        self.assertEqual(len(self.port.targets),1)


if __name__ == "__main__":
    unittest.main()
