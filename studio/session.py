"""串口由会话线程独占。界面只收已读到的反馈并提交动作。"""
from collections import deque
from dataclasses import replace
from threading import Condition
from time import monotonic

from PyQt5.QtCore import QThread, pyqtSignal
from serial.tools import list_ports

from pro_gripper.gripper_sdk import FEEDBACK_INTERVAL_S


class PortScan(QThread):
    found = pyqtSignal(object)

    def run(self):
        try:
            self.found.emit([(item.device, item.description) for item in sorted(list_ports.comports())])
        except (OSError, RuntimeError):
            self.found.emit(None)


def friendly(exc):
    if isinstance(exc, (RuntimeError, ValueError, TimeoutError)):
        return str(exc)
    return "串口通信中断，请检查 USB、供电及设备状态，断开后重新连接。"


class Session(QThread):
    # 只有 queued signal 触达窗口，定时器回调也不访问 QWidget。
    connected = pyqtSignal()
    measured = pyqtSignal(object)
    reply = pyqtSignal(str, bool, str)
    notice = pyqtSignal(str, str)
    feedback = pyqtSignal(object)
    protection = pyqtSignal(object)
    tracking = pyqtSignal(str, object)
    disconnect_failed = pyqtSignal(str)

    def __init__(self, port, profile, parent=None):
        super().__init__(parent)
        self.port, self.profile = port, profile
        self.rate = parent.can_rate.currentData() if parent else 500
        self._cv = Condition()
        self._queue = deque()
        self._motion = None
        self._held = None
        self._lost = False
        self._leaving = False
        self._ready = False

    def submit(self, cmd, arg=None):
        with self._cv:
            if self._leaving:
                return
            if cmd in ("quit", "force", "stop", "disable"):
                self._queue.clear()
                self._leaving = cmd in ("quit", "force")
            self._queue.append((cmd, arg))
            self._cv.notify()

    def _interrupted(self):
        with self._cv:
            return any(cmd not in ("refresh", "profile") for cmd, _ in self._queue)

    def _timeout(self, ok, message):
        # SDK 已经下发了自动张开。本线程只负责核对到位，不发送第二次。
        with self._cv:
            if not self._leaving and not any(c in ("stop", "disable") for c, _ in self._queue):
                self._queue.appendleft(("auto", (ok, message)))
                self._cv.notify()

    def _disarm(self):
        self._held = None
        self.protection.emit(None)

    def _sample(self, cfg=None):
        # 观察动作时以该次下发的行程为准。用户可能已给下次动作换过参数。
        cfg = cfg or self.profile.position_settings
        state = self.device.read_physical_state(position_settings=cfg)
        valid = state["position_deg"] is not None and state["raw_flags"] is not None
        # 停止或退出优先于补充读数。通信失败时不以旧读数充当实时数据。
        readings = {}
        target = None
        if valid and not self._interrupted():
            readings = self.device.read_electrical_parameters()
            if not self._interrupted():
                try:
                    target = self.device.read_target_deg()
                except (RuntimeError, OSError):
                    pass
        self.feedback.emit(dict(state=state, time=monotonic(), target=target, settings=cfg,
                                readings=readings, valid=valid))
        if self._ready and self._lost != (not valid):
            self._lost = not valid
            if valid:
                self.notice.emit("good", "已恢复夹爪实时反馈。")
            else:
                self.notice.emit("error", "位置或状态反馈中断，请检查供电和连接。必要时停止并重新连接。")
        return state

    def _watch(self, cmd, cfg):
        closed = cmd == "close"
        self._motion = cmd
        self.tracking.emit(cmd, cfg.close_ma if closed else cfg.open_ma)
        interrupted = False

        def update():
            nonlocal interrupted
            if not self._interrupted():
                self._sample(cfg)
            interrupted = self._interrupted()
            return interrupted

        try:
            reached = self.device.observe_endpoint(cfg, closed=closed, interrupted=update)
            if interrupted or self._interrupted():
                return
            end = self._sample(cfg)
            name = {"auto": "保护时间到，自动张开", "open": "张开", "close": "闭合"}[cmd]
            target = cfg.closed_deg if closed else cfg.open_deg
            if end["state"] == ("closed" if closed else "open") and reached:
                self.notice.emit("good", f"{name}到位，编码器位置 {end['position_deg']:.1f}°。")
            elif closed:
                pos = end["position_deg"]
                gap = "" if pos is None else f"与目标相差 {abs(pos-target):.1f}°，"
                self.notice.emit("warn", f"未确认全闭，{gap}闭合保护仍在计时。请核对夹口及电流。")
            else:
                raise RuntimeError("未确认张开到位，请检查夹爪行程和夹持物。")
            self._motion = None
        except (RuntimeError, OSError, ValueError) as exc:
            if self._interrupted():
                return
            if closed:
                self.notice.emit("error", "闭合反馈异常，保护仍在计时。请检查夹爪或按停止。")
            else:
                # 和 SDK 的阻塞张开路径相同，未确认张开时尝试停止并解除使能。
                stopped, disabled = self._stop_after_error()
                self.tracking.emit("fault", None)
                if not (stopped and disabled):
                    self.notice.emit("error", "张开异常，停止或解除使能未确认，请立即检查设备。")
                    return
                self.notice.emit("error", friendly(exc) + " 已停止并解除使能。")
            self._motion = None
        finally:
            self.tracking.emit("", None)

    def _stop_after_error(self):
        done = []
        for action in (self.device.stop, self.device.disable):
            try:
                action()
                done.append(True)
            except (OSError, RuntimeError):
                done.append(False)
        return done

    def _command(self, cmd, arg):
        dev = self.device
        if cmd in ("open", "close") and arg:
            # 每次操作带上点击时已保存的参数，停止清空队列也不会令下一次操作使用旧配置。
            self.profile = arg
        cfg = self.profile.position_settings
        if cmd == "profile":
            self.profile = arg
            self._sample()
            return
        if cmd == "auto":
            ok, error = arg
            saved = self._held
            self._disarm()
            if not saved:
                return
            self._motion = None
            if ok:
                self.notice.emit("info", "闭合保护时间已到，正在自动张开。")
                self._watch("auto", saved)
            else:
                self.tracking.emit("fault", None)
                self.notice.emit("error", "自动张开失败，请检查夹爪。 " + error)
            return
        try:
            if cmd == "calibrate":
                if self._held or self._motion:
                    raise RuntimeError("请先停止当前动作。")
                measured = dev.calibrate(confirmed_open=True, settings=arg.position_settings,
                                         cancelled=self._interrupted,
                                         progress=lambda s: self.notice.emit("info",s))
                if not self._interrupted():
                    self.measured.emit(replace(arg, position_settings=measured))
                return
            if cmd == "close":
                if dev.close_timeout_s != self.profile.close_timeout_s:
                    dev.set_close_timeout(self.profile.close_timeout_s)
                dev.clamp(position_settings=cfg)
                self._held = cfg
                self.protection.emit(monotonic() + self.profile.close_timeout_s)
                msg = f"已应答闭合指令，限流 {cfg.close_ma} mA，正在核对位置。"
            elif cmd == "open":
                dev.open(position_settings=cfg, wait_for_endpoint=False)
                self._disarm()
                msg = f"已应答张开指令，限流 {cfg.open_ma} mA，正在核对位置。"
            elif cmd in ("stop", "disable"):
                if cmd == "stop":
                    dev.stop()
                    msg = "已收到停止应答，闭合计时已取消，使能状态保持不变。"
                else:
                    dev.disable()
                    msg = "已收到解除使能应答，闭合计时已取消。"
                self._motion = None
                self._disarm()
            elif cmd == "enable":
                dev.enable_idle()
                msg = "夹爪已确认使能。"
            elif cmd == "refresh":
                state = self._sample()
                if state["position_deg"] is None or state["raw_flags"] is None:
                    raise RuntimeError("未能刷新，请检查连接。")
                msg = "已刷新夹爪状态。"
            else:
                return
        except (RuntimeError, OSError, ValueError) as exc:
            self.reply.emit(cmd, False, friendly(exc))
            return
        self.reply.emit(cmd, True, msg)
        if cmd in ("open", "close"):
            if dev.position_warning:
                self.notice.emit("warn", dev.position_warning)
            self._watch(cmd, cfg)
        elif cmd != "refresh":
            self._sample()

    def _loop(self):
        while True:
            with self._cv:
                if not self._queue:
                    self._cv.wait(FEEDBACK_INTERVAL_S)
                cmd, arg = self._queue.popleft() if self._queue else ("poll", None)
            if cmd == "force":
                break
            if cmd == "quit":
                if self._held or self._motion:
                    try:
                        self.device.stop()
                        self._disarm()
                    except (RuntimeError, OSError) as exc:
                        with self._cv:
                            self._leaving = False
                        self.disconnect_failed.emit(friendly(exc))
                        continue
                break
            if cmd == "poll":
                self._sample()
            else:
                self._command(cmd, arg)

    def run(self):
        try:
            self.device = self.profile.device(self.port)
            self.device.set_close_timeout_callback(self._timeout)
            with self.device as dev:
                if self._leaving:
                    return
                dev.check_support()
                dev.configure_can(self.rate)
                if self._leaving:
                    return
                state = self._sample()
                if self._leaving:
                    return
                if state["position_deg"] is None or state["raw_flags"] is None:
                    raise RuntimeError("已识别桥接板，但未收到夹爪反馈。请检查所选 ID、供电和 CAN 接线。")
                self._ready = True
                self.connected.emit()
                self._loop()
        except (RuntimeError, OSError, ValueError, OverflowError) as exc:
            self.notice.emit("error", friendly(exc))
