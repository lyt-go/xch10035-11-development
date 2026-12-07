"""病虫害防治复发接档与风险处置回写的行为测试。"""
from __future__ import annotations

import os
import sys
import tempfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def client():
    fd, path = tempfile.mkstemp(suffix=".sqlite3")
    os.close(fd)
    old_db = os.environ.get("WORKBENCH_DB")
    os.environ["WORKBENCH_DB"] = path
    for mod in list(sys.modules):
        if mod.startswith("app"):
            del sys.modules[mod]
    from app.main import app
    yield TestClient(app)
    if old_db is not None:
        os.environ["WORKBENCH_DB"] = old_db
    else:
        del os.environ["WORKBENCH_DB"]
    try:
        os.unlink(path)
    except OSError:
        pass


def act(client, module, entry_id, action, **ctx):
    response = client.post(
        f"/api/{module}/{entry_id}/actions", json={"action": action, **ctx}
    )
    return response.json()


def pest(client, entry_id=3):
    return client.get(f"/api/pest_control/{entry_id}").json()


def round_of(entry, label):
    return next(item for item in entry["轮次"] if item["轮次"] == label)


def control(round_obj):
    return round_obj.get("控制结果") or {}


class TestRoundLedger:
    def test_seed_keeps_round_identity(self, client):
        entry = pest(client)
        assert [r["轮次"] for r in entry["轮次"]] == ["P6", "P7", "P8"]
        assert round_of(entry, "P6")["状态"] == "已控制"
        assert round_of(entry, "P7")["状态"] == "反复发生"
        assert round_of(entry, "P8")["状态"] == "防治中"
        # 每轮都有独立的开始时间和用药，旧轮控制凭据仍可回看。
        assert round_of(entry, "P6")["开始时间"] == "2026-07-10"
        assert control(round_of(entry, "P6"))["凭据编号"] == "CTRL-3-P6-20260725"
        assert round_of(entry, "P7")["用药记录"][0]["区段"] == "东侧树冠小段"
        assert entry["当前轮次"] == "P8"
        assert "P6:CTRL-3-P6-20260725" in entry["控制凭据"]

    def test_handoff_does_not_rewrite_source_times(self, client):
        before = pest(client)
        p8_start = round_of(before, "P8")["开始时间"]
        handoff = act(client, "pest_control", 3, "复发接档", 原轮次="P7", 目标轮次="P8")
        assert handoff["ok"] is True
        after = pest(client)
        assert round_of(after, "P8")["开始时间"] == p8_start
        link = round_of(after, "P7")["复发接档"]
        assert link["原轮次开始时间"] == "2026-09-20"
        assert round_of(after, "P7")["开始时间"] == "2026-09-20"
        assert len(after["接档记录"]) == 1

    def test_new_round_opens_with_empty_medication(self, client):
        result = act(client, "pest_control", 3, "复发接档", 原轮次="P7")
        assert result["ok"] is True
        new_round = result["entry"]["轮次"][-1]
        assert new_round["轮次"] == "P9"
        assert new_round["用药记录"] == []
        assert new_round["状态"] == "防治中"
        # 旧轮用药没有被搬走。
        p7 = round_of(result["entry"], "P7")
        assert p7["用药记录"][0]["区段"] == "东侧树冠小段"


