"""开机裁决：payload 跑完之后，用 ADB 自动读出「有没有起来 / 解锁标志变没变」。

背景：诊断变体靠「黑屏不启动」判定死循环是否命中，但这需要人盯着看。
本机 ADB 可用（设备序列号 258c35f9），所以：
  * 设备在观测窗口内被 adb 认到   -> 说明这次没有死循环，走到了正常启动
  * 窗口内一直认不到             -> 说明死循环命中（或链路把自己搞死），黑屏
  * 认到之后读 ro.boot.flash.locked -> 0 就是真解锁（该属性由 aboot 从 devinfo 取）

用法：
  python tools/adb_verdict.py --out logs/xxx [--wait 150] [--expect diag|unlock]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

CANDIDATES = [
    r"D:/Program Files (x86)/WearOS_Toolbox/adb.exe",
    r"D:/Program Files/Git/../Program Files (x86)/WearOS_Toolbox/adb.exe",
    "adb",
]


def find_adb():
    env = os.environ.get("PBFM00_ADB")
    if env and Path(env).is_file():
        return env
    for cand in CANDIDATES:
        p = Path(cand)
        if p.is_file():
            return str(p)
        found = shutil.which(cand)
        if found:
            return found
    return None


def adb(adb_path, *args, timeout=20):
    try:
        out = subprocess.run(
            [adb_path] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
        return out.stdout.decode("utf-8", errors="replace").strip()
    except Exception as exc:  # noqa: BLE001
        return "ERR:" + str(exc)


def devices(adb_path):
    text = adb(adb_path, "devices")
    rows = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            rows.append(parts[0])
    return rows


def getprop(adb_path, serial, prop, tries=4):
    """读属性；期间设备可能重枚举导致 serial 失效，先确认再读，失败重试。"""
    for _ in range(tries):
        rows = devices(adb_path)
        if not rows:
            time.sleep(2)
            continue
        for s in rows:
            value = adb(adb_path, "-s", s, "shell", "getprop", prop).strip()
            if value and not value.startswith("error"):
                return value
        time.sleep(2)
    return ""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--wait", type=int, default=150, help="最多等多少秒")
    parser.add_argument("--interval", type=float, default=3.0)
    parser.add_argument("--expect", default="", choices=("", "diag", "unlock"))
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    adb_path = find_adb()
    result = {
        "adb": adb_path,
        "expect": args.expect,
        "wait_seconds": args.wait,
        "booted": False,
        "serial": None,
        "waited_seconds": None,
        "flash_locked": None,
        "verifiedbootstate": None,
        "boot_mode": None,
        "uptime_seconds": None,
        "appeared_after_seconds": None,
        "verdict": None,
        "hint": None,
    }

    if not adb_path:
        result["verdict"] = "ADB_MISSING"
        result["hint"] = "未找到 adb；请设置 PBFM00_ADB 指向 adb.exe"
    else:
        print("等待设备重新上电并让 adb 认到（最多 %d 秒）……" % args.wait, flush=True)
        started = time.monotonic()
        serial = None
        while time.monotonic() - started < args.wait:
            rows = devices(adb_path)
            if rows:
                serial = rows[0]
                break
            time.sleep(max(0.5, args.interval))
        elapsed = round(time.monotonic() - started, 1)
        result["waited_seconds"] = elapsed
        result["appeared_after_seconds"] = elapsed if serial else None

        if not serial:
            result["verdict"] = "NO_BOOT"
            result["hint"] = (
                "观测窗口内 adb 一直没认到设备：本次 payload 大概率命中了死循环（黑屏），"
                "即该阶段代码已经被执行。长按电源 10-15 秒强制重启后复查。"
            )
        else:
            result["booted"] = True
            result["serial"] = serial
            # 设备刚起来时 adb 可能还是 offline，重试几次
            for _ in range(10):
                if getprop(adb_path, serial, "sys.boot_completed") == "1":
                    break
                time.sleep(2)
            result["flash_locked"] = getprop(adb_path, serial, "ro.boot.flash.locked")
            result["verifiedbootstate"] = getprop(adb_path, serial, "ro.boot.verifiedbootstate")
            result["boot_mode"] = getprop(adb_path, serial, "ro.boot.mode")
            uptime = adb(adb_path, "-s", serial, "shell", "cat", "/proc/uptime")
            try:
                result["uptime_seconds"] = float(uptime.split()[0])
            except Exception:  # noqa: BLE001
                result["uptime_seconds"] = None

            if result["flash_locked"] not in ("0", "1"):
                result["verdict"] = "UNKNOWN"
                result["hint"] = (
                    "设备起来了，但读不到 ro.boot.flash.locked（adb 期间重枚举/reprovision）。"
                    "请在设备稳定后再跑一次 `run_action.py verdict` 复查，不要据此判断成功或失败。"
                )
            elif result["flash_locked"] == "0":
                result["verdict"] = "BOOTED_UNLOCKED"
                result["hint"] = "已解锁：aboot 读到的 devinfo is_unlocked=1（verifiedbootstate 应为 orange）"
            elif elapsed > 90:
                result["verdict"] = "BOOTED_LOCKED_LATE"
                result["hint"] = (
                    "设备是「过了 %d 秒才出现」的：很可能是你手动强启过，"
                    "不能据此判断死循环是否命中，请重跑一次并且全程不要碰手机。" % int(elapsed)
                )
            else:
                result["verdict"] = "BOOTED_LOCKED"
                result["hint"] = (
                    "设备正常启动且仍为 locked："
                    + ("死循环没命中（该阶段未执行）。" if args.expect == "diag" else "本次写入未生效。")
                )

    (out / "adb-verdict.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(result, indent=2, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
