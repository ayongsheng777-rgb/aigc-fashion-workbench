from __future__ import annotations

from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from backend.config import CURRENT_REQUEST_BASE_URL, DEFAULT_PORT, detect_lan_ips
from backend.pipeline import PIPELINE
from backend.pose_library import POSE_MANAGER, WAIMAO_PRESET_GROUP_NAME
from backend.project_store import STORE


MCP_INSTRUCTIONS = """
你是【AIGC服饰电商 · 多商品演示工作台（白模姿态引擎 + 局域网双模 MCP）】的总控智能体。
本项目采用【8 个核心参考图槽位（模特面部/基准站姿/夹克/T恤/牛仔裤/靴子/眼镜/影棚背景）+ 104组离线白模姿态数据库 & 外贸电商姿势组】架构。

【核心生图路由铁律（必读！无云端 Key 时严禁报错停跑）】：
1. 若工作台已启用并填好第三方云端生图通道 API Key（如火山 `seedream`、阿里 `qwen_image`、Google `gemini_image`）：调用 `batch_start` 由工作台后台直接调云端 API 并发出图。
2. 若工作台未配置或未启用任何第三方云端 API Key（默认走 `agent_self`【MCP 智能体自身生图模型】通道）：
   - 绝对不要报错停下，也不要要求用户先去网页配 API Key！
   - 你必须直接调用【你（当前接入 MCP 的智能体）自身具备的生图工具或生图子智能体】（例如 Antigravity 的 `image-generator` / Nano Banana，或宿主环境的图像生成工具）执行真传参考图生图，标准闭环如下：
     ① 领料：调用 `shot_prepare_for_agent`（或直接调 `batch_start`，它会自动返回 `ready_shots` 物料包），获取目标镜头的单姿态完整提示词 `prompt_used`、画幅 `aspect_ratio` 及全部参考图原文件的局域网下载链接 `reference_images[].image_url`（也可传 `include_base64=True` 直接拿 base64）；
     ② 真传图生成：将 `reference_images` 下载/存到你的本地参考图目录，连同 `prompt_used` 一起传给你自身的生图模型生成图像（注意：若返回 `pending_after_anchor` 非空，必须先生成并回传 `anchor-01` 定妆基准图，再调 `shot_prepare_for_agent(shot_ids=pending_after_anchor)` 领取携带了定妆锚点图的后续镜头！）；
     ③ 回传归档与质检：每生成完一张，立即将成图转为 Base64 调用 `shot_submit_from_agent(shot_id=..., image_base64=..., agent_model_name=...)` 回传给工作台——工作台会自动保存为英文命名 WebP、归档旧版至 `history/`、执行四维自动质检并实时刷新网页画册！

其它标准执行原则：
- 若用户未指定 `project_id`，所有工具自动操作【当前活跃项目】。
- 若某张手脚肢体有瑕疵，调 `shot_prepare_for_agent(shot_ids=[...], simplified_limbs=True)`（或有云端 Key 时调 `image_retry(..., simplified_limbs=True)`）执行「肢体有问题？只重做这一张」简化安全姿态重做。
- 导出时调 `export_pack` 返回英文命名 ZIP 及局域网直连下载链接。
安全红线：单轮预算硬上限触顶自动停跑；第三方 API Key 永不经 MCP 返回。
""".strip()


def _lan_base_url() -> str:
    req_base = CURRENT_REQUEST_BASE_URL.get("").strip()
    if req_base:
        return req_base.rstrip("/")
    ip = detect_lan_ips()[0]
    return f"http://{ip}:{DEFAULT_PORT}"


def _enrich_urls(data: Any) -> Any:
    base = _lan_base_url()
    if isinstance(data, dict):
        out: dict[str, Any] = {}
        for k, v in data.items():
            if k in ("image_url", "download_path", "thumbUrl", "imgUrl") and isinstance(v, str) and v.startswith("/"):
                out[k] = f"{base}{v}"
            else:
                out[k] = _enrich_urls(v)
        return out
    if isinstance(data, list):
        return [_enrich_urls(x) for x in data]
    return data


