"""CRUD API router for the 6-order event-print SQLite suite (#22, #25, #26, #27, #28, #29)."""
from __future__ import annotations

import json
import sqlite3
from decimal import Decimal
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..db import get_conn, init_db, now_iso, get_overview, rows_to_dicts
from ..engines.quote_engine import amount_to_rmb_upper, money

router = APIRouter(prefix="/api")


def _get_default_project_id(conn: sqlite3.Connection, order_no: str) -> int:
    row = conn.execute(
        "SELECT id FROM projects WHERE order_no = ? ORDER BY id LIMIT 1", (order_no,)
    ).fetchone()
    if row:
        return int(row["id"])
    row = conn.execute("SELECT id FROM projects ORDER BY id LIMIT 1").fetchone()
    if not row:
        raise HTTPException(400, "尚未初始化任何项目")
    return int(row["id"])


def _safe_money_str(value: str | float | int) -> str:
    try:
        return f"{money(Decimal(str(value))):.2f}"
    except Exception as exc:
        raise HTTPException(422, f"金额格式无效: {value}") from exc


# ---------- Schemas ----------

class ProjectIn(BaseModel):
    code: str = Field(..., min_length=1, max_length=32)
    order_no: str = Field(..., min_length=1, max_length=8)
    title: str = Field(..., min_length=1, max_length=120)
    venue: str = Field("", max_length=80)
    status: str = Field("active", max_length=24)
    brief: str = Field("", max_length=500)
    theme: str = Field("", max_length=80)
    width_m: float = Field(18.0, gt=0, le=500)
    depth_m: float = Field(25.0, gt=0, le=500)
    guest_count: int = Field(96, ge=1, le=10000)
    tax_rate: str = Field("0.06", max_length=12)
    notes: str = Field("", max_length=500)


class ProjectPatch(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=120)
    venue: Optional[str] = Field(None, max_length=80)
    status: Optional[str] = Field(None, max_length=24)
    brief: Optional[str] = Field(None, max_length=500)
    theme: Optional[str] = Field(None, max_length=80)
    width_m: Optional[float] = Field(None, gt=0, le=500)
    depth_m: Optional[float] = Field(None, gt=0, le=500)
    guest_count: Optional[int] = Field(None, ge=1, le=10000)
    tax_rate: Optional[str] = Field(None, max_length=12)
    notes: Optional[str] = Field(None, max_length=500)


class QuoteRecordIn(BaseModel):
    project_id: Optional[int] = None
    label: str = Field(..., min_length=1, max_length=120)
    net_amount: str = Field(..., max_length=24)
    tax_rate: str = Field("0.06", max_length=12)
    tax_amount: Optional[str] = Field(None, max_length=24)
    total_amount: Optional[str] = Field(None, max_length=24)
    rmb_upper: Optional[str] = Field(None, max_length=120)
    issue_count: int = Field(0, ge=0, le=9999)
    payload: dict[str, Any] = Field(default_factory=dict)


class MaterialIn(BaseModel):
    project_id: Optional[int] = None
    point_code: str = Field(..., min_length=1, max_length=16)
    sku: str = Field("", max_length=24)
    name: str = Field(..., min_length=1, max_length=80)
    category: str = Field("通用物料", max_length=40)
    width_m: float = Field(1.0, gt=0, le=200)
    height_m: float = Field(1.0, gt=0, le=200)
    qty: int = Field(1, ge=1, le=10000)
    unit: str = Field("件", max_length=12)
    unit_price: str = Field("0.00", max_length=24)
    bleed_mm: int = Field(3, ge=0, le=20)
    status: str = Field("待制作", max_length=24)


class MaterialPatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=80)
    qty: Optional[int] = Field(None, ge=1, le=10000)
    unit_price: Optional[str] = Field(None, max_length=24)
    status: Optional[str] = Field(None, max_length=24)
    bleed_mm: Optional[int] = Field(None, ge=0, le=20)


class CheckinIn(BaseModel):
    project_id: Optional[int] = None
    point_code: str = Field(..., min_length=1, max_length=16)
    point_name: str = Field(..., min_length=1, max_length=80)
    status: str = Field("缺项", max_length=24)
    diff_score: int = Field(0, ge=0, le=255)
    diff_blocks: int = Field(0, ge=0, le=144)
    reviewer_note: str = Field("", max_length=300)


