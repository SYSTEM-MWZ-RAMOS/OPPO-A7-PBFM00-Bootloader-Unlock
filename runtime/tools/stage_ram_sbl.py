"""阶段 B：把带钩子的 SBL 镜像上传到 DDR 暂存区（不执行）。

只写 stage_address 指定的 DDR 窗口，不触碰任何 Flash 分区。
"""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firehose_io import find_target, open_port, poke_batch, request  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--action-dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--batch", type=int, default=32,
        help="每个 <data> 打包的 poke 条数，1 表示逐条发送（最慢最保守）",
    )
    args = parser.parse_args()
    action = Path(args.action_dir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    profile = json.loads((ROOT / "profile-pbfm00.json").read_text(encoding="utf-8"))
    plan = json.loads((action / "ram-unlock-plan.json").read_text(encoding="utf-8"))
    image = (action / "sbl1-ram-hook.mbn").read_bytes()
    digest = hashlib.sha256(image).hexdigest()
    if digest != plan["staged_sha256"]:
        raise SystemExit("SBL 镜像哈希与 plan 不符，已中止")
    if len(image) > 0x80000:
        raise SystemExit("SBL 镜像超过 512KB 窗口，已中止")

    base = int(profile["stage_address"], 16)
    padded = image + bytes((-len(image)) % 8)

    target = find_target()
    if target is None:
        raise SystemExit("未检测到 9008 设备")

    xml_lines = ['<?xml version="1.0"?>', "<data>"]
    for offset in range(0, len(padded), 8):
        value = int.from_bytes(padded[offset:offset + 8], "little")
        xml_lines.append(
            f'<poke address64="0x{base + offset:08x}" SizeInBytes="8" value="0x{value:016x}" />'
        )
    xml_lines.append("</data>")
    (out / "stage-sbl-ram.xml").write_text("\n".join(xml_lines) + "\n", encoding="utf-8")

    transcript = bytearray()
    result = {
        "address": f"0x{base:08x}",
        "length": len(image),
        "sha256": digest,
        "partition_access": False,
        "executed": False,
        "uploaded": 0,
        "upload_completed": False,
        "batch": max(1, args.batch),
    }
    items = [
        (base + offset, int.from_bytes(padded[offset:offset + 8], "little"), 8)
        for offset in range(0, len(padded), 8)
    ]
    started, last = time.monotonic(), time.monotonic()
    try:
        with open_port(target.device) as port:
            request(port, "<nop />", transcript)
            batch = max(1, args.batch)
            for index in range(0, len(items), batch):
                poke_batch(port, items[index:index + batch], transcript)
                result["uploaded"] = min((index + batch) * 8, len(image))
                if time.monotonic() - last > 5:
                    print(
                        f"DDR 上传 {result['uploaded']}/{len(image)} 字节",
                        flush=True,
                    )
                    last = time.monotonic()
            result["upload_completed"] = result["uploaded"] == len(image)
    except Exception as exc:
        result["error"] = str(exc)
    finally:
        result["seconds"] = round(time.monotonic() - started, 2)
        (out / "stage-sbl-upload.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (out / "stage-sbl-transcript.bin").write_bytes(transcript)
        print(json.dumps(result, indent=2, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
