"""阶段 C：投递 copier 并触发 RAM SBL 执行（本步骤会真正启动内存中的代码）。

执行顺序：
  1. preflight 只读核对三锚点（不匹配默认中止，不写入任何字节）；
  2. 把 ram-boot-copier.bin 逐 4 字节 poke 到其链接地址；
  3. poke programmer 启动槽 = copier 地址，programmer 跳转执行 copier；
  4. copier 按 ELF PT_LOAD 将 0x82000000 的 SBL 复制到运行地址，随后进入 SBL。

不涉及任何 Flash 分区写指令；断电即回到原厂引导路径。
"""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firehose_io import (  # noqa: E402
    TargetError,
    find_target,
    open_port,
    peek,
    poke_batch,
    request,
)
from preflight import collect, summarize  # noqa: E402

ACCEPT_CODE = "I-ACCEPT-PREFLIGHT-DEVIATION"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--action-dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--batch", type=int, default=32, help="copier 投递的每批 poke 条数"
    )
    parser.add_argument(
        "--observe",
        type=float,
        default=12.0,
        help="launch 后的观测窗口秒数（判定是否真的跳走 / USB 是否断开）",
    )
    parser.add_argument(
        "--accept-mismatch",
        default="",
        help=f"preflight 不匹配时仍需继续，必须传 {ACCEPT_CODE}",
    )
    args = parser.parse_args()
    action = Path(args.action_dir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    profile = json.loads((ROOT / "profile-pbfm00.json").read_text(encoding="utf-8"))
    plan = json.loads((action / "ram-unlock-plan.json").read_text(encoding="utf-8"))
    meta = json.loads((action / "ram-boot-copier.json").read_text(encoding="utf-8"))
    copier = (action / "ram-boot-copier.bin").read_bytes()
    if hashlib.sha256(copier).hexdigest() != meta["sha256"]:
        raise SystemExit("copier 哈希与 json 不符，已中止")

    base = int(meta["address"], 16)
    slot = int(profile["launch_slot_address"], 16)

    target = find_target()
    if target is None:
        raise SystemExit("未检测到 9008 设备")

    transcript = bytearray()
    result = {
        "launched": False,
        "unlock_verified": False,
        "partition_commands": False,
        "userdata_read": False,
        "copier_address": f"0x{base:08x}",
        "slot_address": f"0x{slot:08x}",
        "copier_sha256": meta["sha256"],
        "staged_sha256": plan["staged_sha256"],
    }
    try:
        with open_port(target.device) as port:
            request(port, "<nop />", transcript)

            rows = collect(port, profile, transcript)
            summary = summarize(rows)
            result["preflight"] = rows
            result["preflight_summary"] = summary
            print(json.dumps(rows, indent=2, ensure_ascii=False), flush=True)

            if not summary["all_readable"]:
                raise TargetError(
                    "锚点不可读: " + ", ".join(summary["unreadable"])
                    + "；已中止，未写入任何字节"
                )
            if not summary["all_match"]:
                if args.accept_mismatch != ACCEPT_CODE:
                    raise TargetError(
                        "preflight 不匹配: " + ", ".join(summary["mismatches"])
                        + "；已中止，未写入任何字节。"
                        " 若确认要继续，需显式传入接受码。"
                    )
                result["preflight_deviation_accepted"] = True

            tags = []
            items = []
            for offset in range(0, len(copier), 4):
                word = int.from_bytes(copier[offset:offset + 4], "little")
                tags.append(
                    f'<poke address64="0x{base + offset:08x}" SizeInBytes="4" value="0x{word:08x}" />'
                )
                items.append((base + offset, word, 4))
            batch = max(1, args.batch)
            for index in range(0, len(items), batch):
                poke_batch(port, items[index:index + batch], transcript)
            result["copier_poked"] = len(copier)

            # 落位只读复核：poke 若被静默丢弃，这里会立刻暴露
            copier_word0 = int.from_bytes(copier[0:4], "little")
            try:
                observed0 = peek(port, base, transcript)
                result["copier_landing"] = {
                    "address": f"0x{base:08x}",
                    "expected": f"0x{copier_word0:08x}",
                    "observed": f"0x{observed0:08x}",
                    "match": observed0 == copier_word0,
                }
                print(
                    f"copier 落位复核: 0x{base:08x} 期望 0x{copier_word0:08x} "
                    f"实测 0x{observed0:08x} {'一致' if observed0 == copier_word0 else '不一致'}",
                    flush=True,
                )
            except Exception as exc:
                result["copier_landing"] = {"error": str(exc)}

            launch = f'<poke address64="0x{slot:08x}" SizeInBytes="4" value="0x{base:08x}" />'
            (out / "launch-ram-sbl.xml").write_text(
                '<?xml version="1.0"?><data>\n' + "\n".join(tags + [launch]) + "\n</data>\n",
                encoding="utf-8",
            )
            wire = ('<?xml version="1.0"?><data>' + launch + "</data>").encode()
            transcript.extend(b"\nHOST LAUNCH: " + wire + b"\n")
            port.write(wire)
            port.flush()
            result["launched"] = True
            launch_started = time.monotonic()

            # 观测窗口：唯一能区分「programmer 真的跳到 copier」与「只是回了个 ACK」的证据。
            # 跳走的典型表现是 USB 失效 / 端口读抛异常；没跳则端口一直安静可用。
            timeline = []
            disconnected = False
            ack_seen = False
            deadline = launch_started + max(1.0, args.observe)
            while time.monotonic() < deadline:
                try:
                    chunk = port.read(port.in_waiting or 1)
                except Exception as exc:  # 端口失效 = 设备已重启/跳走
                    disconnected = True
                    timeline.append(
                        {
                            "t": round(time.monotonic() - launch_started, 3),
                            "event": "transport_error",
                            "detail": str(exc)[:160],
                        }
                    )
                    break
                if chunk:
                    transcript.extend(chunk)
                    if b'<response value="ACK"' in chunk and not ack_seen:
                        ack_seen = True
                        timeline.append(
                            {
                                "t": round(time.monotonic() - launch_started, 3),
                                "event": "ACK",
                            }
                        )
                    elif not ack_seen:
                        timeline.append(
                            {
                                "t": round(time.monotonic() - launch_started, 3),
                                "event": "bytes",
                                "length": len(chunk),
                            }
                        )
            result["launch_timeline"] = timeline
            result["launch_ack"] = ack_seen
            result["usb_disconnect_observed"] = disconnected

            # 没断开 = programmer 仍在服务：再读一次槽和 copier，判定是「写入没生效」
            # 还是「写入生效但这一跳根本没发生」。
            if not disconnected:
                try:
                    slot_now = peek(port, slot, transcript)
                    result["slot_after_launch"] = f"0x{slot_now:08x}"
                except Exception as exc:
                    result["slot_after_launch"] = "read_error: " + str(exc)[:120]
                try:
                    word_now = peek(port, base, transcript)
                    result["copier_word0_after_launch"] = f"0x{word_now:08x}"
                except Exception as exc:
                    result["copier_word0_after_launch"] = "read_error: " + str(exc)[:120]
                # 读超时同样意味着 programmer 已经不在了（USB 栈随被覆盖的代码一起死掉），
                # 只是端口句柄还没报错而已
                read_failed = any(
                    str(result.get(k, "")).startswith("read_error")
                    for k in ("slot_after_launch", "copier_word0_after_launch")
                )
                if read_failed:
                    result["usb_disconnect_observed"] = True
                    result["disconnect_evidence"] = "poke 后回读超时（programmer 已停止服务）"
                    print("poke 后回读超时：programmer 已停止服务，等同于已被接管。", flush=True)
                else:
                    print(
                        "观测窗口内 USB 未断开：programmer 仍在响应，"
                        f"槽读回 {result.get('slot_after_launch')}",
                        flush=True,
                    )
            else:
                print("观测窗口内 USB 已断开：设备已跳离 programmer（预期行为）。", flush=True)
    except Exception as exc:
        result["error"] = str(exc)
    finally:
        (out / "ram-boot-launch.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (out / "ram-boot-launch-transcript.bin").write_bytes(transcript)
        print(json.dumps(result, indent=2, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
