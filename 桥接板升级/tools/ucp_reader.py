"""MarkPro 夹爪 SDK 的 UCP 帧编解码，用于读取固件版本和能力。"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass

import serial

UCP_VERSION = 0x01
UCP_TYPE_REQUEST = 0x01
UCP_TYPE_RESPONSE = 0x81
ZDT = 0x01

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
