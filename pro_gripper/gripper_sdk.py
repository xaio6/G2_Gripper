"""Mark-Pro 夹爪限流位置控制。角度单位为电机编码器的度数。"""

from __future__ import annotations

import json
import logging
import math
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from . import _ucp as opcodes
from ._ucp import GripperMotor

DEFAULT_CURRENT_MA = 500
MAX_SAFE_CURRENT_MA = 2000
DEFAULT_CLOSE_TIMEOUT_S = 360.0
FEEDBACK_INTERVAL_S = 0.05


@dataclass(frozen=True)
class GripperPositionSettings:
    open_deg: float
    closed_deg: float
    speed_rpm: float
    direction: int
    open_ma: int = DEFAULT_CURRENT_MA
    close_ma: int = DEFAULT_CURRENT_MA
    control_mode: str = "position"

    def __post_init__(self):
        if self.control_mode != "position":
            raise ValueError("本 SDK 仅支持限流位置模式，请将 control_mode 设为 position。")
        for value in (self.open_deg, self.closed_deg, self.speed_rpm):
            if type(value) not in (int, float) or abs(value) > 214748364 or not math.isfinite(value):
                raise ValueError("请输入有效的角度和速度数值。")
            if not math.isclose(value * 10, round(value * 10), abs_tol=1e-6, rel_tol=0):
                raise ValueError("位置和速度最多保留一位小数")
        if round(self.open_deg * 10) == round(self.closed_deg * 10):
            raise ValueError("请输入两个不同且有效的夹爪端点")
        if not 0 < self.speed_rpm <= 3000 or type(self.direction) is not int or self.direction not in (-1, 1):
            raise ValueError("请选择指令方向，并输入 0.1–3000 rpm 的速度")
        for value in (self.open_ma, self.close_ma):
            if type(value) is not int or not 1 <= value <= MAX_SAFE_CURRENT_MA:
                raise ValueError("夹爪电流上限须为 1–2000 mA 的整数")


def _normalize_close_timeout_s(value: float) -> float:
    """闭合保护时间只要求为有限正数，不设置业务上限。"""
    if isinstance(value, bool):
        raise ValueError("夹爪闭合超时时间必须是正数秒")
    try:
        timeout_s = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("夹爪闭合超时时间必须是正数秒") from exc
    if not math.isfinite(timeout_s) or timeout_s <= 0.0:
        raise ValueError("夹爪闭合超时时间必须是正数秒")
    return timeout_s


