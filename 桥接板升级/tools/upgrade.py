"""Windows MarkPro ESP32-S3 application upgrade. Never send motor commands."""
from __future__ import annotations

from datetime import datetime
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import subprocess
import sys
import time
import threading
import tempfile
import layout

import serial
from serial.tools import list_ports

import ucp_reader as ucp
from layout import require, check_s3, select_app

ROOT = Path(__file__).resolve().parent.parent
IMAGE = ROOT / 'MarkPro-v2.4.1-app.bin'
VERSION = 'v2.4.1'
BUILD = '423e8f3fd7879f6f6565'
SHA256 = '2d8fd8e1ce24c76a66fa3f3e1124f0c68a0aeb31b24486c342b31805e218d24e'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def firmware():
    data = IMAGE.read_bytes()
    require(digest(data) == SHA256, '固件与发行文件不一致，请重新解压完整的 2.4 烧录包。')
    check_s3(data)
    require(VERSION.encode() in data and BUILD.encode() in data, '固件版本信息与本包不符。')
    return data


def find_tool():
    folder = (Path(os.environ.get('LOCALAPPDATA', '')) / 'Arduino15/packages/esp32/tools/esptool_py')
    commands = [[str(ROOT/'esptool.exe')]]
    commands += [[str(p)] for p in sorted(folder.glob('*/esptool.exe'),reverse=True)]
    commands += [[shutil.which('esptool') or ''],[sys.executable, '-m', 'esptool']]
    for cmd in commands:
        if not Path(cmd[0]).is_file():
            continue
        result = subprocess.run(cmd+['version'], capture_output=True)
        if result.returncode == 0 and re.search(rb'(?m)^(?:esptool v)?5\.',result.stdout):
            return cmd
    raise ValueError('缺少 esptool 5。请参照《烧录说明》安装，或使用装有对应 ESP32 工具的电脑。')


def exchange(ser, opcode):
    # Both requests use an empty ARGS field. No motor action is encoded.
    require(opcode in (0x7E,0x14), '只允许查询固件版本和夹爪能力。')
    seq = secrets.randbelow(65535)+1
    tlv = ucp.tlv
    payload = (tlv(1,b'\x07') + tlv(2,b'\x01') + tlv(3,bytes([opcode])) +
               tlv(4,struct.pack('<H',500)) + tlv(16,b''))
    packet = ucp.build_ucp_request(seq,payload)
    require(ser.write(packet)==len(packet), '未能完整发送版本查询，请检查 USB 连接。')
    ser.flush()
    return ucp.read_response(ser,seq,1.0)


def read_board(port):
    with serial.Serial(port,115200,timeout=0,write_timeout=2) as ser:
        time.sleep(0.05)  # Same USB settle interval as the MarkPro desktop SDK.
        ser.reset_input_buffer()
        info = exchange(ser,0x7E)
        data = info.data
        require(not info.status and len(data)>=104 and data[:5]==b'HDG1\x02',
                '未识别到 MarkPro 桥接板的版本信息，请核对串口和设备。')
        version = data[68:84].split(b'\0')[0].decode('ascii')
        build = data[84:104].split(b'\0')[0].decode('ascii')
        require(re.fullmatch(r'v\d+\.\d+\.\d+[-\w.]*',version),
                '版本信息无法识别，请核对桥接板。')
        cap = exchange(ser,0x14)
        supported = cap.status==0 and cap.data==b'\xcb\x01'
        require(supported or (cap.status==2 and cap.err_code==0x4fff),
                '夹爪能力应答异常，无法确认桥接板协议。')
        return version,build,supported


def is_release(info):
    version,build,supported = info
    # The HDG1 v2 fixed field includes a trailing NUL in its 20 bytes.
    return version==VERSION and build==BUILD[:19] and supported


def ports():
    return {p.device.upper():p for p in list_ports.comports()}


def identity(p):
    return p.vid,p.pid,p.serial_number,p.location