class CheckinPatch(BaseModel):
    point_name: Optional[str] = Field(None, min_length=1, max_length=80)
    status: Optional[str] = Field(None, max_length=24)
    diff_score: Optional[int] = Field(None, ge=0, le=255)
    diff_blocks: Optional[int] = Field(None, ge=0, le=144)
    reviewer_note: Optional[str] = Field(None, max_length=300)


class PrepressIn(BaseModel):
    project_id: Optional[int] = None
    file_code: str = Field(..., min_length=1, max_length=32)
    title: str = Field(..., min_length=1, max_length=100)
    width_mm: float = Field(..., ge=10, le=2000)
    height_mm: float = Field(..., ge=10, le=2000)
    bleed_mm: float = Field(3.0, ge=0, le=20)
    material: str = Field(..., min_length=1, max_length=60)
    dpi: int = Field(300, ge=72, le=2400)
    check_status: str = Field("通过", max_length=24)
    notes: str = Field("", max_length=300)


class PrepressPatch(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=100)
    dpi: Optional[int] = Field(None, ge=72, le=2400)
    bleed_mm: Optional[float] = Field(None, ge=0, le=20)
    check_status: Optional[str] = Field(None, max_length=24)
    notes: Optional[str] = Field(None, max_length=300)


class AigcCheckIn(BaseModel):
    project_id: Optional[int] = None
    file_name: str = Field(..., min_length=1, max_length=120)
    media_format: str = Field("PNG", max_length=16)
    explicit_hit: bool = False
    implicit_meta: str = Field("", max_length=300)
    source_origin: str = Field("自绘示例", max_length=80)
    ai_label: str = Field("AI 生成", max_length=40)
    review_status: str = Field("已登记", max_length=24)
    notes: str = Field("", max_length=300)


class AigcCheckPatch(BaseModel):
    explicit_hit: Optional[bool] = None
    implicit_meta: Optional[str] = Field(None, max_length=300)
    ai_label: Optional[str] = Field(None, max_length=40)
    review_status: Optional[str] = Field(None, max_length=24)
    notes: Optional[str] = Field(None, max_length=300)


class CulturalDesignIn(BaseModel):
    project_id: Optional[int] = None
    design_code: str = Field(..., min_length=1, max_length=32)
    theme: str = Field(..., min_length=1, max_length=80)
    motif: str = Field(..., min_length=1, max_length=60)
    palette: str = Field("街巷原色", max_length=40)
    product_type: str = Field(..., min_length=1, max_length=40)
    width_mm: float = Field(..., ge=10, le=1000)
    height_mm: float = Field(..., ge=10, le=1000)
    bleed_mm: float = Field(3.0, ge=0, le=20)
    material: str = Field(..., min_length=1, max_length=60)
    ai_mark: str = Field("AI 生成 · 原创几何", max_length=60)
    source_note: str = Field("", max_length=300)


class CulturalDesignPatch(BaseModel):
    palette: Optional[str] = Field(None, max_length=40)
    material: Optional[str] = Field(None, max_length=60)
    source_note: Optional[str] = Field(None, max_length=300)


# ---------- System / DB endpoints ----------

@router.get("/health")
def health():
    ov = get_overview()
    return {
        "status": "ok",
        "service": "02-event-print",
        "orders": ov["orders"],
        "database": ov["database"],
        "journal_mode": ov["journal_mode"],
        "foreign_keys": ov["foreign_keys"],
        "total_rows": ov["total_rows"],
    }


@router.get("/db/overview")
def db_overview():
    return get_overview()


@router.post("/db/seed")
def db_seed():
    counts = init_db(force_seed=True)
    return {"status": "seeded", "tables": counts, "total_rows": sum(counts.values())}


# ---------- Helper for generic patch ----------

def _apply_patch(conn: sqlite3.Connection, table: str, row_id: int, updates: dict[str, Any], touch_updated: bool = False):
    cleaned = {k: v for k, v in updates.items() if v is not None}
    if not cleaned:
        raise HTTPException(400, "未提供需要更新的字段")
    if touch_updated:
        cleaned["updated_at"] = now_iso()
    sets = ", ".join(f"{k} = ?" for k in cleaned)
    cur = conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*cleaned.values(), row_id))
    if cur.rowcount == 0:
        raise HTTPException(404, f"记录 #{row_id} 不存在")
    return dict(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone())


# ---------- Projects CRUD ----------

