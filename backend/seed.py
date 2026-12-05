# -*- coding: utf-8 -*-
from __future__ import annotations

from db import connect, ensure_db, now_iso


# CR-F11 夹具：易武05 停在草稿（装罐齐套红灯未灭），齐套09 为可抽样对照批
F11_BATCHES = [
    ("CAN-易武-05", "易武古树罐头", 300, "草稿"),
    ("CAN-齐套-09", "易武古树罐头", 500, "齐套"),
]


def seed_data_f11() -> None:
    """CR-F11 专用夹具：幂等补齐 F11 两批（草稿易武05 / 齐套齐套09）。

    不 DELETE 任何共享表行——同进程其它测试（test_seed/test_main_chain）可能
    与本夹具落在同一 sqlite 库，清空会污染基线账。只追加缺失的 F11 批，
    并清掉本夹具自己的影子表，保证影子计数用例干净。
    """
    ensure_db()
    with connect() as conn:
        existing = {
            r["batch_no"]
            for r in conn.execute("SELECT batch_no FROM can_batch").fetchall()
        }
        ts = now_iso()
        for no, sku, qty, st in F11_BATCHES:
            if no in existing:
                continue
            conn.execute(
                "INSERT INTO can_batch(batch_no, sku, qty, status, note, actor, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (no, sku, qty, st, "seed-f11", "seed", ts, ts),
            )
        # 影子表是 F11 新增的旁层表，清的是本夹具自己的留痕，不涉基线主表
        conn.execute("DELETE FROM qc_inspection_shadow")
        conn.commit()


def seed_data() -> None:
    ensure_db()
    with connect() as conn:
        if conn.execute("SELECT COUNT(*) AS c FROM can_batch").fetchone()["c"]:
            return
        ts = now_iso()
        batches = [
            ("BATCH-黄桃01", "黄桃糖水", 1200, "齐套"),
            ("BATCH-午餐02", "午餐肉", 800, "齐套"),
            ("BATCH-甜玉米03", "甜玉米", 600, "草稿"),
            ("BATCH-银耳04", "银耳羹", 400, "齐套"),
            ("BATCH-红烧05", "红烧肉", 500, "已出库"),
        ]
        for no, sku, qty, st in batches:
            conn.execute(
                "INSERT INTO can_batch(batch_no, sku, qty, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (no, sku, qty, st, "seed", "seed", ts, ts),
            )
        conn.execute(
            "INSERT INTO vent_seal(vent_no, batch_no, seal_bar, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("VT-01", "BATCH-黄桃01", 1.8, "正式排气", "seed", "seed", ts, ts),
        )
        conn.execute(
            "INSERT INTO vent_seal(vent_no, batch_no, seal_bar, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("VT-02", "BATCH-甜玉米03", 0.5, "试排", "seed", "seed", ts, ts),
        )
        conn.execute(
            "INSERT INTO retort_curve(curve_no, batch_no, target_c, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("CV-01", "BATCH-黄桃01", 121.0, "已闭档", "seed", "seed", ts, ts),
        )
        conn.execute(
            "INSERT INTO f0_total(f0_no, batch_no, f0_min, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("F0-01", "BATCH-黄桃01", 15.2, "已达标", "seed", "seed", ts, ts),
        )
        conn.execute(
            "INSERT INTO cool_depress(cool_no, batch_no, psi_end, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("CL-01", "BATCH-黄桃01", 0.12, "已稳温", "seed", "seed", ts, ts),
        )
        conn.execute(
            "INSERT INTO qc_inspection(insp_no, batch_no, sample_n, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("QC-01", "BATCH-黄桃01", 12, "已过", "seed", "seed", ts, ts),
        )
        conn.execute(
            "INSERT INTO hold_incubation(incu_no, batch_no, hours_48, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("HB-01", "BATCH-黄桃01", 48, "已通过", "seed", "seed", ts, ts),
        )
        conn.execute(
            "INSERT INTO out_cert(cert_no, batch_no, f0_ref, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("CERT-黄桃01", "BATCH-黄桃01", "F0-01", "已签发", "seed", "seed", ts, ts),
        )
        conn.execute(
            "INSERT INTO out_cert(cert_no, batch_no, f0_ref, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("CERT-午餐02", "BATCH-午餐02", "", "草稿", "seed", "seed", ts, ts),
        )
        conn.execute(
            "INSERT INTO hold_incubation(incu_no, batch_no, hours_48, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("HB-02", "BATCH-银耳04", 24, "失败", "seed", "seed", ts, ts),
        )
        conn.commit()


def seed_status_counts() -> dict[str, int]:
    ensure_db()
    with connect() as conn:
        return {
            "can_batch": conn.execute("SELECT COUNT(*) c FROM can_batch").fetchone()["c"],
            "vent_seal": conn.execute("SELECT COUNT(*) c FROM vent_seal").fetchone()["c"],
            "retort_curve": conn.execute("SELECT COUNT(*) c FROM retort_curve").fetchone()["c"],
            "f0_total": conn.execute("SELECT COUNT(*) c FROM f0_total").fetchone()["c"],
            "cool_depress": conn.execute("SELECT COUNT(*) c FROM cool_depress").fetchone()["c"],
            "qc_inspection": conn.execute("SELECT COUNT(*) c FROM qc_inspection").fetchone()["c"],
            "hold_incubation": conn.execute("SELECT COUNT(*) c FROM hold_incubation").fetchone()["c"],
            "out_cert": conn.execute("SELECT COUNT(*) c FROM out_cert").fetchone()["c"],
        }