def check_device(port, original):
    while True:
        device = ports().get(port)
        if device is not None:
            require(identity(device)==original, '串口对应的 USB 设备已改变，已停止。请确认所选控制板。')
            return
        if input(f'{port} 暂不可用。待原板重新连接后按回车复查，输入 Q 退出。').strip():
            raise ValueError('用户已停止操作，未继续写入。')


def after_reset(port, device):
    # The USB CDC port can reappear before the sketch is ready for UCP.
    while True:
        check_device(port,device)
        try:
            return read_board(port)
        except (serial.SerialException,TimeoutError):
            if input('桥接板尚未应答。待原板启动后按回车重新查询，输入 Q 退出。').strip():
                raise ValueError('未能确认桥接板的启动版本。')


def run_visible(cmd, stage):
    start = time.monotonic()
    done = threading.Event()
    progress = ''
    def display():
        while True:
            elapsed = int(time.monotonic()-start)
            status = progress or '等待工具返回进度'
            print(f'\r{stage}  {status}  已用 {elapsed//60:02d}:{elapsed%60:02d}     ', end='', flush=True)
            if done.wait(1):
                break
    output = bytearray()
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          env=dict(os.environ, PYTHONUNBUFFERED='1', NO_COLOR='1')) as proc:
        timer = threading.Thread(target=display, daemon=True)
        timer.start()
        try:
            while chunk := proc.stdout.read1(4096):
                output.extend(chunk)
                tail = re.sub(rb'\x1b\[[0-9;]*[a-zA-Z]', b'', output[-2048:])
                values = re.findall(rb'(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*%', tail)
                if values:
                    progress = values[-1].decode('ascii')+'%'
                else:
                    counts = re.findall(rb'(\d+)\s*/\s*(\d+)', tail)
                    if counts:
                        n, total = map(int,counts[-1])
                        if 0 <= n <= total and total >= 1024:
                            progress = f'{100*n/total:.1f}%'
            code = proc.wait()
        finally:
            done.set()
            timer.join()
            print(f'\r{stage}  {progress}  用时 {time.monotonic()-start:.1f} 秒                       ', flush=True)
    return subprocess.CompletedProcess(cmd,code,bytes(output))


def invoke(tool, port, device, *args):
    check_device(port,device)
    cmd = tool+['--chip','esp32s3','--port',port,'--baud','921600','--after','hard-reset']
    stage = ('识别容量' if args[0]=='flash-id' else '写入固件' if args[0]=='write-flash'
             else '备份整片 Flash' if args[1]=='0x0' else '读取分区')
    result = run_visible(cmd+list(args),stage)
    require(result.returncode==0,
            '烧录工具未完成当前步骤。请检查端口占用、USB 数据线和下载模式。请勿擦除整片 Flash。')
    return result.stdout.decode('utf-8','replace')


def flash_bytes(text):
    text = re.sub(r'\x1b\[[0-9;]*m', '', text)
    m = re.search(r'Detected flash size:\s*(\d+)\s*(MB|KB)\b',text,re.I)
    require(m, '无法读取 Flash 实际容量，已停止以免产生不完整的备份。')
    return int(m[1]) * (1024**2 if m[2].upper()=='MB' else 1024)


def save_backup(run,port):
    print('正在识别 ESP32-S3 和 Flash 容量。')
    capacity = flash_bytes(run('flash-id'))
    backup = ROOT/'backups'/(datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'_'+port)
    backup.mkdir(parents=True,exist_ok=False)
    raw = backup/'flash.bin'
    print(f'正在备份 {capacity//1024//1024} MB。请保持 USB 连接，勿操作机械臂。')
    print('整片读取可能需要几分钟。备份结束后会提示确认写入，请等提示出现再输入端口名。')
    run('read-flash','0x0',str(capacity),str(raw))
    flash = raw.read_bytes()
    require(len(flash)==capacity, 'Flash 备份不完整，请检查磁盘空间和 USB 数据线。')
    (backup/'flash.sha256').write_text(digest(flash)+'  flash.bin\n',encoding='ascii')
    print('备份已保存到烧录包下的 backups/'+backup.name+'，请单独保管。')
    return backup,flash