@router.get("/projects")
def list_projects(order_no: Optional[str] = Query(None)):
    with get_conn() as conn:
        if order_no:
            rows = conn.execute("SELECT * FROM projects WHERE order_no = ? ORDER BY id", (order_no,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM projects ORDER BY order_no, id").fetchall()
        return {"items": rows_to_dicts(rows)}


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn):
    ts = now_iso()
    with get_conn() as conn:
        try:
            cur = conn.execute(
                """INSERT INTO projects
                   (code, order_no, title, venue, status, brief, theme, width_m, depth_m, guest_count, tax_rate, notes, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (body.code, body.order_no, body.title, body.venue, body.status, body.brief,
                 body.theme, body.width_m, body.depth_m, body.guest_count, body.tax_rate, body.notes, ts, ts),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, f"项目编号 {body.code} 已存在") from exc
        return dict(conn.execute("SELECT * FROM projects WHERE id = ?", (cur.lastrowid,)).fetchone())


@router.get("/projects/{project_id}")
def get_project(project_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            raise HTTPException(404, "项目不存在")
        return dict(row)


@router.patch("/projects/{project_id}")
def update_project(project_id: int, body: ProjectPatch):
    with get_conn() as conn:
        return _apply_patch(conn, "projects", project_id, body.model_dump(exclude_unset=True), touch_updated=True)


@router.delete("/projects/{project_id}")
def delete_project(project_id: int):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "项目不存在")
        return {"deleted": project_id}


# ---------- Quote Records CRUD (#27) ----------

@router.get("/quotes")
def list_quotes(project_id: Optional[int] = Query(None)):
    with get_conn() as conn:
        if project_id is not None:
            rows = conn.execute(
                "SELECT * FROM quote_records WHERE project_id = ? ORDER BY id DESC", (project_id,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM quote_records ORDER BY id DESC").fetchall()
        return {"items": rows_to_dicts(rows)}


@router.post("/quotes", status_code=201)
def create_quote(body: QuoteRecordIn):
    net = Decimal(_safe_money_str(body.net_amount))
    try:
        rate = Decimal(body.tax_rate)
    except Exception as exc:
        raise HTTPException(422, "税率格式无效") from exc
    if not Decimal("0") <= rate <= Decimal("1"):
        raise HTTPException(422, "税率须在 0 到 1 之间")
    tax = Decimal(_safe_money_str(body.tax_amount)) if body.tax_amount is not None else money(net * rate)
    total = Decimal(_safe_money_str(body.total_amount)) if body.total_amount is not None else money(net + tax)
    upper = body.rmb_upper if body.rmb_upper is not None else (
        amount_to_rmb_upper(total) if Decimal("0") <= total < Decimal(10**16) else ""
    )
    ts = now_iso()
    with get_conn() as conn:
        pid = body.project_id if body.project_id is not None else _get_default_project_id(conn, "27")
        try:
            cur = conn.execute(
                """INSERT INTO quote_records
                   (project_id, label, net_amount, tax_rate, tax_amount, total_amount, rmb_upper, issue_count, payload_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (pid, body.label, f"{net:.2f}", str(rate), f"{tax:.2f}", f"{total:.2f}",
                 upper, body.issue_count, json.dumps(body.payload, ensure_ascii=False), ts),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(400, "关联项目不存在") from exc
        return dict(conn.execute("SELECT * FROM quote_records WHERE id = ?", (cur.lastrowid,)).fetchone())


@router.delete("/quotes/{quote_id}")
def delete_quote(quote_id: int):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM quote_records WHERE id = ?", (quote_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "报价记录不存在")
        return {"deleted": quote_id}


# ---------- Materials CRUD (#26 / #27) ----------

def _calc_subtotal(width_m: float, height_m: float, qty: int, unit: str, unit_price: str) -> str:
    price = Decimal(_safe_money_str(unit_price))
    if unit == "㎡":
        basis = Decimal(str(width_m)) * Decimal(str(height_m)) * Decimal(qty)
    elif unit == "延米":
        basis = Decimal(str(width_m)) * Decimal(qty)
    else:
        basis = Decimal(qty)
    return f"{money(basis * price):.2f}"


@router.get("/materials")
def list_materials(project_id: Optional[int] = Query(None)):
    with get_conn() as conn:
        if project_id is not None:
            rows = conn.execute(
                "SELECT * FROM materials WHERE project_id = ? ORDER BY point_code, id", (project_id,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM materials ORDER BY project_id, point_code, id").fetchall()
        return {"items": rows_to_dicts(rows)}


@router.post("/materials", status_code=201)
def create_material(body: MaterialIn):
    price_str = _safe_money_str(body.unit_price)
    subtotal = _calc_subtotal(body.width_m, body.height_m, body.qty, body.unit, price_str)
    ts = now_iso()
    with get_conn() as conn:
        pid = body.project_id if body.project_id is not None else _get_default_project_id(conn, "26")
        try:
            cur = conn.execute(
                """INSERT INTO materials
                   (project_id, point_code, sku, name, category, width_m, height_m, qty, unit, unit_price, subtotal, bleed_mm, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (pid, body.point_code, body.sku, body.name, body.category, body.width_m, body.height_m,
                 body.qty, body.unit, price_str, subtotal, body.bleed_mm, body.status, ts),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(400, "关联项目不存在") from exc
        return dict(conn.execute("SELECT * FROM materials WHERE id = ?", (cur.lastrowid,)).fetchone())


@router.patch("/materials/{mat_id}")
def update_material(mat_id: int, body: MaterialPatch):
    with get_conn() as conn:
        existing = conn.execute("SELECT * FROM materials WHERE id = ?", (mat_id,)).fetchone()
        if not existing:
            raise HTTPException(404, "物料记录不存在")
        data = body.model_dump(exclude_unset=True)
        qty = data.get("qty", existing["qty"])
        price = _safe_money_str(data.get("unit_price", existing["unit_price"]))
        if "unit_price" in data:
            data["unit_price"] = price
        data["subtotal"] = _calc_subtotal(existing["width_m"], existing["height_m"], qty, existing["unit"], price)
        return _apply_patch(conn, "materials", mat_id, data)


@router.delete("/materials/{mat_id}")
def delete_material(mat_id: int):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM materials WHERE id = ?", (mat_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "物料记录不存在")
        return {"deleted": mat_id}


# ---------- Checkins CRUD (#28) ----------

@router.get("/checkins")
def list_checkins(status: Optional[str] = Query(None)):
    with get_conn() as conn:
        if status:
            rows = conn.execute("SELECT * FROM checkins WHERE status = ? ORDER BY point_code, id", (status,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM checkins ORDER BY point_code, id").fetchall()
        return {"items": rows_to_dicts(rows)}


@router.post("/checkins", status_code=201)
def create_checkin(body: CheckinIn):
    ts = now_iso()
    checked_at = ts if body.status != "缺项" else ""
    with get_conn() as conn:
        pid = body.project_id if body.project_id is not None else _get_default_project_id(conn, "28")
        try:
            cur = conn.execute(
                """INSERT INTO checkins
                   (project_id, point_code, point_name, status, diff_score, diff_blocks, reviewer_note, checked_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (pid, body.point_code, body.point_name, body.status, body.diff_score,
                 body.diff_blocks, body.reviewer_note, checked_at, ts),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(400, "关联项目不存在") from exc
        return dict(conn.execute("SELECT * FROM checkins WHERE id = ?", (cur.lastrowid,)).fetchone())


@router.patch("/checkins/{checkin_id}")
def update_checkin(checkin_id: int, body: CheckinPatch):
    with get_conn() as conn:
        data = body.model_dump(exclude_unset=True)
        if data.get("status") and data["status"] != "缺项":
            data["checked_at"] = now_iso()
        return _apply_patch(conn, "checkins", checkin_id, data, touch_updated=True)


@router.delete("/checkins/{checkin_id}")
def delete_checkin(checkin_id: int):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM checkins WHERE id = ?", (checkin_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "打卡记录不存在")
        return {"deleted": checkin_id}


# ---------- Prepress Records CRUD (#29) ----------

@router.get("/prepress")
def list_prepress():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM prepress_records ORDER BY file_code, id").fetchall()
        return {"items": rows_to_dicts(rows)}


@router.post("/prepress", status_code=201)
def create_prepress(body: PrepressIn):
    ts = now_iso()
    with get_conn() as conn:
        pid = body.project_id if body.project_id is not None else _get_default_project_id(conn, "29")
        try:
            cur = conn.execute(
                """INSERT INTO prepress_records
                   (project_id, file_code, title, width_mm, height_mm, bleed_mm, material, dpi, check_status, notes, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (pid, body.file_code, body.title, body.width_mm, body.height_mm, body.bleed_mm,
                 body.material, body.dpi, body.check_status, body.notes, ts),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, f"文件编号 {body.file_code} 已存在或项目不存在") from exc
        return dict(conn.execute("SELECT * FROM prepress_records WHERE id = ?", (cur.lastrowid,)).fetchone())


@router.patch("/prepress/{record_id}")
def update_prepress(record_id: int, body: PrepressPatch):
    with get_conn() as conn:
        return _apply_patch(conn, "prepress_records", record_id, body.model_dump(exclude_unset=True))


@router.delete("/prepress/{record_id}")
def delete_prepress(record_id: int):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM prepress_records WHERE id = ?", (record_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "印前记录不存在")
        return {"deleted": record_id}


# ---------- AIGC Checks CRUD (#25) ----------

@router.get("/aigc-checks")
def list_aigc_checks():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM aigc_checks ORDER BY id DESC").fetchall()
        return {"items": rows_to_dicts(rows)}


@router.post("/aigc-checks", status_code=201)
def create_aigc_check(body: AigcCheckIn):
    ts = now_iso()
    with get_conn() as conn:
        pid = body.project_id if body.project_id is not None else _get_default_project_id(conn, "25")
        try:
            cur = conn.execute(
                """INSERT INTO aigc_checks
                   (project_id, file_name, media_format, explicit_hit, implicit_meta, source_origin, ai_label, review_status, notes, checked_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (pid, body.file_name, body.media_format, 1 if body.explicit_hit else 0,
                 body.implicit_meta, body.source_origin, body.ai_label, body.review_status, body.notes, ts),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, f"文件 {body.file_name} 登记记录已存在") from exc
        return dict(conn.execute("SELECT * FROM aigc_checks WHERE id = ?", (cur.lastrowid,)).fetchone())


@router.patch("/aigc-checks/{record_id}")
def update_aigc_check(record_id: int, body: AigcCheckPatch):
    data = body.model_dump(exclude_unset=True)
    if "explicit_hit" in data and data["explicit_hit"] is not None:
        data["explicit_hit"] = 1 if data["explicit_hit"] else 0
    with get_conn() as conn:
        return _apply_patch(conn, "aigc_checks", record_id, data)


@router.delete("/aigc-checks/{record_id}")
def delete_aigc_check(record_id: int):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM aigc_checks WHERE id = ?", (record_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "AIGC 检查记录不存在")
        return {"deleted": record_id}


# ---------- Cultural Designs CRUD (#22) ----------

@router.get("/cultural-designs")
def list_cultural_designs(theme: Optional[str] = Query(None)):
    with get_conn() as conn:
        if theme:
            rows = conn.execute(
                "SELECT * FROM cultural_designs WHERE theme LIKE ? ORDER BY design_code, id",
                (f"%{theme}%",),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM cultural_designs ORDER BY design_code, id").fetchall()
        return {"items": rows_to_dicts(rows)}


@router.post("/cultural-designs", status_code=201)
def create_cultural_design(body: CulturalDesignIn):
    ts = now_iso()
    with get_conn() as conn:
        pid = body.project_id if body.project_id is not None else _get_default_project_id(conn, "22")
        try:
            cur = conn.execute(
                """INSERT INTO cultural_designs
                   (project_id, design_code, theme, motif, palette, product_type, width_mm, height_mm, bleed_mm, material, ai_mark, source_note, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (pid, body.design_code, body.theme, body.motif, body.palette, body.product_type,
                 body.width_mm, body.height_mm, body.bleed_mm, body.material, body.ai_mark, body.source_note, ts),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, f"设计编号 {body.design_code} 已存在") from exc
        return dict(conn.execute("SELECT * FROM cultural_designs WHERE id = ?", (cur.lastrowid,)).fetchone())


@router.patch("/cultural-designs/{design_id}")
def update_cultural_design(design_id: int, body: CulturalDesignPatch):
    with get_conn() as conn:
        return _apply_patch(conn, "cultural_designs", design_id, body.model_dump(exclude_unset=True))


@router.delete("/cultural-designs/{design_id}")
def delete_cultural_design(design_id: int):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM cultural_designs WHERE id = ?", (design_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "文创方案不存在")
        return {"deleted": design_id}
