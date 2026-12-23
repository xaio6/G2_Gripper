"""Read the ESP32-S3 partition table and OTA selection from a full backup."""
from __future__ import annotations

import hashlib
import struct
import zlib
from typing import NamedTuple


class Partition(NamedTuple):
    kind: int
    sub: int
    offset: int
    size: int
    name: str
    flags: int


def require(ok, message):
    if not ok:
        raise ValueError(message)


def table(flash, capacity=None):
    sector = flash[0x8000:0x9000]
    parts = []
    for pos in range(0, 0xC00, 32):
        entry = sector[pos:pos+32]
        if entry[:2] == b'\xeb\xeb':
            require(hashlib.md5(sector[:pos]).digest() == entry[16:],
                    '分区表校验未通过，请保留备份并核对桥接板。')
            return parts
        require(entry[:2] == b'\xaa\x50', '未找到带校验的 ESP32 分区表，无法确定写入地址。')
        _, kind, sub, offset, size, name, flags = struct.unpack('<HBBII16sI', entry)
        require(offset >= 0x9000 and offset % 4096 == 0 and size and size % 4096 == 0
                and offset + size <= (capacity or len(flash)), '分区大小或地址与备份不符。')
        require(all(offset >= p.offset+p.size or offset+size <= p.offset for p in parts),
                '板上分区有重叠，无法可靠识别应用地址。')
        parts.append(Partition(kind, sub, offset, size, name.split(b'\0')[0].decode('ascii'), flags))
    raise ValueError('分区表缺少校验记录，请核对板型和分区。')


def boot_partition(flash, parts):
    apps = [p for p in parts if p.kind == 0]
    factory = [p for p in apps if p.sub == 0]
    ota = sorted((p for p in apps if 0x10 <= p.sub <= 0x1F), key=lambda p:p.sub)
    require(len(factory) <= 1 and len(apps) == len(factory)+len(ota) and apps and
            all(p.sub == 0x10+i for i,p in enumerate(ota)),
            '应用分区类型或编号不符合 MarkPro 布局。')
    if len(apps) == 1:
        return apps[0]
    meta = [p for p in parts if (p.kind,p.sub) == (1,0)]
    require(len(meta)==1 and meta[0].size >= 8192 and not meta[0].flags,
            '多应用分区缺少可读的启动记录，不能确定正在使用的分区。')
    seqs = []
    for address in (meta[0].offset, meta[0].offset+4096):
        record = flash[address:address+32]
        seq, state, crc = struct.unpack('<I20xII',record)
        if record in (b'\xff'*32,b'\x00'*4+b'\xff'*28):
            continue
        require(0 < seq < 0xffffffff and zlib.crc32(record[:4],0xffffffff)==crc,
                '启动记录校验失败。请核对实际启动分区，不要强制覆盖。')
        if state in (3,4):  # ESP_OTA_IMG_INVALID / ESP_OTA_IMG_ABORTED
            continue
        require(state in (2,0xffffffff), '当前板有待确认的启动记录，请先完成原升级或恢复。')
        seqs.append(seq)
    if seqs:
        return ota[(max(seqs)-1) % len(ota)]
    return (factory or ota)[0]


def check_s3(data):
    require(len(data) >= 24 and data[0] == 0xE9 and data[12:14] == b'\x09\x00',
            '未读到可识别的 ESP32-S3 镜像，请核对板型、加密设置和备份。')


def select_app(flash, size, version, build):
    check_s3(flash)
    slot = boot_partition(flash, table(flash))
    require(not slot.flags and slot.offset % 0x10000 == 0 and
            0 < size <= slot.size, '应用分区受保护、地址无效或空间不足。')
    old = flash[slot.offset:slot.offset+slot.size]
    check_s3(old)
    require(b'can_begin_ok' in old and version.encode('ascii')+b'\0' in old and
            (not build or build.encode('ascii') in old),
            '备份中的程序与刚才读取的桥接板版本不一致，无法可靠确认当前应用分区。')
    return slot
