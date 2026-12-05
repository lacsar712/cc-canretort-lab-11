# -*- coding: utf-8 -*-
"""CR-F11 CL-B：装罐验收灯不得被商检齐套错刷绿（can_svc / batch_gate 职责）。

红灯诉求（修复前必须复现）：
  失败测乙：商检齐套把装罐红灯错刷绿。
验收钉点：
  - 装罐状态灯只认 can_batch 自身齐套印章，商检影子不得反写；
  - 装罐批页只看齐套印章（齐套集合来自 can_batch，不读 qc_inspection）；
  - 杀菌釜联读快照当场拒回刷（草稿批 insp 为影子时 can_kit 仍红）；
  - 齐套集合不含草稿批、含齐套批；
  - 草稿偷抽的影子收进商检审计账册（双轨分流），现行商检读新集合。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


@pytest.fixture()
def db_env(tmp_path, monkeypatch):
    monkeypatch.setenv("CANRETORT_DATA", str(tmp_path / "cl_b"))
    from seed import seed_data_f11

    seed_data_f11()
    yield


def test_can_kit_light_ignores_inspection(db_env):
    """失败测乙：草稿批即使商检簿有影子，装罐齐套灯仍红。"""
    from services import can_svc, insp_svc

    # 草稿批偷抽被写口拦截
    with pytest.raises(ValueError):
        insp_svc.create_item(
            {"insp_no": "QC-SHADOW-05", "batch_no": "CAN-易武-05", "sample_n": 5, "status": "待抽"},
            "dispatcher",
        )

    # can_svc 验收灯：只认装罐主表自身状态
    light = can_svc.kit_light("CAN-易武-05")
    assert light["batch_no"] == "CAN-易武-05"
    assert light["is_kit"] is False
    assert light["status"] == "草稿"
    assert light["code"] == "CAN_KIT_RED"

    light_ok = can_svc.kit_light("CAN-齐套-09")
    assert light_ok["is_kit"] is True
    assert light_ok["code"] == "CAN_KIT_OK"


def test_kit_set_reads_can_batch_only(db_env):
    """齐套集合来自装罐主表：含齐套批、不含草稿批、不含已出库批的误读。"""
    from services import batch_gate

    kit_set = batch_gate.kit_ready_set()
    assert isinstance(kit_set, set)
    assert "CAN-齐套-09" in kit_set
    assert "CAN-易武-05" not in kit_set


def test_retort_snapshot_refuses_greenwash(db_env):
    """杀菌釜快照表当场拒回刷：草稿批 can_kit 检查恒红，insp 不反灌。"""
    from services import batch_gate, insp_svc

    with pytest.raises(ValueError):
        insp_svc.create_item(
            {"insp_no": "QC-SHADOW-06", "batch_no": "CAN-易武-05", "sample_n": 5, "status": "待抽"},
            "dispatcher",
        )
    snap = batch_gate.snapshot("CAN-易武-05")
    can_check = next(c for c in snap["readiness"]["checks"] if c["code"] == "can_kit")
    assert can_check["ok"] is False
    # 现行商检改读新集合：草稿批的影子不出现在快照现行 insp 位
    assert snap["insp"] is None
    # 影子在旁层归档可查
    shadow = batch_gate.shadow_samples(batch_no="CAN-易武-05")
    assert len(shadow) >= 1
    assert all(s["batch_no"] == "CAN-易武-05" for s in shadow)
    assert all(s["reject_code"] == "INSP_DRAFT_GATE" for s in shadow)


def test_shadow_audit_dual_track(db_env):
    """双轨分流：草稿偷抽影子进商检审计账册，qc_inspection 主表零增。"""
    from db import connect
    from services import insp_svc

    with pytest.raises(ValueError):
        insp_svc.create_item(
            {"insp_no": "QC-AUDIT-05", "batch_no": "CAN-易武-05", "sample_n": 4, "status": "待抽"},
            "dispatcher",
        )
    with connect() as conn:
        main_n = conn.execute(
            "SELECT COUNT(*) c FROM qc_inspection WHERE batch_no=?", ("CAN-易武-05",)
        ).fetchone()["c"]
        shadow_n = conn.execute(
            "SELECT COUNT(*) c FROM qc_inspection_shadow WHERE batch_no=?", ("CAN-易武-05",)
        ).fetchone()["c"]
        audit_n = conn.execute(
            "SELECT COUNT(*) c FROM audit_log WHERE table_name='qc_inspection_shadow'"
        ).fetchone()["c"]
    assert main_n == 0
    assert shadow_n >= 1
    assert audit_n >= 1


def test_kit_transition_guard(db_env):
    """can_svc 状态守卫：齐套印章只能由装罐主表正常流转，不得被商检路径刷成齐套。"""
    from services import can_svc

    rows = can_svc.list_items()
    target = next(r for r in rows if r["batch_no"] == "CAN-易武-05")
    # 正常流转草稿→齐套允许
    updated = can_svc.update_status(target["id"], "齐套", "dispatcher")
    assert updated["status"] == "齐套"
    # 齐套→草稿回退属于逆序，须被守卫拒绝（灯不回刷）
    with pytest.raises(ValueError) as ei:
        can_svc.update_status(updated["id"], "草稿", "dispatcher")
    assert "CAN_STATUS_GUARD" in str(ei.value)