class ZDTGripperSDK:
    """连接一个 Mark-Pro 夹爪。连接和查询不会发出运动指令。"""

    _POSITION_STATE_EPSILON_DEG = 0.2

    def __init__(
        self, *, port: str, baudrate: int = 115200, motor_id: int = 7,
        position_settings: Optional[GripperPositionSettings] = None,
        close_timeout_s: float = DEFAULT_CLOSE_TIMEOUT_S,
        on_close_timeout: Optional[Callable[[bool, str], None]] = None,
    ):
        if position_settings is not None and not isinstance(position_settings, GripperPositionSettings):
            raise TypeError("position_settings 需要 GripperPositionSettings 对象。")
        self._motor = GripperMotor(port, baudrate, motor_id)
        self.motor_id = motor_id
        self._settings = position_settings
        self._last_commanded_action = "unknown"
        self.last_control_mode = None
        self.position_warning = ""
        self._action_lock = threading.RLock()
        self._close_timeout_s = _normalize_close_timeout_s(close_timeout_s)
        self._close_timeout_timer = None
        self._close_timeout_generation = 0
        self._close_timeout_active = False
        self._timed_open_settings = None
        self._on_close_timeout = on_close_timeout

    @classmethod
    def from_config(cls, port, path, *, on_close_timeout=None):
        """从独立 JSON 配置创建实例，不打开串口。"""
        try:
            cfg = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except OSError as exc:
            raise ValueError("无法读取配置文件，请核对文件名和访问权限。") from exc
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("配置格式不正确，请用 UTF-8 编码保存有效的 JSON。") from exc
        if not isinstance(cfg, dict) or not isinstance(cfg.get("position_settings"), dict):
            raise ValueError("缺少 position_settings，请参考 gripper.example.json。")
        if set(cfg) - {"motor_id", "baudrate", "position_settings", "close_timeout_s"}:
            raise ValueError("配置中存在不支持的字段，请与 gripper.example.json 核对。")
        try:
            settings = GripperPositionSettings(**cfg.pop("position_settings"))
        except TypeError as exc:
            raise ValueError("请核对 position_settings 的字段名称、端点、速度和方向。") from exc
        return cls(port=port, position_settings=settings, on_close_timeout=on_close_timeout, **cfg)

    def get_position_settings(self):
        return self._settings

    def _require_position_settings(self):
        if self._settings is None:
            raise ValueError("开闭前请通过 from_config 或 position_settings 提供夹爪的行程和方向。")
        return self._settings

    def connect(self):
        with self._action_lock:
            self._motor.connect()

    def is_connected(self):
        return self._motor.is_connected()

    def disconnect(self):
        """取消本机计时并释放串口，不向设备发送指令。退出前请先张开或停止。"""
        with self._action_lock:
            self.cancel_close_timeout()
            self._motor.disconnect()

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.disconnect()

    def _safe_motor_stop(self):
        try:
            self._motor.stop()
        except (OSError, RuntimeError):
            logging.getLogger(__name__).warning("未确认停止，请检查夹爪实际状态。")

    def _safe_motor_disable(self):
        try:
            self._motor.disable()
        except (OSError, RuntimeError):
            logging.getLogger(__name__).warning("未确认解除使能，请检查夹爪实际状态。")

    def _enable_with_retry(self, *, attempts: int = 4) -> None:
        """使能：按上位机的自动控制流程解除堵转保护，再尝试使能。"""
        last_err: Optional[Exception] = None
        n = max(1, int(attempts))
        for i in range(n):
            try:
                try:
                    self._motor.release_stall_protection()
                except (OSError, RuntimeError):
                    pass
                if i > 0:
                    self._safe_motor_stop()
                    time.sleep(0.06 + 0.07 * i)
                self._motor.enable()
                return
            except Exception as e:
                last_err = e
                time.sleep(0.08 + 0.06 * i)
        if last_err is not None:
            raise last_err

    @property
    def close_timeout_s(self) -> float:
        """当前闭合保护时间，单位为秒。"""
        with self._action_lock:
            return float(self._close_timeout_s)

    def set_close_timeout(self, timeout_s: float) -> float:
        """设置闭合保护时间；仅接受有限正数，不设置业务上限。"""
        normalized = _normalize_close_timeout_s(timeout_s)
        with self._action_lock:
            self._close_timeout_s = normalized
            was_active = self._close_timeout_active
            settings = self._timed_open_settings
            if was_active:
                self._arm_close_timeout(settings)
        return normalized

    def set_close_timeout_callback(self, callback: Optional[Callable[[bool, str], None]]) -> None:
        self._on_close_timeout = callback

    def cancel_close_timeout(self) -> None:
        """取消当前闭合保护计时。"""
        with self._action_lock:
            timer = self._close_timeout_timer
            self._close_timeout_timer = None
            self._close_timeout_active = False
            self._close_timeout_generation += 1
        if timer is not None:
            timer.cancel()

    def _arm_close_timeout(self, settings: GripperPositionSettings) -> None:
        """从当前时刻重新开始闭合保护计时。"""
        with self._action_lock:
            previous = self._close_timeout_timer
            self._close_timeout_generation += 1
            generation = self._close_timeout_generation
            self._close_timeout_active = True
            self._timed_open_settings = settings
            timer = threading.Timer(
                self._close_timeout_s,
                self._handle_close_timeout,
                args=(generation, settings),
            )
            timer.daemon = True
            self._close_timeout_timer = timer
        if previous is not None:
            previous.cancel()
        timer.start()

    def _handle_close_timeout(self, generation: int, settings: GripperPositionSettings) -> None:
        """闭合计时到期时发送张开指令。下发失败时尝试停止并解除使能。"""
        ok = False
        error = ""
        with self._action_lock:
            if (
                generation != self._close_timeout_generation
                or not self._close_timeout_active
            ):
                return
            self._close_timeout_timer = None
            self._close_timeout_active = False
            try:
                self._execute(settings, closed=False, current_ma=settings.open_ma)
                ok = True
            except Exception as exc:
                error = str(exc).strip() or "夹爪超时自动张开失败"
                self._safe_motor_stop()
                self._safe_motor_disable()
                self._last_commanded_action = "timeout_stop"
                logging.getLogger(__name__).error("自动张开指令未确认，请检查夹爪和供电。")

        callback = self._on_close_timeout
        if callback is not None:
            try:
                callback(ok, error)
            except Exception:
                logging.getLogger(__name__).error("闭合超时通知执行失败，请检查回调函数。")

    def read_trial_position(self) -> float:
        """读取实时编码器位置，通信失败时抛出异常。"""
        with self._action_lock:
            return self._motor.get_position()

    read_position = read_trial_position

    def _read_status_flags(self):
        try:
            return self._motor.get_motor_status()
        except (RuntimeError, OSError):
            return {}

    def stop_trial(self):
        """确认停止应答后取消闭合计时，保留当前使能状态。"""
        with self._action_lock:
            self._motor.stop()
            self.cancel_close_timeout()
            self._last_commanded_action = "stop"

    stop = stop_trial

    def disable(self):
        """解除使能并取消闭合计时，夹爪会失去保持力。"""
        with self._action_lock:
            self._motor.disable()
            self.cancel_close_timeout()
            self._last_commanded_action = "disable"

    def read_physical_state(
        self, *, position_settings: Optional[GripperPositionSettings] = None,
    ) -> Dict[str, Any]:
        """根据编码器实测值判断端点。位置不可用或未到端点时，state 为 unknown。"""
        try:
            position_deg = self.read_trial_position()
        except (RuntimeError, OSError):
            position_deg = None
        flags = self._read_status_flags()
        settings = position_settings or self.get_position_settings()
        open_deg = settings.open_deg if settings else None
        delta = None if open_deg is None or position_deg is None else abs(position_deg - open_deg)
        state = "unknown"
        if delta is not None and self._endpoint_reached(position_deg, open_deg, flags):
            state = "open"
        elif settings and position_deg is not None and self._endpoint_reached(position_deg, settings.closed_deg, flags):
            state = "closed"
        return {
            "state": state,
            "fresh": position_deg is not None or bool(flags),
            "source": f"motor{self.motor_id}_realtime_position" if position_deg is not None else f"motor{self.motor_id}_realtime_unavailable",
            "position_deg": position_deg,
            "open_reference_deg": open_deg,
            "position_delta_from_open_deg": delta,
            "open_limit_side": None,
            "left_limit": bool(flags.get("left_limit")),
            "right_limit": bool(flags.get("right_limit")),
            "enabled": flags.get("enabled"),
            "in_position": flags.get("in_position"),
            "stalled": flags.get("stalled"),
            "stall_protection": flags.get("stall_protection"),
            "raw_flags": flags.get("raw_flags"),
            "last_commanded_action": self._last_commanded_action,
            "observed_at": time.time(),
        }

    def calibrate(self, *, confirmed_open, settings=None, cancelled=lambda: False, progress=lambda msg: None):
        """空夹口已全开时测量行程。返回新参数，不写入电机。"""
        from .calibration import measure
        if confirmed_open is not True:
            raise ValueError("校准前请确认夹爪已全开，夹口空置。")
        with self._action_lock:
            if self._close_timeout_active:
                raise RuntimeError("请先停止闭合动作。")
            return measure(self, settings or self._require_position_settings(), cancelled, progress)

    def configure_can(self, kbps):
        """连接后、控制前选择桥接板 CAN 速率，单位 kbit/s。"""
        with self._action_lock:
            if self._close_timeout_active:
                raise RuntimeError("请先停止夹爪再切换速率。")
            return self._motor.configure_can(kbps)

    def check_support(self):
        """仅查询桥接板限流位置能力，不使能、不下发位置。"""
        reply = self._motor.request(opcodes.POSITION_CURRENT_LIMIT)
        if reply.status == 0 and reply.data == b"\xcb\x01":
            return True
        if reply.status == 2 and reply.err_code == 0x4FFF:
            raise RuntimeError("当前桥接板不支持限流位置控制，请核对板型和固件是否支持 UCP 0x14。")
        if reply.status == 3:
            raise RuntimeError("查询限流位置控制能力超时，请检查串口和桥接板。")
        raise RuntimeError("未识别到限流位置控制能力，请核对串口和桥接板协议。")

    def _move_position(self, settings: GripperPositionSettings, *, closed: bool, current_ma: int, manual=False) -> None:
        if type(current_ma) is not int or not 1 <= current_ma <= MAX_SAFE_CURRENT_MA:
            raise ValueError("夹爪电流上限须为 1–2000 mA")
        with self._motor.lock:
            endpoints = (round(settings.open_deg * 10), round(settings.closed_deg * 10))
            low, high = sorted(endpoints)
            position = round(self.read_trial_position() * 10)
            self.position_warning = ""
            if not low <= position <= high:
                nearest = min(max(position, low), high)
                self.position_warning = f"起始位置 {position / 10:.1f}°，超出设置行程 {abs(position-nearest) / 10:.1f}°。"
                if not manual and not self._at_endpoint(position / 10, nearest / 10):
                    raise ValueError(self.position_warning)
            command_bounds = tuple(sorted(point * settings.direction for point in endpoints))
            target = endpoints[int(closed)] * settings.direction
            command = struct.pack("<iHH", target, round(settings.speed_rpm * 10), int(current_ma))
            try:
                if manual:
                    self._motor.enable()
                else:
                    self._enable_with_retry()
                reply = self._motor.request(
                    opcodes.POSITION_CURRENT_LIMIT, command, gripper_stroke_x10=command_bounds
                )
                if reply.status != 0 or reply.data != b'\x02':
                    raise RuntimeError("夹爪未确认收到位置指令，请检查夹爪和桥接板连接")
            except Exception:
                self._safe_motor_stop()
                self._safe_motor_disable()
                raise
        self._last_commanded_action = "close" if closed else "open"

    def _execute(self, settings, *, closed, current_ma, manual=False):
        if not isinstance(settings, GripperPositionSettings):
            raise TypeError("请提供 GripperPositionSettings 对象。")
        self.check_support()
        self._move_position(settings, closed=closed, current_ma=current_ma, manual=manual)
        self.last_control_mode = "position"

    def clamp(self, current_ma=None, *, position_settings=None):
        """下发闭合目标，收到应答后开始保护计时。到位需另用 observe_endpoint 确认。"""
        with self._action_lock:
            settings = position_settings if position_settings is not None else self._require_position_settings()
            current = settings.close_ma if current_ma is None else current_ma
            self._execute(settings, closed=True, current_ma=current, manual=position_settings is not None)
            self._arm_close_timeout(settings)

    close = clamp

    def release_if_clamped(self):
        """提前结束本次闭合。若计时器已执行或夹爪已停止，不重复下发张开。"""
        with self._action_lock:
            if not self._close_timeout_active:
                return False
            self.open(position_settings=self._timed_open_settings)
            return True

    @classmethod
    def _at_endpoint(cls, position, target):
        return abs(round(position * 10) - round(target * 10)) <= round(cls._POSITION_STATE_EPSILON_DEG * 10)

    def _endpoint_reached(self, position, requested, flags=None):
        if self._at_endpoint(position, requested):
            return True
        # 回报的目标可能与请求相差一个编码器刻度，这时还需要驱动确认到位。
        error_ticks = abs(round(position * 10) - round(requested * 10))
        if error_ticks > round(self._POSITION_STATE_EPSILON_DEG * 10) + 1:
            return False
        if flags is None:
            flags = self._read_status_flags()
        if not flags.get("in_position") or flags.get("stalled") or flags.get("stall_protection"):
            return False
        try:
            target = self.read_target_deg()
        except (RuntimeError, TimeoutError, OSError):
            return False
        return (target is not None and math.isfinite(target)
                and abs(round(target * 10) - round(requested * 10)) <= 1
                and self._at_endpoint(position, target))

    def read_target_deg(self):
        reply = self._motor.request(opcodes.READ_TARGET_POSITION)
        if reply.status == 0 and len(reply.data) == 5 and reply.data[0] in (0, 1):
            return self._motor.parse_position(reply.data)
        return None

    def read_electrical_parameters(self):
        values = {}
        for key, opcode in (("phase_ma", opcodes.READ_PHASE_CURRENT),
                            ("bus_ma", opcodes.READ_BUS_CURRENT),
                            ("bus_mv", opcodes.READ_BUS_VOLTAGE)):
            try:
                reply = self._motor.request(opcode)
                if reply.status == 0 and len(reply.data) == 2:
                    values[key] = int.from_bytes(reply.data, "big")
            except (RuntimeError, TimeoutError, OSError):
                continue
        return values

    def read_phase_current_ma(self):
        return self.read_electrical_parameters().get("phase_ma")

    def enable_idle(self):
        with self._action_lock, self._motor.lock:
            enabled = self._read_status_flags().get("enabled")
            if enabled is None:
                raise RuntimeError("未读到夹爪使能状态，请检查连接。")
            if enabled:
                return
            before = self.read_trial_position()
            try:
                self._motor.enable()
                self._motor.stop()
                time.sleep(0.05)
                if not self._at_endpoint(self.read_trial_position(), before):
                    raise RuntimeError("重新使能时夹爪位置发生变化，请检查夹爪。")
                if not self._read_status_flags().get("enabled"):
                    raise RuntimeError("驱动未确认使能，请检查连接。")
            except Exception:
                self._safe_motor_stop()
                self._safe_motor_disable()
                raise

    def observe_endpoint(self, settings, *, closed, interrupted=lambda: False):
        target = settings.closed_deg if closed else settings.open_deg
        # 与上位机一致，每 50 ms 检查 0.2° 的进展，并按设定转速调整无进展窗口。
        stall_window = max(1.0, 0.2 / (6 * settings.speed_rpm) + FEEDBACK_INTERVAL_S)
        best_distance = math.inf
        last_progress = time.monotonic()
        while not interrupted():
            position = self.read_trial_position()
            distance = abs(position - target)
            now = time.monotonic()
            if self._endpoint_reached(position, target):
                return True
            if best_distance - distance >= 0.2:
                best_distance, last_progress = distance, now
            if now - last_progress >= stall_window:
                return False
            time.sleep(FEEDBACK_INTERVAL_S)
        return False

    def _confirm_open_endpoint(self, settings: GripperPositionSettings) -> None:
        if not self.observe_endpoint(settings, closed=False):
            raise RuntimeError("尚未确认夹爪张开到位。请检查夹爪和夹持物。")

    def open(self, current_ma=None, *, wait_for_endpoint=True, position_settings=None):
        """下发张开目标，默认等到编码器确认张开。"""
        with self._action_lock:
            settings = position_settings if position_settings is not None else self._require_position_settings()
            current = settings.open_ma if current_ma is None else current_ma
            self._execute(settings, closed=False, current_ma=current, manual=position_settings is not None)
            self.cancel_close_timeout()
            if wait_for_endpoint:
                try:
                    self._confirm_open_endpoint(settings)
                except Exception:
                    self._safe_motor_stop()
                    self._safe_motor_disable()
                    raise
