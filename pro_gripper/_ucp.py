"""Mark-Pro 串口传输。实现夹爪所需的 UCP 指令，不启动整机服务。"""

from __future__ import annotations

import struct
import threading
import time
from dataclasses import dataclass

import serial

UCP_VERSION = 0x01
UCP_TYPE_REQUEST = 0x01
UCP_TYPE_RESPONSE = 0x81
ZDT = 0x01

ENABLE = 0x01                   # 电机使能/失能
STOP = 0x02                     # 电机停止
POSITION_CURRENT_LIMIT = 0x14   # 桥接板转发 ZDT 0xCB 限流位置命令
READ_REALTIME_POSITION = 0x20   # 读取实时位置（ZDT 原生格式）
READ_MOTOR_STATUS = 0x23        # 读取电机状态标志
READ_BUS_VOLTAGE = 0x25         # 读取总线电压
READ_BUS_CURRENT = 0x26         # 读取总线电流
READ_PHASE_CURRENT = 0x27       # 读取相电流
READ_TARGET_POSITION = 0x29     # 读取目标位置
RELEASE_STALL_PROTECTION = 0x45  # 解除堵转保护


class TlvTags:
    """TLV 标签常量"""
    # 请求字段
    MOTOR_ID = 0x01
    DRIVER = 0x02
    OPCODE = 0x03
    TIMEOUT_MS = 0x04
    ARGS = 0x10

    # 响应字段
    STATUS = 0x80
    ERR_CODE = 0x81
    DATA = 0x82
    DIAG = 0x83


@dataclass
class UcpResponse:
    """UCP 响应数据结构"""
    status: int         # 状态码 (0=成功)
    err_code: int       # 错误码
    data: bytes         # 响应数据
    diag: bytes         # 诊断信息


def crc16_ibm(data: bytes) -> int:
    """
    计算 CRC16-IBM 校验码

    多项式: 0xA001
    初始值: 0xFFFF
    """
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            lsb = crc & 1
            crc >>= 1
            if lsb:
                crc ^= 0xA001
    return crc & 0xFFFF


def tlv(tag: int, value: bytes) -> bytes:
    """构建 TLV 数据块"""
    return bytes([tag]) + struct.pack("<H", len(value)) + value


def build_ucp_request(seq: int, payload_tlvs: bytes) -> bytes:
    """
    构建 UCP 请求帧

    格式: 0x55 0xAA | ver | type | seq(u16) | len(u16) | payload | crc16(u16)
    """
    header = struct.pack("<BBHH", UCP_VERSION, UCP_TYPE_REQUEST, seq, len(payload_tlvs))
    crc = crc16_ibm(header + payload_tlvs)
    return b"\x55\xAA" + header + payload_tlvs + struct.pack("<H", crc)


def parse_response(payload: bytes) -> UcpResponse:
    fields = {}
    i = 0
    while i < len(payload):
        if i + 3 > len(payload):
            raise RuntimeError("桥接板应答不完整，请检查串口连接。")
        tag, length = struct.unpack_from("<BH", payload, i)
        i += 3
        if i + length > len(payload) or tag in fields:
            raise RuntimeError("桥接板应答格式错误，请核对桥接板协议。")
        fields[tag] = payload[i:i + length]
        i += length
    status = fields.get(TlvTags.STATUS, b"")
    error = fields.get(TlvTags.ERR_CODE, b"\x00\x00")
    if len(status) != 1 or len(error) != 2:
        raise RuntimeError("未收到有效的应答状态，请核对串口和桥接板。")
    return UcpResponse(status[0], int.from_bytes(error, "little"),
                       fields.get(TlvTags.DATA, b""), fields.get(TlvTags.DIAG, b""))


def read_response(ser, expected_seq: int, timeout_s: float) -> UcpResponse:
    """校验帧头、版本、CRC 和请求序号。串口可能分段返回，也可能夹带迟到的旧帧。"""
    deadline = time.monotonic() + timeout_s
    buf = bytearray()
    while time.monotonic() < deadline:
        n = ser.in_waiting
        if n == 0:
            time.sleep(0.0005)
            continue
        buf.extend(ser.read(min(n, 512)))
        while len(buf) >= 8:
            start = buf.find(b"\x55\xaa")
            if start < 0:
                del buf[:-1]
                break
            del buf[:start]
            if len(buf) < 8:
                break
            version, kind, seq, length = struct.unpack_from("<BBHH", buf, 2)
            if version != UCP_VERSION or kind != UCP_TYPE_RESPONSE:
                del buf[:2]
                continue
            end = 8 + length
            if len(buf) < end + 2:
                break
            if crc16_ibm(buf[2:end]) != struct.unpack_from("<H", buf, end)[0]:
                del buf[:2]
                continue
            if seq == expected_seq:
                return parse_response(bytes(buf[8:end]))
            del buf[:end + 2]
    raise TimeoutError("未收到匹配的桥接板应答，请检查所选串口、波特率和连接。")


def _check(reply, action):
    if reply.status:
        reason = {1: "参数无效", 2: "桥接板不支持此指令", 3: "CAN 通信超时",
                  4: "CAN 或电机通信异常", 5: "桥接板内部错误"}.get(reply.status, "应答异常")
        raise RuntimeError(f"{action}失败，{reason}。请检查桥接板、夹爪供电和连接。")


