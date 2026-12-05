# -*- coding: utf-8 -*-
"""CR-F11 CL-C：双会话抢抽占用锁 + CAN-易武-05 五道页轮验（batch_gate 职责）。

红灯诉求（修复前必须复现）：
  争用失败测：同一装罐批两端同时抽样双成。
验收钉点：
  - race_cr_insp_11 两路并发抢抽同一齐套批，恰好一成一败，qc_inspection 只落一行；
  - 草稿批两端抢抽双双被挡，零行；
  - 沿 商检抽样→装罐批→杀菌釜曲线→F0累计→出库合格单 轮验 CAN-易武-05，账实一致；
  - 拍板后商检读集合只挂被选轨：草稿装罐与已抽样分开。
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


@pytest.fixture()
def db_env(tmp_path, monkeypatch):
    monkeypatch.setenv("CANRETORT_DATA", str(tmp_path / "cl_c"))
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


def test_race_cr_insp_11_concurrent_sampling_single_winner(db_env):
    """争用失败测：同一齐套批两端同时抽样，只许一个成。"""
    from services import insp_svc

    results: list[tuple[str, object]] = []
    barrier = threading.Barrier(2)

    def worker(slot: str, insp_no: str):
        barrier.wait()
        try:
            item = insp_svc.create_item(
                {"insp_no": insp_no, "batch_no": "CAN-齐套-09", "sample_n": 8, "status": "待抽"},
                f"qc-{slot}",
            )
            results.append((slot, item))
        except ValueError as exc:
            results.append((slot, exc))

    t1 = threading.Thread(target=worker, args=("甲", "QC-RACE-01"))
    t2 = threading.Thread(target=worker, args=("乙", "QC-RACE-02"))
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)

    assert len(results) == 2
    oks = [r for r in results if isinstance(r[1], dict)]
    errs = [r for r in results if isinstance(r[1], Exception)]
    assert len(oks) == 1, f"应恰好一成，实际 {len(oks)} 成"
    assert len(errs) == 1
    assert "INSP_SLOT_TAKEN" in str(errs[0][1])
    assert _count("qc_inspection", "batch_no=?", ("CAN-齐套-09",)) == 1


def test_race_draft_batch_both_blocked(db_env):
    """草稿批两端抢抽：双双亮红，主表零行，影子双留痕。"""
    from services import insp_svc

    results: list[object] = []
    barrier = threading.Barrier(2)

    def worker(insp_no: str):
        barrier.wait()
        try:
            insp_svc.create_item(
                {"insp_no": insp_no, "batch_no": "CAN-易武-05", "sample_n": 4, "status": "待抽"},
                "qc-race",
            )
            results.append("ok")
        except ValueError as exc:
            results.append(exc)

    t1 = threading.Thread(target=worker, args=("QC-D-01",))
    t2 = threading.Thread(target=worker, args=("QC-D-02",))
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)

    assert len(results) == 2
    assert all(isinstance(r, Exception) and "INSP_DRAFT_GATE" in str(r) for r in results)
    assert _count("qc_inspection", "batch_no=?", ("CAN-易武-05",)) == 0
    assert _count("qc_inspection_shadow", "batch_no=?", ("CAN-易武-05",)) == 2


def test_chain_trace_can_yiwu_05_five_stations(db_env):
    """五道页轮验 CAN-易武-05：商检抽样→装罐批→杀菌釜曲线→F0累计→出库合格单。

    跨表联剔账实：草稿批在五道现行表均无冒充记录，联读快照阻断项置顶。
    """
    from services import batch_gate, can_svc, cert_svc, curve_svc, fzero_svc, insp_svc

    batch = "CAN-易武-05"
    # 1) 商检抽样页：偷抽被挡
    with pytest.raises(ValueError) as ei:
        insp_svc.create_item(
            {"insp_no": "QC-TRACE-05", "batch_no": batch, "sample_n": 3, "status": "待抽"},
            "dispatcher",
        )
    assert "INSP_DRAFT_GATE" in str(ei.value)

    # 2) 装罐批页：仍草稿，齐套灯红
    can_rows = can_svc.list_items()
    can_row = next(r for r in can_rows if r["batch_no"] == batch)
    assert can_row["status"] == "草稿"
    assert can_svc.kit_light(batch)["is_kit"] is False

    # 3) 杀菌釜曲线页：无该批现行曲线
    curves = [r for r in curve_svc.list_items() if r["batch_no"] == batch]
    assert curves == []

    # 4) F0 累计页：无该批 F0
    f0s = [r for r in fzero_svc.list_items() if r["batch_no"] == batch]
    assert f0s == []

    # 5) 出库合格单页：无该批合格单
    certs = [r for r in cert_svc.list_items() if r["batch_no"] == batch]
    assert certs == []

    # 联读快照：齐套红灯置顶，insp 现行位为空
    snap = batch_gate.snapshot(batch)
    assert snap["readiness"]["blocked"][0]["code"] == "can_kit"
    assert snap["insp"] is None
    assert snap["curve"] is None and snap["f0"] is None and snap["cert"] is None


def test_board_separates_draft_and_sampled_tracks(db_env):
    """拍板后商检读集合只挂被选轨：看板把草稿装罐与已抽样分开。"""
    from services import batch_gate, insp_svc

    # 齐套批正常抽样成功
    insp_svc.create_item(
        {"insp_no": "QC-SEP-01", "batch_no": "CAN-齐套-09", "sample_n": 6, "status": "待抽"},
        "dispatcher",
    )
    # 草稿批偷抽留影子
    with pytest.raises(ValueError):
        insp_svc.create_item(
            {"insp_no": "QC-SEP-02", "batch_no": "CAN-易武-05", "sample_n": 6, "status": "待抽"},
            "dispatcher",
        )

    board = batch_gate.board()
    cards = {c["batch_no"]: c for c in board["items"]}
    assert cards["CAN-易武-05"]["status"] == "草稿"
    assert cards["CAN-易武-05"]["sampled_track"] is False
    assert cards["CAN-齐套-09"]["sampled_track"] is True
