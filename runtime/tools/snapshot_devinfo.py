"""阶段 S：只读快照 devinfo 分区头部，判断 device_info.is_unlocked 是否已置位。

aboot 的 write_device_info 把 0x9F0 字节的 device_info 结构写进 devinfo 分区：
  +0x00  magic "ANDROID-BOOT!"
  +0x10  is_unlocked (u32)      <- set_main_unlock(0,1) 写的就是这里
  +0xE0  默认值 1（出厂模板即如此）

本脚本只用 fh_loader --convertprogram2read 读 8 个扇区（4KB），
不写任何字节、不启动任何代码。
"""
import argparse
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from workflow_common import load, parse_gpt, read_sectors  # noqa: E402

MAGIC = b"ANDROID-BOOT!"
STRUCT_SIZE = 0x9F0
SNAPSHOT_SECTORS = 8
DEFAULT_BASELINE = Path(
    r"D:/PBFM00/全分区/GeekFlashTool_Readback_20261212185149095/devinfo.img"
)


def decode(block):
    return {
        "magic_ok": block[: len(MAGIC)] == MAGIC,
        "is_unlocked": struct.unpack_from("<I", block, 0x10)[0],
        "is_unlock_critical": struct.unpack_from("<I", block, 0x14)[0],
        "byte_0xe0": block[0xE0],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", required=True, help="9008 串口名，如 COM10")
    parser.add_argument("--out", required=True, help="输出目录")
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE), help="出厂 devinfo 镜像")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    result = {"device": args.port, "partition": "devinfo", "writes": False}
    try:
        parts = parse_gpt(read_sectors(args.port, 0, 34, out, "gpt-snapshot"))
        if "devinfo" not in parts:
            raise SystemExit("GPT 中没有 devinfo 分区")
        start, _end = parts["devinfo"]
        block = read_sectors(args.port, start, SNAPSHOT_SECTORS, out, "devinfo-head")
        (out / "devinfo-head.bin").write_bytes(block)
        head = block[:STRUCT_SIZE]
        result.update(decode(head))
        result["start_sector"] = start

        baseline_path = Path(args.baseline)
        if baseline_path.is_file():
            base = baseline_path.read_bytes()[:STRUCT_SIZE]
            changes = [i for i in range(STRUCT_SIZE) if head[i] != base[i]]
            result["baseline"] = str(baseline_path)
            result["changed_bytes"] = len(changes)
            result["changed_offsets"] = [f"0x{i:03x}" for i in changes[:16]]
        else:
            result["baseline"] = None

        if not result["magic_ok"]:
            result["conclusion"] = "魔数不符：起始扇区判断错误或分区被改写，结论不可用"
        elif result["is_unlocked"]:
            result["conclusion"] = "is_unlocked=1：解锁标志已写入闪存（持久化成功）"
        else:
            result["conclusion"] = (
                "is_unlocked=0：解锁标志未写入（链路未到达 set_main_unlock，或写盘被拒绝/被复位冲掉）"
            )
    except SystemExit:
        raise
    except Exception as exc:
        result["error"] = str(exc)
    finally:
        (out / "devinfo-snapshot.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print(json.dumps(result, indent=2, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
