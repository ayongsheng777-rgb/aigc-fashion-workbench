from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageStat

from backend.config import DATA_ROOT, PROJECTS_ROOT, USD_TO_CNY_RATE, ensure_dirs
from backend.models import (
    SLOT_BY_INDEX,
    SLOT_BY_KEY,
    SLOT_DEFINITIONS,
    SHOT_TEMPLATES,
    TOTAL_ASSET_SLOTS,
)
from backend.pose_library import (
    POSE_MANAGER,
    WAIMAO_PRESET_GROUP_NAME,
    WAIMAO_PRESET_POSES,
)
from backend.providers import _trim_black_letterbox
from backend.security import decrypt_secret, encrypt_secret, mask_secret_hint


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify_name(name: str) -> str:
    cleaned = re.sub(r"[^\w\-\u4e00-\u9fff]+", "_", name.strip())
    return cleaned.strip("_") or "fashion_project"


DEFAULT_CHANNELS: list[dict[str, Any]] = [
    {
        "provider_id": "agent_self",
        "display_name": "MCP 智能体自身生图模型（免配 Key 接力）",
        "phase_status": "agent_relay_ready",
        "phase_badge": "未配云端 Key 时自动启用 · 调用接入 MCP 的智能体自身生图模型",
        "enabled": True,
        "base_url": "mcp://connected-agent-image-model",
        "model_name": "agent-builtin-image-generator",
        "aspect_ratio": "3:4",
        "resolution": "1024x1365",
        "concurrency": 2,
        "unit_price_cny": 0.0,
        "max_ref_images": 10,
        "currency": "CNY",
        "price_range_note": "0 元工作台侧扣费（由接入 MCP 的智能体调用其自身内置生图模型生成并回传质检）",
        "extra_config": {"relay_mode": True},
    },
    {
        "provider_id": "seedream",
        "display_name": "火山方舟 Seedream",
        "phase_status": "phase1_ready",
        "phase_badge": "一期实测接通 · 国内直连人民币计价",
        "enabled": False,
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model_name": "doubao-seedream-4-0-250828",
        "aspect_ratio": "3:4",
        "resolution": "1536x2048",
        "concurrency": 3,
        "unit_price_cny": 0.22,
        "max_ref_images": 10,
        "currency": "CNY",
        "price_range_note": "约 0.12–0.30 元/张（一轮约 3–7 元）",
        "extra_config": {"watermark": False, "response_format": "b64_json"},
    },
    {
        "provider_id": "qwen_image",
        "display_name": "阿里百炼 Qwen-Image",
        "phase_status": "phase1_ready",
        "phase_badge": "一期实测接通 · 多参考图编辑",
        "enabled": False,
        "base_url": "https://dashscope.aliyuncs.com/api/v1",
        "model_name": "qwen-image-edit",
        "aspect_ratio": "3:4",
        "resolution": "1152*1536",
        "concurrency": 2,
        "unit_price_cny": 0.20,
        "max_ref_images": 6,
        "currency": "CNY",
        "price_range_note": "约 0.10–0.50 元/张（一轮约 2–11 元）",
        "extra_config": {},
    },
    {
        "provider_id": "gemini_image",
        "display_name": "Google Gemini Image",
        "phase_status": "phase1_ready",
        "phase_badge": "一期实测接通 · 默认最便宜付费档",
        "enabled": False,
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "model_name": "gemini-2.5-flash-image",
        "aspect_ratio": "3:4",
        "resolution": "1024x1365",
        "concurrency": 3,
        "unit_price_cny": round(0.0335 * USD_TO_CNY_RATE, 3),
        "max_ref_images": 10,
        "currency": "USD",
        "price_range_note": "无免费档需绑卡；默认最便宜档约 $0.67/轮（约 ¥4.9）",
        "extra_config": {"tier": "economy"},
    },
    {
        "provider_id": "openai_gpt_image",
        "display_name": "OpenAI GPT Image",
        "phase_status": "phase3_pending",
        "phase_badge": "配置位预留 · 待接通/待实测（三期）",
        "enabled": False,
        "base_url": "https://api.openai.com/v1",
        "model_name": "gpt-image-1",
        "aspect_ratio": "3:4",
        "resolution": "1024x1536",
        "concurrency": 2,
        "unit_price_cny": round(0.08 * USD_TO_CNY_RATE, 2),
        "max_ref_images": 8,
        "currency": "USD",
        "price_range_note": "约 $0.04–0.25/张（一轮约 $0.8–5，三期实测接通）",
        "extra_config": {"quality": "medium"},
    },
    {
        "provider_id": "custom_openai",
        "display_name": "自定义 OpenAI 兼容多图接口",
        "phase_status": "custom_configurable",
        "phase_badge": "自加第三方 API · 先测再标",
        "enabled": False,
        "base_url": "https://api.example.com/v1",
        "model_name": "custom-multimodal-image",
        "aspect_ratio": "3:4",
        "resolution": "1024x1365",
        "concurrency": 2,
        "unit_price_cny": 0.25,
        "max_ref_images": 8,
        "currency": "CNY",
        "price_range_note": "按你填写的单张预估价核算",
        "extra_config": {"api_mode": "chat_multimodal"},
    },
    {
        "provider_id": "comfyui_local",
        "display_name": "本地 ComfyUI (IP-Adapter)",
        "phase_status": "phase3_pending",
        "phase_badge": "配置位预留 · 三期接通备选（0元电费外）",
        "enabled": False,
        "base_url": "http://127.0.0.1:8188",
        "model_name": "sdxl_ipadapter_fashion_workflow",
        "aspect_ratio": "3:4",
        "resolution": "768x1024",
        "concurrency": 1,
        "unit_price_cny": 0.0,
        "max_ref_images": 4,
        "currency": "CNY",
        "price_range_note": "0 元（2080 8GB 单张数分钟级，三期备选）",
        "extra_config": {"workflow_json": ""},
    },
]


