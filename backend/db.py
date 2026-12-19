"""SQLite persistence layer (stdlib sqlite3, WAL mode, foreign keys, idempotent demo seed)."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "saig_event_print.db"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    order_no TEXT NOT NULL,
    title TEXT NOT NULL,
    venue TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    brief TEXT NOT NULL DEFAULT '',
    theme TEXT NOT NULL DEFAULT '',
    width_m REAL NOT NULL DEFAULT 18.0,
    depth_m REAL NOT NULL DEFAULT 25.0,
    guest_count INTEGER NOT NULL DEFAULT 96,
    tax_rate TEXT NOT NULL DEFAULT '0.06',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quote_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    label TEXT NOT NULL,
    net_amount TEXT NOT NULL,
    tax_rate TEXT NOT NULL DEFAULT '0.06',
    tax_amount TEXT NOT NULL,
    total_amount TEXT NOT NULL,
    rmb_upper TEXT NOT NULL DEFAULT '',
    issue_count INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    point_code TEXT NOT NULL,
    sku TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '通用物料',
    width_m REAL NOT NULL DEFAULT 1.0,
    height_m REAL NOT NULL DEFAULT 1.0,
    qty INTEGER NOT NULL DEFAULT 1,
    unit TEXT NOT NULL DEFAULT '件',
    unit_price TEXT NOT NULL DEFAULT '0.00',
    subtotal TEXT NOT NULL DEFAULT '0.00',
    bleed_mm INTEGER NOT NULL DEFAULT 3,
    status TEXT NOT NULL DEFAULT '待制作',
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS checkins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    point_code TEXT NOT NULL,
    point_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT '缺项',
    diff_score INTEGER NOT NULL DEFAULT 0,
    diff_blocks INTEGER NOT NULL DEFAULT 0,
    reviewer_note TEXT NOT NULL DEFAULT '',
    checked_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS prepress_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    file_code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    width_mm REAL NOT NULL,
    height_mm REAL NOT NULL,
    bleed_mm REAL NOT NULL DEFAULT 3.0,
    material TEXT NOT NULL,
    dpi INTEGER NOT NULL DEFAULT 300,
    check_status TEXT NOT NULL DEFAULT '通过',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS aigc_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    file_name TEXT NOT NULL UNIQUE,
    media_format TEXT NOT NULL DEFAULT 'PNG',
    explicit_hit INTEGER NOT NULL DEFAULT 0,
    implicit_meta TEXT NOT NULL DEFAULT '',
    source_origin TEXT NOT NULL DEFAULT '自绘示例',
    ai_label TEXT NOT NULL DEFAULT 'AI 生成',
    review_status TEXT NOT NULL DEFAULT '已登记',
    notes TEXT NOT NULL DEFAULT '',
    checked_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS cultural_designs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    design_code TEXT NOT NULL UNIQUE,
    theme TEXT NOT NULL,
    motif TEXT NOT NULL,
    palette TEXT NOT NULL DEFAULT '街巷原色',
    product_type TEXT NOT NULL,
    width_mm REAL NOT NULL,
    height_mm REAL NOT NULL,
    bleed_mm REAL NOT NULL DEFAULT 3.0,
    material TEXT NOT NULL,
    ai_mark TEXT NOT NULL DEFAULT 'AI 生成 · 原创几何',
    source_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_quote_project ON quote_records(project_id);
CREATE INDEX IF NOT EXISTS idx_materials_project ON materials(project_id);
CREATE INDEX IF NOT EXISTS idx_checkins_project ON checkins(project_id);
CREATE INDEX IF NOT EXISTS idx_prepress_project ON prepress_records(project_id);
CREATE INDEX IF NOT EXISTS idx_aigc_project ON aigc_checks(project_id);
CREATE INDEX IF NOT EXISTS idx_cultural_project ON cultural_designs(project_id);
"""