class TestLateReceipt:
    def test_late_p7_control_does_not_close_p8(self, client):
        assert act(client, "pest_control", 3, "标记反复", 轮次="P7")["ok"] is True
        result = act(
            client, "pest_control", 3, "确认控制",
            轮次="P7", 收到时间="2026-12-01T09:00:00",
            确认时间="2026-11-28T10:00:00", 凭据编号="CTRL-3-P7-LATE",
        )
        assert result["ok"] is True
        entry = pest(client)
        assert round_of(entry, "P7")["状态"] == "已控制"
        assert control(round_of(entry, "P7"))["凭据编号"] == "CTRL-3-P7-LATE"
        # P8 仍在防治中，没有被 P7 回执一起写成已控制。
        assert round_of(entry, "P8")["状态"] == "防治中"
        # P8 还没有任何正式控制结果。
        assert "控制结果" not in round_of(entry, "P8") or round_of(entry, "P8")["控制结果"] is None
        assert entry["status"] == "防治中"
        assert entry["当前轮次"] == "P8"

    def test_second_receipt_is_retained_but_not_effective(self, client):
        first = act(client, "pest_control", 3, "确认控制", 轮次="P7", 凭据编号="CTRL-A")
        assert first["ok"] is True
        second = act(
            client, "pest_control", 3, "确认控制",
            轮次="P7", 凭据编号="CTRL-B", 收到时间="2026-12-02T08:00:00",
        )
        assert second["ok"] is True
        entry = pest(client)
        p7 = round_of(entry, "P7")
        # 同一轮只有一个正式控制结果。
        effective = [r for r in p7["回执历史"] if r.get("生效")]
        assert len(effective) == 1
        assert control(p7)["凭据编号"] == "CTRL-A"
        assert p7["回执历史"][-1]["状态"] == "迟到"
        assert "已有正式控制结果" in second["message"]

    def test_late_receipt_cannot_be_booked_to_other_round(self, client):
        act(client, "pest_control", 3, "确认控制", 轮次="P7", 凭据编号="CTRL-P7")
        result = act(
            client, "pest_control", 3, "确认控制",
            轮次="P8", 作业编号="WORK-3-0001", 凭据编号="CTRL-P8-FAKE",
        )
        assert result["ok"] is False
        assert "属于 P7" in result["message"]
        entry = pest(client)
        assert control(round_of(entry, "P8")) == {}

    def test_receipt_without_round_uses_its_work_order(self, client):
        # 回执只带现场作业编号时按作业所属轮次落账，不能默认成当前轮 P8。
        result = act(
            client, "pest_control", 3, "确认控制",
            作业编号="WORK-3-0001", 凭据编号="CTRL-P7-WORK",
            收到时间="2026-12-01T09:00:00",
        )
        assert result["ok"] is True
        entry = pest(client)
        assert control(round_of(entry, "P7"))["凭据编号"] == "CTRL-P7-WORK"
        assert control(round_of(entry, "P8")) == {}

    def test_multi_round_needs_explicit_round(self, client):
        result = act(client, "pest_control", 3, "确认控制")
        assert result["ok"] is False
        assert "必须指明轮次" in result["message"]


class TestRiskDisposal:
    def test_risk_reads_handoff_and_writes_basis_to_round(self, client):
        result = act(
            client, "risk_assess", 1, "确认可控",
            防治编号="PEST-0003", 轮次="P6",
        )
        assert result["ok"] is True
        entry = result["entry"]
        assert entry["处置轮次"] == "P6"
        assert entry["控制依据"] == "CTRL-3-P6-20260725"
        assert entry["受控区段"] == ["主干注药孔"]
        pest_entry = pest(client)
        proof = round_of(pest_entry, "P6")["风险处置证明"]
        assert any(item["证明编号"] == entry["风险处置证明"][-1]["证明编号"] for item in proof)
        # 其他轮次没有收到这张证明。
        assert all(
            item["轮次"] == "P6"
            for item in round_of(pest_entry, "P6")["风险处置证明"]
        )

    def test_risk_cannot_close_uncontrolled_round(self, client):
        result = act(
            client, "risk_assess", 1, "确认可控",
            防治编号="PEST-0003", 轮次="P8",
        )
        assert result["ok"] is False
        assert "尚无生效控制凭据" in result["message"]

    def test_risk_defaults_to_last_controlled_round_when_handoff_live(self, client):
        result = act(client, "risk_assess", 1, "确认可控", 防治编号="PEST-0003")
        assert result["ok"] is True
        # P8 仍是复发处理中，不应被当作已受控范围关闭。
        assert result["entry"]["处置轮次"] == "P6"
        assert result["entry"]["未执行区段"] == ["西侧树冠"]

    def test_disposal_complete_blocks_pending_work(self, client):
        # P8 有已批准但未执行的西侧树冠。
        assert act(client, "pest_control", 3, "确认控制", 轮次="P8", 凭据编号="CTRL-P8")["ok"]
        result = act(
            client, "risk_assess", 1, "处置完成",
            防治编号="PEST-0003", 轮次="P8",
        )
        assert result["ok"] is False
        assert "未执行" in result["message"]


