"""病虫害防治轮次台账。

一只防治记录可以经历多轮虫情：旧轮已经形成正式控制结果后，复发接档
开启下一轮。每轮独立保存开始时间、用药反馈和控制回执，接档只追加
引用，不覆盖任何一轮当时记录的时间。
"""
from __future__ import annotations

import copy
import re
from datetime import datetime
from typing import Any

OPEN_STATUSES = {"已发现", "防治中", "反复发生"}
CONTROLLED_STATUSES = {"已控制"}
PENDING_WORK_STATUSES = {"待作业", "待执行", "未执行", "已批准", "已排期", "作业中"}
DONE_WORK_STATUSES = {"已用药", "已完成", "已执行", "已控制", "已关闭", "执行完毕"}
VOID_WORK_STATUSES = {"已撤销", "已作废", "已取消"}


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def normalize_round(value: Any) -> str | None:
    """把 7 / "7" / "p7" / "P7" 统一成 "P7"。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return f"P{value}"
    text = str(value).strip()
    if not text:
        return None
    matched = re.match(r"^[Pp]?\s*(\d+)$", text)
    if matched:
        return f"P{int(matched.group(1))}"
    return text


def round_number(label: str) -> int | None:
    matched = re.match(r"^P(\d+)$", label or "")
    return int(matched.group(1)) if matched else None


def round_label(round_obj: dict[str, Any]) -> str:
    return normalize_round(
        round_obj.get("轮次")
        or round_obj.get("round")
        or round_obj.get("label")
    ) or ""


def find_round(entry: dict[str, Any], label: Any) -> dict[str, Any] | None:
    wanted = normalize_round(label)
    if not wanted:
        return None
    return next(
        (item for item in entry.get("轮次", []) if round_label(item) == wanted),
        None,
    )


def current_round(entry: dict[str, Any]) -> dict[str, Any] | None:
    rounds = entry.get("轮次", [])
    if not rounds:
        return None
    wanted = normalize_round(entry.get("当前轮次"))
    if wanted:
        found = find_round(entry, wanted)
        if found is not None:
            return found
    return rounds[-1]


def latest_round_label(entry: dict[str, Any]) -> str | None:
    rounds = entry.get("轮次", [])
    if not rounds:
        return None
    return round_label(rounds[-1])


def next_round_label(entry: dict[str, Any]) -> str:
    numbers = [
        value for value in (round_number(round_label(item)) for item in entry.get("轮次", []))
        if value is not None
    ]
    return f"P{max(numbers, default=0) + 1}"


def effective_control(round_obj: dict[str, Any]) -> dict[str, Any] | None:
    result = round_obj.get("控制结果")
    if isinstance(result, dict) and result.get("生效", True) and result.get("结果") == "已控制":
        return result
    return None


def effective_control_summary(entry: dict[str, Any]) -> str:
    parts = []
    for round_obj in entry.get("轮次", []):
        result = effective_control(round_obj)
        if result:
            parts.append(
                f"{round_label(round_obj)}:{result.get('凭据编号', '—')}"
                f"@{result.get('确认时间', '—')}"
            )
    return "；".join(parts) if parts else "无"


def actionable_round_summary(entry: dict[str, Any]) -> str:
    parts = []
    for round_obj in entry.get("轮次", []):
        status = round_obj.get("状态", "")
        if status in OPEN_STATUSES:
            parts.append(f"{round_label(round_obj)}({status})")
    return "；".join(parts) if parts else "无"


def ensure_rounds(entry: dict[str, Any], entry_id: int | None = None) -> list[dict[str, Any]]:
    """兼容旧记录：首次访问时把顶层状态沉淀成第一轮台账。"""
    rounds = entry.get("轮次")
    if not isinstance(rounds, list) or not rounds:
        label = normalize_round(entry.get("当前轮次")) or "P1"
        status = entry.get("status") or "已发现"
        initial_medication = str(entry.get("用药记录") or "").strip()
        medication = []
        if initial_medication and initial_medication != "未用药":
            medication.append({
                "记录编号": f"MED-{entry_id or 0}-{label}-INIT",
                "用药": initial_medication,
                "区段": entry.get("防治方法") or "原始记录范围",
                "时间": entry.get("防治日期") or "",
                "来源": "原始防治记录",
                "作业编号": None,
                "生效": True,
            })
        round_obj: dict[str, Any] = {
            "轮次": label,
            "状态": status,
            "开始时间": entry.get("防治日期") or "",
            "防治方法": entry.get("防治方法"),
            "防治人": entry.get("防治人"),
            "用药记录": medication,
            "回执历史": [],
            "风险处置证明": [],
            "来源接档": None,
            "复发接档": None,
        }
        if status in CONTROLLED_STATUSES:
            round_obj["控制结果"] = {
                "结果": "已控制",
                "确认时间": entry.get("防治日期") or "",
                "收到时间": entry.get("防治日期") or "",
                "凭据编号": f"CTRL-{entry_id or 0}-{label}-HIST",
                "来源": "历史防治记录",
                "生效": True,
            }
        entry["轮次"] = [round_obj]
        entry["当前轮次"] = label

    for index, round_obj in enumerate(entry["轮次"]):
        if not round_label(round_obj):
            round_obj["轮次"] = "P1" if index == 0 else f"P{index + 1}"
        round_obj.setdefault("状态", entry.get("status") or "已发现")
        round_obj.setdefault("开始时间", entry.get("防治日期") or "")
        round_obj.setdefault("防治方法", entry.get("防治方法"))
        round_obj.setdefault("防治人", entry.get("防治人"))
        round_obj.setdefault("用药记录", [])
        round_obj.setdefault("回执历史", [])
        round_obj.setdefault("风险处置证明", [])
        round_obj.setdefault("来源接档", None)
        round_obj.setdefault("复发接档", None)

    if not normalize_round(entry.get("当前轮次")) or find_round(entry, entry.get("当前轮次")) is None:
        entry["当前轮次"] = round_label(entry["轮次"][-1])
    entry.setdefault("接档记录", [])
    entry.setdefault("现场作业", [])
    entry.setdefault("用药台账", [])
    entry.setdefault("风险处置证明", [])
    sync_derived(entry)
    return entry["轮次"]


def sync_derived(entry: dict[str, Any]) -> None:
    """把当前轮状态回写到列表可见的顶层字段。"""
    current = current_round(entry)
    if current is None:
        return
    entry["status"] = current.get("状态", entry.get("status"))
    entry["当前轮次"] = round_label(current)
    entry["可办轮次"] = actionable_round_summary(entry)
    entry["控制凭据"] = effective_control_summary(entry)
    entry["pending"] = entry["status"] in OPEN_STATUSES
    entry["abnormal"] = entry["status"] in {"反复发生", "防治中"} if entry.get("abnormal") is not None else False
    entry["轮次摘要"] = "；".join(
        f"{round_label(item)}:{item.get('状态', '')}" for item in entry.get("轮次", [])
    )
    current_medication = current.get("用药记录") or []
    entry["当前轮用药"] = "；".join(str(item.get("用药", "")) for item in current_medication) or "待用药"
    if "用药记录" not in entry or entry.get("用药记录") in (None, "", "未用药"):
        entry["用药记录"] = entry["当前轮用药"]


def new_credential(prefix: str, entry_id: int, label: str, existing: int = 0) -> str:
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    return f"{prefix}-{entry_id}-{label}-{stamp}-{existing + 1}"


def append_receipt_history(round_obj: dict[str, Any], receipt: dict[str, Any]) -> None:
    round_obj.setdefault("回执历史", []).append(receipt)


def open_next_round(
    entry: dict[str, Any],
    *,
    entry_id: int,
    source_round: dict[str, Any],
    target_label: str,
    operator: str | None,
    method: str | None,
    note: str | None,
    start_time: str | None,
    source_kind: str,
) -> tuple[dict[str, Any] | None, str]:
    """复发接档：追加下一轮，源轮时间与控制结果原样保留。"""
    target_label = normalize_round(target_label) or next_round_label(entry)
    if find_round(entry, target_label) is not None:
        return None, f"轮次 {target_label} 已存在，不能重复接档"
    source_effective = effective_control(source_round)
    handoff_id = new_credential("HAND", entry_id, round_label(source_round), len(entry.get("接档记录", [])))
    created_at = now_iso()
    handoff = {
        "接档编号": handoff_id,
        "防治编号": entry.get("防治编号"),
        "原轮次": round_label(source_round),
        "目标轮次": target_label,
        "接档时间": created_at,
        "来源": source_kind,
        "说明": note or "复发报告确认虫情反复，接档开启下一轮防治",
        # 快照：证明接档没有改写原轮当时记录的时间/凭据。
        "原轮次开始时间": source_round.get("开始时间", ""),
        "原轮次控制结果": copy.deepcopy(source_effective) if source_effective else None,
        "原轮次用药记录": copy.deepcopy(source_round.get("用药记录", [])),
    }
    target_round: dict[str, Any] = {
        "轮次": target_label,
        "状态": "防治中",
        "开始时间": start_time or created_at,
        "防治方法": method or source_round.get("防治方法"),
        "防治人": operator or source_round.get("防治人"),
        "用药记录": [],
        "回执历史": [],
        "风险处置证明": [],
        "来源接档": {
            "接档编号": handoff_id,
            "原轮次": round_label(source_round),
            "接档时间": created_at,
            "来源": source_kind,
            "说明": note or "复发接档",
        },
        "复发接档": None,
        "控制结果": None,
    }
    # 旧轮只追加接档引用，不移动用药；新轮默认待用药。
    source_round["复发接档"] = {
        "接档编号": handoff_id,
        "目标轮次": target_label,
        "接档时间": created_at,
        "来源": source_kind,
        "说明": handoff["说明"],
        "原轮次开始时间": source_round.get("开始时间", ""),
        "原轮次控制时间": (source_effective or {}).get("确认时间", ""),
    }
    entry.setdefault("接档记录", []).append(handoff)
    entry.setdefault("轮次", []).append(target_round)
    entry["当前轮次"] = target_label
    sync_derived(entry)
    return target_round, f"已从 {round_label(source_round)} 接档开启 {target_label}"


def find_work_order(entry: dict[str, Any], work_id: Any) -> dict[str, Any] | None:
    wanted = str(work_id or "").strip()
    if not wanted:
        return None
    return next(
        (item for item in entry.get("现场作业", []) if str(item.get("作业编号")) == wanted),
        None,
    )


def work_order_round(work: dict[str, Any]) -> str | None:
    return normalize_round(work.get("轮次"))


def assignment_round(work: dict[str, Any], assignment: dict[str, Any]) -> str | None:
    """指派自身的轮次优先；作业单可能同时承载多轮的未执行区段。"""
    return normalize_round(assignment.get("轮次")) or normalize_round(work.get("轮次"))


def segment_round(entry: dict[str, Any], segment: str) -> str | None:
    for work in entry.get("现场作业", []):
        detail = (work.get("区段明细") or {}).get(segment)
        if detail and detail.get("轮次"):
            return normalize_round(detail["轮次"])
        for assignment in work.get("指派", []):
            if assignment.get("区段") == segment and assignment.get("状态", "有效") == "有效":
                return assignment_round(work, assignment)
    for record in entry.get("用药台账", []):
        if record.get("区段") == segment and record.get("生效", True):
            return normalize_round(record.get("轮次"))
    return None


def valid_assignments(work: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item for item in work.get("指派", [])
        if item.get("状态", "有效") == "有效"
    ]


def segment_usage(entry: dict[str, Any], segment: str) -> dict[str, Any]:
    """返回某区段的真实占用情况：已用药、有效指派、待作业。"""
    used = []
    assigned = []
    for work in entry.get("现场作业", []):
        for record in work.get("用药记录", []):
            if record.get("区段") == segment and record.get("生效", True):
                used.append({"作业": work, "用药": record,
                             "轮次": normalize_round(record.get("轮次")) or work_order_round(work)})
        for item in valid_assignments(work):
            if item.get("区段") == segment:
                assigned.append({"作业": work, "指派": item,
                                 "轮次": assignment_round(work, item)})
    # 已经记进用药台账的区段同样是既成用药，不能从原轮账上移走。
    for record in entry.get("用药台账", []):
        if record.get("区段") == segment and record.get("生效", True):
            work = find_work_order(entry, record.get("作业编号"))
            used.append({"作业": work, "用药": record,
                         "轮次": normalize_round(record.get("轮次")) or (work_order_round(work) if work else None)})
    return {"used": used, "assigned": assigned}
