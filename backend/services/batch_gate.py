# -*- coding: utf-8 -*-
"""杀菌釜联读：跨表只读拼装。

CR-F11 职责（batch_gate 轨）：
  - kit_ready_set：齐套集合只从 can_batch 主表读，商检簿不得反灌（错刷绿防线）；
  - insert_inspection_atomic：抽样占用锁，BEGIN IMMEDIATE 串行化，同窗同批只许一行；
  - shadow_samples：旁层草稿指纹包，只读归档，现行商检不读它；
  - snapshot/board：现行商检改读齐套集合，草稿装罐与已抽样分轨。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from db import connect
from services.retort_rules import readiness_from_snapshot

# 稳定拦阻码（商检台账拦阻码置顶）
INSP_DRAFT_GATE = "INSP_DRAFT_GATE"
INSP_SLOT_TAKEN = "INSP_SLOT_TAKEN"
INSP_BATCH_MISSING = "INSP_BATCH_MISSING"


class GateError(ValueError):
    """带稳定拦阻码的联读闸门异常。"""

    def __init__(self, code: str, message: str):
        super().__init__(f"[{code}] {message}")
        self.code = code


def _row(conn, sql: str, args: tuple = ()) -> Any:
    return conn.execute(sql, args).fetchone()


def kit_ready_set() -> set[str]:
    """齐套集合：只认 can_batch 自身「齐套」印章，草稿/已出库一律不在集合内。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT batch_no FROM can_batch WHERE status='齐套'"
        ).fetchall()
    return {r["batch_no"] for r in rows}


def can_status(batch_no: str) -> str | None:
    """装罐主表状态（最新一行）；不存在返回 None。"""
    with connect() as conn:
        row = _row(
            conn,
            "SELECT status FROM can_batch WHERE batch_no=? ORDER BY id DESC LIMIT 1",
            (batch_no,),
        )
    return str(row["status"]) if row else None


def _reject_for_batch(batch_no: str) -> str | None:
    """返回该批的商检拦阻码；齐套在册返回 None。"""
    status = can_status(batch_no)
    if status is None:
        return INSP_BATCH_MISSING
    if status != "齐套":
        return INSP_DRAFT_GATE
    return None


def insert_inspection_atomic(data: dict[str, Any], actor: str) -> dict[str, Any]:
    """商检抽样唯一写口：齐套闸门 + 占用锁 + 现行行写入，单事务原子完成。

    - 草稿/缺批：不占现行表，影子归档由 insp_svc 处理，本函数直接抛闸门异常；
    - 齐套批：BEGIN IMMEDIATE 拿库级写锁，同批已抽样即拒（INSP_SLOT_TAKEN），
      并发两端恰好一成一败。
    """
    from db import audit, now_iso

    batch_no = str(data.get("batch_no") or "")
    reject = _reject_for_batch(batch_no)
    if reject is not None:
        if reject == INSP_BATCH_MISSING:
            raise GateError(
                INSP_DRAFT_GATE,
                f"装罐批 {batch_no} 不在齐套集合（主表无此批），禁开商检抽样",
            )
        raise GateError(
            INSP_DRAFT_GATE,
            f"装罐批 {batch_no} 装罐未齐套（红灯未灭），禁开商检抽样",
        )

    cols = ["insp_no", "batch_no", "sample_n", "status", "note", "actor", "created_at", "updated_at"]
    ts = now_iso()
    values = [
        data.get("insp_no"),
        batch_no,
        float(data.get("sample_n") or 0),
        str(data.get("status") or "待抽"),
        data.get("note") or "",
        actor,
        ts,
        ts,
    ]
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        exists = conn.execute(
            "SELECT 1 FROM qc_inspection WHERE batch_no=? LIMIT 1",
            (batch_no,),
        ).fetchone()
        if exists:
            conn.rollback()
            raise GateError(
                INSP_SLOT_TAKEN,
                f"装罐批 {batch_no} 已存在商检抽样，同窗不得叠两行",
            )
        ph = ", ".join("?" for _ in cols)
        cur = conn.execute(
            "INSERT INTO qc_inspection (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    except sqlite3.OperationalError as exc:  # 写锁被另一端持有
        conn.rollback()
        raise GateError(
            INSP_SLOT_TAKEN,
            f"装罐批 {batch_no} 抽样占用锁争用，请重试：{exc}",
        ) from exc
    finally:
        conn.close()
    audit("qc_inspection", item_id, "create", "商检抽样写入（齐套闸门放行）", actor)
    with connect() as conn:
        row = conn.execute("SELECT * FROM qc_inspection WHERE id=?", (item_id,)).fetchone()
    return dict(row)


def insert_shadow(data: dict[str, Any], reject_code: str, fingerprint: str, actor: str) -> int:
    """旁层草稿指纹包：只追加、不回改、不进现行商检读集合。"""
    from db import audit, now_iso

    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO qc_inspection_shadow"
            "(insp_no, batch_no, sample_n, status, reject_code, note, actor, fingerprint, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                data.get("insp_no"),
                data.get("batch_no"),
                float(data.get("sample_n") or 0),
                str(data.get("status") or "待抽"),
                reject_code,
                data.get("note") or "",
                actor,
                fingerprint,
                now_iso(),
            ),
        )
        conn.commit()
        shadow_id = int(cur.lastrowid)
    audit(
        "qc_inspection_shadow",
        shadow_id,
        "shadow-reject",
        f"草稿偷抽影子归档 {reject_code} batch={data.get('batch_no')}",
        actor,
    )
    return shadow_id


