"""PBFM00 工作流公共函数：外部工具调用、GPT 解析、固件校验。

本模块只做只读校验与 DDR 写入编排，不含任何分区写指令。
"""
import hashlib
import json
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class WorkflowError(RuntimeError):
    pass


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def require(condition, message):
    if not condition:
        raise WorkflowError(message)


def run_command(args, log, cwd, marker=None, timeout=1200):
    process = subprocess.run(
        args,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
    )
    text = process.stdout.decode("utf-8", errors="replace")
    log = Path(log)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(text, encoding="utf-8")
    if process.returncode != 0 or (marker and marker not in text):
        if "Failed to open com port handle" in text:
            raise WorkflowError(
                "无法打开下载端口；请关闭其他 9008 工具后重新进入 EDL"
            )
        raise WorkflowError("工具执行失败: " + text[-1500:])
    return text


def fh(port, args, directory, name):
    return run_command(
        [
            str(ROOT / "bin/fh_loader.exe"),
            "--port=\\\\.\\" + port,
            "--memoryname=emmc",
            "--noprompt",
        ]
        + args,
        Path(directory) / (name + ".log"),
        directory,
        "All Finished Successfully",
        180,
    )


def read_sectors(port, start, count, directory, name):
    fh(
        port,
        [
            f"--sendimage={name}.bin",
            "--lun=0",
            f"--start_sector={start}",
            f"--num_sectors={count}",
            "--convertprogram2read",
        ],
        directory,
        name,
    )
    data = (Path(directory) / (name + ".bin")).read_bytes()
    require(len(data) == count * 512, f"{name}: 分区读取长度不符")
    return data


def parse_gpt(data):
    header = struct.unpack_from("<8sIIIIQQQQ16sQIII", data, 512)
    require(
        header[0] == b"EFI PART"
        and header[2] == 92
        and header[12] == 128
        and header[11] <= 128
        and header[10] == 2,
        "unsupported GPT layout",
    )
    header_bytes = bytearray(data[512:604])
    struct.pack_into("<I", header_bytes, 16, 0)
    require(
        zlib.crc32(header_bytes) & 0xFFFFFFFF == header[3],
        "GPT header checksum mismatch",
    )
    entries = data[1024:1024 + header[11] * header[12]]
    require(
        zlib.crc32(entries) & 0xFFFFFFFF == header[13],
        "GPT entry checksum mismatch",
    )
    result = {}
    for index in range(header[11]):
        entry = entries[index * 128:(index + 1) * 128]
        if entry[:16] != bytes(16):
            name = entry[56:128].decode("utf-16-le").rstrip("\0")
            require(name not in result, "duplicate GPT partition name")
            result[name] = struct.unpack_from("<QQ", entry, 32)
    return result


def verify_firmware(port, directory, manifest, model="PBFM00"):
    """读 GPT + 校验 8 个启动分区的 SHA256。全程只读。"""
    parts = parse_gpt(read_sectors(port, 0, 34, directory, "gpt"))
    expected = {"sbl1", "aboot", "rpm", "tz", "devcfg", "keymaster", "cmnlib", "cmnlib64"}
    rows = load(manifest)
    require({row["label"] for row in rows} == expected, "固件清单条目不符")
    observed = {}
    for row in rows:
        name = row["label"]
        require(name in parts, "GPT 缺少分区: " + name)
        start, end = parts[name]
        count = (row["bytes"] + 511) // 512
        require(
            0 < count <= end - start + 1 and row["bytes"] < 16 * 1024 * 1024,
            "分区范围非法: " + name,
        )
        data = read_sectors(port, start, count, directory, "firmware-" + name)
        digest = hashlib.sha256(data[: row["bytes"]]).hexdigest()
        require(digest == row["sha256"], "固件不匹配: " + name)
        observed[name] = {"start_sector": start, "bytes": row["bytes"], "sha256": digest}
    (Path(directory) / "firmware-verified.json").write_text(
        json.dumps(
            {"model": model, "matched": True, "partitions": observed, "userdata_read": False},
            indent=2,
        ),
        encoding="utf-8",
    )
    return observed


def run_tool(script, args, directory, log_name=None):
    return run_command(
        [sys.executable, str(ROOT / "tools" / script)] + list(args),
        Path(directory) / (log_name or (script + ".log")),
        ROOT,
    )
