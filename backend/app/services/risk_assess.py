"""风险评估领域服务：处置前先核对复发接档，控制依据回写到对应防治轮次。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.pest_rounds import (
    current_round,
    effective_control,
    ensure_rounds,
    find_round,
    find_work_order,
    normalize_round,
    now_iso,
    round_label,
    segment_usage,
    sync_derived,
    valid_assignments,
)
from app.store import store


class RiskAssessService(BaseModuleService):
    MODULE = "risk_assess"
    ENTITY = "评估记录"
    OPERATION_TERM = "确认可控"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "评估编号", "古树编号", "倒伏风险", "折枝风险", "雷击风险", "风灾风险",
        "评估人", "评估日期", "关联防治", "处置轮次", "控制依据", "受控区段",
    ]
    REQUIRED_FIELDS = ["评估编号", "古树编号", "倒伏风险"]
    STATUS_ORDER = ["已评估", "风险可控", "风险较高", "已处置"]
    ACTION_RULES = {"确认可控": "风险可控", "标记风险": "风险较高", "处置完成": "已处置"}
    NEGATIVE_ACTIONS = []

    ACTION_ALIASES = {
        "确认可控": "确认可控",
        "标记风险": "标记风险",
        "处置完成": "处置完成",
        "处置": "处置完成",
        "完成处置": "处置完成",
    }

    # ------------------------------------------------------------------ 读取

    def _pest_rows(self) -> list[dict[str, Any]]:
        rows = store.rows("pest_control")
        for row in rows:
            ensure_rounds(row, row.get("id"))
        return rows

    def list_entries(self, **kwargs):
        return super().list_entries(**kwargs)

    # ------------------------------------------------------------------ 动作

    def run_action(
        self,
        entry_id: int,
        action: str,
        context: dict[str, Any] | None = None,
    ):
        """风险处置会回写防治轮次，两个模块必须在同一事务内提交。"""
        with store.edit_many(self.MODULE, "pest_control"):
            result = self._run_action(entry_id, action, context or {})
        if result[0] is not None:
            target = self.ACTION_RULES.get(action)
            if target:
                from app.services.cross_module import orchestrator
                orchestrator.on_status_change(self.MODULE, result[0], target)
        return result

    def _run_action(self, entry_id: int, action: str, context: dict[str, Any] | None = None):
        context = context or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        resolved = self.ACTION_ALIASES.get(action, action)
        handler = {
            "确认可控": self._confirm_controlled,
            "标记风险": self._mark_risk,
            "处置完成": self._complete_disposal,
        }.get(resolved)
        if handler is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        return handler(entry, context, entry_id)

    def _confirm_controlled(self, entry, context, entry_id):
        target = self._resolve_pest(entry, context)
        if isinstance(target, str):
            return None, target
        if target is None:
            entry["status"] = "风险可控"
            entry["pending"] = False
            entry["abnormal"] = False
            return entry, "评估记录已确认可控（未关联具体防治轮次）"
        pest, round_obj, label = target
        control = effective_control(round_obj)
        if control is None:
            return None, (
                f"{pest.get('防治编号')} {label} 尚无生效控制凭据，"
                f"不能按已受控范围确认可控"
            )
        controlled_range = self._controlled_range(pest, round_obj, context)
        pending_work = self._unfinished_work(pest, round_obj)
        proof = {
            "证明编号": context.get("证明编号") or f"RISKPROOF-{entry_id}-{label}",
            "评估编号": entry.get("评估编号"),
            "防治编号": pest.get("防治编号"),
            "轮次": label,
            "控制凭据": control.get("凭据编号"),
            "受控区段": controlled_range,
            "未执行区段": [item["区段"] for item in pending_work],
            "记录时间": now_iso(),
            "评估人": entry.get("评估人"),
            "说明": context.get("说明") or context.get("remark") or "",
        }
        entry["status"] = "风险可控"
        entry["pending"] = False
        entry["abnormal"] = False
        entry["处置轮次"] = label
        entry["控制依据"] = control.get("凭据编号")
        entry["受控区段"] = controlled_range
        entry["未执行区段"] = proof["未执行区段"]
        entry["关联防治"] = pest.get("防治编号")
        entry.setdefault("风险处置证明", []).append(proof)
        # 现场作业里属于该轮且已用药的区段才算关闭范围。
        for work in pest.get("现场作业", []):
            for segment, detail in work.get("区段明细", {}).items():
                detail_round = normalize_round(detail.get("轮次")) or work.get("轮次")
                if detail_round != label:
                    continue
                if segment in controlled_range and detail.get("状态") == "已用药":
                    detail["状态"] = "已关闭"
                    detail["关闭依据"] = control.get("凭据编号")
            for assignment in work.get("指派", []):
                assignment_round = normalize_round(assignment.get("轮次")) or work.get("轮次")
                if (
                    assignment_round == label
                    and assignment.get("区段") in controlled_range
                    and assignment.get("状态") == "有效"
                ):
                    assignment["状态"] = "已关闭"
                    assignment["关闭时间"] = now_iso()
                    assignment["关闭依据"] = control.get("凭据编号")
        round_obj.setdefault("风险处置证明", []).append({**proof})
        round_obj["风险处置证明"] = list({
            item.get("证明编号") or item.get("记录时间"): item
            for item in round_obj["风险处置证明"]
        }.values())
        sync_derived(pest)
        # 双模块同事务回写：证明、控制依据分别落到风险单和对应防治轮。
        message = (
            f"已按 {pest.get('防治编号')} {label} 的控制凭据 {control.get('凭据编号')} "
            f"确认受控范围：{'、'.join(controlled_range) or '无已执行区段'}"
        )
        if proof["未执行区段"]:
            message += f"；未执行区段（{'、'.join(proof['未执行区段'])}）不在本次受控范围"
        return entry, message

    def _mark_risk(self, entry, context, entry_id):
        entry["status"] = "风险较高"
        entry["pending"] = True
        entry["abnormal"] = True
        return entry, "评估记录已标记风险较高"

    def _complete_disposal(self, entry, context, entry_id):
        target = self._resolve_pest(entry, context)
        if isinstance(target, str):
            return None, target
        if target is None:
            entry["status"] = "已处置"
            entry["pending"] = False
            return entry, "评估记录已完成处置（未关联具体防治轮次）"
        pest, round_obj, label = target
        control = effective_control(round_obj)
        if control is None:
            return None, f"{pest.get('防治编号')} {label} 缺少生效控制凭据，不能完成处置回写"
        used_segments = self._controlled_range(pest, round_obj, context)
        pending_work = self._unfinished_work(pest, round_obj)
        if pending_work:
            return None, (
                f"{label} 仍有未执行的用药作业（{'、'.join(item['区段'] for item in pending_work)}），"
                f"不能把整张评估单直接处置完成"
            )
        proof = {
            "证明编号": context.get("证明编号") or f"RISKPROOF-{entry_id}-{label}-DONE",
            "评估编号": entry.get("评估编号"),
            "防治编号": pest.get("防治编号"),
            "轮次": label,
            "控制凭据": control.get("凭据编号"),
            "受控区段": used_segments,
            "记录时间": now_iso(),
            "评估人": entry.get("评估人"),
            "说明": context.get("说明") or "风险处置完成",
        }
        entry["status"] = "已处置"
        entry["pending"] = False
        entry["处置轮次"] = label
        entry["控制依据"] = control.get("凭据编号")
        entry["受控区段"] = used_segments
        entry["关联防治"] = pest.get("防治编号")
        entry.setdefault("风险处置证明", []).append(proof)
        round_obj.setdefault("风险处置证明", []).append({**proof})
        # 同一个证明不能因为重试在防治轮上重复出现。
        round_obj["风险处置证明"] = list({
            item.get("证明编号") or item.get("记录时间"): item
            for item in round_obj["风险处置证明"]
        }.values())
        sync_derived(pest)
        return entry, f"处置完成已回写 {pest.get('防治编号')} {label}，依据 {control.get('凭据编号')}"

    # ------------------------------------------------------------------ 解析

    def _resolve_pest(self, entry, context):
        """定位正在处置的防治记录与轮次；返回 (pest, round) 或错误字符串。"""
        pest_code = context.get("防治编号") or context.get("pest_code")
        pest_id = context.get("防治记录ID") or context.get("pest_id") or context.get("source_entry_id")
        pest = None
        if pest_code:
            pest = next(
                (row for row in self._pest_rows() if row.get("防治编号") == pest_code),
                None,
            )
        elif pest_id:
            pest = store.find("pest_control", int(pest_id))
        else:
            # 从防治详情跳过来时由前端带上防治编号；缺省按同树最近一张
            # 存在复发接档的防治单推断正在处置的对象。
            candidates = [
                row for row in self._pest_rows()
                if row.get("古树编号") == entry.get("古树编号")
            ]
            candidates.sort(key=lambda row: int(row.get("id", 0)))
            for row in reversed(candidates):
                ensure_rounds(row, row.get("id"))
                if row.get("接档记录"):
                    pest = row
                    break
            if pest is None and candidates:
                pest = candidates[-1]
        if pest is None:
            return None
        ensure_rounds(pest, pest.get("id"))
        label = normalize_round(context.get("轮次") or context.get("round"))
        if label:
            round_obj = find_round(pest, label)
        else:
            # 风险员关闭的是“已经受控的范围”，默认取最近一轮有正式控制凭据的轮次；
            # 只有没有任何受控轮次时才退回当前轮。
            controlled_rounds = [
                item for item in pest.get("轮次", [])
                if effective_control(item) is not None
            ]
            round_obj = controlled_rounds[-1] if controlled_rounds else current_round(pest)
        if round_obj is None:
            return (
                f"{pest.get('防治编号')} 不存在轮次 {label}，"
                f"当前轮次 {pest.get('当前轮次')}"
            )
        return pest, round_obj, round_label(round_obj)

    def _controlled_range(self, pest, round_obj, context):
        explicit = context.get("受控区段") or context.get("区段")
        if explicit:
            return [explicit] if isinstance(explicit, str) else list(explicit)
        label = round_label(round_obj)
        used: list[str] = []
        for work in pest.get("现场作业", []):
            for record in work.get("用药记录", []):
                record_round = normalize_round(record.get("轮次")) or work.get("轮次")
                segment = record.get("区段")
                if record_round == label and segment and record.get("生效", True) and segment not in used:
                    used.append(segment)
            for segment, detail in work.get("区段明细", {}).items():
                detail_round = normalize_round(detail.get("轮次")) or work.get("轮次")
                if detail_round == label and detail.get("状态") in {"已用药", "已关闭"} and segment not in used:
                    used.append(segment)
        if not used:
            used = [
                record.get("区段") for record in round_obj.get("用药记录", [])
                if record.get("区段") and record.get("区段") not in used
            ]
        return used

    @staticmethod
    def _unfinished_work(pest, round_obj):
        label = round_label(round_obj)
        pending = []

        def valid_assignment_for(work, segment):
            return next(
                (
                    item for item in work.get("指派", [])
                    if item.get("区段") == segment and item.get("状态", "有效") == "有效"
                ),
                None,
            )

        for work in pest.get("现场作业", []):
            for assignment in work.get("指派", []):
                item_round = normalize_round(assignment.get("轮次")) or work.get("轮次")
                if assignment.get("状态", "有效") == "有效" and item_round == label:
                    pending.append({
                        "区段": assignment.get("区段"),
                        "轮次": label,
                        "作业编号": work.get("作业编号"),
                        "指派编号": assignment.get("指派编号"),
                    })
            # 已批准但还没有执行完的作业，其待作业区段同样不能算进受控范围关闭；
            # 这些区段可能由复发轮接续，仍属于未执行的现场作业。
            for segment, detail in work.get("区段明细", {}).items():
                if detail.get("状态") in {"待作业", "未执行"} and not valid_assignment_for(work, segment):
                    pending.append({
                        "区段": segment,
                        "轮次": normalize_round(detail.get("轮次")) or label,
                        "作业编号": work.get("作业编号"),
                        "待接续": True,
                    })
        return pending