def shadow_samples(batch_no: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    """旁层只读归档查询；现行商检流程不得调用它充当抽样记录。"""
    with connect() as conn:
        if batch_no:
            rows = conn.execute(
                "SELECT * FROM qc_inspection_shadow WHERE batch_no=? ORDER BY id DESC LIMIT ?",
                (batch_no, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM qc_inspection_shadow ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [dict(r) for r in rows]


def snapshot(batch_no: str) -> dict[str, Any]:
    with connect() as conn:
        can = _row(conn, "SELECT * FROM can_batch WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        vent = _row(conn, "SELECT * FROM vent_seal WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        curve = _row(conn, "SELECT * FROM retort_curve WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        f0 = _row(conn, "SELECT * FROM f0_total WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        cool = _row(conn, "SELECT * FROM cool_depress WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        incu = _row(conn, "SELECT * FROM hold_incubation WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        cert = _row(conn, "SELECT * FROM out_cert WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        # 现行商检改读新集合：只有装罐齐套印章在册的批才联读 qc_inspection
        kit_rows = {
            r["batch_no"]
            for r in conn.execute("SELECT batch_no FROM can_batch WHERE status='齐套'").fetchall()
        }
        insp = None
        if batch_no in kit_rows:
            insp = _row(
                conn,
                "SELECT * FROM qc_inspection WHERE batch_no=? ORDER BY id DESC LIMIT 1",
                (batch_no,),
            )
    snap = {
        "batch_no": batch_no,
        "can": dict(can) if can else None,
        "vent": dict(vent) if vent else None,
        "curve": dict(curve) if curve else None,
        "f0": dict(f0) if f0 else None,
        "cool": dict(cool) if cool else None,
        "insp": dict(insp) if insp else None,
        "incu": dict(incu) if incu else None,
        "cert": dict(cert) if cert else None,
    }
    snap["readiness"] = readiness_from_snapshot(snap)
    return snap


def triage() -> dict[str, Any]:
    hints: list[dict[str, str]] = []
    with connect() as conn:
        for row in conn.execute("SELECT * FROM can_batch WHERE status='草稿'").fetchall():
            hints.append({"kind": "装罐草稿", "ref": row["batch_no"], "text": "草稿装罐不得开排气封口、禁开商检抽样"})
        for row in conn.execute("SELECT * FROM vent_seal WHERE status='试排'").fetchall():
            hints.append({"kind": "试排", "ref": row["batch_no"], "text": "试排禁开杀菌曲线"})
        for row in conn.execute("SELECT * FROM retort_curve WHERE status='杀菌中'").fetchall():
            hints.append({"kind": "杀菌中", "ref": row["batch_no"], "text": "杀菌进行中禁改目标温度工艺档"})
        for row in conn.execute("SELECT * FROM retort_curve WHERE status!='已闭档'").fetchall():
            if row["status"] == "杀菌中":
                continue
            hints.append({"kind": "曲线未闭", "ref": row["batch_no"], "text": "曲线未闭禁累计 F0"})
        for row in conn.execute("SELECT * FROM f0_total WHERE status!='已达标'").fetchall():
            hints.append({"kind": "F0未达", "ref": row["batch_no"], "text": "F0 未达禁开冷却减压"})
        for row in conn.execute("SELECT * FROM cool_depress WHERE status!='已稳温'").fetchall():
            hints.append({"kind": "冷却未稳", "ref": row["batch_no"], "text": "冷却未稳禁商检抽样"})
        for row in conn.execute("SELECT * FROM qc_inspection WHERE status!='已过'").fetchall():
            hints.append({"kind": "商检未过", "ref": row["batch_no"], "text": "商检未过禁开保温试验"})
        for row in conn.execute("SELECT * FROM hold_incubation WHERE status='失败'").fetchall():
            hints.append({"kind": "保温失败", "ref": row["batch_no"], "text": "保温失败禁签发合格单"})
        for row in conn.execute("SELECT * FROM out_cert WHERE status='草稿'").fetchall():
            hints.append({"kind": "草稿合格单", "ref": row["cert_no"], "text": "草稿合格单不得冒充已签发"})
        for row in conn.execute("SELECT * FROM out_cert WHERE status='已签发'").fetchall():
            hints.append({"kind": "已签发", "ref": row["cert_no"], "text": "已签发禁回改草稿合格单"})
        # 旁层影子置顶提示：草稿偷抽留痕但未进现行账
        for row in conn.execute(
            "SELECT batch_no, reject_code, COUNT(*) AS c FROM qc_inspection_shadow "
            "GROUP BY batch_no, reject_code ORDER BY MAX(id) DESC LIMIT 20"
        ).fetchall():
            hints.append(
                {
                    "kind": "商检影子",
                    "ref": row["batch_no"],
                    "text": f"草稿偷抽被拦 {row['c']} 次（{row['reject_code']}，旁层归档）",
                }
            )
    return {"count": len(hints), "items": hints[:80]}


def board() -> dict[str, Any]:
    with connect() as conn:
        batches = conn.execute("SELECT batch_no, status FROM can_batch ORDER BY id").fetchall()
        sampled = {
            r["batch_no"]
            for r in conn.execute("SELECT DISTINCT batch_no FROM qc_inspection").fetchall()
        }
    cards = []
    for p in batches:
        snap = snapshot(p["batch_no"])
        cards.append(
            {
                "batch_no": p["batch_no"],
                "status": p["status"],
                "blocked_count": snap["readiness"]["blocked_count"],
                "summary_zh": snap["readiness"]["summary_zh"],
                # 拍板后商检读集合只挂被选轨：草稿装罐与已抽样分开
                "sampled_track": p["batch_no"] in sampled,
            }
        )
    return {"count": len(cards), "items": cards}
