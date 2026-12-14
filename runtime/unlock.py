"""OPPO A7 (PBFM00) Bootloader 解锁 / 回锁执行器。

设计原则
--------
* **RAM-only**：不向 Flash 发送任何写/擦除指令，不读写 userdata。
* **只调用原厂函数**：解锁通过调用 aboot 自带的 `set_main_unlock(0, 1)` 完成，
  由原厂代码经 SCM → TrustZone 写入 RPMB，属官方解锁路径。
* **不修改任何启动分区**（boot / system / vendor / recovery / dtbo / vbmeta 全不碰）。
* 断电后 RAM 内容消失，但已经写进 RPMB 的锁状态会保留 —— 这就是「持久解锁」的来源。

命令
----
  python unlock.py unlock        解锁（set_main_unlock(0, 1)）
  python unlock.py relock        回锁（set_main_unlock(0, 0)）
  python unlock.py status        只读检查当前锁状态（走 adb，不需要 9008）
  python unlock.py check         离线自检 payload 完整性（不接触设备）

常用参数
--------
  --via-adb      设备已开机且 adb 在线时，自动 reboot edl，省去手动按键
  --yes          跳过交互确认（无人值守）
  --wait 150     等待启动并裁决的秒数
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from workflow_common import WorkflowError, load, require, run_command, run_tool

ROOT = Path(__file__).resolve().parent
PROFILE_PATH = ROOT / "profile-pbfm00.json"
STAGE_MARKER = "Sahara protocol completed"

ACTIONS = {
    "unlock": ("unlock-s1", "解锁", "set_main_unlock(0, 1)"),
    "relock": ("relock-s1", "回锁", "set_main_unlock(0, 0)"),
}


# ---------------------------------------------------------------- 基础设施
def check_package(profile, action):
    """校验 payload 完整性与安全声明，防止半成品或越界包被执行。"""
    loader = ROOT / profile["firehose_loader"]
    require(loader.is_file(), "缺少 Firehose loader: " + str(loader))
    blob = loader.read_bytes()
    require(blob[:4] == b"\x7fELF", "Firehose loader 不是 ELF: " + str(loader))
    digest = hashlib.sha256(blob).hexdigest()
    require(digest == profile["firehose_loader_sha256"],
            "Firehose loader 哈希不符\n  期望 %s\n  实际 %s"
            % (profile["firehose_loader_sha256"], digest))

    folder = ROOT / profile["action_root"] / action
    require(folder.is_dir(), "动作目录不存在: " + str(folder))
    plan = load(folder / "ram-unlock-plan.json")
    meta = load(folder / "ram-boot-copier.json")

    require(plan["action"] == action, "plan.action 与请求不符")
    require(plan["partition_write_commands"] is False, "plan 含分区写指令，已中止")
    require(plan["userdata_read"] is False, "plan 声明读取 userdata，已中止")
    require(hashlib.sha256((folder / "sbl1-ram-hook.mbn").read_bytes()).hexdigest()
            == plan["staged_sha256"], "payload 哈希不符: " + action)
    require(hashlib.sha256((folder / "ram-boot-copier.bin").read_bytes()).hexdigest()
            == meta["sha256"], "copier 哈希不符: " + action)
    return folder, plan


def confirm(word, auto):
    if auto:
        print("（自动确认：%s）" % word, flush=True)
        return True
    return input("输入 %s 并回车：" % word).strip() == word


def start_sahara(port_device, out):
    print("正在下发 Firehose loader（R15_NEO.elf）……", flush=True)
    last = None
    for attempt in range(1, 4):
        try:
            run_command(
                [str(ROOT / "bin/QSaharaServer.exe"),
                 "-p", "\\\\.\\" + port_device,
                 "-s", "13:" + str(ROOT / "bin/R15_NEO.elf"),
                 "-t", "20"],
                out / ("sahara-%d.log" % attempt), out, STAGE_MARKER, 120,
            )
            print("Sahara 完成（第 %d 次），programmer 已进入 Firehose。" % attempt, flush=True)
            return
        except WorkflowError as exc:
            last = exc
            print("Sahara 第 %d 次失败: %s" % (attempt, exc), flush=True)
            time.sleep(0.8)
    raise WorkflowError("Sahara 连续 3 次失败：" + str(last))


def announce_target():
    print("=" * 62, flush=True)
    print("  现在请让手机进入 9008（EDL）", flush=True)
    print("  1) 手机关机", flush=True)
    print("  2) 按住音量-和电源开机进入recovery模式", flush=True)
    print("  3) 插上 USB --点击版本号3-5下，弹出的窗口点击确定，进入9008模式，工具会自动握手", flush=True)
    print("  EDL 窗口约 30 秒，插线后请不要再动设备", flush=True)
    print("=" * 62, flush=True)


def adb_reboot_edl():
    """设备已开机时，直接让它重启进 9008，省去手动按组合键。"""
    from tools.adb_verdict import find_adb
    adb = find_adb()
    if not adb:
        return False
    try:
        text = subprocess.run([adb, "devices"], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=20
                              ).stdout.decode("utf-8", "replace")
        serials = [l.split()[0] for l in text.splitlines()[1:]
                   if len(l.split()) >= 2 and l.split()[1] == "device"]
        if not serials:
            return False
        print("通过 adb 让设备重启进 9008（%s）……" % serials[0], flush=True)
        subprocess.run([adb, "-s", serials[0], "reboot", "edl"],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
        return True
    except Exception:  # noqa: BLE001
        return False


def wait_edl(already=False):
    from firehose_io import wait_target
    if not already:
        announce_target()
    target = wait_target(300)
    if target.location:
        os.environ["PBFM00_TARGET_USB_LOCATION"] = target.location
        print("已锁定目标: %s @ %s" % (target.device, target.location), flush=True)
    else:
        print("已锁定目标: %s" % target.device, flush=True)
    return target.device


# ---------------------------------------------------------------- 主流程
def do_preflight(device, out):
    """三个阶段锚点核对：确认 programmer 的加载态与基线一致。"""
    run_tool("probe_preflight.py", ["--out", str(out)], out)
    report = load(out / "preflight-probe.json")
    if report.get("error"):
        raise WorkflowError("预检读取失败: " + str(report["error"]))
    anchors = report.get("anchors") or []
    for a in anchors:
        print("  %-18s %s  期望 %s  实测 %s  %s" % (
            a.get("name"), a.get("address"), a.get("expected"),
            a.get("observed"), "OK" if a.get("match") else "★不一致"))
    if not (report.get("summary") or {}).get("all_match"):
        raise WorkflowError("锚点与基线不一致，已停在写入之前（设备固件可能不匹配）")
    print("三个锚点全部一致。", flush=True)


def do_upload(action_dir, out):
    print("上传 SBL 到 DDR 暂存区（尚未执行）……", flush=True)
    run_tool("stage_ram_sbl.py", ["--action-dir", str(action_dir), "--out", str(out)], out)
    rep = load(out / "stage-sbl-upload.json")
    require(rep.get("upload_completed") is True, "SBL 上传未完成: " + str(rep.get("error")))
    print("DDR 上传完成：%d 字节 @ %s" % (rep["length"], rep["address"]), flush=True)


def do_launch(action_dir, out):
    print("触发执行（内存中的 copier 接管启动）……", flush=True)
    run_tool("launch_ram_sbl.py", ["--action-dir", str(action_dir), "--out", str(out)], out)
    rep = load(out / "ram-boot-launch.json")
    if rep.get("error"):
        raise WorkflowError("启动未完成: " + str(rep["error"]))
    landing = rep.get("copier_landing") or {}
    if landing.get("match") is False:
        raise WorkflowError(
            "copier 落位复核不一致（期望 %s 实测 %s），DDR 写入未生效"
            % (landing.get("expected"), landing.get("observed")))


def do_verdict(out, wait):
    run_tool("adb_verdict.py", ["--out", str(out), "--wait", str(wait), "--expect", "unlock"], out)
    rep = load(out / "adb-verdict.json")
    print("裁决: %s" % rep.get("verdict"), flush=True)
    print("  %s" % (rep.get("hint") or ""), flush=True)
    if rep.get("flash_locked") is not None:
        dev_state = "-"
        serial = rep.get("serial")
        if serial:
            try:
                from tools.adb_verdict import find_adb, getprop
                adb = find_adb()
                if adb:
                    dev_state = getprop(adb, serial, "ro.boot.vbmeta.device_state")
            except Exception:  # noqa: BLE001
                pass
        print("  flash.locked=%s  verifiedbootstate=%s  device_state=%s"
              % (rep.get("flash_locked"), rep.get("verifiedbootstate"), dev_state),
              flush=True)
    return rep


def main():
    ap = argparse.ArgumentParser(description="PBFM00 Bootloader 解锁/回锁")
    ap.add_argument("command", choices=("unlock", "relock", "status", "check"))
    ap.add_argument("--via-adb", action="store_true", help="设备已开机时自动重启进 9008")
    ap.add_argument("--yes", action="store_true", help="跳过交互确认")
    ap.add_argument("--wait", type=int, default=150, help="等待启动裁决的秒数")
    args = ap.parse_args()

    profile = load(PROFILE_PATH)
    out = ROOT / "logs" / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    print("本次产物: %s" % out, flush=True)

    if args.command == "status":
        run_tool("adb_verdict.py", ["--out", str(out), "--wait", "20"], out)
        rep = load(out / "adb-verdict.json")
        if rep.get("verdict") in ("NO_BOOT", "ADB_MISSING"):
            print("读不到设备：请确认手机已开机、USB 已连接、并已授权 USB 调试。")
            print("（本条只做读取，不会改动设备）")
            return
        locked = rep.get("flash_locked")
        print("flash.locked        = %s" % locked)
        print("verifiedbootstate   = %s" % rep.get("verifiedbootstate"))
        print("解锁状态: %s" % ("已解锁 ✓" if locked == "0" else "未解锁" if locked == "1" else "未知"))
        return

    if args.command == "check":
        for name, (action, label, _) in ACTIONS.items():
            _, plan = check_package(profile, action)
            print("[OK] %-6s %-10s payload=%s… stage=%sB"
                  % (name, action, plan["staged_sha256"][:16],
                     plan.get("sbl_stage_length", "?")))
        print("离线自检通过：payload 完整，未接触设备。")
        return

    action, label, call_desc = ACTIONS[args.command]
    action_dir, plan = check_package(profile, action)

    print("=" * 62)
    print("  %s —— 内存中调用 %s" % (label, call_desc))
    print("  payload: %s…" % plan["staged_sha256"][:16])
    print("  不写入任何启动分区；解锁状态由原厂代码写入 RPMB")
    if args.command == "relock":
        print("  ⚠ 回锁会校验启动分区完整性，请先恢复官方镜像")
    print("=" * 62)

    already = False
    if args.via_adb and adb_reboot_edl():
        print("已发出 reboot edl，等待 9008 端口……", flush=True)
        already = True
    device = wait_edl(already)

    start_sahara(device, out)
    do_preflight(device, out)
    do_upload(action_dir, out)

    if not confirm(args.command.upper(), args.yes):
        raise WorkflowError("已取消。RAM 内容断电即消失，Flash 未被改动。")

    do_launch(action_dir, out)
    rep = do_verdict(out, args.wait)

    if rep.get("verdict") == "BOOTED_UNLOCKED" and args.command == "unlock":
        print("\n★ 解锁成功。此状态已写入 RPMB，重启后保持。", flush=True)
        print("  首次进入系统若提示「内部存储损坏」，属正常现象：", flush=True)
        print("  解锁会更换 userdata 加密密钥，需恢复出厂设置（清空数据）后才能进系统。", flush=True)
    elif rep.get("verdict") == "BOOTED_LOCKED" and args.command == "relock":
        print("\n★ 回锁成功。", flush=True)
    else:
        print("\n请按上面的提示处理；若设备未启动，长按电源 10-15 秒强制重启。", flush=True)


if __name__ == "__main__":
    try:
        from a03_instance_guard import single_instance
        with single_instance():
            main()
    except (WorkflowError, Exception, KeyboardInterrupt) as exc:  # noqa: BLE001
        print("已停止: " + str(exc), flush=True)
        sys.exit(1)
