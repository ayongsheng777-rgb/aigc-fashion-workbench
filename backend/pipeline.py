from __future__ import annotations

import asyncio
import os
import uuid
import zipfile
from pathlib import Path
from typing import Any

from backend.config import EXPORTS_ROOT
from backend.models import SHOT_TEMPLATE_BY_ID, ShotTemplate
from backend.pose_library import POSE_MANAGER
from backend.project_store import STORE, WorkbenchStore, slugify_name
from backend.prompts import build_reference_bundle, compose_single_pose_shot_prompt
from backend.providers import generate_with_provider
from backend.qc import run_auto_qc


class PipelineOrchestrator:
    """Manages 8-slot + white-model pose 3+1 pilot & 20-shot batch execution, framing alignment checks,
    single-pose isolated prompt assembly, budget cap hard-stops, simplified limb redo, and ZIP export.
    """

    def __init__(self, store: WorkbenchStore) -> None:
        self.store = store
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._cancel_flags: dict[str, str] = {}

    def resolve_provider_for_group(self, project_id: str, group_key: str, explicit_provider: str | None = None) -> str:
        allow_mock = os.environ.get("WORKBENCH_ALLOW_MOCK", "") == "1"
        if explicit_provider and explicit_provider.strip():
            cand = explicit_provider.strip()
            if cand != "mock_demo" or allow_mock:
                return cand
        settings = self.store.get_settings()
        overrides = settings.get("group_provider_overrides") or {}
        if group_key in overrides and overrides[group_key]:
            if overrides[group_key] != "mock_demo" or allow_mock:
                return overrides[group_key]
        proj = self.store.get_project(project_id)
        chosen = proj["meta"].get("default_provider") or settings.get("default_provider", "seedream")
        if chosen == "mock_demo" and not allow_mock:
            for ch in self.store.list_channels(for_mcp=True):
                if ch["phase_status"] in ("phase1_ready", "custom_configurable") and ch["has_api_key"]:
                    return ch["provider_id"]
            return "seedream"
        return chosen

    def select_target_shots(
        self,
        project_id: str,
        mode: str = "pilot_3plus1",
        shot_ids: list[str] | None = None,
        groups: list[str] | None = None,
        force_regenerate: bool = False,
    ) -> list[dict[str, Any]]:
        all_shots = self.store.get_shots(project_id)
        candidates: list[dict[str, Any]] = []

        if shot_ids:
            wanted = set(shot_ids)
            candidates = [s for s in all_shots if s["shot_id"] in wanted]
        elif groups:
            gset = set(groups)
            anchor = next((s for s in all_shots if s["is_anchor"]), None)
            if anchor and anchor["status"] != "completed":
                candidates.append(anchor)
            candidates.extend(s for s in all_shots if s["group_key"] in gset and not s["is_anchor"])
        elif mode == "anchor_only":
            candidates = [s for s in all_shots if s["is_anchor"]]
        elif mode == "pilot_3plus1":
            candidates = [s for s in all_shots if s["is_anchor"] or s["is_pilot_hard3"]]
        elif mode == "remaining_17":
            anchor = next((s for s in all_shots if s["is_anchor"]), None)
            if anchor and anchor["status"] != "completed":
                candidates.append(anchor)
            candidates.extend(s for s in all_shots if not s["is_anchor"] and not s["is_pilot_hard3"])
        else:
            candidates = list(all_shots)

        if not force_regenerate:
            candidates = [
                s
                for s in candidates
                if s["status"] != "completed" or s["manual_qc_verdict"] == "redo"
            ]
        return candidates

    def _validate_poses_framing(self, pose_sels: list[dict[str, Any]], framing: str) -> tuple[bool, str]:
        for p in pose_sels:
            ok, msg = POSE_MANAGER.check_framing_compatibility(p["system"], framing)  # type: ignore[arg-type]
            if not ok:
                return False, f"姿态【{p['poseName']}】({p['system']}) 与取景不匹配：{msg}"
        return True, ""

    def estimate_plan(
        self,
        project_id: str | None = None,
        mode: str = "full_20",
        shot_ids: list[str] | None = None,
        groups: list[str] | None = None,
        provider_id: str | None = None,
        force_regenerate: bool = False,
    ) -> dict[str, Any]:
        pid = self.store.resolve_project_id(project_id)
        proj = self.store.get_project(pid)
        asset_report = self.store.check_assets(pid)
        slots_map = {s["slot_index"]: s for s in proj["slots"]}
        pose_sels = proj["pose_selections"]
        framing = proj["meta"].get("framing", "full")

        framing_ok, framing_err = self._validate_poses_framing(pose_sels, framing)
        anchor_shot = next((s for s in proj["shots"] if s["is_anchor"]), None)
        anchor_path = anchor_shot.get("output_abs_path") if anchor_shot and anchor_shot["status"] == "completed" else None

        targets = self.select_target_shots(
            project_id=pid,
            mode=mode,
            shot_ids=shot_ids,
            groups=groups,
            force_regenerate=force_regenerate,
        )

        shot_plans: list[dict[str, Any]] = []
        estimated_cost = 0.0
        dropped_warnings: list[str] = []

        for sh in targets:
            eff_provider = self.resolve_provider_for_group(pid, sh["group_key"], provider_id)
            ch = self.store.get_channel(eff_provider, for_mcp=True) or {
                "provider_id": eff_provider,
                "display_name": eff_provider,
                "unit_price_cny": 0.0,
                "max_ref_images": 8,
                "has_api_key": False,
                "phase_status": "unknown",
            }
            tmpl = SHOT_TEMPLATE_BY_ID[sh["shot_id"]]
            assigned_pose = None
            if not tmpl.is_anchor and pose_sels:
                assigned_pose = pose_sels[(tmpl.pose_position - 1) % len(pose_sels)]

            inc, drop = build_reference_bundle(
                shot=tmpl,
                slots_map=slots_map,
                anchor_image_path=anchor_path,
                pose_ref_file_path=None,
                pose_display_label=(assigned_pose or {}).get("poseName", tmpl.default_pose_label),
                max_refs=int(ch.get("max_ref_images", 8)),
            )
            price = float(ch.get("unit_price_cny", 0.0))
            estimated_cost += price
            if drop:
                dropped_roles = "、".join(r.role for r in drop)
                dropped_warnings.append(
                    f"{sh['shot_id']} 在通道 {ch['display_name']}（上限 {ch['max_ref_images']} 张）将按优先级舍弃：{dropped_roles}"
                )
            shot_plans.append(
                {
                    "shot_id": sh["shot_id"],
                    "title": sh["title"],
                    "group_key": sh["group_key"],
                    "is_anchor": sh["is_anchor"],
                    "is_pilot_hard3": sh["is_pilot_hard3"],
                    "pose_id": (assigned_pose or {}).get("poseId", "slot2_base"),
                    "pose_name": (assigned_pose or {}).get("poseName", "正面全身基准站姿" if tmpl.is_anchor else "随机白模姿态"),
                    "pose_angle": (assigned_pose or {}).get("angle", "正面"),
                    "provider_id": eff_provider,
                    "model_name": ch.get("model_name", ""),
                    "unit_price_cny": round(price, 4),
                    "included_ref_count": len(inc),
                    "included_roles": [f"图{r.ref_number}:{r.role}" for r in inc],
                    "dropped_roles": [r.role for r in drop],
                }
            )

        redo_reserve_cny = round(estimated_cost * 0.15, 4)
        current_spent = float(proj["meta"].get("round_spent_cny", 0.0))
        budget_limit = float(proj["meta"].get("budget_limit_cny", self.store.get_settings().get("budget_limit_cny", 20.0)))
        projected_total = round(current_spent + estimated_cost, 4)
        within_budget = projected_total <= budget_limit + 1e-6

        return {
            "project_id": pid,
            "project_name": proj["name"],
            "mode": mode,
            "pose_mode": proj["pose_mode"],
            "active_pose_group": proj["summary"]["active_pose_group"],
            "framing": framing,
            "framing_compatible": framing_ok,
            "framing_error": framing_err,
            "assets_ready": asset_report["ready_to_run"],
            "missing_slots": asset_report["missing_slots"],
            "error_slots": asset_report["error_slots"],
            "planned_shot_count": len(shot_plans),
            "estimated_batch_cost_cny": round(estimated_cost, 4),
            "suggested_redo_reserve_cny": redo_reserve_cny,
            "estimated_with_reserve_cny": round(estimated_cost + redo_reserve_cny, 4),
            "already_spent_cny": round(current_spent, 4),
            "projected_cumulative_cny": projected_total,
            "budget_limit_cny": round(budget_limit, 2),
            "within_budget": within_budget,
            "dropped_ref_warnings": dropped_warnings,
            "shots": shot_plans,
        }

    async def start_batch(
        self,
        project_id: str | None = None,
        mode: str = "pilot_3plus1",
        shot_ids: list[str] | None = None,
        groups: list[str] | None = None,
        provider_id: str | None = None,
        force_regenerate: bool = False,
        source: str = "ui",
        bypass_ui_confirm: bool = False,
        wait_for_completion: bool = False,
        raise_budget_to_cny: float | None = None,
    ) -> dict[str, Any]:
        pid = self.store.resolve_project_id(project_id)

        if pid in self._tasks and not self._tasks[pid].done():
            return {
                "started": False,
                "status": "already_running",
                "project_id": pid,
                "message": "当前项目已有批量生图任务正在运行中，请通过 batch_status 查看进度或先暂停。",
            }

        if raise_budget_to_cny is not None and raise_budget_to_cny > 0:
            self.store.update_project_meta(pid, {"budget_limit_cny": float(raise_budget_to_cny)})

        asset_check = self.store.check_assets(pid)
        if not asset_check["ready_to_run"]:
            missing_names = [f"槽位{m['slot_index']}({m['title']})" for m in asset_check["missing_slots"]]
            err_names = [f"槽位{e['slot_index']}({','.join(e['issues'])})" for e in asset_check["error_slots"]]
            return {
                "started": False,
                "status": "assets_incomplete",
                "project_id": pid,
                "missing_slots": asset_check["missing_slots"],
                "error_slots": asset_check["error_slots"],
                "message": f"8个核心素材槽位体检未通过，禁止带病开跑！缺失/错误：{'; '.join(missing_names + err_names)}",
            }

        # Server-side framing compatibility re-verification (Section 7 & Section 12 #13)
        proj = self.store.get_project(pid)
        framing = proj["meta"].get("framing", "full")
        pose_sels = proj["pose_selections"]
        if pose_sels:
            ok_frame, frame_err = self._validate_poses_framing(pose_sels, framing)
            if not ok_frame:
                return {
                    "started": False,
                    "status": "framing_mismatch",
                    "project_id": pid,
                    "message": frame_err,
                }
        else:
            # Random mode (`poseMode == 'random'`): draw 4 stratified white-model poses matching framing!
            drawn_res = await POSE_MANAGER.draw_random_poses(count=4, include_back=False, framing=framing)  # type: ignore[arg-type]
            pose_sels = drawn_res["poses"]

        plan = self.estimate_plan(
            project_id=pid,
            mode=mode,
            shot_ids=shot_ids,
            groups=groups,
            provider_id=provider_id,
            force_regenerate=force_regenerate,
        )
        if plan["planned_shot_count"] == 0:
            return {
                "started": False,
                "status": "nothing_to_run",
                "project_id": pid,
                "plan": plan,
                "message": "所选范围内的镜头均已完成（断点续跑自动跳过已成功镜头；如需重跑请开启 force_regenerate 或使用单张重做）。",
            }

        first_prov = plan["shots"][0]["provider_id"]
        first_ch = self.store.get_channel(first_prov, for_mcp=False)
        if not first_ch:
            return {"started": False, "status": "invalid_provider", "project_id": pid, "message": f"未知生图通道: {first_prov}"}
        if first_ch["phase_status"] == "phase3_pending":
            return {
                "started": False,
                "status": "provider_phase3_pending",
                "project_id": pid,
                "message": f"通道【{first_ch['display_name']}】为三期待接通配置位，一期请选择火山 Seedream、阿里 Qwen-Image、Google Gemini Image 或自定义兼容接口。",
            }
        if not first_ch["has_api_key"]:
            return {
                "started": False,
                "status": "missing_api_key",
                "project_id": pid,
                "message": f"通道【{first_ch['display_name']}】尚未填写 API Key，已拦截开跑（绝不生成假方案图）。请在工作台右上角【模型通道与密钥】中填入加密 Key 后再启动。",
            }

        settings = self.store.get_settings()
        if not plan["within_budget"]:
            cfm = self.store.create_confirmation(
                project_id=pid,
                action_type="budget_exceeded_batch",
                summary=f"启动 {mode}（共 {plan['planned_shot_count']} 张）预计累计花费 ¥{plan['projected_cumulative_cny']:.2f}，超出单轮预算上限 ¥{plan['budget_limit_cny']:.2f}",
                estimated_cost_cny=plan["estimated_batch_cost_cny"],
                payload={
                    "mode": mode,
                    "shot_ids": shot_ids,
                    "groups": groups,
                    "provider_id": provider_id,
                    "force_regenerate": force_regenerate,
                    "suggested_new_budget": round(plan["projected_cumulative_cny"] + 5.0, 2),
                },
            )
            self.store.update_project_meta(pid, {"batch_state": "paused_budget_exceeded"})
            return {
                "started": False,
                "status": "budget_limit_exceeded",
                "project_id": pid,
                "confirm_id": cfm["confirm_id"],
                "plan": plan,
                "message": (
                    f"单轮预算护栏触发：当前已花 ¥{plan['already_spent_cny']:.2f} + 本批预估 ¥{plan['estimated_batch_cost_cny']:.2f} "
                    f"= ¥{plan['projected_cumulative_cny']:.2f}，超过单轮上限 ¥{plan['budget_limit_cny']:.2f}。请在工作台界面确认调高预算上限后再继续。"
                ),
            }

        if (
            source == "mcp"
            and not bypass_ui_confirm
            and settings.get("confirmation_mode") == "ui_confirm"
            and plan["estimated_batch_cost_cny"] > 0
        ):
            cfm = self.store.create_confirmation(
                project_id=pid,
                action_type="mcp_batch_start",
                summary=f"MCP 助手请求启动 {mode}（{plan['planned_shot_count']} 张，通道 {first_ch['display_name']}）",
                estimated_cost_cny=plan["estimated_batch_cost_cny"],
                payload={
                    "mode": mode,
                    "shot_ids": shot_ids,
                    "groups": groups,
                    "provider_id": provider_id,
                    "force_regenerate": force_regenerate,
                },
            )
            return {
                "started": False,
                "status": "awaiting_ui_confirmation",
                "project_id": pid,
                "confirm_id": cfm["confirm_id"],
                "plan": plan,
                "message": "当前已开启“严格界面弹窗确认”模式，请在网页工作台点击弹窗【确认执行】按钮后开跑。",
            }

        self._cancel_flags.pop(pid, None)
        target_ids = [s["shot_id"] for s in plan["shots"]]
        batch_key = "batch_" + uuid.uuid4().hex[:10]
        stage_name = "pilot" if mode == "pilot_3plus1" else ("anchor" if mode == "anchor_only" else "full_batch")
        self.store.update_project_meta(pid, {"batch_state": "running", "pipeline_stage": stage_name})
        self.store.log_activity(
            f"启动生图流水线 [{mode}]：共 {len(target_ids)} 张，姿态组《{proj['summary']['active_pose_group']}》，预估 ¥{plan['estimated_batch_cost_cny']:.2f}",
            source=source,
            project_id=pid,
        )

        task = asyncio.create_task(
            self._run_shots_worker(
                project_id=pid,
                shot_ids=target_ids,
                batch_poses=pose_sels,
                batch_key=batch_key,
                explicit_provider=provider_id,
            )
        )
        self._tasks[pid] = task

        if wait_for_completion:
            await task
            return {
                "started": True,
                "completed_inline": True,
                "batch_key": batch_key,
                "status": self.get_batch_status(pid),
                "plan": plan,
            }

        return {
            "started": True,
            "completed_inline": False,
            "project_id": pid,
            "batch_key": batch_key,
            "queued_shots": target_ids,
            "plan": plan,
            "message": f"已启动 {len(target_ids)} 张生图任务，可随时调用 batch_status 查询实时进度。",
        }

    async def _run_shots_worker(
        self,
        project_id: str,
        shot_ids: list[str],
        batch_poses: list[dict[str, Any]],
        batch_key: str,
        explicit_provider: str | None = None,
    ) -> None:
        try:
            total_count = len(shot_ids)
            all_batch_pose_names = [p["poseName"] for p in batch_poses]
            index_map = {sid: idx for idx, sid in enumerate(shot_ids, start=1)}

            remaining_ids = list(shot_ids)
            if "anchor-01" in remaining_ids:
                remaining_ids.remove("anchor-01")
                ok = await self._execute_single_shot(
                    project_id=project_id,
                    shot_id="anchor-01",
                    batch_poses=batch_poses,
                    other_pose_names=all_batch_pose_names,
                    shot_idx_in_batch=index_map["anchor-01"],
                    total_in_batch=total_count,
                    batch_key=batch_key,
                    explicit_provider=explicit_provider,
                )
                if not ok and self._cancel_flags.get(project_id):
                    return

            if not remaining_ids:
                self._finalize_batch_state(project_id)
                return

            sample_prov = self.resolve_provider_for_group(project_id, "jeans", explicit_provider)
            sample_ch = self.store.get_channel(sample_prov, for_mcp=True) or {}
            concurrency = max(1, min(6, int(sample_ch.get("concurrency", 3))))
            sem = asyncio.Semaphore(concurrency)

            async def _guarded(sid: str) -> None:
                async with sem:
                    if self._cancel_flags.get(project_id):
                        return
                    await self._execute_single_shot(
                        project_id=project_id,
                        shot_id=sid,
                        batch_poses=batch_poses,
                        other_pose_names=all_batch_pose_names,
                        shot_idx_in_batch=index_map[sid],
                        total_in_batch=total_count,
                        batch_key=batch_key,
                        explicit_provider=explicit_provider,
                    )

            await asyncio.gather(*[_guarded(sid) for sid in remaining_ids])
            self._finalize_batch_state(project_id)
        except Exception as exc:
            self.store.log_activity(f"流水线异常中止: {exc}", source="pipeline", project_id=project_id, level="error")
            self.store.update_project_meta(project_id, {"batch_state": "paused"})

    def _finalize_batch_state(self, project_id: str) -> None:
        flag = self._cancel_flags.get(project_id, "")
        proj = self.store.get_project(project_id)
        cur_state = proj["meta"].get("batch_state", "running")
        if cur_state == "paused_budget_exceeded":
            return
        if flag == "pause":
            self.store.update_project_meta(project_id, {"batch_state": "paused"})
        elif flag == "cancel":
            self.store.update_project_meta(project_id, {"batch_state": "cancelled"})
        else:
            stage = "qc" if proj["summary"]["completed_20_count"] >= 20 else proj["meta"].get("pipeline_stage", "pilot")
            self.store.update_project_meta(project_id, {"batch_state": "completed", "pipeline_stage": stage})
            self.store.log_activity(
                f"批次执行完毕：已完成 {proj['summary']['completed_20_count']}/20 张成图，累计花费 ¥{proj['summary']['round_spent_cny']:.2f}",
                source="pipeline",
                project_id=project_id,
            )

    async def _execute_single_shot(
        self,
        project_id: str,
        shot_id: str,
        batch_poses: list[dict[str, Any]],
        other_pose_names: list[str],
        shot_idx_in_batch: int,
        total_in_batch: int,
        batch_key: str,
        explicit_provider: str | None = None,
        override_pose_sel: dict[str, Any] | None = None,
        simplified_redo: bool = False,
        existing_base_prompt: str = "",
        extra_prompt_note: str = "",
    ) -> bool:
        if self._cancel_flags.get(project_id):
            return False

        proj = self.store.get_project(project_id)
        settings = self.store.get_settings()
        tmpl = SHOT_TEMPLATE_BY_ID[shot_id]

        primary_id = self.resolve_provider_for_group(project_id, tmpl.group_key, explicit_provider)
        fallbacks = [fb for fb in (settings.get("fallback_providers") or []) if fb != primary_id]
        provider_chain = [primary_id] + fallbacks

        slots_map = {s["slot_index"]: s for s in proj["slots"]}
        anchor_shot = next((s for s in proj["shots"] if s["is_anchor"]), None)
        anchor_path = anchor_shot.get("output_abs_path") if anchor_shot and anchor_shot["status"] == "completed" else None
        aspect_ratio = proj["meta"].get("aspect_ratio") or settings.get("default_aspect_ratio", "3:4")
        framing = proj["meta"].get("framing", "full")
        anti_ai = bool(settings.get("anti_ai_style", True))

        # Assign exact single pose for this shot
        pose_sel: dict[str, Any] | None = None
        pose_ref_file: str | None = None
        if not tmpl.is_anchor:
            if override_pose_sel:
                pose_sel = override_pose_sel
            elif batch_poses:
                pose_sel = batch_poses[(tmpl.pose_position - 1) % len(batch_poses)]
            if pose_sel:
                pose_ref_file = await POSE_MANAGER.resolve_pose_reference_file(pose_sel)

        pose_id = (pose_sel or {}).get("poseId", "anchor-slot2")
        pose_name = (pose_sel or {}).get("poseName", tmpl.default_pose_label)
        pose_angle = (pose_sel or {}).get("angle", "正面")
        pose_random = bool((pose_sel or {}).get("isRandom", False))
        pose_tier = str((pose_sel or {}).get("tierLabel", ""))
        pose_display = f"{'随机 · ' + pose_tier + '：' if pose_random else ''}{pose_name} ({pose_angle})"

        last_err = ""
        last_mod_blocked = False
        used_prov = primary_id
        used_model = ""

        for chain_idx, prov_id in enumerate(provider_chain):
            ch = self.store.get_channel(prov_id, for_mcp=False)
            if not ch or ch.get("phase_status") == "phase3_pending" or not ch.get("has_api_key"):
                continue

            fresh_meta = self.store.get_project(project_id)["meta"]
            spent_now = float(fresh_meta.get("round_spent_cny", 0.0))
            limit_now = float(fresh_meta.get("budget_limit_cny", 20.0))
            unit_cost = float(ch.get("unit_price_cny", 0.0))
            if unit_cost > 0 and (spent_now + unit_cost) > (limit_now + 1e-6):
                self._cancel_flags[project_id] = "pause"
                self.store.update_project_meta(project_id, {"batch_state": "paused_budget_exceeded"})
                self.store.log_activity(
                    f"单轮预算到顶自动停跑：已花 ¥{spent_now:.2f}，下一张 {shot_id} 需 ¥{unit_cost:.2f}，超上限 ¥{limit_now:.2f}",
                    source="guardrail",
                    project_id=project_id,
                    level="warn",
                )
                return False

            if chain_idx > 0:
                self.store.log_activity(
                    f"⚠️ 镜头 {shot_id} 主通道失败，按预设顺序切换备用通道【{ch['display_name']} / {ch['model_name']}】重试",
                    source="fallback",
                    project_id=project_id,
                    level="warn",
                )

            used_prov = prov_id
            used_model = ch["model_name"]
            self.store.mark_shot_running(project_id, shot_id, used_prov, used_model)

            inc_refs, drop_refs = build_reference_bundle(
                shot=tmpl,
                slots_map=slots_map,
                anchor_image_path=anchor_path,
                pose_ref_file_path=pose_ref_file,
                pose_display_label=pose_display,
                max_refs=int(ch.get("max_ref_images", 8)),
            )
            if drop_refs:
                self.store.log_activity(
                    f"提示：{shot_id} 因通道 {ch['display_name']} 参考图上限({ch['max_ref_images']})，按优先级舍弃：{[r.role for r in drop_refs]}",
                    source="ref_limit",
                    project_id=project_id,
                    level="warn",
                )

            assembled = compose_single_pose_shot_prompt(
                shot=tmpl,
                included_refs=inc_refs,
                slots_map=slots_map,
                pose_sel=pose_sel,
                other_batch_pose_names=other_pose_names,
                shot_index_in_batch=shot_idx_in_batch,
                total_in_batch=total_in_batch,
                anti_ai_style=anti_ai,
                aspect_ratio=aspect_ratio,
                framing=framing,
                simplified_redo=simplified_redo,
                existing_base_prompt=existing_base_prompt,
                extra_note=extra_prompt_note,
            )

            api_key = self.store.get_channel_decrypted_key(prov_id)

            for attempt in range(2):
                res = await generate_with_provider(
                    channel=ch,
                    api_key=api_key,
                    shot=tmpl,
                    included_refs=inc_refs,
                    dropped_refs=drop_refs,
                    prompt=assembled["prompt_used"],
                    negative_prompt=assembled["negative_prompt"],
                    aspect_ratio=aspect_ratio,
                )
                if res.success and res.image_bytes:
                    hero_slot = slots_map.get(tmpl.hero_slot_index) if tmpl.hero_slot_index else None
                    bg_slot = slots_map.get(8)
                    qc_report = run_auto_qc(
                        generated_bytes=res.image_bytes,
                        shot_kind=tmpl.shot_kind,
                        group_key=tmpl.group_key,
                        expected_aspect_ratio=aspect_ratio,
                        hero_slot=hero_slot,
                        bg_slot=bg_slot,
                    )
                    self.store.save_generated_shot(
                        project_id=project_id,
                        shot_id=shot_id,
                        image_bytes=res.image_bytes,
                        provider_id=used_prov,
                        model_name=used_model,
                        cost_cny=res.actual_cost_cny,
                        prompt_text=assembled["prompt_used"],
                        negative_prompt=assembled["negative_prompt"],
                        base_prompt=assembled["base_prompt"],
                        pose_breakdown=assembled["pose_breakdown"],
                        pose_id=pose_id,
                        pose_label=pose_display,
                        pose_random=pose_random,
                        pose_tier=pose_tier,
                        batch_key=batch_key,
                        included_refs=res.included_refs,
                        dropped_refs=res.dropped_refs,
                        auto_qc=qc_report,
                    )
                    self.store.log_activity(
                        f"✅ 出图完成 {shot_id} · {pose_display} [{ch['display_name']}] 花费 ¥{res.actual_cost_cny:.2f}",
                        source="pipeline",
                        project_id=project_id,
                    )
                    return True

                last_err = res.error_reason
                last_mod_blocked = res.is_moderation_blocked
                if res.is_moderation_blocked:
                    break
                if attempt == 0:
                    await asyncio.sleep(1.2)

            if last_mod_blocked:
                break

        self.store.save_failed_shot(
            project_id=project_id,
            shot_id=shot_id,
            provider_id=used_prov,
            model_name=used_model,
            error_reason=last_err or "生图请求失败",
            is_moderation_blocked=last_mod_blocked,
        )
        self.store.log_activity(f"❌ 出图失败 {shot_id}: {last_err}", source="pipeline", project_id=project_id, level="error")
        return False

    def pause_or_cancel(self, project_id: str | None = None, action: str = "pause", source: str = "ui") -> dict[str, Any]:
        pid = self.store.resolve_project_id(project_id)
        act = "cancel" if action == "cancel" else "pause"
        self._cancel_flags[pid] = act
        new_state = "cancelled" if act == "cancel" else "paused"
        self.store.update_project_meta(pid, {"batch_state": new_state})
        self.store.log_activity(
            f"已执行{'取消' if act == 'cancel' else '暂停'}指令（正在收尾当前请求，后续队列停止扣费）",
            source=source,
            project_id=pid,
            level="warn",
        )
        return self.get_batch_status(pid)

    async def retry_single_image(
        self,
        shot_id: str,
        project_id: str | None = None,
        provider_id: str | None = None,
        pose_id: str | None = None,
        simplified_limbs: bool = False,
        extra_prompt_note: str = "",
        raise_budget_to_cny: float | None = None,
        source: str = "ui",
    ) -> dict[str, Any]:
        """Supports both normal single-image redo and Section 9 `redoWorkSimplified` ('肢体有问题？只重做这一张')."""
        pid = self.store.resolve_project_id(project_id)
        if shot_id not in SHOT_TEMPLATE_BY_ID:
            raise ValueError(f"未知镜头编号: {shot_id}")

        if raise_budget_to_cny is not None and raise_budget_to_cny > 0:
            self.store.update_project_meta(pid, {"budget_limit_cny": float(raise_budget_to_cny)})

        tmpl = SHOT_TEMPLATE_BY_ID[shot_id]
        eff_prov = self.resolve_provider_for_group(pid, tmpl.group_key, provider_id)
        ch = self.store.get_channel(eff_prov, for_mcp=False)
        if not ch:
            raise ValueError(f"未知生图通道: {eff_prov}")
        if ch["phase_status"] == "phase3_pending":
            raise ValueError(f"通道【{ch['display_name']}】为三期待接通配置位，请选择一期已接通通道")
        if not ch["has_api_key"]:
            raise ValueError(f"通道【{ch['display_name']}】尚未填写 API Key，请先在设置中配置加密密钥")

        proj = self.store.get_project(pid)
        prev_shot = self.store.get_shot(pid, shot_id)
        spent = float(proj["meta"].get("round_spent_cny", 0.0))
        limit = float(proj["meta"].get("budget_limit_cny", 20.0))
        price = float(ch.get("unit_price_cny", 0.0))

        if price > 0 and (spent + price) > (limit + 1e-6):
            cfm = self.store.create_confirmation(
                project_id=pid,
                action_type="budget_exceeded_retry",
                summary=f"单张重做 {shot_id} 需 ¥{price:.2f}，累计将达 ¥{spent + price:.2f}（超单轮上限 ¥{limit:.2f}）",
                estimated_cost_cny=price,
                payload={
                    "shot_id": shot_id,
                    "provider_id": eff_prov,
                    "pose_id": pose_id,
                    "simplified_limbs": simplified_limbs,
                    "extra_prompt_note": extra_prompt_note,
                    "suggested_new_budget": round(spent + price + 5.0, 2),
                },
            )
            return {
                "retried": False,
                "status": "budget_limit_exceeded",
                "confirm_id": cfm["confirm_id"],
                "message": f"超单轮预算上限（已花 ¥{spent:.2f} / 上限 ¥{limit:.2f}），请在工作台界面确认调高上限后再重做。",
            }

        # Resolve pose override if specified, otherwise preserve original shot's pose or current project pose selection
        override_pose_sel: dict[str, Any] | None = None
        if pose_id and pose_id.strip():
            target_pid = pose_id.strip()
            # Search project pose_selections, preset groups, and white-model catalog
            for ps in proj["pose_selections"]:
                if ps["poseId"] == target_pid:
                    override_pose_sel = ps
                    break
            if not override_pose_sel:
                for pg in self.store.list_pose_groups():
                    for ps in pg["selections"]:
                        if ps["poseId"] == target_pid:
                            override_pose_sel = ps
                            break
            if not override_pose_sel:
                catalog = await POSE_MANAGER.get_pose_catalog()
                for grp in catalog["poses"]:
                    for ang in grp["angles"]:
                        if ang["id"] == target_pid:
                            override_pose_sel = POSE_MANAGER.normalize_selection_readback(
                                {
                                    "position": 1,
                                    "poseId": ang["id"],
                                    "poseName": grp["name"],
                                    "system": grp["system"],
                                    "category": grp["category"],
                                    "angle": ang["angle"],
                                    "viewMode": "white",
                                }
                            )
                            break

        self._cancel_flags.pop(pid, None)
        mode_tag = "肢体简化安全重做" if simplified_limbs else "单张重做"
        self.store.log_activity(f"触发{mode_tag} {shot_id}（原图保留在 history/ 供对比）", source=source, project_id=pid)

        batch_key = prev_shot.get("batch_key") or ("batch_" + uuid.uuid4().hex[:10])
        existing_base = prev_shot.get("base_prompt", "") if simplified_limbs else ""

        ok = await self._execute_single_shot(
            project_id=pid,
            shot_id=shot_id,
            batch_poses=proj["pose_selections"],
            other_pose_names=[p["poseName"] for p in proj["pose_selections"]],
            shot_idx_in_batch=1,
            total_in_batch=1,
            batch_key=batch_key,
            explicit_provider=eff_prov,
            override_pose_sel=override_pose_sel,
            simplified_redo=simplified_limbs,
            existing_base_prompt=existing_base,
            extra_prompt_note=extra_prompt_note,
        )
        updated_shot = self.store.get_shot(pid, shot_id)
        return {
            "retried": ok,
            "simplified_limbs": simplified_limbs,
            "status": updated_shot["status"],
            "shot": updated_shot,
            "round_spent_cny": self.store.get_project(pid)["summary"]["round_spent_cny"],
        }

    def get_batch_status(self, project_id: str | None = None) -> dict[str, Any]:
        pid = self.store.resolve_project_id(project_id)
        proj = self.store.get_project(pid)
        shots = proj["shots"]
        is_running = pid in self._tasks and not self._tasks[pid].done()
        batch_state = "running" if is_running else proj["meta"].get("batch_state", "idle")

        counts: dict[str, int] = {"pending": 0, "running": 0, "completed": 0, "failed": 0, "moderation_blocked": 0}
        for s in shots:
            counts[s["status"]] = counts.get(s["status"], 0) + 1

        return {
            "project_id": pid,
            "project_name": proj["name"],
            "batch_state": batch_state,
            "pipeline_stage": proj["meta"].get("pipeline_stage", "import"),
            "is_running": is_running,
            "pose_mode": proj["pose_mode"],
            "active_pose_group": proj["summary"]["active_pose_group"],
            "counts_all_21": counts,
            "completed_20_count": proj["summary"]["completed_20_count"],
            "anchor_completed": proj["summary"]["anchor_completed"],
            "pilot_3plus1_completed": proj["summary"]["pilot_3plus1_completed"],
            "round_spent_cny": proj["summary"]["round_spent_cny"],
            "budget_limit_cny": proj["summary"]["budget_limit_cny"],
            "budget_remaining_cny": round(
                max(0.0, proj["summary"]["budget_limit_cny"] - proj["summary"]["round_spent_cny"]), 4
            ),
            "pending_confirmations": self.store.list_pending_confirmations(pid),
            "shots": [
                {
                    "shot_id": s["shot_id"],
                    "group_key": s["group_key"],
                    "title": s["title"],
                    "pose_id": s.get("pose_id", ""),
                    "pose_label": s.get("pose_label", ""),
                    "status": s["status"],
                    "version": s["version"],
                    "provider_id": s["provider_id"],
                    "cost_cny": s["cost_cny"],
                    "auto_qc_overall": s["auto_qc"].get("overall_status", ""),
                    "manual_qc_verdict": s["manual_qc_verdict"],
                    "error_reason": s["error_reason"],
                    "image_url": s["image_url"],
                }
                for s in shots
            ],
        }

    def get_qc_results(self, project_id: str | None = None) -> dict[str, Any]:
        pid = self.store.resolve_project_id(project_id)
        proj = self.store.get_project(pid)
        items = []
        warn_ids = []
        fail_ids = []
        for s in proj["shots"]:
            if s["status"] != "completed":
                continue
            overall = s["auto_qc"].get("overall_status", "pass")
            if overall == "warn":
                warn_ids.append(s["shot_id"])
            elif overall == "fail":
                fail_ids.append(s["shot_id"])
            items.append(
                {
                    "shot_id": s["shot_id"],
                    "group_key": s["group_key"],
                    "title": s["title"],
                    "pose_id": s.get("pose_id", ""),
                    "pose_label": s.get("pose_label", ""),
                    "version": s["version"],
                    "history_count": len(s["history"]),
                    "auto_qc_overall": overall,
                    "auto_qc_checks": s["auto_qc"].get("checks", {}),
                    "manual_qc_verdict": s["manual_qc_verdict"],
                    "manual_qc_note": s["manual_qc_note"],
                    "dropped_refs": s["dropped_refs"],
                    "image_url": s["image_url"],
                }
            )
        return {
            "project_id": pid,
            "completed_total": len(items),
            "auto_warn_shots": warn_ids,
            "auto_fail_shots": fail_ids,
            "manual_approved_count": sum(1 for x in items if x["manual_qc_verdict"] == "approved"),
            "manual_redo_count": sum(1 for x in items if x["manual_qc_verdict"] == "redo"),
            "manual_discarded_count": sum(1 for x in items if x["manual_qc_verdict"] == "discarded"),
            "items": items,
        }

    def export_zip_pack(
        self,
        project_id: str | None = None,
        group_key: str = "all",
        output_dir: str | None = None,
        only_approved: bool = False,
        overwrite: bool = True,
        lan_base_url: str = "",
        source: str = "ui",
    ) -> dict[str, Any]:
        pid, _ = self.store.get_project_dir(project_id)
        proj = self.store.get_project(pid)

        eligible = []
        for s in proj["shots"]:
            if s["status"] != "completed" or not s["output_abs_path"]:
                continue
            if s["manual_qc_verdict"] == "discarded":
                continue
            if only_approved and s["manual_qc_verdict"] != "approved":
                continue
            if group_key != "all" and s["group_key"] != group_key:
                continue
            eligible.append(s)

        if not eligible:
            raise ValueError("当前筛选条件下没有可导出的成图（请先生成成图或检查是否全部被标记为废弃）")

        safe_proj = slugify_name(proj["name"])
        zip_filename = f"{safe_proj}_{group_key}_pack.zip"
        dest_folder = Path(output_dir).expanduser().resolve() if output_dir and output_dir.strip() else EXPORTS_ROOT
        dest_folder.mkdir(parents=True, exist_ok=True)
        zip_path = dest_folder / zip_filename

        if zip_path.exists() and not overwrite:
            raise ValueError(f"导出目标文件已存在 `{zip_path}`，如需覆盖请传 overwrite=True")

        packed_files: list[str] = []
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for s in eligible:
                src = Path(s["output_abs_path"])
                if src.exists():
                    arc_name = f"{s['group_key']}/{s['shot_id']}.webp"
                    zf.write(src, arcname=arc_name)
                    packed_files.append(arc_name)

        lan_zip = EXPORTS_ROOT / zip_filename
        if zip_path.resolve() != lan_zip.resolve():
            import shutil
            shutil.copy2(zip_path, lan_zip)

        self.store.update_project_meta(pid, {"pipeline_stage": "exported"})
        self.store.log_activity(
            f"📦 打包导出完成：{zip_filename}（含 {len(packed_files)} 张英文命名成图）",
            source=source,
            project_id=pid,
        )
        dl_path = f"/api/exports/{zip_filename}"
        return {
            "project_id": pid,
            "group_key": group_key,
            "file_count": len(packed_files),
            "files": packed_files,
            "zip_path": str(zip_path),
            "download_path": dl_path,
            "lan_download_url": f"{lan_base_url.rstrip('/')}{dl_path}" if lan_base_url else dl_path,
        }


PIPELINE = PipelineOrchestrator(STORE)