def upgrade(full=False):
    app = firmware()
    tool = find_tool()
    print('MarkPro  |  ESP32-S3  |  夹爪限流位置控制  |  '+VERSION)
    print('请固定机械臂，按设备要求断开运动电源，保留桥接板 USB，关闭占用串口的软件。')

    devices=ports()
    require(devices,'没有发现串口。请连接 MarkPro 的 USB 数据线并重新打开。')
    for name,p in sorted(devices.items()):
        print(f'  {name:<8} {p.description}')
    port = input('输入串口号直接烧录（如 160），回车取消  ').strip().upper()
    if not port:
        return
    if port.isdecimal(): port='COM'+port
    require(port in devices,'未找到所选串口，请核对设备管理器。')
    device=identity(devices[port])
    info=read_board(port)
    print(f'当前版本 {info[0]}，夹爪限流位置功能'+('已支持。' if info[2] else '尚未支持。'))
    if is_release(info):
        print('已运行本版固件，夹爪能力查询通过，无需重复烧录。')
        return
    def run(*args):
        return invoke(tool,port,device,*args)
    if full:
        backup,flash=save_backup(run,port)
        slot=select_app(flash,len(app),info[0],info[1])
    else:
        capacity=flash_bytes(run('flash-id'))
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'layout.bin'
            run('read-flash','0x8000','32768',str(path))
            region=path.read_bytes()
        require(len(region)==32768,'分区读取不完整，已停止。')
        header=bytes(0x8000)+region
        parts=layout.table(header,capacity)
        require(all(p.offset+8192<=len(header) for p in parts if (p.kind,p.sub)==(1,0)),
                '无法确认启动记录，请使用完整备份模式。')
        slot=layout.boot_partition(header,parts)
        require(not slot.flags and slot.offset%65536==0 and len(app)<=slot.size,'应用分区不匹配。')
    offset=hex(slot.offset)
    print(f'将 {port} 的 {slot.name} 分区（{offset}）从 {info[0]} 升至 {VERSION}。')
    require(firmware()==app,'固件发生变化，请重新解压。')
    require(after_reset(port,device)==info,'桥接板信息发生变化，已取消写入。')
    print('正在写入应用。请勿断电、拔线或关闭窗口。')
    try:
        run('write-flash','--flash-mode','keep','--flash-freq','keep','--flash-size','keep',
            offset,str(IMAGE))
        require(is_release(after_reset(port,device)), '未读到本版启动信息和夹爪能力。')
    except (Exception,KeyboardInterrupt):
        print('写入阶段已经开始，尚未确认升级成功。保持运动电源断开。')
        raise
    print('升级成功。v2.4.1 已启动，支持夹爪限流位置控制。')


if __name__=='__main__':
    try:
        if sys.argv[1:]==['--check']:
            firmware()
            find_tool()
            print('本地文件和烧录工具检查通过，未打开串口。')
        elif sys.argv[1:]==['--backup']:
            upgrade(True)
        elif len(sys.argv)==1:
            upgrade()
        else:
            raise ValueError('请从烧录包根目录启动。')
    except (EOFError,KeyboardInterrupt):
        sys.exit('操作已中断。')
    except (serial.SerialException,TimeoutError):
        sys.exit('串口未就绪或无有效应答。请等待 USB 恢复，关闭占用串口的软件，再核对端口和版本。')
    except OSError:
        sys.exit('文件或设备无法访问。请完整解压到可写目录，并检查磁盘空间、端口和 USB 连接。')
    except UnicodeError:
        sys.exit('无法识别固件版本或分区名称，已停止。')
    except (RuntimeError,ValueError) as e:
        sys.exit(str(e))