class GripperMotor:
    """单个夹爪独占一个串口，动作和定时器共享同一通信锁。"""

    def __init__(self, port: str, baudrate: int, motor_id: int):
        if not isinstance(port, str) or not port.strip():
            raise ValueError("请指定夹爪桥接板的串口。")
        if type(motor_id) is not int or not 1 <= motor_id <= 255:
            raise ValueError("电机 ID 请输入 1 至 255，0 为广播地址。")
        if type(baudrate) is not int or baudrate <= 0:
            raise ValueError("波特率必须是正整数。")
        self.port, self.baudrate, self.motor_id = port.strip(), baudrate, motor_id
        self.lock = threading.RLock()
        self.ser = None
        self.seq = 1

    def is_connected(self):
        return self.ser is not None and self.ser.is_open

    def connect(self):
        with self.lock:
            if self.is_connected():
                return
            try:
                self.ser = serial.Serial(
                    port=self.port, baudrate=self.baudrate,
                    bytesize=serial.EIGHTBITS, parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE, timeout=0, write_timeout=2.0,
                    xonxoff=False, rtscts=False, dsrdtr=False,
                )
                self.ser.reset_input_buffer()
                self.ser.reset_output_buffer()
                time.sleep(0.05)
            except (OSError, ValueError) as exc:
                self.disconnect()
                raise RuntimeError("无法打开串口，请检查端口号、波特率，并退出占用该串口的程序。") from exc

    def disconnect(self):
        with self.lock:
            if self.ser is not None:
                self.ser.close()
                self.ser = None

    def request(self, opcode, args=b"", timeout_ms=500, *, gripper_stroke_x10=None):
        if opcode == POSITION_CURRENT_LIMIT and args:
            if len(args) != 8 or gripper_stroke_x10 is None:
                raise ValueError("限流位置指令需要夹爪行程。")
            low, high = gripper_stroke_x10
            target, speed, current = struct.unpack("<iHH", args)
            if not (low <= target <= high and 0 < speed <= 30000 and 0 < current <= 2000):
                raise ValueError("夹爪位置、速度或电流超出允许范围。")
        with self.lock:
            if not self.is_connected():
                raise RuntimeError("尚未连接夹爪，请先调用 connect() 或使用 with。")
            stale = self.ser.in_waiting
            if stale:
                self.ser.read(stale)
            motor_id, driver = self.motor_id, ZDT
            payload = b"".join([
                tlv(TlvTags.MOTOR_ID, struct.pack("<B", motor_id)),
                tlv(TlvTags.DRIVER, struct.pack("<B", driver)),
                tlv(TlvTags.OPCODE, struct.pack("<B", opcode)),
                tlv(TlvTags.TIMEOUT_MS, struct.pack("<H", timeout_ms)),
                tlv(TlvTags.ARGS, args),
            ])
            seq = self.seq
            self.seq = (seq + 1) & 0xFFFF or 1
            frame = build_ucp_request(seq, payload)
            if self.ser.write(frame) != len(frame):
                raise RuntimeError("串口发送不完整，请检查连接和夹爪实际状态。")
            self.ser.flush()
            return read_response(self.ser, seq, max(0.6, timeout_ms / 1000.0 + 0.5))

    def configure_can(self, kbps):
        """设置桥接板运行时速率并独立回读，不改变电机参数。"""
        if type(kbps) is not int or kbps not in (125, 250, 500, 1000):
            raise ValueError("CAN 速率可选 125、250、500、1000 kbit/s。")
        with self.lock:
            target = struct.pack("<H", kbps)
            current = self.request(0x7D)
            if current.status == 2 and current.err_code == 0x4FFF:
                if kbps == 500:
                    return 500
                raise RuntimeError("当前桥接板不支持切换 CAN 速率，请先升级 MarkPro v2.4.1。")
            if current.status or len(current.data) != 2:
                raise RuntimeError("读取 CAN 速率失败，请检查桥接板固件。")
            if current.data != target:
                ack = self.request(0x7D, target)
                if ack.err_code == 0x7D02:
                    raise RuntimeError("请先停止轨迹和周期反馈，再切换 CAN 速率。")
                if ack.status or ack.data != target:
                    raise RuntimeError("桥接板未确认切换 CAN 速率，请检查设备。")
                current = self.request(0x7D)
                if current.status or current.data != target:
                    raise RuntimeError("CAN 速率回读不一致，已取消连接。")
            return kbps

    def _read(self, opcode, label):
        """按上位机的状态读取策略重试瞬时通信错误，运动指令不重发。"""
        for attempt in range(3):
            try:
                reply = self.request(opcode, timeout_ms=300)
            except TimeoutError:
                if attempt == 2:
                    raise
            else:
                if reply.status == 0:
                    return reply.data
                if attempt == 2 or not (reply.status in (3, 4) or reply.err_code in (0x0101, 0x4034)):
                    _check(reply, label)
            time.sleep(0.03)

    @staticmethod
    def parse_position(data):
        if len(data) < 5 or data[0] not in (0, 1):
            raise RuntimeError("位置反馈格式异常，请检查夹爪驱动和桥接板协议。")
        value = struct.unpack_from(">I", data, 1)[0] / 10.0
        return -value if data[0] else value

    def get_position(self):
        return self.parse_position(self._read(READ_REALTIME_POSITION, "读取夹爪编码器位置"))

    def get_motor_status(self):
        data = self._read(READ_MOTOR_STATUS, "读取夹爪状态")
        if not data:
            raise RuntimeError("未收到夹爪状态，请检查连接。")
        b = data[0]
        return dict(enabled=bool(b & 1), in_position=bool(b & 2), stalled=bool(b & 4),
                    stall_protection=bool(b & 8), left_limit=bool(b & 16),
                    right_limit=bool(b & 32), raw_flags=b)

    def enable(self):
        _check(self.request(ENABLE, b"\x01\x00"), "使能夹爪")

    def disable(self):
        _check(self.request(ENABLE, b"\x00\x00"), "解除夹爪使能")

    def stop(self):
        _check(self.request(STOP, b"\x00"), "停止夹爪")

    def release_stall_protection(self):
        _check(self.request(RELEASE_STALL_PROTECTION), "解除堵转保护")
