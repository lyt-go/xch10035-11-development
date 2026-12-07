"""病虫害防治领域服务：一轮一个正式控制结果，复发接档只追加下一轮。"""
from __future__ import annotations

import copy
from typing import Any

from app.services.base import BaseModuleService
from app.services.pest_rounds import (
    OPEN_STATUSES,
    append_receipt_history,
    current_round,
    effective_control,
    ensure_rounds,
    find_round,
    find_work_order,
    new_credential,
    next_round_label,
    normalize_round,
    now_iso,
    open_next_round,
    round_label,
    segment_usage,
    sync_derived,
    work_order_round,
)
from app.store import store


class PestControlService(BaseModuleService):
    MODULE = "pest_control"
    ENTITY = "防治记录"
    OPERATION_TERM = "开始防治"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "防治编号", "古树编号", "害虫种类", "危害程度", "防治方法", "用药记录",
        "防治人", "防治日期", "当前轮次", "可办轮次", "控制凭据", "轮次摘要",
        "当前轮用药",
    ]
    REQUIRED_FIELDS = ["防治编号", "古树编号", "害虫种类"]
    STATUS_ORDER = ["已发现", "防治中", "已控制", "反复发生"]
    ACTION_RULES = {"开始防治": "防治中", "确认控制": "已控制", "标记反复": "反复发生"}
    NEGATIVE_ACTIONS = []

    ACTION_ALIASES = {
        "开始防治": "开始防治",
        "确认控制": "确认控制",
        "控制确认": "确认控制",
        "标记反复": "标记反复",
        "标记复发": "标记反复",
        "复发接档": "复发接档",
        "接档": "复发接档",
        "新增接档": "复发接档",
        "开启下一轮": "复发接档",
        "登记用药": "登记用药",
        "用药回执": "登记用药",
        "提交用药": "登记用药",
        "用药反馈": "登记用药",
        "签出作业": "签出作业",
        "申请签出": "签出作业",
        "指派用药": "签出作业",
        "执行作业": "执行作业",
        "用药完成": "执行作业",
        "作业完成": "执行作业",
        "撤销指派": "撤销指派",
        "作废指派": "撤销指派",
        "关闭受控区段": "关闭受控区段",
        "关闭受控范围": "关闭受控区段",
    }

    # ------------------------------------------------------------------ 读取

    def list_entries(self, **kwargs):
        items, total = super().list_entries(**kwargs)
        for item in items:
            ensure_rounds(item, item.get("id"))
        return items, total

    def get_entry(self, entry_id: int):
        entry = store.find(self.MODULE, entry_id)
        if entry is not None:
            ensure_rounds(entry, entry_id)
        return entry

    # ------------------------------------------------------------------ 登记

    def _create_entry(self, values: dict[str, Any]):
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        entry["当前轮次"] = normalize_round(values.get("当前轮次")) or "P1"
        for key in ("轮次", "接档记录", "现场作业", "用药台账", "风险处置证明"):
            if isinstance(values.get(key), list):
                entry[key] = copy.deepcopy(values[key])
        ensure_rounds(entry, entry.get("id"))
        return entry, missing

    # ------------------------------------------------------------------ 动作

    def _run_action(self, entry_id: int, action: str, context: dict[str, Any] | None = None):
        context = context or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        ensure_rounds(entry, entry_id)
        resolved = self.ACTION_ALIASES.get(action, action)
        handler = {
            "开始防治": self._start_round,
            "确认控制": self._confirm_control,
            "标记反复": self._mark_recurrence,
            "复发接档": self._handoff_round,
            "登记用药": self._record_medication,
            "签出作业": self._sign_out_work,
            "执行作业": self._execute_work,
            "撤销指派": self._revoke_assignment,
            "关闭受控区段": self._close_controlled_segment,
        }.get(resolved)
        if handler is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        return handler(entry, context, entry_id)

    # 开始防治 ---------------------------------------------------------

    def _start_round(self, entry, context, entry_id):
        round_obj = self._resolve_round(entry, context, fallback="open")
        if round_obj is None:
            return None, self._round_error(entry, context, "开始防治")
        if round_obj.get("状态") == "已控制":
            return None, f"{round_label(round_obj)} 已确认控制，不能重新开始；复发应使用复发接档开启下一轮"
        round_obj["状态"] = "防治中"
        round_obj["开始时间"] = round_obj.get("开始时间") or context.get("开始时间") or now_iso()
        if context.get("防治方法"):
            round_obj["防治方法"] = context["防治方法"]
        if context.get("防治人"):
            round_obj["防治人"] = context["防治人"]
        sync_derived(entry)
        return entry, f"{round_label(round_obj)} 已开始防治"

    # 确认控制 ---------------------------------------------------------

    def _confirm_control(self, entry, context, entry_id):
        context = dict(context)
        # 现场回执可以只带回执编号或现场作业编号：先据此回到它所属的轮次，
        # 避免多轮并存时把 P7 的回执误写成 P8。
        if not (
            context.get("轮次") or context.get("round")
            or context.get("原轮次") or context.get("source_round")
            or context.get("回执编号") or context.get("receipt_id")
        ):
            work = find_work_order(entry, context.get("作业编号") or context.get("work_id"))
            linked = work_order_round(work) if work is not None else None
            if linked:
                context["轮次"] = linked
        round_obj = self._resolve_round(entry, context, fallback="uncontrolled")
        if round_obj is None:
            return None, self._round_error(entry, context, "确认控制")
        label = round_label(round_obj)
        existing = effective_control(round_obj)
        receipt_time = (
            context.get("收到时间")
            or context.get("received_at")
            or context.get("回执时间")
            or now_iso()
        )
        confirm_time = (
            context.get("确认时间")
            or context.get("confirmed_at")
            or context.get("提交时间")
            or receipt_time
        )
        credential = context.get("凭据编号") or context.get("credential")
        receipt = {
            "回执编号": credential or new_credential(
                "RCPT", entry_id, label, len(round_obj.get("回执历史", []))
            ),
            "轮次": label,
            "收到时间": receipt_time,
            "确认时间": confirm_time,
            "结果": context.get("结果") or "已控制",
            "来源": context.get("来源") or context.get("receipt_source") or "现场控制回执",
            "说明": context.get("说明") or context.get("remark") or "",
        }
        # 迟到的现场用药结论只能计入解析出的轮次，不能算到别的轮次。
        work_id = context.get("作业编号") or context.get("work_id")
        work = find_work_order(entry, work_id)
        if work is not None:
            linked = work_order_round(work)
            if linked and linked != label:
                return None, (
                    f"作业 {work.get('作业编号')} 属于 {linked}，"
                    f"不能作为 {label} 的用药反馈"
                )
        self._attach_receipt_medication(entry, round_obj, context, receipt_time, receipt["来源"])

        if existing is not None:
            append_receipt_history(round_obj, {**receipt, "生效": False, "状态": "迟到", "处理": "重复回执，保留回看"})
            sync_derived(entry)
            return entry, (
                f"{label} 已有正式控制结果（{existing.get('凭据编号')}），"
                f"迟到的控制回执仅登记为回看记录，未改写 {entry.get('当前轮次')} 的控制状态"
            )

        round_obj["控制结果"] = {
            "结果": "已控制",
            "确认时间": confirm_time,
            "收到时间": receipt_time,
            "凭据编号": credential or new_credential("CTRL", entry_id, label, 0),
            "来源": receipt["来源"],
            "生效": True,
            "说明": receipt["说明"],
        }
        round_obj["状态"] = "已控制"
        append_receipt_history(round_obj, {**receipt, "生效": True, "状态": "生效"})
        if not round_obj.get("开始时间"):
            round_obj["开始时间"] = confirm_time
        if context.get("防治方法"):
            round_obj["防治方法"] = context["防治方法"]
        sync_derived(entry)
        message = f"{label} 已确认控制，控制凭据 {round_obj['控制结果']['凭据编号']}"
        if normalize_round(entry.get("当前轮次")) != label:
            current = current_round(entry)
            message += f"；{entry.get('当前轮次')} 仍为 {current.get('状态') if current else '—'}"
        return entry, message

    def _attach_receipt_medication(self, entry, round_obj, context, receipt_time, source):
        medication = context.get("用药") or context.get("用药记录")
        if not medication:
            return
        items = medication if isinstance(medication, list) else [medication]
        for item in items:
            if isinstance(item, dict):
                record = copy.deepcopy(item)
            else:
                record = {"用药": str(item)}
            record.setdefault("记录编号", new_credential(
                "MED", entry.get("id"), round_label(round_obj), len(round_obj.get("用药记录", []))
            ))
            record.setdefault("时间", context.get("用药时间") or receipt_time)
            record.setdefault("区段", context.get("区段") or "回执所述范围")
            record.setdefault("作业编号", context.get("作业编号") or context.get("work_id"))
            record.setdefault("轮次", round_label(round_obj))
            record.setdefault("来源", source)
            record.setdefault("生效", True)
            round_obj.setdefault("用药记录", []).append(record)
            entry.setdefault("用药台账", []).append({
                **copy.deepcopy(record),
                "轮次": round_label(round_obj),
                "防治编号": entry.get("防治编号"),
                "作业编号": record.get("作业编号"),
                "记入时间": now_iso(),
            })

    # 标记反复 ---------------------------------------------------------

    def _mark_recurrence(self, entry, context, entry_id):
        round_obj = self._resolve_round(entry, context, fallback="latest_controlled_or_open")
        if round_obj is None:
            return None, self._round_error(entry, context, "标记反复")
        label = round_label(round_obj)
        effective = effective_control(round_obj)
        round_obj["状态"] = "反复发生"
        round_obj["复发报告"] = {
            "报告时间": context.get("报告时间") or context.get("收到时间") or now_iso(),
            "说明": context.get("说明") or context.get("remark") or "巡护员报告虫情复发",
            "来源": context.get("来源") or "巡护员",
        }
        sync_derived(entry)
        basis = effective.get("凭据编号") if effective else "尚无正式控制凭据"
        return entry, f"{label} 已标记反复发生（原控制凭据：{basis}），可另行办理复发接档"

    # 复发接档 ---------------------------------------------------------

    def _handoff_round(self, entry, context, entry_id):
        source = self._resolve_round(entry, context, fallback="latest_controlled_or_open")
        if source is None:
            return None, self._round_error(entry, context, "复发接档")
        if source.get("状态") not in OPEN_STATUSES and effective_control(source) is None:
            return None, f"{round_label(source)} 既未确认控制也未标记反复，不能开启下一轮"
        target_label = normalize_round(
            context.get("目标轮次") or context.get("target_round") or context.get("下一轮")
        ) or next_round_label(entry)
        existing = find_round(entry, target_label)

        if existing is not None:
            # 巡护员可能已经手工选出下一轮；只补接档引用，不覆盖它的时间。
            already = [
                item for item in entry.get("接档记录", [])
                if normalize_round(item.get("目标轮次")) == target_label
                and normalize_round(item.get("原轮次")) == round_label(source)
            ]
            source_effective = effective_control(source)
            if not already:
                handoff = {
                    "接档编号": new_credential(
                        "HAND", entry_id, round_label(source), len(entry.get("接档记录", []))
                    ),
                    "防治编号": entry.get("防治编号"),
                    "原轮次": round_label(source),
                    "目标轮次": target_label,
                    "接档时间": now_iso(),
                    "来源": context.get("来源") or context.get("source") or "复发报告",
                    "说明": context.get("说明") or "复发报告确认虫情反复，接档到已选中的下一轮",
                    "原轮次开始时间": source.get("开始时间", ""),
                    "原轮次控制时间": (source_effective or {}).get("确认时间", ""),
                    "原轮次控制结果": copy.deepcopy(source_effective) if source_effective else None,
                    "原轮次用药记录": copy.deepcopy(source.get("用药记录", [])),
                }
                entry.setdefault("接档记录", []).append(handoff)
                existing["来源接档"] = {
                    "接档编号": handoff["接档编号"],
                    "原轮次": round_label(source),
                    "接档时间": handoff["接档时间"],
                    "来源": handoff["来源"],
                    "说明": handoff["说明"],
                }
                source["复发接档"] = {
                    "接档编号": handoff["接档编号"],
                    "目标轮次": target_label,
                    "接档时间": handoff["接档时间"],
                    "来源": handoff["来源"],
                    "说明": handoff["说明"],
                    "原轮次开始时间": source.get("开始时间", ""),
                    "原轮次控制时间": handoff["原轮次控制时间"],
                }
            entry["当前轮次"] = target_label
            sync_derived(entry)
            return entry, f"{target_label} 已存在，复发接档已对齐 {round_label(source)} → {target_label}，未改写时间"

        created, message = open_next_round(
            entry,
            entry_id=entry_id,
            source_round=source,
            target_label=target_label,
            operator=context.get("防治人"),
            method=context.get("防治方法"),
            note=context.get("说明") or context.get("remark"),
            start_time=context.get("开始时间") or context.get("报告时间"),
            source_kind=context.get("来源") or context.get("source") or "复发报告",
        )
        if created is None:
            return None, message
        sync_derived(entry)
        return entry, message

    # 登记用药 ---------------------------------------------------------

    def _record_medication(self, entry, context, entry_id):
        context = dict(context)
        if not (
            context.get("轮次") or context.get("round")
            or context.get("原轮次") or context.get("source_round")
        ):
            work = find_work_order(entry, context.get("作业编号") or context.get("work_id"))
            linked = work_order_round(work) if work is not None else None
            if linked:
                context["轮次"] = linked
        round_obj = self._resolve_round(entry, context, fallback="open_or_latest")
        if round_obj is None:
            return None, self._round_error(entry, context, "登记用药")
        work = find_work_order(entry, context.get("作业编号") or context.get("work_id"))
        if work is not None:
            linked = work_order_round(work)
            if linked and linked != round_label(round_obj):
                return None, (
                    f"作业 {work.get('作业编号')} 属于 {linked}，"
                    f"不能把现场结论记到 {round_label(round_obj)} 的用药反馈"
                )
        medication = context.get("用药") or context.get("用药记录")
        if not medication:
            return None, "缺少用药内容，无法登记用药反馈"
        segment = context.get("区段") or (work or {}).get("区段") or "未注明区段"
        record = {
            "记录编号": context.get("记录编号") or new_credential(
                "MED", entry_id, round_label(round_obj), len(round_obj.get("用药记录", []))
            ),
            "用药": medication,
            "区段": segment,
            "时间": context.get("用药时间") or context.get("时间") or now_iso(),
            "来源": context.get("来源") or "现场用药回执",
            "作业编号": (work or {}).get("作业编号"),
            "轮次": round_label(round_obj),
            "生效": True,
        }
        late = bool(effective_control(round_obj))
        if late:
            record["迟到"] = True
            record["来源"] = context.get("来源") or "迟到的现场回执"
        round_obj.setdefault("用药记录", []).append(record)
        if work is not None:
            work.setdefault("用药记录", []).append(copy.deepcopy(record))
            segments = work.setdefault("区段明细", {})
            if isinstance(segments, dict) and segment in segments:
                segments[segment]["状态"] = "已用药"
        entry.setdefault("用药台账", []).append({
            **copy.deepcopy(record),
            "轮次": round_label(round_obj),
            "防治编号": entry.get("防治编号"),
            "记入时间": now_iso(),
        })
        sync_derived(entry)
        prefix = "迟到回执已归入原轮" if late else "用药反馈已登记"
        return entry, f"{prefix} {round_label(round_obj)}：{segment}"

    # 签出作业 ---------------------------------------------------------

    def _sign_out_work(self, entry, context, entry_id):
        # 签出默认针对正在办理的复发轮；显式给了轮次（包括原作业的旧轮）
        # 时按该轮核对，但已受控轮不会接受新的用药指派。
        round_obj = self._resolve_round(entry, context, fallback="current")
        if round_obj is None:
            return None, self._round_error(entry, context, "签出作业")
        label = round_label(round_obj)
        if round_obj.get("状态") == "已控制":
            return None, f"{label} 已受控，不能再签出用药作业；请针对复发轮次办理"
        segments = context.get("区段") or context.get("segments") or context.get("区段明细")
        if isinstance(segments, str):
            segments = [segments]
        if not isinstance(segments, list) or not segments:
            return None, "请指明要签出的现场区段"
        work = find_work_order(entry, context.get("作业编号") or context.get("work_id"))
        if work is None:
            work = {
                "作业编号": context.get("作业编号") or new_credential(
                    "WORK", entry_id, label, len(entry.get("现场作业", []))
                ),
                "防治编号": entry.get("防治编号"),
                "轮次": label,
                "区段": "、".join(str(item) for item in segments),
                "状态": "待作业",
                "批准状态": context.get("批准状态") or "已批准",
                "批准依据": context.get("依据") or context.get("控制依据") or "",
                "指派": [],
                "用药记录": [],
                "区段明细": {},
                "创建时间": now_iso(),
            }
            entry.setdefault("现场作业", []).append(work)
        else:
            work["轮次"] = label
            work.setdefault("区段明细", {})

        transfer = bool(context.get("转接") or context.get("接管原作业") or context.get("allow_transfer"))
        basis = context.get("依据") or context.get("控制依据")
        if not basis:
            proof = effective_control(round_obj)
            if proof:
                basis = proof.get("凭据编号")
            else:
                handoff = round_obj.get("来源接档") or {}
                basis = handoff.get("接档编号") or ""
        accepted: list[str] = []
        rejected: list[dict[str, Any]] = []
        for raw_segment in segments:
            segment = str(raw_segment).strip()
            if not segment:
                continue
            detail = work["区段明细"].setdefault(
                segment,
                {"区段": segment, "状态": "待作业", "来源": "签出申请"},
            )
            usage = segment_usage(entry, segment)
            if usage["used"]:
                used_round = usage["used"][0].get("轮次") or "原轮"
                rejected.append({
                    "区段": segment,
                    "原因": f"该区段已在 {used_round} 完成用药，已用药不能移出原轮",
                    "真实可执行": False,
                })
                continue
            foreign = [
                item for item in usage["assigned"]
                if (item.get("轮次") or round_label(item["作业"])) != label
            ]
            same_round = [
                item for item in usage["assigned"]
                if (item.get("轮次") or round_label(item["作业"])) == label
            ]
            if same_round:
                rejected.append({
                    "区段": segment,
                    "原因": "同一待作业区段已有本轮的生效用药指派",
                    "真实可执行": False,
                })
                continue
            can_transfer = any(
                (item["作业"].get("批准状态") in {"已批准", "已签出"})
                or (item["作业"].get("状态") in {"待作业", "作业中", "未执行"}
                    and (item["作业"].get("区段明细") or {}).get(segment, {}).get("状态") == "待作业")
                for item in foreign
            )
            if foreign and not (transfer or can_transfer):
                rejected.append({
                    "区段": segment,
                    "原因": "同一待作业区段已有其他轮次的有效用药指派",
                    "真实可执行": False,
                })
                continue
            for item in foreign:
                # 只撤销未执行的旧指派，旧轮已经记下的用药不动。
                source_label = item.get("轮次") or round_label(item["作业"])
                for assignment in item["作业"].get("指派", []):
                    if assignment.get("区段") == segment and assignment.get("状态", "有效") == "有效":
                        assignment["状态"] = "已撤销"
                        assignment["撤销原因"] = f"接档转至 {label}"
                        assignment["撤销时间"] = now_iso()
                item["作业"].setdefault("转移历史", []).append({
                    "原轮次": source_label,
                    "目标轮次": label,
                    "区段": segment,
                    "时间": now_iso(),
                    "说明": "接档接续未执行区段，旧轮已用药保留",
                })
                item["作业"]["批准状态"] = "已签出"
            assignment = {
                "指派编号": new_credential("ASSIGN", entry_id, label, len(work.get("指派", []))),
                "轮次": label,
                "区段": segment,
                "作业编号": work.get("作业编号"),
                "状态": "有效",
                "签出时间": now_iso(),
                "依据": basis,
                "来源": context.get("来源") or "风险处置签出",
            }
            work["指派"].append(assignment)
            detail["状态"] = "已签出"
            detail["轮次"] = label
            detail["指派编号"] = assignment["指派编号"]
            detail["依据"] = basis
            accepted.append(segment)
        if work.get("区段明细") and not any(
            item.get("状态") == "待作业" for item in work["区段明细"].values()
        ):
            work["状态"] = "待作业" if accepted else work.get("状态")
        if work.get("区段明细") and not any(
            item.get("状态") == "待作业" for item in work["区段明细"].values()
        ):
            work["状态"] = "待作业" if accepted else work.get("状态")
        sync_derived(entry)
        if not accepted:
            reason = "；".join(f"{item['区段']}:{item['原因']}" for item in rejected) or "没有可执行区段"
            return None, f"{label} 未签出任何有效指派：{reason}"
        message = f"{label} 已签出 {('、'.join(accepted))}"
        if rejected:
            message += "；不可执行：" + "；".join(
                f"{item['区段']}（{item['原因']}）" for item in rejected
            )
        return entry, message

    # 执行作业 ---------------------------------------------------------

    def _execute_work(self, entry, context, entry_id):
        work = find_work_order(entry, context.get("作业编号") or context.get("work_id"))
        if work is None:
            return None, "未找到现场作业"
        label = normalize_round(context.get("轮次")) or work_order_round(work)
        round_obj = find_round(entry, label) if label else None
        if round_obj is None:
            return None, "现场作业没有归属轮次，无法记入用药"
        segments = context.get("区段") or context.get("segments")
        if isinstance(segments, str):
            segments = [segments]
        if not segments:
            segments = [
                item["区段"] for item in work.get("指派", [])
                if item.get("状态", "有效") == "有效"
                and (item.get("轮次") or label) == label
            ]
        for segment in segments:
            assignment = next(
                (item for item in work.get("指派", [])
                 if item.get("区段") == segment
                 and item.get("状态", "有效") == "有效"
                 and (item.get("轮次") or label) == label),
                None,
            )
            if assignment is None:
                return None, f"{segment} 在 {label} 没有有效用药指派，不能执行"
            medication = context.get("用药") or work.get("用药") or "按批准用药"
            record = {
                "记录编号": new_credential("MED", entry_id, label, len(round_obj.get("用药记录", []))),
                "用药": medication,
                "区段": segment,
                "时间": context.get("用药时间") or now_iso(),
                "来源": "现场作业执行回执",
                "作业编号": work.get("作业编号"),
                "轮次": label,
                "生效": True,
            }
            round_obj.setdefault("用药记录", []).append(record)
            work.setdefault("用药记录", []).append(copy.deepcopy(record))
            assignment["状态"] = "已执行"
            assignment["执行时间"] = record["时间"]
            detail = work.setdefault("区段明细", {}).setdefault(segment, {"区段": segment})
            detail.setdefault("轮次", normalize_round(assignment.get("轮次")) or work_order_round(work) or label)
            detail["状态"] = "已用药"
            entry.setdefault("用药台账", []).append({
                **copy.deepcopy(record),
                "轮次": label,
                "防治编号": entry.get("防治编号"),
                "记入时间": now_iso(),
            })
        remaining = [
            item for item in work.get("指派", [])
            if item.get("状态", "有效") == "有效"
        ]
        if not remaining:
            work["状态"] = "已用药"
        sync_derived(entry)
        return entry, f"{label} 现场作业已执行并记入本轮用药：{'、'.join(map(str, segments))}"

    # 撤销指派 ---------------------------------------------------------

    def _revoke_assignment(self, entry, context, entry_id):
        work = find_work_order(entry, context.get("作业编号") or context.get("work_id"))
        if work is None:
            return None, "未找到现场作业"
        assignment_id = str(context.get("指派编号") or context.get("assignment_id") or "")
        segment = context.get("区段")
        changed = []
        for item in work.get("指派", []):
            if item.get("状态", "有效") != "有效":
                continue
            if assignment_id and item.get("指派编号") != assignment_id:
                continue
            if segment and item.get("区段") != segment:
                continue
            item["状态"] = "已撤销"
            item["撤销原因"] = context.get("说明") or "风险员撤销未执行指派"
            item["撤销时间"] = now_iso()
            changed.append(item.get("区段"))
        if not changed:
            return None, "没有匹配的有效指派"
        sync_derived(entry)
        return entry, f"已撤销指派：{'、'.join(str(item) for item in changed)}；原轮已用药未变动"

    # 关闭受控区段 -----------------------------------------------------

    def _close_controlled_segment(self, entry, context, entry_id):
        work = find_work_order(entry, context.get("作业编号") or context.get("work_id"))
        if work is None:
            return None, "未找到现场作业"
        label = normalize_round(context.get("轮次")) or work_order_round(work)
        round_obj = find_round(entry, label) if label else None
        if round_obj is None or effective_control(round_obj) is None:
            return None, "该区段所属轮次没有生效控制凭据，不能按已受控范围关闭"
        segment = context.get("区段")
        if not segment:
            return None, "请指明要关闭的受控区段"
        closed = []
        for assignment in work.get("指派", []):
            if assignment.get("区段") == segment and assignment.get("状态", "有效") == "有效":
                assignment["状态"] = "已关闭"
                assignment["关闭时间"] = now_iso()
                assignment["关闭依据"] = round_obj["控制结果"]["凭据编号"]
                closed.append(segment)
        detail = work.setdefault("区段明细", {}).setdefault(segment, {"区段": segment})
        detail["状态"] = "已关闭"
        detail["关闭依据"] = round_obj["控制结果"]["凭据编号"]
        if not closed and detail.get("状态") == "已用药":
            detail["状态"] = "已关闭"
            closed.append(segment)
        if not closed:
            return None, f"{segment} 没有可关闭的有效指派"
        work["状态"] = "已关闭" if not any(
            item.get("状态", "有效") == "有效" for item in work.get("指派", [])
        ) else work.get("状态")
        sync_derived(entry)
        return entry, f"{label} 受控区段 {segment} 已关闭，依据 {round_obj['控制结果']['凭据编号']}"

    # ------------------------------------------------------------------ 解析

    def _resolve_round(self, entry, context, fallback):
        # 显式轮次永远优先：多轮并存时，迟到回执必须带着它所属的轮次。
        explicit = context.get("轮次") or context.get("round") or context.get("原轮次") or context.get("source_round")
        if explicit:
            return find_round(entry, explicit)
        receipt_id = context.get("回执编号") or context.get("receipt_id")
        if receipt_id:
            for round_obj in entry.get("轮次", []):
                if any(
                    str(item.get("回执编号")) == str(receipt_id)
                    for item in round_obj.get("回执历史", [])
                ):
                    return round_obj
        rounds = entry.get("轮次", [])
        if not rounds:
            return None
        if fallback == "current":
            # 只有“签出作业”这类明确以正在办理轮为对象的动作可以默认当前轮。
            return current_round(entry)
        # 其余动作在多轮并存时不猜轮次：P7 的迟到回执不能写成 P8。
        if len(rounds) > 1:
            return None
        current = current_round(entry)
        if fallback == "open" and current and current.get("状态") in OPEN_STATUSES:
            return current
        if fallback == "uncontrolled" and current and effective_control(current) is None:
            return current
        if fallback == "latest_controlled_or_open":
            controlled = [item for item in rounds if effective_control(item) is not None]
            return controlled[-1] if controlled else current
        if fallback == "open_or_latest":
            return current
        return current

    @staticmethod
    def _round_error(entry, context, action):
        rounds = [
            f"{round_label(item)}（{item.get('状态', '')}）" for item in entry.get("轮次", [])
        ]
        target = context.get("轮次") or context.get("round")
        if target:
            return f"不存在轮次 {target}；当前轮次：{'、'.join(rounds)}"
        if len(rounds) > 1:
            return f"记录存在多轮防治（{'、'.join(rounds)}），办理{action}时必须指明轮次"
        return f"记录没有可用轮次，无法办理{action}"