def create_mcp_server() -> MCPServer:
    mcp = MCPServer(
        name="aigc-fashion-workbench",
        title="AIGC服饰电商工作台 MCP Server (8槽位锁图 + 白模姿态库)",
        description="真传多参考图服饰电商生图工作台：8槽位体检、素体白模姿态库与《外贸电商姿势组》、3+1先验与20张批量流水线、简化肢体重做与打包导出",
        instructions=MCP_INSTRUCTIONS,
        version="2.0.0",
    )

    @mcp.tool(
        name="workbench_overview",
        description="查看工作台全局概览：当前活跃项目（8槽位状态、当前激活的姿势组合如《外贸电商姿势组》）、已保存姿势组列表、生图通道状态（不含任何API Key）与预算设置。",
    )
    def workbench_overview() -> dict[str, Any]:
        settings = STORE.get_settings()
        active_id = STORE.resolve_project_id(None)
        active_proj = STORE.get_project(active_id)
        channels = STORE.list_channels(for_mcp=True)
        has_cloud = PIPELINE.has_configured_cloud_channel()
        return _enrich_urls(
            {
                "lan_workbench_url": _lan_base_url(),
                "active_project_id": active_id,
                "active_project_name": active_proj["name"],
                "active_project_summary": active_proj["summary"],
                "has_cloud_api_key_configured": has_cloud,
                "effective_generation_mode": "cloud_api" if has_cloud else "agent_self_model",
                "generation_routing_notice": (
                    "检测到已启用云端生图通道，可直接调 batch_start 由工作台后台出图（或指定 provider_id='agent_self' 改由智能体自身模型生图）。"
                    if has_cloud
                    else "✅ 当前工作台未配置第三方云端生图 Key，已自动启用【MCP 智能体自身生图模型 (agent_self)】模式（就绪可用，无需报错或催用户配 Key）！当用户下达生图任务时，请直接调 shot_prepare_for_agent（或 batch_start）领取真传参考图 URL 与单姿态提示词，用你自身的生图模型/image-generator 子智能体生成图像后，调 shot_submit_from_agent(image_base64=...) 回传工作台完成自动质检与网页展示！"
                ),
                "pose_mode": active_proj["pose_mode"],
                "pose_selections": active_proj["pose_selections"],
                "pose_groups": [
                    {"group_name": g["group_name"], "pose_count": g["pose_count"], "is_builtin": g["is_builtin"], "description": g["description"]}
                    for g in STORE.list_pose_groups()
                ],
                "global_settings": {
                    "default_provider": settings.get("default_provider"),
                    "fallback_providers": settings.get("fallback_providers"),
                    "budget_limit_cny": settings.get("budget_limit_cny"),
                    "confirmation_mode": settings.get("confirmation_mode"),
                    "default_aspect_ratio": settings.get("default_aspect_ratio"),
                },
                "channels": [
                    {
                        "provider_id": c["provider_id"],
                        "display_name": c["display_name"],
                        "phase_status": c["phase_status"],
                        "phase_badge": c["phase_badge"],
                        "enabled": c["enabled"],
                        "has_api_key": c["has_api_key"],
                        "model_name": c["model_name"],
                        "unit_price_cny": c["unit_price_cny"],
                        "max_ref_images": c["max_ref_images"],
                    }
                    for c in channels
                ],
                "projects": STORE.list_projects(),
            }
        )

    @mcp.tool(
        name="project_create",
        description=f"新建服饰拍摄项目（8参考图槽位，自动默认绑定《{WAIMAO_PRESET_GROUP_NAME}》，初始化便携项目文件夹并设为活跃项目）。",
    )
    def project_create(
        name: str,
        custom_dir: str | None = None,
        aspect_ratio: str = "3:4",
        budget_limit_cny: float | None = None,
        default_provider: str | None = None,
    ) -> dict[str, Any]:
        proj = STORE.create_project(
            name=name,
            custom_dir=custom_dir,
            aspect_ratio=aspect_ratio,
            budget_limit_cny=budget_limit_cny,
            default_provider=default_provider,
        )
        return _enrich_urls(
            {
                "project_id": proj["project_id"],
                "name": proj["name"],
                "project_dir": proj["project_dir"],
                "meta": proj["meta"],
                "summary": proj["summary"],
            }
        )

    @mcp.tool(
        name="project_save",
        description="显式保存当前项目（持久化项目名、画幅、取景、单轮预算上限、默认通道、模特特征文字及当前白模姿态配置，并导出便携快照 project_saved.json）。",
    )
    def project_save(
        project_id: str | None = None,
        name: str | None = None,
        aspect_ratio: str | None = None,
        framing: Literal["full", "two-thirds", "upper"] | None = None,
        budget_limit_cny: float | None = None,
        default_provider: str | None = None,
        character_traits: str | None = None,
    ) -> dict[str, Any]:
        updates = {
            "name": name,
            "aspect_ratio": aspect_ratio,
            "framing": framing,
            "budget_limit_cny": budget_limit_cny,
            "default_provider": default_provider,
            "character_traits": character_traits,
        }
        res = STORE.save_project_snapshot(project_id=project_id, updates=updates, source="mcp")
        return {
            "saved_at": res["saved_at"],
            "snapshot_path": res["snapshot_path"],
            "summary": res["project"]["summary"],
        }

    @mcp.tool(
        name="project_switch",
        description="切换当前活跃项目，或修改项目的画幅(如3:4)、取景(full/two-thirds/upper)、默认生图通道及槽位1模特特征文字。",
    )
    def project_switch(
        project_id: str | None = None,
        aspect_ratio: str | None = None,
        framing: Literal["full", "two-thirds", "upper"] | None = None,
        default_provider: str | None = None,
        character_traits: str | None = None,
    ) -> dict[str, Any]:
        pid = STORE.resolve_project_id(project_id)
        STORE.set_active_project(pid)
        meta_updates: dict[str, Any] = {}
        if aspect_ratio:
            meta_updates["aspect_ratio"] = aspect_ratio
        if framing:
            meta_updates["framing"] = framing
        if default_provider:
            meta_updates["default_provider"] = default_provider
        if meta_updates:
            STORE.update_project_meta(pid, meta_updates)
        if character_traits is not None:
            STORE.update_slot_meta(pid, 1, character_traits=character_traits)
        proj = STORE.get_project(pid)
        return {"project_id": pid, "name": proj["name"], "meta": proj["meta"], "summary": proj["summary"]}

    @mcp.tool(
        name="asset_import",
        description=(
            "向项目的 8 个核心素材槽位导入参考图原文件（1模特面部/2基准站姿/3夹克/4T恤/5牛仔裤/6靴子/7眼镜/8影棚背景；姿势已改用白模姿态库无需导入）。"
            "支持 directory_path 文件夹智能归位，或单槽位 slot(1..8) + file_path / image_url / image_base64。"
        ),
    )
    async def asset_import(
        project_id: str | None = None,
        slot: int | str | None = None,
        file_path: str | None = None,
        image_url: str | None = None,
        image_base64: str | None = None,
        directory_path: str | None = None,
        overwrite: bool = True,
        custom_label: str | None = None,
        character_traits: str | None = None,
    ) -> dict[str, Any]:
        pid = STORE.resolve_project_id(project_id)
        if directory_path and directory_path.strip():
            imported = STORE.auto_match_directory(
                project_id=pid,
                directory_path=directory_path.strip(),
                overwrite=overwrite,
                source="mcp",
            )
            return _enrich_urls(
                {
                    "mode": "directory_auto_match",
                    "imported_count": len(imported),
                    "imported_slots": [
                        {"slot_index": s["slot_index"], "title": s["title"], "file_name": s["file_name"], "health_status": s["health_status"]}
                        for s in imported
                    ],
                    "asset_check": STORE.check_assets(pid),
                }
            )

        if slot is None:
            raise ValueError("导入单张素材时请提供 slot (1..8)，或提供 directory_path 批量匹配。")

        item = await STORE.import_slot_flexible(
            project_id=pid,
            slot=slot,
            file_path=file_path,
            image_url=image_url,
            image_base64=image_base64,
            overwrite=overwrite,
            custom_label=custom_label,
            character_traits=character_traits,
            source="mcp",
        )
        return _enrich_urls({"mode": "single_slot", "slot": item, "ready_to_run": STORE.check_assets(pid)["ready_to_run"]})

    @mcp.tool(
        name="asset_check",
        description="检查 8 个参考图槽位完整性、分辨率、贴边裁切、槽位8背景黑边状态，以及当前项目绑定的白模姿态组合。",
    )
    def asset_check(project_id: str | None = None) -> dict[str, Any]:
        return _enrich_urls(STORE.check_assets(project_id))

    @mcp.tool(
        name="pose_catalog_search",
        description=(
            "检索素体白模姿态库（104组安全电商白模：电商主推46 / 全身补充37 / 上半身补充21，含6个自定义背面）与已保存的姿势组合（如《外贸电商姿势组》）。"
            "filter_tab 可选：'tier1'（电商主推）、'full'（全身标准）、'upper'（上半身）、'back'（背面）、'all'（全部）。"
        ),
    )
    async def pose_catalog_search(
        filter_tab: Literal["tier1", "full", "upper", "back", "all"] = "tier1",
        keyword: str = "",
        category: str = "",
        limit: int = 30,
    ) -> dict[str, Any]:
        catalog = await POSE_MANAGER.get_pose_catalog()
        kw = keyword.strip().lower()
        cat = category.strip()
        matched = []
        for p in catalog["poses"]:
            if filter_tab == "tier1" and p["tier"] != 1:
                continue
            if filter_tab == "full" and p["system"] != "全身单人・标准系":
                continue
            if filter_tab == "upper" and p["system"] != "上半身单人":
                continue
            if filter_tab == "back" and p["system"] != "自定义背面":
                continue
            if cat and p["category"] != cat:
                continue
            if kw and (kw not in p["name"].lower() and kw not in p["code"].lower() and kw not in p["category"].lower()):
                continue
            matched.append(
                {
                    "code": p["code"],
                    "name": p["name"],
                    "system": p["system"],
                    "category": p["category"],
                    "tier": p["tier"],
                    "tierLabel": p["tierLabel"],
                    "angles": [{"angle": a["angle"], "poseId": a["id"]} for a in p["angles"]],
                }
            )
        return {
            "catalog_counts": catalog["counts"],
            "saved_pose_groups": STORE.list_pose_groups(),
            "matched_total": len(matched),
            "poses": matched[: max(1, min(104, limit))],
            "attribution": catalog["attribution"],
        }

    @mcp.tool(
        name="pose_select_or_group",
        description=(
            "切换或保存当前项目的白模姿态："
            "① 传 apply_group_name='外贸电商姿势组'（或其他已存姿势组名）一键套用该姿势组；"
            "② 传 pose_ids=['...']（1–10个具体角度条目 poseId）手选白模姿态并持久化；可选传 save_as_group_name 另存为新姿势组合；"
            "③ 传 clear_to_random=True 清空手选姿态，切换为随机白模抽取模式。"
        ),
    )
    async def pose_select_or_group(
        project_id: str | None = None,
        apply_group_name: str | None = None,
        pose_ids: list[str] | None = None,
        save_as_group_name: str | None = None,
        clear_to_random: bool = False,
    ) -> dict[str, Any]:
        pid = STORE.resolve_project_id(project_id)
        if clear_to_random:
            sels = STORE.save_pose_selections(pid, [], active_group_name="随机白模模式", source="mcp")
            return {"pose_mode": "random", "pose_selections": sels}

        if apply_group_name and apply_group_name.strip():
            sels = STORE.apply_pose_group_to_project(pid, apply_group_name.strip(), source="mcp")
            return _enrich_urls({"pose_mode": "selected", "active_pose_group": apply_group_name.strip(), "pose_selections": sels})

        if not pose_ids:
            raise ValueError("请提供 apply_group_name、pose_ids(1..10个) 或设 clear_to_random=True")
        if len(pose_ids) > 10:
            raise ValueError("多选姿态上限为 10 个，请勿超过 10 个")

        catalog = await POSE_MANAGER.get_pose_catalog()
        lookup: dict[str, dict[str, str]] = {}
        for pg in STORE.list_pose_groups():
            for ps in pg["selections"]:
                lookup[ps["poseId"]] = {
                    "poseId": ps["poseId"],
                    "poseName": ps["poseName"],
                    "system": ps["system"],
                    "category": ps["category"],
                    "angle": ps["angle"],
                    "viewMode": "white",
                }
        for grp in catalog["poses"]:
            for ang in grp["angles"]:
                lookup[ang["id"]] = {
                    "poseId": ang["id"],
                    "poseName": grp["name"],
                    "system": grp["system"],
                    "category": grp["category"],
                    "angle": ang["angle"],
                    "viewMode": "white",
                }

        resolved = []
        for target_id in pose_ids:
            if target_id not in lookup:
                raise ValueError(f"未在姿态库中找到 poseId: {target_id}（请传带机位后缀的条目 id）")
            resolved.append(lookup[target_id])

        g_label = save_as_group_name.strip() if save_as_group_name and save_as_group_name.strip() else "MCP自定义白模选姿"
        if save_as_group_name and save_as_group_name.strip():
            STORE.save_pose_group(g_label, resolved, description="通过 MCP 智能体创建的自定义姿势组合")
        sels = STORE.save_pose_selections(pid, resolved, active_group_name=g_label, source="mcp")
        return _enrich_urls({"pose_mode": "selected", "active_pose_group": g_label, "pose_selections": sels})

    @mcp.tool(
        name="pose_draw_random",
        description="从素体白模库按档位分层随机抽取 1–10 个不重复安全姿态（支持 framing='full'|'two-thirds'|'upper' 与 include_back 背面配额）。设 apply_to_project=True 可直接应用到当前项目。",
    )
    async def pose_draw_random(
        count: int = 4,
        include_back: bool = False,
        framing: Literal["full", "two-thirds", "upper"] = "full",
        apply_to_project: bool = True,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        drawn = await POSE_MANAGER.draw_random_poses(count=count, include_back=include_back, framing=framing)
        if apply_to_project:
            pid = STORE.resolve_project_id(project_id)
            STORE.update_project_meta(pid, {"framing": framing})
            STORE.save_pose_selections(pid, drawn["poses"], active_group_name=f"随机白模批次({count}姿)", source="mcp")
        return _enrich_urls(drawn)

    @mcp.tool(
        name="plan_estimate",
        description=(
            "生成出图计划与成本预估（只算不跑，不扣费）。"
            "mode 可选：'pilot_3plus1'（定妆1张+最难3张）、'remaining_17'（其余17张）、'full_20'（整轮20+1张）、'anchor_only'。"
            "同时检查取景与所选白模姿态是否兼容。"
        ),
    )
    def plan_estimate(
        project_id: str | None = None,
        mode: Literal["pilot_3plus1", "remaining_17", "full_20", "anchor_only"] = "full_20",
        groups: list[str] | None = None,
        shot_ids: list[str] | None = None,
        provider_id: str | None = None,
        force_regenerate: bool = False,
    ) -> dict[str, Any]:
        return PIPELINE.estimate_plan(
            project_id=project_id,
            mode=mode,
            shot_ids=shot_ids,
            groups=groups,
            provider_id=provider_id,
            force_regenerate=force_regenerate,
        )

    @mcp.tool(
        name="shot_prepare_for_agent",
        description=(
            "【智能体自身模型生图 · 第一步：领料】当工作台未配置云端 API Key（或指定由智能体自身生图）时调用。"
            "返回目标镜头的完整单姿态隔离提示词 `prompt_used`、负面词 `negative_prompt`、画幅 `aspect_ratio` 以及全部真传参考图原文件的局域网下载链接 `reference_images[].image_url`（设 include_base64=True 可直接返回 base64 data_uri）。"
            "注意：若 `anchor-01` 定妆基准图尚未生成，本工具会自动先返回 `anchor-01` 并告知 `pending_after_anchor` 清单；请先生成并调 `shot_submit_from_agent` 回传 `anchor-01`，再调本工具领取携带了定妆锚点图的后续镜头！"
        ),
    )
    async def shot_prepare_for_agent(
        project_id: str | None = None,
        mode: Literal["pilot_3plus1", "remaining_17", "full_20", "anchor_only", "custom"] = "pilot_3plus1",
        groups: list[str] | None = None,
        shot_ids: list[str] | None = None,
        force_regenerate: bool = False,
        simplified_limbs: bool = False,
        extra_prompt_note: str = "",
        include_base64: bool = False,
    ) -> dict[str, Any]:
        eff_mode = "custom" if (shot_ids or groups) else mode
        res = await PIPELINE.prepare_shots_for_agent(
            project_id=project_id,
            mode=eff_mode,
            shot_ids=shot_ids,
            groups=groups,
            force_regenerate=force_regenerate,
            simplified_limbs=simplified_limbs,
            extra_prompt_note=extra_prompt_note,
            include_base64=include_base64,
        )
        return _enrich_urls(res)

    @mcp.tool(
        name="shot_submit_from_agent",
        description=(
            "【智能体自身模型生图 · 第二步：回传成图质检归档】当你用自身生图模型（如 image-generator / Nano Banana）生成完单张图片后调用。"
            "跨电脑局域网调用请读取你生成的本地图片转为 Base64 传入 `image_base64`（也可传 `image_url` 或工作台同机 `file_path`）。"
            "工作台将自动存为标准英文名 WebP（如 output/fullbody/fullbody-01.webp）、归档历史版本至 history/、执行四维自动质检并实时刷新网页画册！"
        ),
    )
    async def shot_submit_from_agent(
        shot_id: str,
        image_base64: str | None = None,
        image_url: str | None = None,
        file_path: str | None = None,
        agent_model_name: str = "mcp-agent-builtin-model",
        project_id: str | None = None,
    ) -> dict[str, Any]:
        res = await PIPELINE.submit_agent_generated_shot(
            shot_id=shot_id,
            project_id=project_id,
            image_base64=image_base64,
            image_url=image_url,
            file_path=file_path,
            agent_model_name=agent_model_name,
        )
        return _enrich_urls(res)

    @mcp.tool(
        name="batch_start",
        description=(
            "启动真传参考图 + 白模单姿态隔离生图流水线。"
            "• 若工作台已启用云端 API Key（Seedream/Qwen/Gemini），由工作台后台直接并发请求云端出图；"
            "• 若工作台未配置云端 API Key（默认走 `agent_self`），本工具不会报错，而是自动切换为【智能体自身模型接力模式】并返回 `ready_shots` 物料包（等同于调用 `shot_prepare_for_agent`），你只需接着用自身生图模型生成并调 `shot_submit_from_agent` 回传即可！"
        ),
    )
    async def batch_start(
        project_id: str | None = None,
        mode: Literal["pilot_3plus1", "remaining_17", "full_20", "anchor_only"] = "pilot_3plus1",
        groups: list[str] | None = None,
        shot_ids: list[str] | None = None,
        provider_id: str | None = None,
        force_regenerate: bool = False,
        wait_for_completion: bool = False,
    ) -> dict[str, Any]:
        res = await PIPELINE.start_batch(
            project_id=project_id,
            mode=mode,
            shot_ids=shot_ids,
            groups=groups,
            provider_id=provider_id,
            force_regenerate=force_regenerate,
            source="mcp",
            wait_for_completion=wait_for_completion,
        )
        return _enrich_urls(res)

    @mcp.tool(
        name="batch_status",
        description="查询批量生图实时进度：当前阶段、激活姿态组、已完成张数、失败张数、累计花费金额（元）、剩余预算及各张成图的局域网预览 URL。",
    )
    def batch_status(project_id: str | None = None) -> dict[str, Any]:
        return _enrich_urls(PIPELINE.get_batch_status(project_id))

    @mcp.tool(
        name="batch_pause",
        description="暂停或取消正在运行的批量生图任务（止损随时可调）。action 可传 'pause' 或 'cancel'。",
    )
    def batch_pause(
        project_id: str | None = None,
        action: Literal["pause", "cancel"] = "pause",
    ) -> dict[str, Any]:
        return _enrich_urls(PIPELINE.pause_or_cancel(project_id=project_id, action=action, source="mcp"))

    @mcp.tool(
        name="batch_cancel",
        description="立即取消当前项目的生图队列任务（已生成的成图保留，未跑的不再扣费）。",
    )
    def batch_cancel(project_id: str | None = None) -> dict[str, Any]:
        return _enrich_urls(PIPELINE.pause_or_cancel(project_id=project_id, action="cancel", source="mcp"))

    @mcp.tool(
        name="image_retry",
        description=(
            "单张成图重做（如 shot_id='jeans-01'）。原图自动归档至 history/ 保留对比；"
            "• 若原图手脚肢体有多手/重叠问题，请设 simplified_limbs=True 触发【肢体有问题？只重做这一张】简化姿态安全重做！"
            "• 也支持传 pose_id 更换其他白模姿态、extra_prompt_note 补充修正要求、或 provider_id 更换生图通道。"
        ),
    )
    async def image_retry(
        shot_id: str,
        project_id: str | None = None,
        provider_id: str | None = None,
        pose_id: str | None = None,
        simplified_limbs: bool = False,
        extra_prompt_note: str = "",
    ) -> dict[str, Any]:
        res = await PIPELINE.retry_single_image(
            shot_id=shot_id,
            project_id=project_id,
            provider_id=provider_id,
            pose_id=pose_id,
            simplified_limbs=simplified_limbs,
            extra_prompt_note=extra_prompt_note,
            source="mcp",
        )
        return _enrich_urls(res)

    @mcp.tool(
        name="qc_results",
        description="获取全部成图的四维自动初筛质检报告（取景完整性、与主推商品原图色差比对、手脚姿势、背景一致性）与人工质检状态清单。",
    )
    def qc_results(project_id: str | None = None) -> dict[str, Any]:
        return _enrich_urls(PIPELINE.get_qc_results(project_id))

    @mcp.tool(
        name="qc_review",
        description="标记单张成图的质检结论（'approved' 通过 / 'redo' 待重做 / 'discarded' 废弃），或传 rollback_to_version 回退到历史旧版。",
    )
    def qc_review(
        shot_id: str,
        verdict: Literal["approved", "redo", "discarded", "pending"] = "approved",
        note: str = "",
        rollback_to_version: int | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        pid = STORE.resolve_project_id(project_id)
        if rollback_to_version is not None:
            shot = STORE.rollback_shot_version(pid, shot_id, rollback_to_version)
            return _enrich_urls({"action": "rollback", "shot": shot})
        shot = STORE.set_shot_qc_verdict(pid, shot_id, verdict=verdict, note=note)
        return _enrich_urls({"action": "verdict_updated", "shot": shot})

    @mcp.tool(
        name="export_pack",
        description=(
            "按组或整批打包导出英文编号成图 ZIP（如 jeans/jeans-01.webp）。"
            "group_key 传 'all' 导出整批，或传 'jacket' / 'tshirt' / 'jeans' / 'boots' / 'fullbody' / 'anchor' 单组打包。"
            "返回本地 ZIP 路径与局域网 HTTP 直连下载链接 lan_download_url。"
        ),
    )
    def export_pack(
        project_id: str | None = None,
        group_key: Literal["all", "anchor", "jacket", "tshirt", "jeans", "boots", "fullbody"] = "all",
        output_dir: str | None = None,
        only_approved: bool = False,
        overwrite: bool = True,
    ) -> dict[str, Any]:
        return PIPELINE.export_zip_pack(
            project_id=project_id,
            group_key=group_key,
            output_dir=output_dir,
            only_approved=only_approved,
            overwrite=overwrite,
            lan_base_url=_lan_base_url(),
            source="mcp",
        )

    @mcp.prompt(
        name="run_fashion_shoot",
        description="8槽位真传参考图 + 白模姿态库 3+1 先验与 20 张批量出图标准执行模板",
    )
    def run_fashion_shoot_prompt(target_provider: str = "") -> str:
        prov_clause = f"使用生图通道 `{target_provider}`" if target_provider else "使用当前项目配置的默认生图通道"
        return (
            f"请帮我操作当前活跃的服饰电商项目，{prov_clause}执行标准拍摄任务：\n"
            "1. 调用 `asset_check` 核验 8 个核心素材槽位与当前挂载的白模姿态组（默认《外贸电商姿势组》）；\n"
            "2. 调用 `plan_estimate(mode='pilot_3plus1')` 汇报先验 3+1 张的姿态绑定、参考图锁定关系与预估费用；\n"
            "3. 调用 `batch_start(mode='pilot_3plus1', wait_for_completion=True)` 先生成定妆基准图与最难 3 张；\n"
            "4. 调用 `qc_results` 汇报质检结果与预览链接，询问是否继续放行其余 17 张 (`remaining_17`)。"
        )

    @mcp.prompt(
        name="run_fullbody_4",
        description="单独生成全身组 (4张) 任务的 MCP 标准指令模板",
    )
    def run_fullbody_4_prompt(target_provider: str = "") -> str:
        prov_clause = f"使用生图通道 `{target_provider}`" if target_provider else "使用当前项目配置的默认生图通道"
        return (
            f"请帮我操作当前活跃项目，{prov_clause}单独执行【中景全身组 (4 张)】生成任务：\n"
            "1. 调用 `asset_check` 确认 8 个核心素材槽位已就绪，并确认当前绑定的 4 个白模姿态；\n"
            "2. 调用 `plan_estimate(groups=['fullbody'])` 核算全身组 4 张（及未生成时的定妆基准锚点）预估花费；\n"
            "3. 调用 `batch_start(groups=['fullbody'], wait_for_completion=True)` 启动并等待全身组 4 张生成完毕；\n"
            "4. 调用 `qc_results` 汇报全身组 4 张的质检结果与局域网预览图 URL，如需打包则调 `export_pack(group_key='fullbody')`。"
        )

    return mcp


MCP_INSTANCE = create_mcp_server()

LAN_TRANSPORT_SECURITY = TransportSecuritySettings(
    enable_dns_rebinding_protection=False,
    validate_host=False,
    validate_origin=False,
)
