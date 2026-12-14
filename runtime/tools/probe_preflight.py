"""阶段 A：只读预检。

前提：QSaharaServer 已下发 R15_NEO.elf，programmer 处于 Firehose 等待态。
本脚本仅 peek 三个锚点并把结果写入 JSON，不做任何写入、不启动任何代码。
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firehose_io import find_target, open_port, request  # noqa: E402
from preflight import collect, summarize  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, help="输出目录")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    profile = json.loads((ROOT / "profile-pbfm00.json").read_text(encoding="utf-8"))
    target = find_target()
    if target is None:
        raise SystemExit("未检测到 9008 设备；请先完成 Sahara 加载")

    transcript = bytearray()
    result = {"model": profile["model"], "device": target.device, "writes": False}
    started = time.monotonic()
    try:
        with open_port(target.device) as port:
            request(port, "<nop />", transcript)
            rows = collect(port, profile, transcript)
            result["anchors"] = rows
            result["summary"] = summarize(rows)
    except Exception as exc:
        result["error"] = str(exc)
    finally:
        result["seconds"] = round(time.monotonic() - started, 2)
        (out / "preflight-probe.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (out / "preflight-probe-transcript.bin").write_bytes(transcript)
        print(json.dumps(result, indent=2, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
