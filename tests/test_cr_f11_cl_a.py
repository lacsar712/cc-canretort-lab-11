# -*- coding: utf-8 -*-
"""CR-F11 CL-A：商检写口拦截草稿装罐（insp_svc 职责）。

红灯诉求（修复前必须复现）：
  失败测甲：草稿装罐仍能记商检抽样，且抽样列上涨。
验收钉点：
  - 草稿批号抽样被拦，qc_inspection 零增；
  - 拒因写在商检摘要条（summarize 拒绝条置顶）；
  - 装罐批仍草稿；
  - 齐套批号可正常抽样；
  - 同窗对同一齐套批不得叠两行（重复抽样被挡）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


@pytest.fixture()
def db_env(tmp_path, monkeypatch):
    # 测试级隔离：monkeypatch 在用例结束后自动还原，不污染同进程其它测试的库路径
    monkeypatch.setenv("CANRETORT_DATA", str(tmp_path / "cl_a"))
    from seed import seed_data_f11

    seed_data_f11()
    yield


def _count(table: str, where: str = "", args: tuple = ()) -> int:
    from db import connect

    sql = f"SELECT COUNT(*) AS c FROM {table}"
    if where:
        sql += " WHERE " + where
    with connect() as conn:
        return int(conn.execute(sql, args).fetchone()["c"])


def test_draft_batch_sampling_rejected_zero_growth(db_env):
    """失败测甲：草稿装罐偷开商检抽样必须亮红，商检抽样零增。"""
    from services import can_svc, insp_svc

    batch = "CAN-易武-05"
    # 前置：该批确实是草稿、齐套红灯未灭
    can = can_svc.list_items()
    target = next(r for r in can if r["batch_no"] == batch)
    assert target["status"] == "草稿"

    before = _count("qc_inspection")
    with pytest.raises(ValueError) as ei:
        insp_svc.create_item(
            {"insp_no": "QC-DRAFT-05", "batch_no": batch, "sample_n": 6, "status": "待抽"},
            "dispatcher",
        )
    # 商检台账拦阻码置顶：错误信息带稳定拦阻码
    msg = str(ei.value)
    assert "INSP_DRAFT_GATE" in msg
    assert batch in msg

    after = _count("qc_inspection")
    assert after == before, "草稿偷抽后商检抽样列不得上涨"


def test_reject_reason_in_inspection_summary_strip(db_env):
    """拒因写在商检摘要条：summarize 携带置顶拒绝条。"""
    from services import insp_svc

    with pytest.raises(ValueError):
        insp_svc.create_item(
            {"insp_no": "QC-DRAFT-06", "batch_no": "CAN-易武-05", "sample_n": 3, "status": "待抽"},
            "dispatcher",
        )
    summary = insp_svc.summarize()
    assert "reject_strip" in summary
    strip = summary["reject_strip"]
    assert strip and strip[0]["code"] == "INSP_DRAFT_GATE"
    assert strip[0]["batch_no"] == "CAN-易武-05"


def test_can_batch_still_draft_after_blocked_sampling(db_env):
    """装罐仍草稿：被拦抽样不得回刷装罐主表状态。"""
    from services import can_svc, insp_svc

    with pytest.raises(ValueError):
        insp_svc.create_item(
            {"insp_no": "QC-DRAFT-07", "batch_no": "CAN-易武-05", "sample_n": 3, "status": "待抽"},
            "dispatcher",
        )
    rows = can_svc.list_items()
    target = next(r for r in rows if r["batch_no"] == "CAN-易武-05")
    assert target["status"] == "草稿"


def test_kit_complete_batch_sampling_allowed_once(db_env):
    """齐套批号可抽样；同窗再抽同一批必须被挡（不得叠两行）。"""
    from services import insp_svc

    ok = insp_svc.create_item(
        {"insp_no": "QC-KIT-01", "batch_no": "CAN-齐套-09", "sample_n": 8, "status": "待抽"},
        "dispatcher",
    )
    assert ok["batch_no"] == "CAN-齐套-09"
    assert _count("qc_inspection", "batch_no=?", ("CAN-齐套-09",)) == 1

    # 同窗重复抽样：双质检同窗抽样双落必须被禁
    with pytest.raises(ValueError) as ei:
        insp_svc.create_item(
            {"insp_no": "QC-KIT-02", "batch_no": "CAN-齐套-09", "sample_n": 8, "status": "待抽"},
            "dispatcher",
        )
    assert "INSP_SLOT_TAKEN" in str(ei.value)
    assert _count("qc_inspection", "batch_no=?", ("CAN-齐套-09",)) == 1


def test_unknown_batch_also_gated(db_env):
    """连装罐主表都不存在的批号更不得开商检抽样。"""
    from services import insp_svc

    before = _count("qc_inspection")
    with pytest.raises(ValueError) as ei:
        insp_svc.create_item(
            {"insp_no": "QC-GHOST", "batch_no": "CAN-不存在-99", "sample_n": 1, "status": "待抽"},
            "dispatcher",
        )
    assert "INSP_DRAFT_GATE" in str(ei.value)
    assert _count("qc_inspection") == before
