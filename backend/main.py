from __future__ import annotations

import json
import re
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from backend.config import (
    BASE_DIR,
    CURRENT_REQUEST_BASE_URL,
    DEFAULT_HOST,
    DEFAULT_PORT,
    EXPORTS_ROOT,
    FRONTEND_DIST,
    detect_lan_ips,
    ensure_dirs,
)
from backend.mcp_server import LAN_TRANSPORT_SECURITY, MCP_INSTANCE
from backend.models import (
    BatchStartRequest,
    ChannelUpdateRequest,
    CreateProjectRequest,
    DrawRandomPosesRequest,
    GlobalSettingsUpdateRequest,
    ImageRetryRequest,
    QcDecisionRequest,
    SLOT_DEFINITIONS,
    SavePoseGroupRequest,
    SavePoseSelectionsRequest,
    SaveProjectRequest,
    UpdateSlotMetaRequest,
)
from backend.pipeline import PIPELINE
from backend.pose_library import POSE_DB_DIR, POSE_MANAGER, PRESETS_DIR
from backend.project_store import STORE
from backend.providers import test_channel_connection
from backend.security import get_or_create_mcp_token, rotate_mcp_token, verify_mcp_token


mcp_streamable_app = MCP_INSTANCE.streamable_http_app(
    streamable_http_path="/mcp",
    max_request_body_size=32 * 1024 * 1024,
    transport_security=LAN_TRANSPORT_SECURITY,
    host="0.0.0.0",
)