class WorkbenchStore:
    """Manages global workbench config/channels/pose_groups and per-project portable folder + SQLite DB."""

    def __init__(self) -> None:
        ensure_dirs()
        self.global_db_path = DATA_ROOT / "workbench.db"
        self._init_global_db()
        self._migrate_existing_projects()

    def _global_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.global_db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _project_conn(self, project_dir: Path) -> sqlite3.Connection:
        db_file = project_dir / "project.db"
        conn = sqlite3.connect(str(db_file), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_global_db(self) -> None:
        with self._global_conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    project_dir TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS channels (
                    provider_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    phase_status TEXT NOT NULL,
                    phase_badge TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    api_key_cipher TEXT NOT NULL DEFAULT '',
                    key_hint TEXT NOT NULL DEFAULT '',
                    base_url TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    aspect_ratio TEXT NOT NULL DEFAULT '3:4',
                    resolution TEXT NOT NULL DEFAULT '1024x1365',
                    concurrency INTEGER NOT NULL DEFAULT 2,
                    unit_price_cny REAL NOT NULL DEFAULT 0.2,
                    max_ref_images INTEGER NOT NULL DEFAULT 8,
                    currency TEXT NOT NULL DEFAULT 'CNY',
                    price_range_note TEXT NOT NULL DEFAULT '',
                    extra_config_json TEXT NOT NULL DEFAULT '{}',
                    total_spent_cny REAL NOT NULL DEFAULT 0.0,
                    total_images INTEGER NOT NULL DEFAULT 0,
                    last_test_status TEXT NOT NULL DEFAULT '',
                    last_test_at TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS pose_groups (
                    group_name TEXT PRIMARY KEY,
                    description TEXT NOT NULL DEFAULT '',
                    is_builtin INTEGER NOT NULL DEFAULT 0,
                    selections_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pending_confirmations (
                    confirm_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    estimated_cost_cny REAL NOT NULL DEFAULT 0.0,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS activity_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL,
                    level TEXT NOT NULL DEFAULT 'info',
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

            default_settings = {
                "active_project_id": "",
                "default_provider": "agent_self",
                "fallback_providers": [],
                "budget_limit_cny": 20.0,
                "confirmation_mode": "token_auto",
                "anti_ai_style": True,
                "default_aspect_ratio": "3:4",
                "group_provider_overrides": {},
            }
            for k, v in default_settings.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value_json) VALUES (?, ?)",
                    (k, json.dumps(v, ensure_ascii=False)),
                )

            for ch in DEFAULT_CHANNELS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO channels (
                        provider_id, display_name, phase_status, phase_badge, enabled,
                        base_url, model_name, aspect_ratio, resolution, concurrency,
                        unit_price_cny, max_ref_images, currency, price_range_note, extra_config_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ch["provider_id"],
                        ch["display_name"],
                        ch["phase_status"],
                        ch["phase_badge"],
                        1 if ch["enabled"] else 0,
                        ch["base_url"],
                        ch["model_name"],
                        ch["aspect_ratio"],
                        ch["resolution"],
                        ch["concurrency"],
                        ch["unit_price_cny"],
                        ch["max_ref_images"],
                        ch["currency"],
                        ch["price_range_note"],
                        json.dumps(ch["extra_config"], ensure_ascii=False),
                    ),
                )

            # Seed built-in pose combination: 外贸电商姿势组 (preserved from user's 4 uploaded poses)
            waimao_selections = [
                {
                    "poseId": p["poseId"],
                    "poseName": p["poseName"],
                    "system": p["system"],
                    "category": p["category"],
                    "angle": p["angle"],
                    "viewMode": "white",
                }
                for p in WAIMAO_PRESET_POSES
            ]
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO pose_groups (group_name, description, is_builtin, selections_json, created_at, updated_at)
                VALUES (?, ?, 1, ?, ?, ?)
                ON CONFLICT(group_name) DO UPDATE SET
                    description = excluded.description,
                    selections_json = excluded.selections_json,
                    updated_at = excluded.updated_at
                """,
                (
                    WAIMAO_PRESET_GROUP_NAME,
                    "内置默认组合：由上传的 4 个标准外贸电商机位（侧面二角度 / 侧面角度 / 后面特写 / 正面特写）固化而成",
                    json.dumps(waimao_selections, ensure_ascii=False),
                    now,
                    now,
                ),
            )

        if not self.list_projects():
            self.create_project(name="默认服饰拍摄项目")

    def _migrate_existing_projects(self) -> None:
        """Seamlessly upgrade existing 12-slot projects to 8-slot + white-model `pose_selections` schema."""
        with self._global_conn() as conn:
            rows = conn.execute("SELECT project_id, project_dir FROM projects").fetchall()
        for r in rows:
            p_dir = Path(r["project_dir"])
            if not p_dir.exists() or not (p_dir / "project.db").exists():
                continue
            with self._project_conn(p_dir) as pconn:
                # Remove legacy slots 9..12 from asset_slots
                pconn.execute("DELETE FROM asset_slots WHERE slot_index > ?", (TOTAL_ASSET_SLOTS,))
                # Ensure pose_selections table exists per Section 10 spec
                pconn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS pose_selections (
                        position INTEGER PRIMARY KEY,
                        pose_id TEXT NOT NULL,
                        pose_name TEXT NOT NULL,
                        system TEXT NOT NULL,
                        category TEXT NOT NULL,
                        angle TEXT NOT NULL,
                        view_mode TEXT NOT NULL DEFAULT 'white',
                        is_random INTEGER NOT NULL DEFAULT 0,
                        updated_at INTEGER NOT NULL
                    );
                    """
                )
                # Ensure new columns on shots table exist
                existing_cols = {
                    col["name"] for col in pconn.execute("PRAGMA table_info(shots)").fetchall()
                }
                new_cols = [
                    ("pose_id", "TEXT NOT NULL DEFAULT ''"),
                    ("pose_random", "INTEGER NOT NULL DEFAULT 0"),
                    ("pose_tier", "TEXT NOT NULL DEFAULT ''"),
                    ("batch_key", "TEXT NOT NULL DEFAULT ''"),
                    ("base_prompt", "TEXT NOT NULL DEFAULT ''"),
                    ("pose_breakdown_json", "TEXT NOT NULL DEFAULT '{}'"),
                ]
                for cname, cdef in new_cols:
                    if cname not in existing_cols:
                        pconn.execute(f"ALTER TABLE shots ADD COLUMN {cname} {cdef}")

                # Ensure framing & active_pose_group meta keys exist
                pconn.execute(
                    "INSERT OR IGNORE INTO project_meta (key, value_json) VALUES ('framing', '\"full\"')"
                )
                pconn.execute(
                    "INSERT OR IGNORE INTO project_meta (key, value_json) VALUES ('active_pose_group', ?)",
                    (json.dumps(WAIMAO_PRESET_GROUP_NAME, ensure_ascii=False),),
                )
                pconn.execute(
                    "INSERT OR IGNORE INTO project_meta (key, value_json) VALUES ('last_saved_at', ?)",
                    (json.dumps(utc_now_iso()),),
                )

                # If project has no pose_selections yet, initialize to 外贸电商姿势组
                cnt = pconn.execute("SELECT COUNT(*) AS c FROM pose_selections").fetchone()["c"]
                if cnt == 0:
                    ts_ms = int(time.time() * 1000)
                    for idx, wp in enumerate(WAIMAO_PRESET_POSES, start=1):
                        pconn.execute(
                            """
                            INSERT INTO pose_selections (
                                position, pose_id, pose_name, system, category, angle, view_mode, is_random, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, 'white', 0, ?)
                            """,
                            (idx, wp["poseId"], wp["poseName"], wp["system"], wp["category"], wp["angle"], ts_ms),
                        )

    # ---------------- Global Settings & Activity Logs ----------------

    def get_settings(self) -> dict[str, Any]:
        with self._global_conn() as conn:
            rows = conn.execute("SELECT key, value_json FROM settings").fetchall()
        return {r["key"]: json.loads(r["value_json"]) for r in rows}

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._global_conn() as conn:
            for k, v in updates.items():
                if v is not None:
                    conn.execute(
                        "INSERT INTO settings (key, value_json) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json",
                        (k, json.dumps(v, ensure_ascii=False)),
                    )
        return self.get_settings()

    def log_activity(
        self,
        message: str,
        source: str = "system",
        project_id: str = "",
        level: str = "info",
    ) -> None:
        with self._global_conn() as conn:
            conn.execute(
                "INSERT INTO activity_logs (project_id, source, level, message, created_at) VALUES (?, ?, ?, ?, ?)",
                (project_id, source, level, message, utc_now_iso()),
            )

    def get_activity_logs(self, project_id: str | None = None, limit: int = 60) -> list[dict[str, Any]]:
        with self._global_conn() as conn:
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM activity_logs WHERE project_id IN ('', ?) ORDER BY id DESC LIMIT ?",
                    (project_id, limit),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM activity_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # ---------------- Channel Management ----------------

    def list_channels(self, for_mcp: bool = False) -> list[dict[str, Any]]:
        include_mock = os.environ.get("WORKBENCH_ALLOW_MOCK", "") == "1"
        with self._global_conn() as conn:
            rows = conn.execute("SELECT * FROM channels ORDER BY rowid ASC").fetchall()
        items: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            if d["provider_id"] == "mock_demo" and not include_mock:
                continue
            has_key = bool(d.pop("api_key_cipher", ""))
            hint = d.pop("key_hint", "")
            d["enabled"] = bool(d["enabled"])
            d["has_api_key"] = has_key or d["provider_id"] in ("agent_self", "mock_demo", "comfyui_local")
            if not for_mcp:
                d["key_hint"] = hint
            d["extra_config"] = json.loads(d.pop("extra_config_json", "{}") or "{}")
            items.append(d)
        return items

    def get_channel(self, provider_id: str, for_mcp: bool = False) -> dict[str, Any] | None:
        for ch in self.list_channels(for_mcp=for_mcp):
            if ch["provider_id"] == provider_id:
                return ch
        return None

    def get_channel_decrypted_key(self, provider_id: str) -> str:
        with self._global_conn() as conn:
            row = conn.execute(
                "SELECT api_key_cipher FROM channels WHERE provider_id = ?",
                (provider_id,),
            ).fetchone()
        if not row or not row["api_key_cipher"]:
            return ""
        return decrypt_secret(row["api_key_cipher"])

    def update_channel(self, provider_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        current = self.get_channel(provider_id, for_mcp=False)
        if not current:
            raise ValueError(f"未知生图通道: {provider_id}")

        with self._global_conn() as conn:
            if updates.get("clear_key"):
                conn.execute(
                    "UPDATE channels SET api_key_cipher = '', key_hint = '' WHERE provider_id = ?",
                    (provider_id,),
                )
            elif updates.get("api_key"):
                raw_key = str(updates["api_key"]).strip()
                if raw_key:
                    cipher = encrypt_secret(raw_key)
                    hint = mask_secret_hint(raw_key)
                    conn.execute(
                        "UPDATE channels SET api_key_cipher = ?, key_hint = ? WHERE provider_id = ?",
                        (cipher, hint, provider_id),
                    )

            field_map = {
                "enabled": lambda v: 1 if v else 0,
                "base_url": str,
                "model_name": str,
                "aspect_ratio": str,
                "resolution": str,
                "concurrency": lambda v: max(1, min(10, int(v))),
                "unit_price_cny": lambda v: max(0.0, float(v)),
                "max_ref_images": lambda v: max(1, min(16, int(v))),
            }
            for field_name, caster in field_map.items():
                if field_name in updates and updates[field_name] is not None:
                    conn.execute(
                        f"UPDATE channels SET {field_name} = ? WHERE provider_id = ?",
                        (caster(updates[field_name]), provider_id),
                    )
            if "extra_config" in updates and updates["extra_config"] is not None:
                merged = {**current.get("extra_config", {}), **updates["extra_config"]}
                conn.execute(
                    "UPDATE channels SET extra_config_json = ? WHERE provider_id = ?",
                    (json.dumps(merged, ensure_ascii=False), provider_id),
                )

        return self.get_channel(provider_id, for_mcp=False) or {}

    def record_channel_test(self, provider_id: str, status_msg: str) -> None:
        with self._global_conn() as conn:
            conn.execute(
                "UPDATE channels SET last_test_status = ?, last_test_at = ? WHERE provider_id = ?",
                (status_msg, utc_now_iso(), provider_id),
            )

    def add_channel_spend(self, provider_id: str, cost_cny: float) -> None:
        with self._global_conn() as conn:
            conn.execute(
                "UPDATE channels SET total_spent_cny = ROUND(total_spent_cny + ?, 4), total_images = total_images + 1 WHERE provider_id = ?",
                (cost_cny, provider_id),
            )

    # ---------------- Named Pose Combinations (`外贸电商姿势组` & Custom Groups) ----------------

    def list_pose_groups(self) -> list[dict[str, Any]]:
        with self._global_conn() as conn:
            rows = conn.execute("SELECT * FROM pose_groups ORDER BY is_builtin DESC, updated_at DESC").fetchall()
        groups: list[dict[str, Any]] = []
        for r in rows:
            raw_sels = json.loads(r["selections_json"] or "[]")
            normalized = [
                POSE_MANAGER.normalize_selection_readback({**s, "position": idx})
                for idx, s in enumerate(raw_sels, start=1)
            ]
            groups.append(
                {
                    "group_name": r["group_name"],
                    "description": r["description"],
                    "is_builtin": bool(r["is_builtin"]),
                    "pose_count": len(normalized),
                    "selections": normalized,
                    "updated_at": r["updated_at"],
                }
            )
        return groups

    def save_pose_group(self, group_name: str, selections: list[dict[str, Any]], description: str = "") -> dict[str, Any]:
        gname = group_name.strip()
        if not gname:
            raise ValueError("姿势组名称不能为空")
        if len(selections) < 1 or len(selections) > 10:
            raise ValueError("姿势组包含的姿态数量须在 1–10 之间")
        now = utc_now_iso()
        clean_sels = [
            {
                "poseId": s["poseId"],
                "poseName": s["poseName"],
                "system": s["system"],
                "category": s["category"],
                "angle": s["angle"],
                "viewMode": s.get("viewMode", "white") if s.get("viewMode") in ("white", "depth") else "white",
            }
            for s in selections
        ]
        with self._global_conn() as conn:
            existing = conn.execute("SELECT is_builtin FROM pose_groups WHERE group_name = ?", (gname,)).fetchone()
            is_b = int(existing["is_builtin"]) if existing else 0
            conn.execute(
                """
                INSERT INTO pose_groups (group_name, description, is_builtin, selections_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(group_name) DO UPDATE SET
                    description = excluded.description,
                    selections_json = excluded.selections_json,
                    updated_at = excluded.updated_at
                """,
                (gname, description.strip(), is_b, json.dumps(clean_sels, ensure_ascii=False), now, now),
            )
        return next(g for g in self.list_pose_groups() if g["group_name"] == gname)

    def apply_pose_group_to_project(self, project_id: str | None, group_name: str, source: str = "ui") -> list[dict[str, Any]]:
        pid = self.resolve_project_id(project_id)
        grp = next((g for g in self.list_pose_groups() if g["group_name"] == group_name), None)
        if not grp:
            raise ValueError(f"未找到姿势组合: {group_name}")
        saved = self.save_pose_selections(pid, grp["selections"], active_group_name=group_name, source=source)
        return saved

    def delete_pose_group(self, group_name: str) -> list[dict[str, Any]]:
        gname = group_name.strip()
        with self._global_conn() as conn:
            row = conn.execute("SELECT is_builtin FROM pose_groups WHERE group_name = ?", (gname,)).fetchone()
            if not row:
                raise ValueError(f"未找到姿势组合: {gname}")
            if bool(row["is_builtin"]):
                raise ValueError(f"内置默认组合《{gname}》不可删除")
            conn.execute("DELETE FROM pose_groups WHERE group_name = ?", (gname,))
        self.log_activity(f"已删除自选姿势组合《{gname}》", source="pose")
        return self.list_pose_groups()

    # ---------------- Project Creation, Save & Portable Directory Structure ----------------

    def create_project(
        self,
        name: str,
        custom_dir: str | None = None,
        aspect_ratio: str = "3:4",
        budget_limit_cny: float | None = None,
        default_provider: str | None = None,
    ) -> dict[str, Any]:
        project_id = "proj_" + uuid.uuid4().hex[:8]
        now = utc_now_iso()
        if custom_dir and custom_dir.strip():
            proj_dir = Path(custom_dir.strip()).expanduser().resolve()
        else:
            folder_name = f"{slugify_name(name)}_{project_id[-4:]}"
            proj_dir = (PROJECTS_ROOT / folder_name).resolve()

        for sub in [
            proj_dir / "assets",
            proj_dir / "output" / "anchor",
            proj_dir / "output" / "jacket",
            proj_dir / "output" / "tshirt",
            proj_dir / "output" / "jeans",
            proj_dir / "output" / "boots",
            proj_dir / "output" / "fullbody",
            proj_dir / "history",
            proj_dir / "logs",
        ]:
            sub.mkdir(parents=True, exist_ok=True)

        settings = self.get_settings()
        eff_budget = budget_limit_cny if budget_limit_cny is not None else float(settings.get("budget_limit_cny", 20.0))
        eff_provider = default_provider or settings.get("default_provider", "seedream")

        self._init_project_db(
            proj_dir=proj_dir,
            project_id=project_id,
            name=name,
            aspect_ratio=aspect_ratio,
            budget_limit_cny=eff_budget,
            default_provider=eff_provider,
        )

        with self._global_conn() as conn:
            conn.execute(
                "INSERT INTO projects (project_id, name, project_dir, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (project_id, name, str(proj_dir), now, now),
            )
        self.update_settings({"active_project_id": project_id})
        self.save_project_snapshot(project_id)
        self.log_activity(f"创建新项目《{name}》（默认挂载《{WAIMAO_PRESET_GROUP_NAME}》）", source="project", project_id=project_id)
        return self.get_project(project_id)

    def _init_project_db(
        self,
        proj_dir: Path,
        project_id: str,
        name: str,
        aspect_ratio: str,
        budget_limit_cny: float,
        default_provider: str,
    ) -> None:
        now = utc_now_iso()
        ts_ms = int(time.time() * 1000)
        with self._project_conn(proj_dir) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS project_meta (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS asset_slots (
                    slot_index INTEGER PRIMARY KEY,
                    slot_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    role_label TEXT NOT NULL,
                    custom_label TEXT NOT NULL DEFAULT '',
                    character_traits TEXT NOT NULL DEFAULT '',
                    file_name TEXT NOT NULL DEFAULT '',
                    file_rel_path TEXT NOT NULL DEFAULT '',
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    file_size INTEGER NOT NULL DEFAULT 0,
                    health_status TEXT NOT NULL DEFAULT 'missing',
                    health_issues_json TEXT NOT NULL DEFAULT '["尚未导入图片"]',
                    dominant_rgb_json TEXT NOT NULL DEFAULT '[128,128,128]',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pose_selections (
                    position INTEGER PRIMARY KEY,
                    pose_id TEXT NOT NULL,
                    pose_name TEXT NOT NULL,
                    system TEXT NOT NULL,
                    category TEXT NOT NULL,
                    angle TEXT NOT NULL,
                    view_mode TEXT NOT NULL DEFAULT 'white',
                    is_random INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS shots (
                    shot_id TEXT PRIMARY KEY,
                    sort_order INTEGER NOT NULL,
                    group_key TEXT NOT NULL,
                    group_title TEXT NOT NULL,
                    title TEXT NOT NULL,
                    shot_kind TEXT NOT NULL,
                    hero_slot_index INTEGER,
                    pose_slot_index INTEGER NOT NULL,
                    pose_label TEXT NOT NULL,
                    pose_id TEXT NOT NULL DEFAULT '',
                    pose_random INTEGER NOT NULL DEFAULT 0,
                    pose_tier TEXT NOT NULL DEFAULT '',
                    batch_key TEXT NOT NULL DEFAULT '',
                    base_prompt TEXT NOT NULL DEFAULT '',
                    pose_breakdown_json TEXT NOT NULL DEFAULT '{}',
                    is_anchor INTEGER NOT NULL DEFAULT 0,
                    is_pilot_hard3 INTEGER NOT NULL DEFAULT 0,
                    pilot_reason TEXT NOT NULL DEFAULT '',
                    counts_toward_20 INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'pending',
                    output_rel_path TEXT NOT NULL DEFAULT '',
                    version INTEGER NOT NULL DEFAULT 0,
                    provider_id TEXT NOT NULL DEFAULT '',
                    model_name TEXT NOT NULL DEFAULT '',
                    cost_cny REAL NOT NULL DEFAULT 0.0,
                    prompt_text TEXT NOT NULL DEFAULT '',
                    negative_prompt TEXT NOT NULL DEFAULT '',
                    included_refs_json TEXT NOT NULL DEFAULT '[]',
                    dropped_refs_json TEXT NOT NULL DEFAULT '[]',
                    error_reason TEXT NOT NULL DEFAULT '',
                    auto_qc_json TEXT NOT NULL DEFAULT '{}',
                    manual_qc_verdict TEXT NOT NULL DEFAULT 'pending',
                    manual_qc_note TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS shot_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shot_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    archive_rel_path TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    cost_cny REAL NOT NULL,
                    auto_qc_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS spend_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shot_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    provider_id TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    cost_cny REAL NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            meta = {
                "project_id": project_id,
                "name": name,
                "aspect_ratio": aspect_ratio,
                "framing": "full",
                "active_pose_group": WAIMAO_PRESET_GROUP_NAME,
                "budget_limit_cny": budget_limit_cny,
                "round_spent_cny": 0.0,
                "default_provider": default_provider,
                "pipeline_stage": "import",
                "batch_state": "idle",
                "created_at": now,
                "last_saved_at": now,
            }
            for k, v in meta.items():
                conn.execute(
                    "INSERT OR IGNORE INTO project_meta (key, value_json) VALUES (?, ?)",
                    (k, json.dumps(v, ensure_ascii=False)),
                )

            for s in SLOT_DEFINITIONS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO asset_slots (
                        slot_index, slot_key, title, role_label, custom_label, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (s.slot_index, s.slot_key, s.title, s.role_label, s.default_product_name, now),
                )

            # Default pose_selections: 外贸电商姿势组 (4 poses)
            for idx, wp in enumerate(WAIMAO_PRESET_POSES, start=1):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO pose_selections (
                        position, pose_id, pose_name, system, category, angle, view_mode, is_random, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'white', 0, ?)
                    """,
                    (idx, wp["poseId"], wp["poseName"], wp["system"], wp["category"], wp["angle"], ts_ms),
                )

            for order, t in enumerate(SHOT_TEMPLATES, start=1):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO shots (
                        shot_id, sort_order, group_key, group_title, title, shot_kind,
                        hero_slot_index, pose_slot_index, pose_label, is_anchor,
                        is_pilot_hard3, pilot_reason, counts_toward_20, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        t.shot_id,
                        order,
                        t.group_key,
                        t.group_title,
                        t.title,
                        t.shot_kind,
                        t.hero_slot_index,
                        t.pose_position,
                        t.default_pose_label,
                        1 if t.is_anchor else 0,
                        1 if t.is_pilot_hard3 else 0,
                        t.pilot_reason,
                        1 if t.counts_toward_20 else 0,
                        now,
                    ),
                )

    def get_pose_selections(self, project_id: str | None = None) -> list[dict[str, Any]]:
        _, p_dir = self.get_project_dir(project_id)
        with self._project_conn(p_dir) as conn:
            rows = conn.execute("SELECT * FROM pose_selections ORDER BY position ASC").fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                POSE_MANAGER.normalize_selection_readback(
                    {
                        "position": r["position"],
                        "poseId": r["pose_id"],
                        "poseName": r["pose_name"],
                        "system": r["system"],
                        "category": r["category"],
                        "angle": r["angle"],
                        "viewMode": r["view_mode"],
                        "isRandom": bool(r["is_random"]),
                    }
                )
            )
        return out

    def save_pose_selections(
        self,
        project_id: str | None,
        selections: list[dict[str, Any]],
        active_group_name: str | None = None,
        source: str = "ui",
    ) -> list[dict[str, Any]]:
        """`savePoseSelections` per Section 6 & 10:
        - Up to 10 pose items (rejects >10 explicitly, never truncates silently!)
        - Whole-table delete & rewrite with `position = 1..N`
        - Empty list clears back to `random` mode.
        """
        if len(selections) > 10:
            raise ValueError("多选姿态上限为 10 个，超过上限禁止静默截断，请删减后再保存。")

        pid, p_dir = self.get_project_dir(project_id)
        ts_ms = int(time.time() * 1000)
        with self._project_conn(p_dir) as conn:
            conn.execute("DELETE FROM pose_selections")
            for idx, item in enumerate(selections, start=1):
                sys_name = item["system"]
                eff_view = item.get("viewMode", "white") if item.get("viewMode") in ("white", "depth") else "white"
                conn.execute(
                    """
                    INSERT INTO pose_selections (
                        position, pose_id, pose_name, system, category, angle, view_mode, is_random, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        idx,
                        str(item["poseId"]).strip(),
                        str(item["poseName"]).strip(),
                        sys_name,
                        str(item["category"]).strip(),
                        str(item["angle"]).strip(),
                        eff_view,
                        1 if item.get("isRandom") else 0,
                        ts_ms,
                    ),
                )

        grp_tag = active_group_name if active_group_name is not None else ("随机模式" if not selections else "自定义白模选姿")
        self.update_project_meta(pid, {"active_pose_group": grp_tag, "last_saved_at": utc_now_iso()})
        self.log_activity(
            f"已保存姿态配置（{grp_tag}，共 {len(selections)} 个姿态）" if selections else "已清空手选姿态，切换为随机白模抽取模式",
            source=source,
            project_id=pid,
        )
        return self.get_pose_selections(pid)

    def save_project_snapshot(
        self,
        project_id: str | None = None,
        updates: dict[str, Any] | None = None,
        source: str = "ui",
    ) -> dict[str, Any]:
        """Explicit `💾 保存项目`: updates metadata, slot labels/traits, and writes portable `project_saved.json`."""
        pid, p_dir = self.get_project_dir(project_id)
        now = utc_now_iso()
        if updates:
            meta_patch: dict[str, Any] = {}
            for k in ("name", "aspect_ratio", "budget_limit_cny", "default_provider", "framing"):
                if k in updates and updates[k] is not None:
                    meta_patch[k] = updates[k]
            if meta_patch:
                self.update_project_meta(pid, meta_patch)
                if "name" in meta_patch:
                    with self._global_conn() as gconn:
                        gconn.execute(
                            "UPDATE projects SET name = ?, updated_at = ? WHERE project_id = ?",
                            (str(meta_patch["name"]).strip(), now, pid),
                        )
            if updates.get("character_traits") is not None:
                self.update_slot_meta(pid, 1, character_traits=str(updates["character_traits"]))
            if updates.get("slot_labels"):
                for s_idx, lbl in updates["slot_labels"].items():
                    self.update_slot_meta(pid, int(s_idx), custom_label=str(lbl))

        self.update_project_meta(pid, {"last_saved_at": now})
        proj = self.get_project(pid)
        snapshot = {
            "saved_at": now,
            "project_id": pid,
            "name": proj["name"],
            "project_dir": proj["project_dir"],
            "meta": proj["meta"],
            "pose_mode": proj["pose_mode"],
            "pose_selections": proj["pose_selections"],
            "slots": [
                {
                    "slot_index": s["slot_index"],
                    "slot_key": s["slot_key"],
                    "custom_label": s["custom_label"],
                    "character_traits": s["character_traits"],
                    "file_rel_path": s["file_rel_path"],
                    "health_status": s["health_status"],
                }
                for s in proj["slots"]
            ],
            "summary": proj["summary"],
        }
        snap_path = p_dir / "project_saved.json"
        snap_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        self.log_activity(f"💾 项目《{proj['name']}》已完整保存至 {snap_path.name}", source=source, project_id=pid)
        return {"saved_at": now, "snapshot_path": str(snap_path), "project": self.get_project(pid)}

    def list_projects(self) -> list[dict[str, Any]]:
        with self._global_conn() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
        active_id = self.get_settings().get("active_project_id", "")
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["is_active"] = d["project_id"] == active_id
            p_dir = Path(d["project_dir"])
            d["exists"] = p_dir.exists()
            if p_dir.exists() and (p_dir / "project.db").exists():
                meta = self._read_project_meta(p_dir)
                d["round_spent_cny"] = meta.get("round_spent_cny", 0.0)
                d["batch_state"] = meta.get("batch_state", "idle")
                d["pipeline_stage"] = meta.get("pipeline_stage", "import")
                d["last_saved_at"] = meta.get("last_saved_at", d["updated_at"])
            out.append(d)
        return out

    def resolve_project_id(self, project_id: str | None = None) -> str:
        if project_id and project_id.strip():
            return project_id.strip()
        active = self.get_settings().get("active_project_id", "")
        if active:
            return active
        projects = self.list_projects()
        if projects:
            first_id = projects[0]["project_id"]
            self.update_settings({"active_project_id": first_id})
            return first_id
        created = self.create_project("默认服饰拍摄项目")
        return created["project_id"]

    def set_active_project(self, project_id: str) -> dict[str, Any]:
        proj = self.get_project(project_id)
        self.update_settings({"active_project_id": project_id})
        return proj

    def get_project_dir(self, project_id: str | None = None) -> tuple[str, Path]:
        pid = self.resolve_project_id(project_id)
        with self._global_conn() as conn:
            row = conn.execute("SELECT project_dir FROM projects WHERE project_id = ?", (pid,)).fetchone()
        if not row:
            raise ValueError(f"未找到项目: {pid}")
        p_dir = Path(row["project_dir"])
        if not p_dir.exists():
            raise ValueError(f"项目文件夹不存在: {p_dir}")
        return pid, p_dir

    def _read_project_meta(self, proj_dir: Path) -> dict[str, Any]:
        with self._project_conn(proj_dir) as conn:
            rows = conn.execute("SELECT key, value_json FROM project_meta").fetchall()
        return {r["key"]: json.loads(r["value_json"]) for r in rows}

    def update_project_meta(self, project_id: str | None, updates: dict[str, Any]) -> dict[str, Any]:
        pid, p_dir = self.get_project_dir(project_id)
        with self._project_conn(p_dir) as conn:
            for k, v in updates.items():
                if v is not None:
                    conn.execute(
                        "INSERT INTO project_meta (key, value_json) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json",
                        (k, json.dumps(v, ensure_ascii=False)),
                    )
        with self._global_conn() as gconn:
            gconn.execute("UPDATE projects SET updated_at = ? WHERE project_id = ?", (utc_now_iso(), pid))
        return self._read_project_meta(p_dir)

    def get_project(self, project_id: str | None = None) -> dict[str, Any]:
        pid, p_dir = self.get_project_dir(project_id)
        meta = self._read_project_meta(p_dir)
        slots = self.get_slots(pid)
        pose_sels = self.get_pose_selections(pid)
        shots = self.get_shots(pid, pose_selections=pose_sels)

        filled_slots = sum(1 for s in slots if s["health_status"] != "missing")
        error_slots = sum(1 for s in slots if s["health_status"] in ("missing", "error"))
        completed_20 = sum(1 for sh in shots if sh["counts_toward_20"] and sh["status"] == "completed")
        anchor_shot = next((sh for sh in shots if sh["is_anchor"]), None)
        pilot_hard3 = [sh for sh in shots if sh["is_pilot_hard3"]]
        pilot_ready = bool(anchor_shot and anchor_shot["status"] == "completed") and all(
            sh["status"] == "completed" for sh in pilot_hard3
        )
        pose_mode = "selected" if len(pose_sels) > 0 else "random"

        return {
            "project_id": pid,
            "name": meta.get("name", pid),
            "project_dir": str(p_dir),
            "meta": meta,
            "pose_mode": pose_mode,
            "pose_selections": pose_sels,
            "summary": {
                "filled_slots": filled_slots,
                "total_slots": TOTAL_ASSET_SLOTS,
                "all_slots_ready": error_slots == 0,
                "pose_mode": pose_mode,
                "selected_pose_count": len(pose_sels),
                "active_pose_group": meta.get("active_pose_group", WAIMAO_PRESET_GROUP_NAME),
                "anchor_completed": bool(anchor_shot and anchor_shot["status"] == "completed"),
                "pilot_3plus1_completed": pilot_ready,
                "completed_20_count": completed_20,
                "failed_count": sum(1 for sh in shots if sh["status"] in ("failed", "moderation_blocked")),
                "approved_count": sum(1 for sh in shots if sh["manual_qc_verdict"] == "approved"),
                "redo_flagged_count": sum(1 for sh in shots if sh["manual_qc_verdict"] == "redo"),
                "round_spent_cny": round(float(meta.get("round_spent_cny", 0.0)), 4),
                "budget_limit_cny": round(float(meta.get("budget_limit_cny", 20.0)), 2),
                "last_saved_at": meta.get("last_saved_at", ""),
            },
            "slots": slots,
            "shots": shots,
        }

    # ---------------- 8-Slot Asset Import & Health Inspection ----------------

    def get_slots(self, project_id: str | None = None) -> list[dict[str, Any]]:
        pid, p_dir = self.get_project_dir(project_id)
        with self._project_conn(p_dir) as conn:
            rows = conn.execute(
                "SELECT * FROM asset_slots WHERE slot_index <= ? ORDER BY slot_index ASC",
                (TOTAL_ASSET_SLOTS,),
            ).fetchall()
        slots: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            if d["slot_index"] not in SLOT_BY_INDEX:
                continue
            d["rule_note"] = SLOT_BY_INDEX[d["slot_index"]].rule_note
            d["category"] = SLOT_BY_INDEX[d["slot_index"]].category
            d["health_issues"] = json.loads(d.pop("health_issues_json", "[]") or "[]")
            d["dominant_rgb"] = json.loads(d.pop("dominant_rgb_json", "[128,128,128]") or "[128,128,128]")
            rel = d.get("file_rel_path", "")
            abs_p = (p_dir / rel) if rel else None
            if abs_p and abs_p.exists():
                d["file_path"] = str(abs_p)
                d["image_url"] = f"/api/projects/{pid}/files/{rel}?t={int(abs_p.stat().st_mtime)}"
            else:
                d["file_path"] = ""
                d["image_url"] = ""
                if d["health_status"] != "missing":
                    d["health_status"] = "missing"
                    d["health_issues"] = ["原文件丢失，请重新上传"]
            slots.append(d)
        return slots

    def _inspect_slot_image(self, slot_index: int, img_bytes: bytes) -> dict[str, Any]:
        with Image.open(io.BytesIO(img_bytes)) as im:
            width, height = im.size
            has_alpha = im.mode in ("RGBA", "LA") or ("transparency" in im.info)
            rgb_im = im.convert("RGB")

            issues: list[str] = []
            status = "ok"

            min_side = min(width, height)
            if min_side < 240:
                status = "error"
                issues.append(f"分辨率过小 ({width}x{height})，无法保证模型看清细节（需 ≥240px，建议 ≥800px）")
            elif min_side < 600:
                status = "warn"
                issues.append(f"分辨率偏低 ({width}x{height})，建议 ≥800px 以提升面料与版型锁图精度")

            ratio = width / max(1, height)
            if ratio < 0.28 or ratio > 3.5:
                status = "error" if status == "error" else "warn"
                issues.append(f"长宽比异常 ({width}:{height})，可能存在不完整裁切")

            if has_alpha and slot_index in (3, 4, 5, 6):
                alpha = im.convert("RGBA").getchannel("A")
                bbox = alpha.getbbox()
                if bbox:
                    touch_edges = sum(
                        [bbox[0] <= 1, bbox[1] <= 1, bbox[2] >= width - 1, bbox[3] >= height - 1]
                    )
                    if touch_edges >= 3:
                        if status == "ok":
                            status = "warn"
                        issues.append("商品主体紧贴画布边缘（疑似局部切边），建议留出余量保证商品完整入镜")

            if slot_index == 8:
                gray = rgb_im.convert("L")
                band_h = max(2, int(height * 0.04))
                band_w = max(2, int(width * 0.04))
                strips = [
                    ("顶部", gray.crop((0, 0, width, band_h))),
                    ("底部", gray.crop((0, height - band_h, width, height))),
                    ("左侧", gray.crop((0, 0, band_w, height))),
                    ("右侧", gray.crop((width - band_w, 0, width, height))),
                ]
                black_sides = [side_name for side_name, strip in strips if ImageStat.Stat(strip).mean[0] < 18.0]
                if black_sides:
                    status = "warn" if status == "ok" else status
                    issues.append(f"背景图{'、'.join(black_sides)}检测到黑边")

            cw0, ch0 = int(width * 0.2), int(height * 0.2)
            cw1, ch1 = max(cw0 + 1, int(width * 0.8)), max(ch0 + 1, int(height * 0.8))
            center_crop = rgb_im.crop((cw0, ch0, cw1, ch1))
            mean_rgb = [int(round(c)) for c in ImageStat.Stat(center_crop).mean[:3]]

            auto_traits = ""
            if slot_index == 1:
                luma = 0.299 * mean_rgb[0] + 0.587 * mean_rgb[1] + 0.114 * mean_rgb[2]
                tone_desc = "自然白皙肤色" if luma >= 145 else "自然健康肤色"
                auto_traits = f"电商服饰模特，{tone_desc}，五官立体清晰，神态自然（参考原图 {width}x{height}，可在下方修改性别/发型等细节）"

            return {
                "width": width,
                "height": height,
                "health_status": status,
                "health_issues": issues,
                "dominant_rgb": mean_rgb,
                "auto_traits": auto_traits,
            }

    def resolve_slot_index(self, slot: int | str) -> int:
        if isinstance(slot, int):
            if slot in SLOT_BY_INDEX:
                return slot
            raise ValueError(f"槽位编号必须在 1..{TOTAL_ASSET_SLOTS} 之间（姿势已改走白模姿态库，无需导入姿势槽位），收到: {slot}")
        s = str(slot).strip()
        if s.isdigit() and int(s) in SLOT_BY_INDEX:
            return int(s)
        if s in SLOT_BY_KEY:
            return SLOT_BY_KEY[s].slot_index
        s_low = s.lower()
        for defn in SLOT_DEFINITIONS:
            if s_low == defn.role_label.lower() or any(kw in s_low for kw in defn.keywords):
                return defn.slot_index
        raise ValueError(f"无法识别槽位 '{slot}'，请传 1..{TOTAL_ASSET_SLOTS} 或标准槽位键名如 product_jeans")

    def import_slot_bytes(
        self,
        project_id: str | None,
        slot: int | str,
        img_bytes: bytes,
        original_filename: str = "upload.png",
        overwrite: bool = True,
        custom_label: str | None = None,
        character_traits: str | None = None,
        source: str = "ui",
    ) -> dict[str, Any]:
        pid, p_dir = self.get_project_dir(project_id)
        slot_idx = self.resolve_slot_index(slot)
        defn = SLOT_BY_INDEX[slot_idx]

        existing_slots = {s["slot_index"]: s for s in self.get_slots(pid)}
        cur = existing_slots[slot_idx]
        if cur["health_status"] != "missing" and not overwrite:
            raise ValueError(f"槽位 {slot_idx}（{defn.title}）已有素材 `{cur['file_name']}`，如需覆盖请传 overwrite=True")

        # Automatically trim mobile screenshot black bars on background (Slot 8) on upload!
        with Image.open(io.BytesIO(img_bytes)) as im:
            ext = (im.format or "PNG").lower()
            if ext == "jpeg":
                ext = "jpg"
            if slot_idx == 8:
                trimmed = _trim_black_letterbox(im)
                if trimmed.size != im.size:
                    buf = io.BytesIO()
                    trimmed.save(buf, format="PNG")
                    img_bytes = buf.getvalue()
                    ext = "png"
            elif ext not in ("png", "jpg", "webp"):
                ext = "png"
                buf = io.BytesIO()
                im.save(buf, format="PNG")
                img_bytes = buf.getvalue()

        inspection = self._inspect_slot_image(slot_idx, img_bytes)

        dest_name = f"slot_{slot_idx:02d}_{defn.slot_key}.{ext}"
        rel_path = f"assets/{dest_name}"
        abs_dest = p_dir / rel_path
        for old_f in (p_dir / "assets").glob(f"slot_{slot_idx:02d}_{defn.slot_key}.*"):
            if old_f != abs_dest:
                old_f.unlink(missing_ok=True)
        abs_dest.write_bytes(img_bytes)

        eff_traits = character_traits if character_traits is not None else inspection["auto_traits"]
        eff_label = custom_label if custom_label is not None else cur["custom_label"]

        with self._project_conn(p_dir) as conn:
            conn.execute(
                """
                UPDATE asset_slots SET
                    file_name = ?,
                    file_rel_path = ?,
                    width = ?,
                    height = ?,
                    file_size = ?,
                    custom_label = ?,
                    character_traits = ?,
                    health_status = ?,
                    health_issues_json = ?,
                    dominant_rgb_json = ?,
                    updated_at = ?
                WHERE slot_index = ?
                """,
                (
                    original_filename or dest_name,
                    rel_path,
                    inspection["width"],
                    inspection["height"],
                    len(img_bytes),
                    eff_label,
                    eff_traits,
                    inspection["health_status"],
                    json.dumps(inspection["health_issues"], ensure_ascii=False),
                    json.dumps(inspection["dominant_rgb"]),
                    utc_now_iso(),
                    slot_idx,
                ),
            )

        self.log_activity(
            f"导入槽位{slot_idx}（{defn.role_label}）: {original_filename} [{inspection['width']}x{inspection['height']}] -> {inspection['health_status']}",
            source=source,
            project_id=pid,
        )
        return next(s for s in self.get_slots(pid) if s["slot_index"] == slot_idx)

    async def import_slot_flexible(
        self,
        project_id: str | None,
        slot: int | str,
        file_path: str | None = None,
        image_url: str | None = None,
        image_base64: str | None = None,
        overwrite: bool = True,
        custom_label: str | None = None,
        character_traits: str | None = None,
        source: str = "mcp",
    ) -> dict[str, Any]:
        raw_bytes: bytes
        orig_name = "imported.png"
        if file_path and file_path.strip():
            p = Path(file_path.strip()).expanduser()
            if not p.exists() or not p.is_file():
                raise ValueError(f"服务器本地路径不存在: {file_path}")
            raw_bytes = p.read_bytes()
            orig_name = p.name
        elif image_url and image_url.strip():
            url = image_url.strip()
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                raw_bytes = resp.content
            orig_name = url.split("?")[0].rstrip("/").split("/")[-1] or "remote_image.png"
        elif image_base64 and image_base64.strip():
            b64 = image_base64.strip()
            if "," in b64 and b64.startswith("data:"):
                b64 = b64.split(",", 1)[1]
            raw_bytes = base64.b64decode(b64)
            orig_name = f"base64_slot_{slot}.png"
        else:
            raise ValueError("必须提供 file_path、image_url 或 image_base64 之一")

        return self.import_slot_bytes(
            project_id=project_id,
            slot=slot,
            img_bytes=raw_bytes,
            original_filename=orig_name,
            overwrite=overwrite,
            custom_label=custom_label,
            character_traits=character_traits,
            source=source,
        )

    def auto_match_directory(
        self,
        project_id: str | None,
        directory_path: str,
        overwrite: bool = True,
        source: str = "mcp",
    ) -> list[dict[str, Any]]:
        folder = Path(directory_path).expanduser().resolve()
        if not folder.exists() or not folder.is_dir():
            raise ValueError(f"素材目录不存在: {directory_path}")

        img_files = sorted(
            f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
        )
        if not img_files:
            raise ValueError(f"目录 `{directory_path}` 下未找到图片文件")

        assigned: dict[int, Path] = {}
        unassigned: list[Path] = []
        for f in img_files:
            stem_low = f.stem.lower()
            matched_idx: int | None = None
            for defn in SLOT_DEFINITIONS:
                if defn.slot_index in assigned:
                    continue
                if any(kw in stem_low for kw in defn.keywords):
                    matched_idx = defn.slot_index
                    break
            if matched_idx is not None:
                assigned[matched_idx] = f
            else:
                unassigned.append(f)

        for defn in SLOT_DEFINITIONS:
            if defn.slot_index not in assigned and unassigned:
                assigned[defn.slot_index] = unassigned.pop(0)

        imported: list[dict[str, Any]] = []
        for s_idx in sorted(assigned.keys()):
            f = assigned[s_idx]
            res = self.import_slot_bytes(
                project_id=project_id,
                slot=s_idx,
                img_bytes=f.read_bytes(),
                original_filename=f.name,
                overwrite=overwrite,
                source=source,
            )
            imported.append(res)
        return imported

    def update_slot_meta(
        self,
        project_id: str | None,
        slot_index: int,
        custom_label: str | None = None,
        character_traits: str | None = None,
    ) -> dict[str, Any]:
        pid, p_dir = self.get_project_dir(project_id)
        with self._project_conn(p_dir) as conn:
            if custom_label is not None:
                conn.execute(
                    "UPDATE asset_slots SET custom_label = ?, updated_at = ? WHERE slot_index = ?",
                    (custom_label.strip(), utc_now_iso(), slot_index),
                )
            if character_traits is not None:
                conn.execute(
                    "UPDATE asset_slots SET character_traits = ?, updated_at = ? WHERE slot_index = ?",
                    (character_traits.strip(), utc_now_iso(), slot_index),
                )
        return next(s for s in self.get_slots(pid) if s["slot_index"] == slot_index)

    def check_assets(self, project_id: str | None = None) -> dict[str, Any]:
        """8-slot asset health inspection + active white-model pose configuration report."""
        pid, _ = self.get_project_dir(project_id)
        slots = self.get_slots(pid)
        pose_sels = self.get_pose_selections(pid)
        meta = self.get_project(pid)["meta"]

        missing = [
            {"slot_index": s["slot_index"], "slot_key": s["slot_key"], "title": s["title"]}
            for s in slots
            if s["health_status"] == "missing"
        ]
        errors = [
            {
                "slot_index": s["slot_index"],
                "slot_key": s["slot_key"],
                "title": s["title"],
                "issues": s["health_issues"],
            }
            for s in slots
            if s["health_status"] == "error"
        ]
        warnings = [
            {
                "slot_index": s["slot_index"],
                "slot_key": s["slot_key"],
                "title": s["title"],
                "issues": s["health_issues"],
            }
            for s in slots
            if s["health_status"] == "warn"
        ]
        ready_to_run = len(missing) == 0 and len(errors) == 0
        return {
            "project_id": pid,
            "ready_to_run": ready_to_run,
            "filled_count": TOTAL_ASSET_SLOTS - len(missing),
            "total_slots": TOTAL_ASSET_SLOTS,
            "missing_slots": missing,
            "error_slots": errors,
            "warning_slots": warnings,
            "character_traits_slot1": slots[0]["character_traits"] if slots else "",
            "pose_mode": "selected" if pose_sels else "random",
            "active_pose_group": meta.get("active_pose_group", WAIMAO_PRESET_GROUP_NAME),
            "pose_selections": pose_sels,
            "slots": slots,
        }

    # ---------------- Shots, History, Rollback & Ledger ----------------

    def get_shots(self, project_id: str | None = None, pose_selections: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        pid, p_dir = self.get_project_dir(project_id)
        pose_sels = pose_selections if pose_selections is not None else self.get_pose_selections(pid)
        with self._project_conn(p_dir) as conn:
            rows = conn.execute("SELECT * FROM shots ORDER BY sort_order ASC").fetchall()
            hist_rows = conn.execute("SELECT * FROM shot_history ORDER BY version DESC").fetchall()

        hist_by_shot: dict[str, list[dict[str, Any]]] = {}
        for hr in hist_rows:
            hd = dict(hr)
            rel = hd["archive_rel_path"]
            hd["auto_qc"] = json.loads(hd.pop("auto_qc_json", "{}") or "{}")
            hd["image_url"] = f"/api/projects/{pid}/files/{rel}" if rel and (p_dir / rel).exists() else ""
            hist_by_shot.setdefault(hd["shot_id"], []).append(hd)

        shots: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["is_anchor"] = bool(d["is_anchor"])
            d["is_pilot_hard3"] = bool(d["is_pilot_hard3"])
            d["counts_toward_20"] = bool(d["counts_toward_20"])
            d["pose_random"] = bool(d.get("pose_random", 0))
            d["included_refs"] = json.loads(d.pop("included_refs_json", "[]") or "[]")
            d["dropped_refs"] = json.loads(d.pop("dropped_refs_json", "[]") or "[]")
            d["auto_qc"] = json.loads(d.pop("auto_qc_json", "{}") or "{}")
            d["pose_breakdown"] = json.loads(d.pop("pose_breakdown_json", "{}") or "{}")

            # Dynamically display current mapped white-model pose for pending shots
            pos_num = int(d.get("pose_slot_index") or 1)
            if not d["is_anchor"] and d["status"] == "pending" and pose_sels:
                mapped_pose = pose_sels[(pos_num - 1) % len(pose_sels)]
                d["pose_id"] = mapped_pose["poseId"]
                d["pose_label"] = f"{mapped_pose['poseName']} ({mapped_pose['angle']})"
                d["pose_thumb_url"] = mapped_pose.get("thumbUrl", "")
            else:
                d["pose_thumb_url"] = ""

            rel = d.get("output_rel_path", "")
            abs_p = (p_dir / rel) if rel else None
            if abs_p and abs_p.exists():
                d["output_abs_path"] = str(abs_p)
                d["image_url"] = f"/api/projects/{pid}/files/{rel}?v={d['version']}&t={int(abs_p.stat().st_mtime)}"
            else:
                d["output_abs_path"] = ""
                d["image_url"] = ""
            d["history"] = hist_by_shot.get(d["shot_id"], [])
            shots.append(d)
        return shots

    def get_shot(self, project_id: str | None, shot_id: str) -> dict[str, Any]:
        for sh in self.get_shots(project_id):
            if sh["shot_id"] == shot_id:
                return sh
        raise ValueError(f"未找到镜头编号: {shot_id}")

    def mark_shot_running(self, project_id: str, shot_id: str, provider_id: str, model_name: str) -> None:
        _, p_dir = self.get_project_dir(project_id)
        with self._project_conn(p_dir) as conn:
            conn.execute(
                "UPDATE shots SET status = 'running', provider_id = ?, model_name = ?, error_reason = '', updated_at = ? WHERE shot_id = ?",
                (provider_id, model_name, utc_now_iso(), shot_id),
            )

    def save_generated_shot(
        self,
        project_id: str,
        shot_id: str,
        image_bytes: bytes,
        provider_id: str,
        model_name: str,
        cost_cny: float,
        prompt_text: str,
        negative_prompt: str,
        base_prompt: str,
        pose_breakdown: dict[str, Any],
        pose_id: str,
        pose_label: str,
        pose_random: bool,
        pose_tier: str,
        batch_key: str,
        included_refs: list[dict[str, Any]],
        dropped_refs: list[dict[str, Any]],
        auto_qc: dict[str, Any],
    ) -> dict[str, Any]:
        pid, p_dir = self.get_project_dir(project_id)
        shot = self.get_shot(pid, shot_id)
        now = utc_now_iso()

        prev_rel = shot.get("output_rel_path", "")
        prev_ver = int(shot.get("version", 0))
        if prev_rel and (p_dir / prev_rel).exists() and prev_ver >= 1:
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            arch_rel = f"history/{shot_id}_v{prev_ver}_{ts}.webp"
            shutil.copy2(p_dir / prev_rel, p_dir / arch_rel)
            with self._project_conn(p_dir) as conn:
                conn.execute(
                    """
                    INSERT INTO shot_history (shot_id, version, archive_rel_path, provider_id, model_name, cost_cny, auto_qc_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        shot_id,
                        prev_ver,
                        arch_rel,
                        shot.get("provider_id", ""),
                        shot.get("model_name", ""),
                        float(shot.get("cost_cny", 0.0)),
                        json.dumps(shot.get("auto_qc", {}), ensure_ascii=False),
                        now,
                    ),
                )

        new_ver = prev_ver + 1
        out_rel = f"output/{shot['group_key']}/{shot_id}.webp"
        abs_out = p_dir / out_rel
        abs_out.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(io.BytesIO(image_bytes)) as im:
            im.convert("RGB").save(abs_out, format="WEBP", quality=92)

        with self._project_conn(p_dir) as conn:
            conn.execute(
                """
                UPDATE shots SET
                    status = 'completed',
                    output_rel_path = ?,
                    version = ?,
                    provider_id = ?,
                    model_name = ?,
                    cost_cny = ?,
                    prompt_text = ?,
                    negative_prompt = ?,
                    base_prompt = ?,
                    pose_breakdown_json = ?,
                    pose_id = ?,
                    pose_label = ?,
                    pose_random = ?,
                    pose_tier = ?,
                    batch_key = ?,
                    included_refs_json = ?,
                    dropped_refs_json = ?,
                    error_reason = '',
                    auto_qc_json = ?,
                    manual_qc_verdict = CASE WHEN manual_qc_verdict = 'redo' THEN 'pending' ELSE manual_qc_verdict END,
                    updated_at = ?
                WHERE shot_id = ?
                """,
                (
                    out_rel,
                    new_ver,
                    provider_id,
                    model_name,
                    round(cost_cny, 4),
                    prompt_text,
                    negative_prompt,
                    base_prompt,
                    json.dumps(pose_breakdown, ensure_ascii=False),
                    pose_id,
                    pose_label,
                    1 if pose_random else 0,
                    pose_tier if pose_random else "",
                    batch_key,
                    json.dumps(included_refs, ensure_ascii=False),
                    json.dumps(dropped_refs, ensure_ascii=False),
                    json.dumps(auto_qc, ensure_ascii=False),
                    now,
                    shot_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO spend_ledger (shot_id, version, provider_id, model_name, cost_cny, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'charged', ?)
                """,
                (shot_id, new_ver, provider_id, model_name, round(cost_cny, 4), now),
            )
            total_row = conn.execute("SELECT COALESCE(SUM(cost_cny), 0.0) AS s FROM spend_ledger").fetchone()
            new_round_spent = round(float(total_row["s"]), 4)
            conn.execute(
                "INSERT INTO project_meta (key, value_json) VALUES ('round_spent_cny', ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json",
                (json.dumps(new_round_spent),),
            )

        self.add_channel_spend(provider_id, cost_cny)
        self._append_project_jsonl(
            p_dir,
            {
                "timestamp": now,
                "event": "shot_completed",
                "shot_id": shot_id,
                "version": new_ver,
                "batch_key": batch_key,
                "pose_id": pose_id,
                "pose_label": pose_label,
                "pose_random": pose_random,
                "provider_id": provider_id,
                "model_name": model_name,
                "cost_cny": round(cost_cny, 4),
                "round_spent_cny": new_round_spent,
                "included_refs_count": len(included_refs),
                "dropped_refs": [r.get("role") for r in dropped_refs],
                "auto_qc_overall": auto_qc.get("overall_status", "pass"),
            },
        )
        return self.get_shot(pid, shot_id)

    def save_failed_shot(
        self,
        project_id: str,
        shot_id: str,
        provider_id: str,
        model_name: str,
        error_reason: str,
        is_moderation_blocked: bool = False,
    ) -> dict[str, Any]:
        pid, p_dir = self.get_project_dir(project_id)
        status = "moderation_blocked" if is_moderation_blocked else "failed"
        now = utc_now_iso()
        with self._project_conn(p_dir) as conn:
            conn.execute(
                "UPDATE shots SET status = ?, provider_id = ?, model_name = ?, error_reason = ?, updated_at = ? WHERE shot_id = ?",
                (status, provider_id, model_name, error_reason, now, shot_id),
            )
        self._append_project_jsonl(
            p_dir,
            {
                "timestamp": now,
                "event": status,
                "shot_id": shot_id,
                "provider_id": provider_id,
                "model_name": model_name,
                "cost_cny": 0.0,
                "error_reason": error_reason,
            },
        )
        return self.get_shot(pid, shot_id)

    def rollback_shot_version(self, project_id: str | None, shot_id: str, target_version: int) -> dict[str, Any]:
        pid, p_dir = self.get_project_dir(project_id)
        shot = self.get_shot(pid, shot_id)
        target_entry = next((h for h in shot["history"] if int(h["version"]) == int(target_version)), None)
        if not target_entry:
            raise ValueError(f"未找到 {shot_id} 的历史版本 v{target_version}")
        arch_path = p_dir / target_entry["archive_rel_path"]
        if not arch_path.exists():
            raise ValueError(f"历史版本文件不存在: {arch_path}")

        cur_rel = shot.get("output_rel_path") or f"output/{shot['group_key']}/{shot_id}.webp"
        cur_abs = p_dir / cur_rel
        if cur_abs.exists():
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            backup_rel = f"history/{shot_id}_v{shot['version']}_{ts}.webp"
            shutil.copy2(cur_abs, p_dir / backup_rel)
            with self._project_conn(p_dir) as conn:
                conn.execute(
                    """
                    INSERT INTO shot_history (shot_id, version, archive_rel_path, provider_id, model_name, cost_cny, auto_qc_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        shot_id,
                        shot["version"],
                        backup_rel,
                        shot["provider_id"],
                        shot["model_name"],
                        shot["cost_cny"],
                        json.dumps(shot["auto_qc"], ensure_ascii=False),
                        utc_now_iso(),
                    ),
                )

        shutil.copy2(arch_path, cur_abs)
        with self._project_conn(p_dir) as conn:
            conn.execute(
                """
                UPDATE shots SET
                    status = 'completed',
                    output_rel_path = ?,
                    version = ?,
                    provider_id = ?,
                    model_name = ?,
                    auto_qc_json = ?,
                    updated_at = ?
                WHERE shot_id = ?
                """,
                (
                    cur_rel,
                    target_version,
                    target_entry["provider_id"],
                    target_entry["model_name"],
                    json.dumps(target_entry["auto_qc"], ensure_ascii=False),
                    utc_now_iso(),
                    shot_id,
                ),
            )
        self.log_activity(f"回退镜头 {shot_id} 至历史版本 v{target_version}", source="qc", project_id=pid)
        return self.get_shot(pid, shot_id)

    def set_shot_qc_verdict(
        self,
        project_id: str | None,
        shot_id: str,
        verdict: str,
        note: str = "",
    ) -> dict[str, Any]:
        pid, p_dir = self.get_project_dir(project_id)
        with self._project_conn(p_dir) as conn:
            conn.execute(
                "UPDATE shots SET manual_qc_verdict = ?, manual_qc_note = ?, updated_at = ? WHERE shot_id = ?",
                (verdict, note.strip(), utc_now_iso(), shot_id),
            )
        self.log_activity(f"质检标记 {shot_id} -> {verdict}", source="qc", project_id=pid)
        return self.get_shot(pid, shot_id)

    def _append_project_jsonl(self, p_dir: Path, entry: dict[str, Any]) -> None:
        log_file = p_dir / "logs" / "generation.jsonl"
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    # ---------------- Pending UI Confirmations ----------------

    def create_confirmation(
        self,
        project_id: str,
        action_type: str,
        summary: str,
        estimated_cost_cny: float,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        cid = "cfm_" + uuid.uuid4().hex[:10]
        now = utc_now_iso()
        with self._global_conn() as conn:
            conn.execute(
                """
                INSERT INTO pending_confirmations (confirm_id, project_id, action_type, summary, estimated_cost_cny, payload_json, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (cid, project_id, action_type, summary, round(estimated_cost_cny, 4), json.dumps(payload, ensure_ascii=False), now),
            )
        self.log_activity(f"等待界面确认：{summary}（预估 ¥{estimated_cost_cny:.2f}）", source="guardrail", project_id=project_id, level="warn")
        return self.get_confirmation(cid) or {}

    def get_confirmation(self, confirm_id: str) -> dict[str, Any] | None:
        with self._global_conn() as conn:
            row = conn.execute("SELECT * FROM pending_confirmations WHERE confirm_id = ?", (confirm_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["payload"] = json.loads(d.pop("payload_json", "{}") or "{}")
        return d

    def list_pending_confirmations(self, project_id: str | None = None) -> list[dict[str, Any]]:
        with self._global_conn() as conn:
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM pending_confirmations WHERE status = 'pending' AND project_id = ? ORDER BY created_at DESC",
                    (project_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM pending_confirmations WHERE status = 'pending' ORDER BY created_at DESC"
                ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d.pop("payload_json", "{}") or "{}")
            out.append(d)
        return out

    def resolve_confirmation(self, confirm_id: str, approved: bool) -> dict[str, Any]:
        status = "approved" if approved else "rejected"
        with self._global_conn() as conn:
            conn.execute(
                "UPDATE pending_confirmations SET status = ?, resolved_at = ? WHERE confirm_id = ?",
                (status, utc_now_iso(), confirm_id),
            )
        item = self.get_confirmation(confirm_id)
        if not item:
            raise ValueError(f"未找到确认项: {confirm_id}")
        return item


STORE = WorkbenchStore()
