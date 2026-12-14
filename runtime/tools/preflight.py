"""preflight 锚点采集（只读）。

三锚点属于 Firehose programmer(R15_NEO.elf) 的加载态属性：
同一份 ELF 加载到同一基址时，其值应与机型无关。
本模块只 peek，不 poke。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from firehose_io import peek  # noqa: E402


def collect(port, profile, transcript=None):
    rows = []
    for item in profile["preflight"]:
        address = int(item["address"], 16)
        expected = int(item["expected"], 16)
        try:
            observed = peek(port, address, transcript)
            error = None
        except Exception as exc:  # 读取失败不等于不匹配，单独标注
            observed = None
            error = str(exc)
        rows.append(
            {
                "name": item["name"],
                "address": f"0x{address:08x}",
                "expected": f"0x{expected:08x}",
                "observed": None if observed is None else f"0x{observed:08x}",
                "match": observed == expected,
                "readable": observed is not None,
                "role": item.get("role", ""),
                "error": error,
            }
        )
    return rows


def summarize(rows):
    return {
        "all_match": all(row["match"] for row in rows),
        "all_readable": all(row["readable"] for row in rows),
        "mismatches": [row["name"] for row in rows if row["readable"] and not row["match"]],
        "unreadable": [row["name"] for row in rows if not row["readable"]],
    }