mcp_sse_app = MCP_INSTANCE.sse_app(
    sse_path="/mcp-sse/sse",
    message_path="/mcp-sse/messages/",
    max_request_body_size=32 * 1024 * 1024,
    transport_security=LAN_TRANSPORT_SECURITY,
    host="0.0.0.0",
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_dirs()
    get_or_create_mcp_token()
    async with mcp_streamable_app.router.lifespan_context(mcp_streamable_app):
        yield


fastapi_app = FastAPI(
    title="AIGC服饰电商 · 多商品演示工作台 (白模姿态库 + 局域网双模 MCP)",
    version="2.0.0",
    lifespan=lifespan,
)

fastapi_app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _build_lan_mcp_info(request: Request | None = None) -> dict[str, Any]:
    lan_ips = detect_lan_ips()
    # Prefer standard LAN 192.168.x.x / 172.x / 10.x matching request host if available
    primary_ip = next((ip for ip in lan_ips if ip.startswith("192.168.")), lan_ips[0])
    port = DEFAULT_PORT
    if request and request.url.port:
        port = request.url.port
    token = get_or_create_mcp_token()
    lan_base = f"http://{primary_ip}:{port}"
    local_base = f"http://127.0.0.1:{port}"
    streamable_url = f"{lan_base}/mcp"
    streamable_url_with_query = f"{lan_base}/mcp?token={token}"
    sse_url = f"{lan_base}/mcp-sse/sse"
    sse_url_with_query = f"{lan_base}/mcp-sse/sse?token={token}"
    python_exe = sys.executable

    return {
        "lan_ips": lan_ips,
        "primary_ip": primary_ip,
        "port": port,
        "lan_workbench_url": lan_base,
        "local_workbench_url": local_base,
        "mcp_token": token,
        "streamable_http_url": streamable_url,
        "streamable_http_url_query_auth": streamable_url_with_query,
        "sse_url": sse_url,
        "sse_url_query_auth": sse_url_with_query,
        "client_configs": {
            "streamable_http_bearer": {
                "mcpServers": {
                    "aigc-fashion-workbench": {
                        "type": "streamable-http",
                        "url": streamable_url,
                        "headers": {
                            "Authorization": f"Bearer {token}",
                        },
                    }
                }
            },
            "streamable_http_url_token": {
                "mcpServers": {
                    "aigc-fashion-workbench": {
                        "url": streamable_url_with_query,
                    }
                }
            },
            "sse_lan": {
                "mcpServers": {
                    "aigc-fashion-workbench": {
                        "type": "sse",
                        "url": sse_url,
                        "headers": {
                            "Authorization": f"Bearer {token}",
                        },
                    }
                }
            },
            "local_stdio": {
                "mcpServers": {
                    "aigc-fashion-workbench-local": {
                        "command": python_exe,
                        "args": ["-m", "backend.mcp_stdio"],
                        "cwd": str(BASE_DIR),
                    }
                }
            },
        },
    }


@fastapi_app.get("/api/health")
def api_health() -> dict[str, Any]:
    return {"ok": True, "service": "aigc-fashion-workbench", "version": "2.0.0"}


@fastapi_app.get("/api/bootstrap")
def api_bootstrap(request: Request, project_id: str | None = None) -> dict[str, Any]:
    pid = STORE.resolve_project_id(project_id)
    return {
        "lan_info": _build_lan_mcp_info(request),
        "settings": STORE.get_settings(),
        "channels": STORE.list_channels(for_mcp=False),
        "pose_groups": STORE.list_pose_groups(),
        "projects": STORE.list_projects(),
        "active_project": STORE.get_project(pid),
        "pending_confirmations": STORE.list_pending_confirmations(pid),
        "activity_logs": STORE.get_activity_logs(pid, limit=50),
    }


# ---------------- White-Model Pose Catalog & Pose Combination Endpoints ----------------


@fastapi_app.get("/api/poses/catalog")
async def api_get_pose_catalog(refresh: bool = False) -> dict[str, Any]:
    try:
        catalog = await POSE_MANAGER.get_pose_catalog(force_refresh=refresh)
        return {**catalog, "pose_groups": STORE.list_pose_groups()}
    except Exception as e:
        raise HTTPException(status_code=503, detail=str(e))


@fastapi_app.get("/api/poses/groups")
def api_list_pose_groups() -> dict[str, Any]:
    return {"pose_groups": STORE.list_pose_groups()}


@fastapi_app.post("/api/poses/groups")
def api_save_pose_group(req: SavePoseGroupRequest, project_id: str | None = None) -> dict[str, Any]:
    try:
        grp = STORE.save_pose_group(
            group_name=req.group_name,
            selections=[s.model_dump() for s in req.selections],
            description=req.description,
        )
        pid = STORE.resolve_project_id(project_id)
        STORE.apply_pose_group_to_project(pid, grp["group_name"], source="ui")
        return {
            "group": grp,
            "pose_groups": STORE.list_pose_groups(),
            "project": STORE.get_project(pid),
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@fastapi_app.delete("/api/poses/groups/{group_name}")
def api_delete_pose_group(group_name: str) -> dict[str, Any]:
    try:
        remaining = STORE.delete_pose_group(group_name)
        return {"pose_groups": remaining}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@fastapi_app.post("/api/projects/{project_id}/poses/selections")
def api_save_pose_selections(project_id: str, req: SavePoseSelectionsRequest) -> dict[str, Any]:
    try:
        sels = STORE.save_pose_selections(
            project_id=project_id,
            selections=[s.model_dump() for s in req.selections],
            active_group_name=req.active_group_name,
            source="ui",
        )
        return {"pose_selections": sels, "project": STORE.get_project(project_id)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@fastapi_app.post("/api/projects/{project_id}/poses/apply-group")
async def api_apply_pose_group(project_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    gname = (body.get("group_name") or "").strip()
    try:
        sels = STORE.apply_pose_group_to_project(project_id, gname, source="ui")
        return {"pose_selections": sels, "project": STORE.get_project(project_id)}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@fastapi_app.post("/api/projects/{project_id}/poses/draw-random")
async def api_draw_random_poses(project_id: str, req: DrawRandomPosesRequest) -> dict[str, Any]:
    try:
        res = await POSE_MANAGER.draw_random_poses(
            count=req.count,
            include_back=req.includeBack,
            framing=req.framing,
            allowed_pose_ids=req.allowedPoseIds,
        )
        if req.apply_to_project:
            STORE.update_project_meta(project_id, {"framing": req.framing})
            STORE.save_pose_selections(
                project_id,
                res["poses"],
                active_group_name=f"随机白模批次({req.count}姿)",
                source="ui",
            )
        return {**res, "project": STORE.get_project(project_id)}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@fastapi_app.get("/api/pose-assets/{category}/{filename}")
def api_serve_pose_preset_asset(category: str, filename: str) -> FileResponse:
    if category not in ("waimao_ecommerce", "custom_back"):
        raise HTTPException(status_code=404, detail="未知姿态分类目录")
    safe_file = Path(filename).name
    target = (PRESETS_DIR / category / safe_file).resolve()
    if not str(target).startswith(str(PRESETS_DIR.resolve())) or not target.is_file():
        raise HTTPException(status_code=404, detail="姿态资源不存在")
    return FileResponse(target, headers={"Cache-Control": "public, max-age=86400"})


@fastapi_app.get("/api/pose-db/{rel_path:path}")
def api_serve_local_pose_db(rel_path: str) -> FileResponse:
    target = (POSE_DB_DIR / rel_path).resolve()
    if not str(target).startswith(str(POSE_DB_DIR.resolve())) or not target.is_file():
        raise HTTPException(status_code=404, detail="本地白模库文件不存在")
    return FileResponse(target, headers={"Cache-Control": "public, max-age=86400"})


# ---------------- Project, Settings & Channels Endpoints ----------------


@fastapi_app.post("/api/mcp-token/rotate")
async def api_rotate_mcp_token(request: Request) -> dict[str, Any]:
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:
        pass
    custom = body.get("custom_token")
    new_tok = rotate_mcp_token(custom)
    STORE.log_activity("已更新局域网 MCP 访问令牌", source="security")
    return {"mcp_token": new_tok, "lan_info": _build_lan_mcp_info(request)}


@fastapi_app.put("/api/settings")
def api_update_settings(req: GlobalSettingsUpdateRequest) -> dict[str, Any]:
    updates = req.model_dump(exclude_none=True)
    new_settings = STORE.update_settings(updates)
    if "budget_limit_cny" in updates:
        active_id = STORE.resolve_project_id(None)
        STORE.update_project_meta(active_id, {"budget_limit_cny": float(updates["budget_limit_cny"])})
    if "default_provider" in updates:
        active_id = STORE.resolve_project_id(None)
        STORE.update_project_meta(active_id, {"default_provider": updates["default_provider"]})
    STORE.log_activity("已保存工作台全局设置", source="ui")
    return {"settings": new_settings}


@fastapi_app.get("/api/channels")
def api_list_channels() -> dict[str, Any]:
    return {"channels": STORE.list_channels(for_mcp=False)}


@fastapi_app.put("/api/channels/{provider_id}")
def api_update_channel(provider_id: str, req: ChannelUpdateRequest) -> dict[str, Any]:
    try:
        updated = STORE.update_channel(provider_id, req.model_dump(exclude_none=True))
        STORE.log_activity(f"已更新生图通道【{updated.get('display_name', provider_id)}】配置（密钥已加密存储）", source="ui")
        return {"channel": updated, "channels": STORE.list_channels(for_mcp=False)}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@fastapi_app.post("/api/channels/{provider_id}/test")
async def api_test_channel(provider_id: str) -> dict[str, Any]:
    ch = STORE.get_channel(provider_id, for_mcp=False)
    if not ch:
        raise HTTPException(status_code=404, detail=f"未知通道: {provider_id}")
    key = STORE.get_channel_decrypted_key(provider_id)
    res = await test_channel_connection(ch, key)
    STORE.record_channel_test(provider_id, ("通过: " if res["ok"] else "失败: ") + res["message"])
    return {"result": res, "channel": STORE.get_channel(provider_id, for_mcp=False)}


@fastapi_app.post("/api/projects")
def api_create_project(req: CreateProjectRequest) -> dict[str, Any]:
    proj = STORE.create_project(
        name=req.name,
        custom_dir=req.custom_dir,
        aspect_ratio=req.aspect_ratio,
        budget_limit_cny=req.budget_limit_cny,
        default_provider=req.default_provider,
    )
    return {"project": proj, "projects": STORE.list_projects()}


@fastapi_app.post("/api/projects/{project_id}/save")
def api_save_project(project_id: str, req: SaveProjectRequest | None = None) -> dict[str, Any]:
    updates = req.model_dump(exclude_none=True) if req else None
    res = STORE.save_project_snapshot(project_id=project_id, updates=updates, source="ui")
    return {**res, "projects": STORE.list_projects()}


@fastapi_app.post("/api/projects/{project_id}/activate")
def api_activate_project(project_id: str) -> dict[str, Any]:
    try:
        proj = STORE.set_active_project(project_id)
        return {"project": proj, "projects": STORE.list_projects()}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@fastapi_app.get("/api/projects/{project_id}")
def api_get_project(project_id: str) -> dict[str, Any]:
    try:
        return {
            "project": STORE.get_project(project_id),
            "pending_confirmations": STORE.list_pending_confirmations(project_id),
            "activity_logs": STORE.get_activity_logs(project_id, limit=50),
        }
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@fastapi_app.put("/api/projects/{project_id}/meta")
async def api_update_project_meta(project_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    allowed = {
        k: body[k]
        for k in ("aspect_ratio", "budget_limit_cny", "default_provider", "name", "framing")
        if k in body
    }
    meta = STORE.update_project_meta(project_id, allowed)
    return {"meta": meta, "project": STORE.get_project(project_id)}


@fastapi_app.post("/api/projects/{project_id}/slots/{slot_index}/upload")
async def api_upload_slot(
    project_id: str,
    slot_index: int,
    file: UploadFile = File(...),
    custom_label: str | None = Form(None),
    character_traits: str | None = Form(None),
) -> dict[str, Any]:
    try:
        raw = await file.read()
        slot_item = STORE.import_slot_bytes(
            project_id=project_id,
            slot=slot_index,
            img_bytes=raw,
            original_filename=file.filename or f"slot_{slot_index}.png",
            overwrite=True,
            custom_label=custom_label,
            character_traits=character_traits,
            source="ui",
        )
        return {"slot": slot_item, "project": STORE.get_project(project_id)}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@fastapi_app.post("/api/projects/{project_id}/slots/batch-upload")
async def api_batch_upload_slots(
    project_id: str,
    files: list[UploadFile] = File(...),
) -> dict[str, Any]:
    """Smart multi-file drag-and-drop upload across the 8 core reference slots."""
    try:
        items_data: list[tuple[str, bytes]] = []
        for f in files:
            items_data.append((f.filename or "upload.png", await f.read()))

        assigned: dict[int, tuple[str, bytes]] = {}
        unassigned: list[tuple[str, bytes]] = []
        for fname, raw in items_data:
            stem_low = Path(fname).stem.lower()
            matched_idx = None
            for defn in SLOT_DEFINITIONS:
                if defn.slot_index in assigned:
                    continue
                if any(kw in stem_low for kw in defn.keywords):
                    matched_idx = defn.slot_index
                    break
            if matched_idx is not None:
                assigned[matched_idx] = (fname, raw)
            else:
                unassigned.append((fname, raw))

        existing = {s["slot_index"]: s for s in STORE.get_slots(project_id)}
        for defn in SLOT_DEFINITIONS:
            if defn.slot_index not in assigned and unassigned and existing[defn.slot_index]["health_status"] == "missing":
                assigned[defn.slot_index] = unassigned.pop(0)
        for defn in SLOT_DEFINITIONS:
            if defn.slot_index not in assigned and unassigned:
                assigned[defn.slot_index] = unassigned.pop(0)

        imported = []
        for s_idx in sorted(assigned.keys()):
            fname, raw = assigned[s_idx]
            imported.append(
                STORE.import_slot_bytes(
                    project_id=project_id,
                    slot=s_idx,
                    img_bytes=raw,
                    original_filename=fname,
                    overwrite=True,
                    source="ui_batch",
                )
            )
        return {"imported_count": len(imported), "project": STORE.get_project(project_id)}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@fastapi_app.put("/api/projects/{project_id}/slots/{slot_index}/meta")
def api_update_slot_meta(project_id: str, slot_index: int, req: UpdateSlotMetaRequest) -> dict[str, Any]:
    slot_item = STORE.update_slot_meta(
        project_id=project_id,
        slot_index=slot_index,
        custom_label=req.custom_label,
        character_traits=req.character_traits,
    )
    return {"slot": slot_item, "project": STORE.get_project(project_id)}


@fastapi_app.get("/api/projects/{project_id}/asset-check")
def api_asset_check(project_id: str) -> dict[str, Any]:
    return STORE.check_assets(project_id)


@fastapi_app.post("/api/projects/{project_id}/plan-estimate")
def api_plan_estimate(project_id: str, req: BatchStartRequest) -> dict[str, Any]:
    return PIPELINE.estimate_plan(
        project_id=project_id,
        mode=req.mode,
        shot_ids=req.shot_ids,
        groups=req.groups,
        provider_id=req.provider_id,
        force_regenerate=req.force_regenerate,
    )


@fastapi_app.post("/api/projects/{project_id}/batch/start")
async def api_batch_start(project_id: str, req: BatchStartRequest) -> dict[str, Any]:
    return await PIPELINE.start_batch(
        project_id=project_id,
        mode=req.mode,
        shot_ids=req.shot_ids,
        groups=req.groups,
        provider_id=req.provider_id,
        force_regenerate=req.force_regenerate,
        source="ui",
        bypass_ui_confirm=True,
        raise_budget_to_cny=req.raise_budget_to_cny,
    )


@fastapi_app.post("/api/projects/{project_id}/batch/control")
async def api_batch_control(project_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    action = body.get("action", "pause")
    return PIPELINE.pause_or_cancel(project_id=project_id, action=action, source="ui")


@fastapi_app.get("/api/projects/{project_id}/batch/status")
def api_batch_status(project_id: str) -> dict[str, Any]:
    return {
        "status": PIPELINE.get_batch_status(project_id),
        "project": STORE.get_project(project_id),
        "pending_confirmations": STORE.list_pending_confirmations(project_id),
        "activity_logs": STORE.get_activity_logs(project_id, limit=50),
    }


@fastapi_app.post("/api/projects/{project_id}/shots/{shot_id}/retry")
async def api_retry_shot(project_id: str, shot_id: str, req: ImageRetryRequest) -> dict[str, Any]:
    try:
        res = await PIPELINE.retry_single_image(
            shot_id=shot_id,
            project_id=project_id,
            provider_id=req.provider_id,
            pose_id=req.pose_id,
            simplified_limbs=req.simplified_limbs,
            extra_prompt_note=req.extra_prompt_note,
            raise_budget_to_cny=req.raise_budget_to_cny,
            source="ui",
        )
        return {**res, "project": STORE.get_project(project_id)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@fastapi_app.post("/api/projects/{project_id}/shots/{shot_id}/qc")
def api_shot_qc(project_id: str, shot_id: str, req: QcDecisionRequest) -> dict[str, Any]:
    shot = STORE.set_shot_qc_verdict(project_id, shot_id, verdict=req.verdict, note=req.note)
    return {"shot": shot, "project": STORE.get_project(project_id)}


@fastapi_app.post("/api/projects/{project_id}/shots/{shot_id}/rollback/{version}")
def api_shot_rollback(project_id: str, shot_id: str, version: int) -> dict[str, Any]:
    try:
        shot = STORE.rollback_shot_version(project_id, shot_id, target_version=version)
        return {"shot": shot, "project": STORE.get_project(project_id)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@fastapi_app.get("/api/projects/{project_id}/qc-results")
def api_qc_results(project_id: str) -> dict[str, Any]:
    return PIPELINE.get_qc_results(project_id)


@fastapi_app.post("/api/projects/{project_id}/export")
async def api_export_pack(project_id: str, request: Request) -> dict[str, Any]:
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:
        pass
    try:
        lan_info = _build_lan_mcp_info(request)
        return PIPELINE.export_zip_pack(
            project_id=project_id,
            group_key=body.get("group_key", "all"),
            output_dir=body.get("output_dir"),
            only_approved=bool(body.get("only_approved", False)),
            overwrite=bool(body.get("overwrite", True)),
            lan_base_url=lan_info["lan_workbench_url"],
            source="ui",
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@fastapi_app.post("/api/confirmations/{confirm_id}/resolve")
async def api_resolve_confirmation(confirm_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    approved = bool(body.get("approved", False))
    new_budget = body.get("new_budget_limit_cny")
    item = STORE.resolve_confirmation(confirm_id, approved=approved)
    pid = item["project_id"]

    exec_result: dict[str, Any] = {}
    if approved:
        payload = item.get("payload") or {}
        target_budget = new_budget or payload.get("suggested_new_budget")
        if item["action_type"].startswith("budget_exceeded") and target_budget:
            STORE.update_project_meta(pid, {"budget_limit_cny": float(target_budget)})
            STORE.log_activity(f"已在界面确认上调单轮预算上限至 ¥{float(target_budget):.2f}", source="ui", project_id=pid)

        if item["action_type"] in ("mcp_batch_start", "budget_exceeded_batch"):
            exec_result = await PIPELINE.start_batch(
                project_id=pid,
                mode=payload.get("mode", "pilot_3plus1"),
                shot_ids=payload.get("shot_ids"),
                groups=payload.get("groups"),
                provider_id=payload.get("provider_id"),
                force_regenerate=bool(payload.get("force_regenerate", False)),
                source="ui_confirmed",
                bypass_ui_confirm=True,
            )
        elif item["action_type"] == "budget_exceeded_retry":
            exec_result = await PIPELINE.retry_single_image(
                shot_id=payload["shot_id"],
                project_id=pid,
                provider_id=payload.get("provider_id"),
                pose_id=payload.get("pose_id"),
                simplified_limbs=bool(payload.get("simplified_limbs", False)),
                extra_prompt_note=payload.get("extra_prompt_note", ""),
                source="ui_confirmed",
            )
    else:
        STORE.log_activity(f"已拒绝待确认操作：{item['summary']}", source="ui", project_id=pid, level="warn")

    return {
        "confirmation": item,
        "execution": exec_result,
        "project": STORE.get_project(pid),
        "pending_confirmations": STORE.list_pending_confirmations(pid),
    }


@fastapi_app.get("/api/projects/{project_id}/files/{rel_path:path}")
def api_serve_project_file(project_id: str, rel_path: str) -> FileResponse:
    _, p_dir = STORE.get_project_dir(project_id)
    target = (p_dir / rel_path).resolve()
    if not str(target).startswith(str(p_dir.resolve())) or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(target)


@fastapi_app.get("/api/exports/{filename}")
def api_serve_export_zip(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    target = (EXPORTS_ROOT / safe_name).resolve()
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="导出包不存在")
    return FileResponse(target, media_type="application/zip", filename=safe_name)


class WorkbenchASGIHub:
    def __init__(self, rest_app: FastAPI, stream_mcp: ASGIApp, sse_mcp: ASGIApp) -> None:
        self.rest_app = rest_app
        self.stream_mcp = stream_mcp
        self.sse_mcp = sse_mcp
        self._authed_sse_sessions: dict[str, float] = {}

    def _extract_token(self, scope: Scope) -> str:
        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        auth = headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        if headers.get("x-mcp-token"):
            return headers["x-mcp-token"].strip()
        qs = scope.get("query_string", b"").decode("latin1")
        if qs:
            parsed = parse_qs(qs)
            if "token" in parsed and parsed["token"]:
                return parsed["token"][0].strip()
        return ""

    def _extract_sse_session_id(self, scope: Scope) -> str:
        qs = scope.get("query_string", b"").decode("latin1")
        if not qs:
            return ""
        parsed = parse_qs(qs)
        sid = (parsed.get("session_id") or [""])[0].strip()
        return sid.replace("-", "")

    def _cleanup_expired_sse(self) -> None:
        now = time.monotonic()
        expired = [k for k, exp in self._authed_sse_sessions.items() if exp < now]
        for k in expired:
            self._authed_sse_sessions.pop(k, None)

    async def _send_401(self, send: Send) -> None:
        payload = json.dumps(
            {
                "error": "unauthorized_mcp_client",
                "message": "局域网 MCP 访问需要有效令牌：请在 Header 携带 'Authorization: Bearer <TOKEN>' 或在 URL 附加 '?token=<TOKEN>'。",
            },
            ensure_ascii=False,
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(payload)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": payload})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.rest_app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        headers_dict = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        req_host = headers_dict.get("host", "").strip()
        req_scheme = scope.get("scheme", "http")
        ctx_token = None
        if req_host:
            ctx_token = CURRENT_REQUEST_BASE_URL.set(f"{req_scheme}://{req_host}")

        try:
            if path in ("/mcp", "/mcp/"):
                tok = self._extract_token(scope)
                if not verify_mcp_token(tok):
                    await self._send_401(send)
                    return
                patched_scope = dict(scope)
                patched_scope["path"] = "/mcp"
                await self.stream_mcp(patched_scope, receive, send)
                return

            if path.startswith("/mcp-sse/"):
                self._cleanup_expired_sse()
                tok = self._extract_token(scope)
                token_ok = verify_mcp_token(tok)
                sid = self._extract_sse_session_id(scope)
                session_ok = bool(sid and sid in self._authed_sse_sessions)

                if not (token_ok or session_ok):
                    await self._send_401(send)
                    return

                if path.rstrip("/") == "/mcp-sse/sse":
                    async def wrapped_send(event: dict[str, Any]) -> None:
                        if event.get("type") == "http.response.body":
                            body_bytes = event.get("body", b"")
                            if b"session_id=" in body_bytes:
                                m = re.search(rb"session_id=([0-9a-fA-F\-]+)", body_bytes)
                                if m:
                                    norm_sid = m.group(1).decode("ascii").replace("-", "")
                                    self._authed_sse_sessions[norm_sid] = time.monotonic() + 7200.0
                        await send(event)

                    await self.sse_mcp(scope, receive, wrapped_send)
                    return

                patched_scope = dict(scope)
                if path == "/mcp-sse/messages":
                    patched_scope["path"] = "/mcp-sse/messages/"
                await self.sse_mcp(patched_scope, receive, send)
                return
        finally:
            if ctx_token is not None:
                CURRENT_REQUEST_BASE_URL.reset(ctx_token)

        if not path.startswith("/api/") and path not in ("/docs", "/openapi.json", "/redoc"):
            if FRONTEND_DIST.exists():
                rel = path.lstrip("/")
                candidate = (FRONTEND_DIST / rel).resolve()
                if rel and str(candidate).startswith(str(FRONTEND_DIST.resolve())) and candidate.is_file():
                    resp = FileResponse(candidate)
                    await resp(scope, receive, send)
                    return
                index_html = FRONTEND_DIST / "index.html"
                if index_html.is_file():
                    resp = FileResponse(index_html)
                    await resp(scope, receive, send)
                    return

        await self.rest_app(scope, receive, send)


app = WorkbenchASGIHub(
    rest_app=fastapi_app,
    stream_mcp=mcp_streamable_app,
    sse_mcp=mcp_sse_app,
)


def run_server() -> None:
    lan_ips = detect_lan_ips()
    token = get_or_create_mcp_token()
    print("=" * 68)
    print("  AIGC服饰电商 · 多商品演示工作台 v2.0 (白模姿态引擎 + 局域网双模 MCP)")
    print("=" * 68)
    print(f"  本机工作台界面 : http://127.0.0.1:{DEFAULT_PORT}")
    for ip in lan_ips:
        print(f"  局域网工作台   : http://{ip}:{DEFAULT_PORT}")
        print(f"  局域网 MCP(推荐): http://{ip}:{DEFAULT_PORT}/mcp")
        print(f"  局域网 MCP(SSE): http://{ip}:{DEFAULT_PORT}/mcp-sse/sse")
    print(f"  MCP Bearer令牌 : {token}")
    print("=" * 68)
    uvicorn.run("backend.main:app", host=DEFAULT_HOST, port=DEFAULT_PORT, reload=False)


if __name__ == "__main__":
    run_server()