class TestFieldWorkConflict:
    def test_used_segment_stays_on_p7_ledger(self, client):
        result = act(
            client, "pest_control", 3, "签出作业",
            轮次="P8", 作业编号="WORK-3-0001",
            区段=["东侧树冠小段", "西侧树冠"], 转接=True,
        )
        assert result["ok"] is True
        entry = pest(client)
        # 东侧树冠小段已在 P7 用药，不能被签出到 P8。
        assert "东侧树冠小段" in result["message"]
        assert "不可执行" in result["message"]
        p7_med = {item["区段"] for item in round_of(entry, "P7")["用药记录"]}
        assert "东侧树冠小段" in p7_med
        p8_med = {item["区段"] for item in round_of(entry, "P8")["用药记录"]}
        assert "东侧树冠小段" not in p8_med
        # 未执行的西侧树冠转接到 P8。
        assignments = entry["现场作业"][0]["指派"]
        assert [a["区段"] for a in assignments if a["状态"] == "有效"] == ["西侧树冠"]
        assert assignments[0]["轮次"] == "P8"

    def test_same_segment_cannot_get_two_valid_assignments(self, client):
        first = act(
            client, "pest_control", 3, "签出作业",
            轮次="P8", 作业编号="WORK-3-0001", 区段=["西侧树冠"], 转接=True,
        )
        assert first["ok"] is True
        second = act(
            client, "pest_control", 3, "签出作业",
            轮次="P8", 区段=["西侧树冠"], 转接=True,
        )
        assert second["ok"] is False
        assert "已有本轮的生效用药指派" in second["message"]
        entry = pest(client)
        valid = [
            a for a in entry["现场作业"][0]["指派"]
            if a["区段"] == "西侧树冠" and a["状态"] == "有效"
        ]
        assert len(valid) == 1

    def test_executing_p8_keeps_medication_split(self, client):
        act(
            client, "pest_control", 3, "签出作业",
            轮次="P8", 作业编号="WORK-3-0001", 区段=["西侧树冠"], 转接=True,
        )
        executed = act(
            client, "pest_control", 3, "执行作业",
            轮次="P8", 作业编号="WORK-3-0001", 区段=["西侧树冠"],
            用药="噻虫啉微囊悬浮剂，西侧树冠点注",
        )
        assert executed["ok"] is True
        entry = pest(client)
        assert {m["区段"] for m in round_of(entry, "P8")["用药记录"]} == {"西侧树冠"}
        assert {m["区段"] for m in round_of(entry, "P7")["用药记录"]} == {"东侧树冠小段"}
        ledger = [(item["轮次"], item["区段"]) for item in entry["用药台账"]]
        assert ("P7", "东侧树冠小段") in ledger
        assert ("P8", "西侧树冠") in ledger

    def test_risk_closes_controlled_range_but_not_pending_work(self, client):
        close = act(
            client, "risk_assess", 1, "确认可控",
            防治编号="PEST-0003", 轮次="P6",
        )
        assert close["ok"] is True
        sign = act(
            client, "pest_control", 3, "签出作业",
            轮次="P8", 作业编号="WORK-3-0001", 区段=["西侧树冠"], 转接=True,
        )
        assert sign["ok"] is True
        entry = pest(client)
        work = entry["现场作业"][0]
        # P6 的受控区段关闭有控制凭据作为依据。
        assert work["区段明细"]["东侧树冠小段"]["状态"] == "已用药"
        valid_assignments = [
            a for a in work["指派"] if a["状态"] == "有效"
        ]
        assert [a["区段"] for a in valid_assignments] == ["西侧树冠"]
        assert "P8" in sign["message"]
