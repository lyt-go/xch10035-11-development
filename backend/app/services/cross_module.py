"""跨模块业务编排：检测跨模块关系、生成关联数据和同步状态。"""
from __future__ import annotations

from typing import Any

from app.store import store


class CrossModuleOrchestrator:
    """跨模块业务规则引擎，在动作执行后被调用。"""

    # 跨模块数据链路定义
    CROSS_LINKS = [
        {
            "name": "古树登记触发首次生长监测",
            "source_module": "tree_register",
            "target_module": "growth_monitor",
            "source_status": "已建档",
            "auto_create": {
                "监测编号": "GROW-AUTO-{source_id}",
                "新梢长度": "待首次监测",
                "叶色评级": "待首次监测",
                "花果数量": 0,
                "病虫害等级": "待首次监测",
                "监测人": "系统自动",
                "监测日期": "待排期",
            },
        },
        {
            "name": "生长监测衰退关联养护方案",
            "source_module": "growth_monitor",
            "target_module": "conserve_plan",
            "source_status": "生长衰退",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "关联养护需求",
        },
        {
            "name": "土壤检测养分不足关联施肥方案",
            "source_module": "soil_test",
            "target_module": "fertilizer_plan",
            "source_status": "养分不足",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "关联施肥需求",
        },
        {
            "name": "病虫害防治关联古树风险评估",
            "source_module": "pest_control",
            "target_module": "risk_assess",
            "source_status": "已发现",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "关联风险评估",
        },
        {
            "name": "空洞探测存在空洞关联支撑加固",
            "source_module": "cavity_detect",
            "target_module": "support_install",
            "source_status": "存在空洞",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "需要支撑加固",
        },
        {
            "name": "根系受损关联养护方案",
            "source_module": "root_protect",
            "target_module": "conserve_plan",
            "source_status": "根系受损",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "关联养护需求",
        },
        {
            "name": "树干测量停滞关联生长监测",
            "source_module": "trunk_measure",
            "target_module": "growth_monitor",
            "source_status": "增长停滞",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "关联生长监测复核",
        },
        {
            "name": "叶片分析缺素关联施肥方案",
            "source_module": "leaf_analysis",
            "target_module": "fertilizer_plan",
            "source_status": "缺素症状",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "需要施肥补充",
        },
        {
            "name": "灌溉记录干旱关联土壤检测",
            "source_module": "irrigation_log",
            "target_module": "soil_test",
            "source_status": "土壤干旱",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "需要土壤复查",
        },
        {
            "name": "风险评估较高关联应急救护",
            "source_module": "risk_assess",
            "target_module": "emergency_rescue",
            "source_status": "风险较高",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "需要应急救护方案",
        },
        {
            "name": "光照不足关联修剪记录",
            "source_module": "light_condition",
            "target_module": "pruning_record",
            "source_status": "光照不足",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "需要疏枝修剪",
        },
        {
            "name": "应急救护后关联养护方案",
            "source_module": "emergency_rescue",
            "target_module": "conserve_plan",
            "source_status": "已救护",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "需要制定恢复养护方案",
        },
    ]

    def get_cross_links_for_module(self, module: str) -> list[dict[str, Any]]:
        """返回某模块作为源或目标的跨模块链路。"""
        links = []
        for link in self.CROSS_LINKS:
            if link["source_module"] == module or link["target_module"] == module:
                links.append(link)
        return links

    def get_related_entries(self, module: str, tree_code: str) -> list[dict[str, Any]]:
        """根据古树编号查找其他模块中的相关记录。"""
        results: list[dict[str, Any]] = []
        for link in self.CROSS_LINKS:
            target_mod = None
            if link["source_module"] == module:
                target_mod = link["target_module"]
            elif link["target_module"] == module:
                target_mod = link["source_module"]
            if target_mod:
                for row in store.rows(target_mod):
                    row_tree_code = row.get("古树编号") or row.get("母树编号")
                    if row_tree_code == tree_code:
                        results.append({
                            "module": target_mod,
                            "link_name": link["name"],
                            "link_type": link.get("link_type", link["name"]),
                            "entry": row,
                        })
        return results

    def on_status_change(self, module: str, entry: dict[str, Any], new_status: str) -> list[dict[str, Any]]:
        """状态变更时触发跨模块联动，返回生成的关联条目。"""
        created: list[dict[str, Any]] = []
        for link in self.CROSS_LINKS:
            if link["source_module"] != module:
                continue
            if not self._status_reached(link, entry, new_status):
                continue
            if link.get("auto_create") and not self._auto_create_exists(link, entry):
                created.append(self._auto_create(link, entry))
        return created

    @staticmethod
    def _status_reached(link: dict[str, Any], entry: dict[str, Any], new_status: str) -> bool:
        if new_status == link["source_status"]:
            return True
        # 防治轮次台账已推进到新状态时，源记录的顶层状态可能已随当前轮回写，
        # 链路触发应跟随任何一轮进入触发状态，而不是只看顶层字段。
        return any(
            item.get("状态") == link["source_status"]
            for item in entry.get("轮次", [])
        )

    @staticmethod
    def _tree_code(entry: dict[str, Any]) -> str:
        return entry.get("古树编号") or entry.get("母树编号") or ""

    def _auto_create_exists(self, link: dict[str, Any], entry: dict[str, Any]) -> bool:
        tree_code = self._tree_code(entry)
        return any(
            row.get("古树编号") == tree_code and row.get("监测人") == "系统自动"
            for row in store.rows(link["target_module"])
        )

    def _auto_create(self, link: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
        tree_code = self._tree_code(entry)
        with store.edit(link["target_module"]):
            rows = store.rows(link["target_module"])
            new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            new_entry = {
                "id": new_id,
                "status": list(link["auto_create"].get("_statuses", ["已监测"]))[0],
                "pending": True,
                "abnormal": False,
            }
            for field, value in link["auto_create"].items():
                if isinstance(value, str):
                    new_entry[field] = value.format(source_id=entry["id"])
                else:
                    new_entry[field] = value
            new_entry["古树编号"] = tree_code
            # Set the first status from the target module's statuses
            new_entry["status"] = "已监测"
            rows.append(new_entry)
        return {
            "module": link["target_module"],
            "name": link["name"],
            "entry": new_entry,
        }

    def get_all_cross_links_summary(self) -> list[dict[str, Any]]:
        """获取所有跨模块关联概览。"""
        summary: list[dict[str, Any]] = []
        for link in self.CROSS_LINKS:
            source_rows = store.rows(link["source_module"])
            in_status = [r for r in source_rows if r.get("status") == link["source_status"]]
            tree_codes: set[str] = set()
            for r in in_status:
                tc = r.get("古树编号") or r.get("母树编号")
                if tc:
                    tree_codes.add(tc)
            has_link = 0
            for row in store.rows(link["target_module"]):
                tc = row.get("古树编号") or row.get("母树编号")
                if tc in tree_codes and not tc.startswith(link["target_module"].split("_")[0].upper()):
                    has_link += 1
            summary.append({
                "name": link["name"],
                "source_module": link["source_module"],
                "target_module": link["target_module"],
                "source_count": len(in_status),
                "linked_count": has_link,
                "trigger_status": link["source_status"],
            })
        return summary

    def get_tree_cross_view(self, tree_code: str) -> dict[str, Any]:
        """获取某棵古树的跨模块全景视图。"""
        modules_data: dict[str, list[dict[str, Any]]] = {}
        for module_name in sorted(store.module_names()):
            entries = [
                r for r in store.rows(module_name)
                if (r.get("古树编号") or r.get("母树编号")) == tree_code
            ]
            if entries:
                modules_data[module_name] = entries

        # 收集跨模块关联
        links_found: list[dict[str, Any]] = []
        for link in self.CROSS_LINKS:
            source_entries = modules_data.get(link["source_module"], [])
            target_entries = modules_data.get(link["target_module"], [])
            if source_entries and target_entries:
                status_match = any(e.get("status") == link["source_status"] for e in source_entries)
                if status_match:
                    links_found.append({
                        "name": link["name"],
                        "source_module": link["source_module"],
                        "target_module": link["target_module"],
                        "trigger_status": link["source_status"],
                        "type": link.get("link_type", link["name"]),
                        "source_count": len(source_entries),
                        "target_count": len(target_entries),
                    })

        return {
            "tree_code": tree_code,
            "module_count": len(modules_data),
            "modules": {k: len(v) for k, v in modules_data.items()},
            "cross_links": links_found,
            "total_entries": sum(len(v) for v in modules_data.values()),
        }


orchestrator = CrossModuleOrchestrator()