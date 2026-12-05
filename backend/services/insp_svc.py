# -*- coding: utf-8 -*-
"""罐头杀菌釜台 · 商检抽样（杀菌釜主链，非冷链扣留/窑火/纺织/茶叶同骨）。

CR-F11：商检席只挡草稿抽样。写口经 batch_gate 齐套闸门与占用锁；
草稿偷抽不进现行 qc_inspection，影子收旁层 qc_inspection_shadow 并入审计账册。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from db import audit, connect, now_iso
from services import batch_gate


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM qc_inspection ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM qc_inspection WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def _shadow_fingerprint(data: dict[str, Any]) -> str:
    """草稿指纹：偷抽请求内容的稳定哈希，旁层归档用。"""
    payload = {k: data.get(k) for k in ("insp_no", "batch_no", "sample_n", "status", "note")}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '待抽')
    data.setdefault("note", '')
    data.setdefault("actor", 'system')
    if data.get("insp_no") in (None, ""):
        raise ValueError("insp_no不能为空")
    if data.get("batch_no") in (None, ""):
        raise ValueError("batch_no不能为空")
    if data.get("sample_n") in (None, ""):
        raise ValueError("sample_n不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    data["sample_n"] = float(data["sample_n"])
    data["actor"] = actor or data.get("actor") or "system"

    # 齐套闸门 + 占用锁：唯一现行写口在 batch_gate，单事务原子完成
    try:
        return batch_gate.insert_inspection_atomic(data, data["actor"])
    except batch_gate.GateError as exc:
        if exc.code == batch_gate.INSP_DRAFT_GATE:
            # 双轨分流：草稿偷抽影子收旁层只读归档 + 审计账册，现行表零增
            batch_gate.insert_shadow(
                data,
                reject_code=batch_gate.INSP_DRAFT_GATE,
                fingerprint=_shadow_fingerprint(data),
                actor=data["actor"],
            )
        raise


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("qc_inspection", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE qc_inspection SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("qc_inspection", item_id, "status", transition_note("qc_inspection", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def reject_strip(limit: int = 10) -> list[dict[str, Any]]:
    """商检摘要条：草稿偷抽拦阻码置顶，取自旁层影子归档。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT batch_no, reject_code AS code, COUNT(*) AS count, "
            "MAX(created_at) AS last_at "
            "FROM qc_inspection_shadow GROUP BY batch_no, reject_code "
            "ORDER BY last_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {
        "title": "商检抽样",
        "total": len(rows),
        "by_status": by,
        # 拒因写在商检摘要条、拦阻码置顶
        "reject_strip": reject_strip(),
    }


def page_bundle() -> dict[str, Any]:
    return {
        "service": "insp_svc.py",
        "title": "商检抽样",
        "table": "qc_inspection",
        "summary": summarize(),
        "note": "商检抽样写口只服务本工序；下游可读须走 batch_gate 联读。",
    }


def batch_cross_snapshot(batch_no: str) -> dict[str, Any]:
    with connect() as conn:
        pile = conn.execute("SELECT * FROM pile_batch WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        intake = None
        if pile:
            intake = conn.execute("SELECT * FROM leaf_intake WHERE intake_no=? ORDER BY id DESC LIMIT 1", (pile["intake_no"],)).fetchone()
        turn = conn.execute("SELECT * FROM turn_log WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        climate = conn.execute("SELECT * FROM climate_patrol WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        moisture = conn.execute("SELECT * FROM moisture_test WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        judge = conn.execute("SELECT * FROM ferment_judge WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        store = conn.execute("SELECT * FROM dry_store WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        blend = conn.execute("SELECT * FROM blend_seal WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
    return {
        "batch_no": batch_no,
        "intake": dict(intake) if intake else None,
        "pile": dict(pile) if pile else None,
        "turn": dict(turn) if turn else None,
        "climate": dict(climate) if climate else None,
        "moisture": dict(moisture) if moisture else None,
        "judge": dict(judge) if judge else None,
        "store": dict(store) if store else None,
        "blend": dict(blend) if blend else None,
    }


def retort_check_01() -> str:
    """釜台值班核对 1：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对1 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_02() -> str:
    """釜台值班核对 2：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对2 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_03() -> str:
    """釜台值班核对 3：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对3 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_04() -> str:
    """釜台值班核对 4：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对4 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_05() -> str:
    """釜台值班核对 5：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对5 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_06() -> str:
    """釜台值班核对 6：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对6 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_07() -> str:
    """釜台值班核对 7：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对7 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_08() -> str:
    """釜台值班核对 8：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对8 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_09() -> str:
    """釜台值班核对 9：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对9 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_10() -> str:
    """釜台值班核对 10：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对10 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_11() -> str:
    """釜台值班核对 11：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对11 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_12() -> str:
    """釜台值班核对 12：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对12 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_13() -> str:
    """釜台值班核对 13：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对13 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_14() -> str:
    """釜台值班核对 14：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对14 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_15() -> str:
    """釜台值班核对 15：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对15 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_16() -> str:
    """釜台值班核对 16：商检抽样与邻工序对照。"""
    s = summarize()
    return '商检抽样核对16 total=' + str(s['total']) + ' by=' + str(s['by_status'])


def retort_bundle() -> list[str]:
    return [fn() for fn in [retort_check_01, retort_check_02, retort_check_03, retort_check_04, retort_check_05, retort_check_06, retort_check_07, retort_check_08, retort_check_09, retort_check_10, retort_check_11, retort_check_12, retort_check_13, retort_check_14, retort_check_15, retort_check_16]]
