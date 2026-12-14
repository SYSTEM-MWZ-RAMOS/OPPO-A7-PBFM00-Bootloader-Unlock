"""Firehose 串口原语（PBFM00 专用）。

只提供 request / peek / poke 三个动作，本模块自身不包含任何分区读写指令。
所有对目标机的写入都限定在 DDR 临时区与 programmer 的启动槽。
"""
import re
import time

import serial
from serial.tools import list_ports

VID_QUALCOMM = 0x05C6
PID_EDL = 0x9008
PID_DIAG = 0x900E


class TargetError(RuntimeError):
    pass


def find_target():
    """返回唯一处于 9008 的设备；多于一个或处在 900E 时报错。"""
    devices = [
        port
        for port in list_ports.comports()
        if port.vid == VID_QUALCOMM and port.pid in (PID_EDL, PID_DIAG)
    ]
    if not devices:
        return None
    if len(devices) > 1:
        raise TargetError(
            "检测到多台 9008 设备，请只连接目标 PBFM00 一台"
        )
    port = devices[0]
    if port.pid != PID_EDL:
        raise TargetError(
            "当前设备处于 900E（诊断）模式，请重新进入 9008（EDL）"
        )
    return port


def wait_target(seconds=300, interval=0.15):
    """紧密轮询等待 9008 出现。

    interval 默认 0.15s：目标机 EDL 窗口只有约 30 秒，
    必须尽早抓住端口并立刻发起 Sahara 握手。
    """
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        port = find_target()
        if port is not None:
            return port
        time.sleep(interval)
    raise TargetError(
        f"等待 9008 超时（{seconds}s）；若设备已退出 EDL，请重新进入后重跑"
    )


def open_port(device, timeout=0.1):
    return serial.Serial(device, 115200, timeout=timeout, write_timeout=3)


def request(port, tag, transcript=None, timeout=6.0):
    """发送一条 Firehose 指令并等待 ACK。

    tag 形如 '<nop />'，外层 <data> 由本函数补齐。
    """
    xml = ('<?xml version="1.0"?><data>' + tag + '</data>').encode()
    if transcript is not None:
        transcript.extend(b"\nHOST: " + xml + b"\n")
    port.write(xml)
    port.flush()
    reply = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        reply.extend(port.read(port.in_waiting or 1))
        if b'<response value="ACK"' in reply:
            break
        if b'<response value="NAK"' in reply:
            raise TargetError("指令被 NAK 拒绝: " + tag[:96])
    if transcript is not None:
        transcript.extend(reply)
    if b'<response value="ACK"' not in reply:
        raise TargetError(
            "无 ACK 应答: " + tag[:96] + " / " + reply.decode("utf-8", "replace")[:200]
        )
    return bytes(reply)


def peek(port, address, transcript=None):
    """读取 4 字节内存。"""
    reply = request(
        port,
        f'<peek address64="0x{address:08x}" SizeInBytes="4" />',
        transcript,
    )
    raw = bytearray()
    for value in re.findall(rb'<log\s+value="([^"]*)"', reply):
        if re.fullmatch(rb'(?:\s*0x[0-9a-fA-F]{2}\s*)+', value):
            raw.extend(int(item, 16) for item in re.findall(rb'0x([0-9a-fA-F]{2})', value))
    if len(raw) != 4:
        raise TargetError(
            f"peek 0x{address:08x} 返回长度异常: {len(raw)} 字节"
        )
    return int.from_bytes(raw, "little")


def poke32(port, address, value, transcript=None):
    return request(
        port,
        f'<poke address64="0x{address:08x}" SizeInBytes="4" value="0x{value:08x}" />',
        transcript,
    )


def poke64(port, address, value, transcript=None):
    return request(
        port,
        f'<poke address64="0x{address:08x}" SizeInBytes="8" value="0x{value:016x}" />',
        transcript,
    )


def poke_batch(port, items, transcript=None, per_item_timeout=0.6, base_timeout=3.0):
    """把多条 poke 打包进同一个 <data> 发送，逐条等待 ACK。

    items: [(address, value, size)]，size 取 4 或 8。
    返回实际收到的 ACK 数量；不足即判失败。
    """
    if not items:
        return 0
    tags = []
    for address, value, size in items:
        if size == 8:
            tags.append(
                f'<poke address64="0x{address:08x}" SizeInBytes="8" value="0x{value:016x}" />'
            )
        else:
            tags.append(
                f'<poke address64="0x{address:08x}" SizeInBytes="4" value="0x{value:08x}" />'
            )
    xml = ('<?xml version="1.0"?><data>' + "".join(tags) + "</data>").encode()
    if transcript is not None:
        transcript.extend(b"\nHOST-BATCH(%d): " % len(tags) + xml[:160] + b"...\n")
    port.write(xml)
    port.flush()

    acknowledged = 0
    buffer = bytearray()
    deadline = time.monotonic() + base_timeout + per_item_timeout * len(tags)
    while acknowledged < len(tags) and time.monotonic() < deadline:
        buffer.extend(port.read(port.in_waiting or 1))
        naks = buffer.count(b'<response value="NAK"')
        if naks:
            if transcript is not None:
                transcript.extend(buffer)
            raise TargetError(f"批量 poke 出现 NAK（已确认 {acknowledged}/{len(tags)}）")
        acknowledged = buffer.count(b'<response value="ACK"')
    if transcript is not None:
        transcript.extend(buffer[-512:])
    if acknowledged != len(tags):
        raise TargetError(
            f"批量 poke ACK 不足: {acknowledged}/{len(tags)}（programmer 缓冲可能不足，"
            f"请用 --batch 1 重试）"
        )
    return acknowledged