TABLE_NAMES = (
    "projects",
    "quote_records",
    "materials",
    "checkins",
    "prepress_records",
    "aigc_checks",
    "cultural_designs",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def get_db_path() -> Path:
    custom = os.environ.get("SAIG_DB_PATH")
    path = Path(custom) if custom else DEFAULT_DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(get_db_path()), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    init_db()
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


_initialized_paths: set[str] = set()


def init_db(force_seed: bool = False) -> dict[str, int]:
    db_path = get_db_path()
    key = str(db_path.resolve())
    with connect() as conn:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
        if force_seed or key not in _initialized_paths:
            seed_if_empty(conn)
            conn.commit()
            _initialized_paths.add(key)
        return _table_counts(conn)


def _table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in TABLE_NAMES:
        counts[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    return counts


def seed_if_empty(conn: sqlite3.Connection) -> dict[str, int]:
    """Idempotently seed demo records for all 6 orders (#22, #25, #26, #27, #28, #29)."""
    ts = now_iso()

    project_seeds = [
        ("PRJ-22", "22", "老街文创图案设计助手 · 江岸系列", "黎黄陂路", "active",
         "输入街巷主题出 3 套原创几何图案，套用于明信片、帆布袋印区和冰箱贴。", "黎黄陂路", 1.0, 1.0, 1, "0.06", "自拟演示项目，不复刻历史建筑原貌。"),
        ("PRJ-25", "25", "AIGC 作品标识和版权自查批次", "线上审核", "active",
         "检查画面显式 AI 标识、读取/写入隐式元数据并登记素材来源。", "江岸文创审核", 1.0, 1.0, 1, "0.06", "工具不得用于去除他人标识。"),
        ("PRJ-26", "26", "江畔展厅 · 活动布置方案", "江畔展厅", "active",
         "品牌发布、嘉宾签到、合影与交流，主视觉面向来宾。", "碧江 · 暖金", 18.0, 25.0, 96, "0.06", "效果图须标注“示意”。"),
        ("PRJ-27", "27", "蜂鸟创意 · 物料报价自动核算", "江岸区活动布置", "active",
         "按点位清单、标准价格表与约定税率核算面积/数量/税额/大写。", "蜂鸟基准报价", 18.0, 25.0, 96, "0.06", "历史报价单不外传，当前为自拟数据。"),
        ("PRJ-28", "28", "江畔展厅 · 施工进度与现场验收", "江畔展厅", "active",
         "师傅按点位拍照打卡，自动对照参考图判断已完成/缺项/不符待核。", "现场施工批次", 18.0, 25.0, 96, "0.06", "照片只用于项目内部。"),
        ("PRJ-29", "29", "江城十景 · 设计稿一键出印刷文件", "本地印前中心", "active",
         "按编号匹配设计稿和尺寸表，输出带 3 mm 出血、裁切线与材质标注的 PDF。", "江城十景", 1.0, 1.0, 1, "0.06", "设计稿仅本地处理，不外传。"),
    ]
    for row in project_seeds:
        conn.execute(
            """INSERT OR IGNORE INTO projects
               (code, order_no, title, venue, status, brief, theme, width_m, depth_m, guest_count, tax_rate, notes, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (*row, ts, ts),
        )

    pid = {
        r["code"]: int(r["id"])
        for r in conn.execute("SELECT id, code FROM projects").fetchall()
    }

    if conn.execute("SELECT COUNT(*) FROM quote_records").fetchone()[0] == 0:
        conn.execute(
            """INSERT INTO quote_records
               (project_id, label, net_amount, tax_rate, tax_amount, total_amount, rmb_upper, issue_count, payload_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                pid["PRJ-27"],
                "基准示例报价单（12 点位 / 15 明细）",
                "11482.73",
                "0.06",
                "688.96",
                "12171.69",
                "壹万贰仟壹佰柒拾壹元陆角玖分",
                0,
                json.dumps({"source": "baseline", "points": 12, "lines": 15}, ensure_ascii=False),
                ts,
            ),
        )
        conn.execute(
            """INSERT INTO quote_records
               (project_id, label, net_amount, tax_rate, tax_amount, total_amount, rmb_upper, issue_count, payload_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                pid["PRJ-27"],
                "含 5 处典型错漏演练版（待修复）",
                "11520.00",
                "0.03",
                "345.60",
                "11865.60",
                "壹万壹仟捌佰陆拾伍圆陆角",
                5,
                json.dumps({"source": "drill", "note": "演示用 5 处典型错漏"}, ensure_ascii=False),
                ts,
            ),
        )

    if conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == 0:
        mat_rows = [
            (pid["PRJ-26"], "P01", "M01", "舞台主画面", "主视觉", 10.0, 3.0, 1, "㎡", "88.00", "2640.00", 3, "待出图"),
            (pid["PRJ-26"], "P02", "M10", "低台地毯", "地面布置", 10.0, 3.0, 1, "㎡", "32.00", "960.00", 0, "已确认"),
            (pid["PRJ-26"], "P03", "M11", "来宾座椅", "家具租赁", 0.5, 0.5, 96, "件", "19.00", "1824.00", 0, "已确认"),
            (pid["PRJ-26"], "P04", "M12", "签到台", "迎宾区", 2.0, 1.0, 1, "套", "480.00", "480.00", 3, "制作中"),
            (pid["PRJ-26"], "P05", "M07", "入口指引立牌", "导视系统", 0.8, 1.8, 2, "套", "169.00", "338.00", 3, "待出图"),
            (pid["PRJ-26"], "P06", "M06", "中轴引导地贴", "地面布置", 17.0, 1.0, 2, "延米", "26.00", "884.00", 3, "待制作"),
            (pid["PRJ-27"], "P01", "M01", "桁架喷绘背景", "主视觉", 5.0, 3.0, 1, "㎡", "85.00", "1275.00", 3, "已核算"),
            (pid["PRJ-27"], "P02", "M03", "签到处写真裱板", "迎宾区", 2.4, 1.2, 2, "㎡", "68.00", "391.68", 3, "已核算"),
        ]
        conn.executemany(
            """INSERT INTO materials
               (project_id, point_code, sku, name, category, width_m, height_m, qty, unit, unit_price, subtotal, bleed_mm, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(*r, ts) for r in mat_rows],
        )

    if conn.execute("SELECT COUNT(*) FROM checkins").fetchone()[0] == 0:
        chk_rows = [
            (pid["PRJ-28"], "P01", "舞台主视觉", "已完成", 8, 2, "画面平直，已对照示意核验。", ts),
            (pid["PRJ-28"], "P02", "签到台", "不符待核", 44, 58, "桌布色调与方案略偏，等待现场复拍。", ts),
            (pid["PRJ-28"], "P03", "市集入口", "缺项", 0, 0, "尚未上传现场打卡图。", ""),
            (pid["PRJ-28"], "P04", "新品展台", "缺项", 0, 0, "尚未上传现场打卡图。", ""),
            (pid["PRJ-28"], "P05", "茶歇区", "待比对", 0, 0, "已拍实景，等待补充参考图。", ts),
            (pid["PRJ-28"], "P06", "出口指引", "缺项", 0, 0, "待安装完成后补拍。", ""),
        ]
        conn.executemany(
            """INSERT INTO checkins
               (project_id, point_code, point_name, status, diff_score, diff_blocks, reviewer_note, checked_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(*r, ts) for r in chk_rows],
        )

    prepress_rows = [
        (pid["PRJ-29"], "HN-01", "东湖春晓 · 明信片", 148, 100, 3, "哑粉纸", 300, "通过", "含四边 3 mm 出血与裁切线。"),
        (pid["PRJ-29"], "HN-02", "黄鹤远眺 · 明信片", 148, 100, 3, "白卡纸", 300, "通过", "分辨率达标 300 ppi。"),
        (pid["PRJ-29"], "HN-03", "江滩晨雾 · 海报", 210, 297, 3, "铜版纸", 300, "通过", "A4 竖版印刷标准。"),
        (pid["PRJ-29"], "HN-04", "里份红砖 · 折页", 210, 148, 3, "哑粉纸", 300, "通过", "色彩模式提示：RGB 样稿。"),
        (pid["PRJ-29"], "HN-05", "两江交汇 · 书签", 55, 160, 3, "特种纸", 300, "通过", "竖版细长裁切已核验。"),
        (pid["PRJ-29"], "HN-06", "轮渡笛声 · 明信片", 148, 100, 3, "白卡纸", 300, "通过", "净尺寸校验通过。"),
        (pid["PRJ-29"], "HN-07", "琴台夜雨 · 帆布袋贴", 220, 260, 3, "棉帆布热转印", 300, "通过", "正面印区含出血 226×266 mm。"),
        (pid["PRJ-29"], "HN-08", "梧桐光影 · 冰箱贴", 65, 65, 3, "磁性背贴", 300, "通过", "方形 65×65 mm 刀模待厂确认。"),
        (pid["PRJ-29"], "HN-09", "江城旧巷 · 贴纸", 90, 90, 3, "不干胶", 300, "通过", "裁切边界预检通过。"),
        (pid["PRJ-29"], "HN-10", "城市书纸 · 扉页", 170, 240, 3, "艺术纸", 300, "通过", "十件齐全，可批量导出。"),
    ]
    for r in prepress_rows:
        conn.execute(
            """INSERT OR IGNORE INTO prepress_records
               (project_id, file_code, title, width_mm, height_mm, bleed_mm, material, dpi, check_status, notes, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (*r, ts),
        )

    aigc_rows = [
        (pid["PRJ-25"], "card-01.png", "PNG", 1, "XMP/PNG tEXt: AIGC-Label=true", "自绘示例", "AI 生成", "已登记", "角落显式标识已检出。"),
        (pid["PRJ-25"], "card-02.jpg", "JPEG", 0, "未检测到隐式标记", "自绘示例", "待人工核验", "待补充", "如属 AI 生成，请补显式与隐式标识。"),
        (pid["PRJ-25"], "card-03.png", "PNG", 1, "PNG tEXt: generator=SAIG-Demo", "自有原创", "AI 辅助生成", "已登记", "元数据写入并回读成功。"),
        (pid["PRJ-25"], "card-04.jpg", "JPEG", 1, "EXIF UserComment: AIGC=true", "自绘示例", "AI 生成", "已登记", "显式与隐式双重标识齐全。"),
        (pid["PRJ-25"], "card-05.png", "PNG", 0, "未检测到隐式标记", "公有领域示例", "非 AI 作品", "已登记", "人工确认属于实拍/矢量素材。"),
    ]
    for r in aigc_rows:
        conn.execute(
            """INSERT OR IGNORE INTO aigc_checks
               (project_id, file_name, media_format, explicit_hit, implicit_meta, source_origin, ai_label, review_status, notes, checked_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (*r, ts),
        )

    design_rows = [
        (pid["PRJ-22"], "JA-01-01", "黎黄陂路", "林荫来信", "街巷原色", "明信片", 148, 100, 3, "350g 白卡", "AI 生成 · 原创几何", "本项目 Canvas 自绘，无外部图片。"),
        (pid["PRJ-22"], "JA-01-02", "黎黄陂路", "林荫来信", "街巷原色", "帆布袋印区", 220, 260, 3, "棉帆布热转印", "AI 生成 · 原创几何", "抽象树叶与街道母题。"),
        (pid["PRJ-22"], "JA-01-03", "黎黄陂路", "林荫来信", "街巷原色", "冰箱贴", 65, 65, 3, "磁性背贴", "AI 生成 · 原创几何", "方形带 3 mm 出血。"),
        (pid["PRJ-22"], "JA-02-01", "黎黄陂路", "窗间光影", "暮色江蓝", "明信片", 148, 100, 3, "350g 白卡", "AI 生成 · 原创几何", "拱券几何抽象意象。"),
        (pid["PRJ-22"], "JA-02-02", "黎黄陂路", "窗间光影", "暮色江蓝", "帆布袋印区", 220, 260, 3, "棉帆布热转印", "AI 生成 · 原创几何", "不复刻具体历史建筑。"),
        (pid["PRJ-22"], "JA-02-03", "黎黄陂路", "窗间光影", "暮色江蓝", "冰箱贴", 65, 65, 3, "磁性背贴", "AI 生成 · 原创几何", "商用前需核验字体许可。"),
        (pid["PRJ-22"], "JA-03-01", "巴公房子", "江上帆影", "秋阳暖调", "明信片", 148, 100, 3, "350g 白卡", "AI 生成 · 原创几何", "水波与帆几何母题。"),
        (pid["PRJ-22"], "JA-03-02", "巴公房子", "江上帆影", "秋阳暖调", "帆布袋印区", 220, 260, 3, "棉帆布热转印", "AI 生成 · 原创几何", "印前需厂方确认热转印色域。"),
        (pid["PRJ-22"], "JA-03-03", "巴公房子", "江上帆影", "秋阳暖调", "冰箱贴", 65, 65, 3, "磁性背贴", "AI 生成 · 原创几何", "含出血 71×71 mm。"),
    ]
    for r in design_rows:
        conn.execute(
            """INSERT OR IGNORE INTO cultural_designs
               (project_id, design_code, theme, motif, palette, product_type, width_mm, height_mm, bleed_mm, material, ai_mark, source_note, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (*r, ts),
        )

    return _table_counts(conn)


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


def get_overview() -> dict[str, Any]:
    with get_conn() as conn:
        counts = _table_counts(conn)
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        foreign_keys = bool(conn.execute("PRAGMA foreign_keys;").fetchone()[0])
        projects = rows_to_dicts(
            conn.execute("SELECT id, code, order_no, title, venue, status FROM projects ORDER BY order_no, id").fetchall()
        )
    return {
        "database": get_db_path().name,
        "journal_mode": journal_mode,
        "foreign_keys": foreign_keys,
        "tables": counts,
        "total_rows": sum(counts.values()),
        "orders": ["22", "25", "26", "27", "28", "29"],
        "projects": projects,
    }
