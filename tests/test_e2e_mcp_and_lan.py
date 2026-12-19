from __future__ import annotations

import io
import json
import os
import socket
import sqlite3
import threading
import time
import zipfile
from pathlib import Path

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from PIL import Image


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_png_bytes(color: tuple[int, int, int], size: tuple[int, int] = (900, 1200), black_border: bool = False) -> bytes:
    im = Image.new("RGB", size, color)
    if black_border:
        for y in range(70):
            for x in range(size[0]):
                im.putpixel((x, y), (0, 0, 0))
                im.putpixel((x, size[1] - 1 - y), (0, 0, 0))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture(scope="module")
def live_workbench(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("workbench_v2_e2e")
    port = _find_free_port()
    os.environ["WORKBENCH_DATA_DIR"] = str(data_dir)
    os.environ["WORKBENCH_PROJECTS_DIR"] = str(data_dir / "projects")
    os.environ["WORKBENCH_PORT"] = str(port)
    os.environ["WORKBENCH_ALLOW_MOCK"] = "1"

    from backend.main import app
    from backend.project_store import STORE
    from backend.security import get_or_create_mcp_token

    # Register internal test-only mock_demo channel in test DB so offline E2E runs without real cloud charges
    with sqlite3.connect(str(STORE.global_db_path)) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO channels (
                provider_id, display_name, phase_status, phase_badge, enabled,
                base_url, model_name, aspect_ratio, resolution, concurrency,
                unit_price_cny, max_ref_images, currency, price_range_note, extra_config_json
            ) VALUES ('mock_demo', 'Test Compositor', 'sandbox_ready', 'Test Only', 1,
                      'local://test', 'test-v1', '3:4', '900x1200', 4, 0.0, 10, 'CNY', '', '{}')
            """
        )

    token = get_or_create_mcp_token()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            r = httpx.get(f"{base_url}/api/health", timeout=1.0)
            if r.status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    else:
        raise RuntimeError("Workbench server failed to start in time")

    yield {"base_url": base_url, "token": token, "data_dir": data_dir}
    server.should_exit = True
    thread.join(timeout=5.0)


@pytest.mark.asyncio
async def test_white_model_catalog_14_point_checklist(live_workbench):
    """Verifies Section 12 checklist of `bai-mo-fang-an-yi-zhi-ji-shu-wen-dang.md` + `外贸电商姿势组`."""
    base_url = live_workbench["base_url"]

    async with httpx.AsyncClient(timeout=30.0) as client:
        cat_res = await client.get(f"{base_url}/api/poses/catalog")
        assert cat_res.status_code == 200
        cat = cat_res.json()

        # 1. Total 104 groups, zero sexy/couple systems
        assert len(cat["poses"]) == 104
        systems = {p["system"] for p in cat["poses"]}
        assert systems == {"全身单人・标准系", "上半身单人", "自定义背面"}
        for p in cat["poses"]:
            assert p["category"] not in ("性感・大胆系", "挤胸・强调事业线系")

        # 2. Tier 1 = 46 (36 full + 4 upper + 6 back), Tier 2 = 37, Tier 3 = 21
        assert cat["counts"]["tier1_main"] == 46
        assert cat["counts"]["tier2_full_extra"] == 37
        assert cat["counts"]["tier3_upper_extra"] == 21

        # 3 & 12. Custom back = 6 (CB01..CB06), now upgraded with 3D Z-buffer Depth maps (hasDepth=True) + custom pose group CRUD!
        back_poses = [p for p in cat["poses"] if p["system"] == "自定义背面"]
        assert len(back_poses) == 6
        cb05 = next(p for p in back_poses if p["code"] == "CB05")
        assert cb05["name"] == "背面坐姿·双手搭膝"
        for bp in back_poses:
            assert bp["hasDepth"] is True
            depth_url = bp["angles"][0]["depthImgUrl"]
            assert depth_url.endswith("-depth.webp")
            dr = await client.get(f"{base_url}{depth_url}")
            assert dr.status_code == 200 and len(dr.content) > 500

        # 4. Upper pool = 25; random draw under framing='upper' draws ONLY from `上半身单人`
        assert cat["counts"]["upper_pool"] == 25
        proj_res = await client.post(
            f"{base_url}/api/projects",
            json={"name": "白模清单验收项目", "default_provider": "mock_demo"},
        )
        pid = proj_res.json()["project"]["project_id"]

        # Verify default active pose group is `外贸电商姿势组` with 4 white-model catalog poses
        assert proj_res.json()["project"]["summary"]["active_pose_group"] == "外贸电商姿势组"
        assert len(proj_res.json()["project"]["pose_selections"]) == 4
        assert proj_res.json()["project"]["summary"]["total_slots"] == 8

        # Verify adding & deleting custom one-click pose group
        save_grp_res = await client.post(
            f"{base_url}/api/poses/groups?project_id={pid}",
            json={
                "group_name": "背面与侧面自选组",
                "selections": [
                    {
                        "poseId": "custom-back-06",
                        "poseName": "背面半侧身·肩部微转",
                        "system": "自定义背面",
                        "category": "背面展示",
                        "angle": "背面",
                        "viewMode": "depth",
                    },
                    {
                        "poseId": "full_single_P018_side",
                        "poseName": "站立・双手扶腰",
                        "system": "全身单人・标准系",
                        "category": "站姿",
                        "angle": "侧面",
                        "viewMode": "depth",
                    },
                ],
            },
        )
        assert save_grp_res.status_code == 200
        assert any(g["group_name"] == "背面与侧面自选组" for g in save_grp_res.json()["pose_groups"])
        assert save_grp_res.json()["project"]["summary"]["active_pose_group"] == "背面与侧面自选组"
        del_grp_res = await client.delete(f"{base_url}/api/poses/groups/背面与侧面自选组")
        assert del_grp_res.status_code == 200
        assert not any(g["group_name"] == "背面与侧面自选组" for g in del_grp_res.json()["pose_groups"])
        await client.post(f"{base_url}/api/projects/{pid}/poses/apply-group", json={"group_name": "外贸电商姿势组"})

        rand_upper = await client.post(
            f"{base_url}/api/projects/{pid}/poses/draw-random",
            json={"count": 5, "includeBack": False, "framing": "upper"},
        )
        assert rand_upper.status_code == 200
        assert all(p["system"] == "上半身单人" for p in rand_upper.json()["poses"])

        # 5. Full framing random 10 with includeBack=True -> exact 2 distinct back poses at positions 9 & 10; count 5 -> exact 1 back at position 5
        rand_10 = (
            await client.post(
                f"{base_url}/api/projects/{pid}/poses/draw-random",
                json={"count": 10, "includeBack": True, "framing": "full"},
            )
        ).json()["poses"]
        assert len(rand_10) == 10
        assert [p["system"] == "自定义背面" for p in rand_10] == [False] * 8 + [True, True]
        assert rand_10[8]["poseId"] != rand_10[9]["poseId"]

        rand_5 = (
            await client.post(
                f"{base_url}/api/projects/{pid}/poses/draw-random",
                json={"count": 5, "includeBack": True, "framing": "full"},
            )
        ).json()["poses"]
        assert [p["system"] == "自定义背面" for p in rand_5] == [False] * 4 + [True]

        # 9 & 14. High-risk P014/握脚踝 safe rewrite & CB02 lookback vs true back rules
        from backend.models import SHOT_TEMPLATE_BY_ID
        from backend.prompts import compose_single_pose_shot_prompt

        p014_out = compose_single_pose_shot_prompt(
            shot=SHOT_TEMPLATE_BY_ID["fullbody-01"],
            included_refs=[],
            slots_map={},
            pose_sel={"poseId": "full_single_P014_front", "poseName": "握脚踝・单膝立起", "system": "全身单人・标准系", "category": "坐姿", "angle": "正面"},
        )
        assert p014_out["high_risk_rewritten"] is True
        assert "far away from ankles" in p014_out["pose_breakdown"]["leftArm"]
        assert "anatomically correct hands and fingers" in p014_out["prompt_used"]
        assert "three hands, duplicated hands, overlapping hands" in p014_out["negative_prompt"]

        cb02_out = compose_single_pose_shot_prompt(
            shot=SHOT_TEMPLATE_BY_ID["fullbody-03"],
            included_refs=[],
            slots_map={},
            pose_sel={"poseId": "custom-back-02", "poseName": "背面站立·回眸", "system": "自定义背面", "category": "背面展示", "angle": "背面"},
        )
        assert "BACK VIEW, SEEN FROM BEHIND" in cb02_out["prompt_used"]
        assert "允许头部向一侧肩膀上方微转露出自然侧脸回望" in cb02_out["prompt_used"]


@pytest.mark.asyncio
async def test_8slot_upload_mcp_execution_framing_guard_and_simplified_redo(live_workbench):
    base_url = live_workbench["base_url"]
    token = live_workbench["token"]
    data_dir: Path = live_workbench["data_dir"]

    async with httpx.AsyncClient(timeout=30.0) as web_client:
        # Unauthenticated MCP rejected
        assert (await web_client.post(f"{base_url}/mcp", json={})).status_code == 401

        # Encrypted key storage check
        secret = "sk-NEVER-EXPOSE-KEY-776655"
        await web_client.put(f"{base_url}/api/channels/seedream", json={"api_key": secret, "enabled": True})
        assert secret.encode("utf-8") not in (data_dir / "workbench.db").read_bytes()

        # Create project & upload 8 core reference slots (including Slot 8 with phone black bars -> auto-trimmed to 'ok'!)
        p_res = await web_client.post(
            f"{base_url}/api/projects",
            json={"name": "8槽位白模联调项目", "aspect_ratio": "3:4", "default_provider": "mock_demo"},
        )
        pid = p_res.json()["project"]["project_id"]

        files_8 = [
            ("files", ("01_model_face.png", _make_png_bytes((235, 204, 184)), "image/png")),
            ("files", ("02_base_pose.png", _make_png_bytes((220, 225, 232)), "image/png")),
            ("files", ("03_jacket.png", _make_png_bytes((52, 60, 70)), "image/png")),
            ("files", ("04_tshirt.png", _make_png_bytes((40, 42, 45)), "image/png")),
            ("files", ("05_jeans.png", _make_png_bytes((152, 186, 216)), "image/png")),
            ("files", ("06_boots.png", _make_png_bytes((66, 54, 48)), "image/png")),
            ("files", ("07_glasses.png", _make_png_bytes((36, 36, 40)), "image/png")),
            ("files", ("08_studio_bg.png", _make_png_bytes((236, 235, 231), black_border=True), "image/png")),
        ]
        up_res = await web_client.post(f"{base_url}/api/projects/{pid}/slots/batch-upload", files=files_8)
        assert up_res.status_code == 200
        proj_after_up = up_res.json()["project"]
        assert proj_after_up["summary"]["filled_slots"] == 8
        assert proj_after_up["summary"]["all_slots_ready"] is True
        slot8 = next(s for s in proj_after_up["slots"] if s["slot_index"] == 8)
        assert slot8["health_status"] == "ok"  # Black bars automatically trimmed on upload!

    # Connect via LAN MCP Streamable HTTP
    async with streamable_http_client(f"{base_url}/mcp?token={token}") as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            # Verify no API key leaks via workbench_overview
            ov = await session.call_tool("workbench_overview", {})
            assert "sk-NEVER-EXPOSE" not in ov.content[0].text

            # Checklist #13: Framing mismatch blocked! Set framing='upper' while `外贸电商姿势组` has full-body poses
            await session.call_tool("project_switch", {"framing": "upper"})
            mismatch_run = json.loads(
                (await session.call_tool("batch_start", {"mode": "pilot_3plus1"})).content[0].text
            )
            assert mismatch_run["started"] is False
            assert mismatch_run["status"] == "framing_mismatch"

            # Restore framing='full' and save project (`project_save`)
            save_res = json.loads(
                (await session.call_tool("project_save", {"framing": "full"})).content[0].text
            )
            assert Path(save_res["snapshot_path"]).exists()

            # Run 3+1 pilot synchronously
            pilot = json.loads(
                (
                    await session.call_tool(
                        "batch_start",
                        {"mode": "pilot_3plus1", "provider_id": "mock_demo", "wait_for_completion": True},
                    )
                ).content[0].text
            )
            assert pilot["started"] is True
            assert pilot["status"]["pilot_3plus1_completed"] is True

            # Checklist #8: Every generated shot in the batch MUST have a distinct `prompt_text` (`promptUsed`)!
            async with httpx.AsyncClient(timeout=10.0) as hc:
                full_proj = (await hc.get(f"{base_url}/api/projects/{pid}")).json()["project"]
            completed_prompts = [
                s["prompt_text"] for s in full_proj["shots"] if s["status"] == "completed"
            ]
            assert len(completed_prompts) == 4
            assert len(set(completed_prompts)) == 4  # All 4 prompts strictly distinct!

            # Checklist #10: Simplified limb redo (`simplified_limbs=True`) keeps original in history/ & preserves batch_key!
            orig_jeans = next(s for s in full_proj["shots"] if s["shot_id"] == "jeans-01")
            orig_batch_key = orig_jeans["batch_key"]
            redo_res = json.loads(
                (
                    await session.call_tool(
                        "image_retry",
                        {"shot_id": "jeans-01", "provider_id": "mock_demo", "simplified_limbs": True},
                    )
                ).content[0].text
            )
            assert redo_res["retried"] is True
            assert redo_res["simplified_limbs"] is True
            assert redo_res["shot"]["version"] == 2
            assert redo_res["shot"]["batch_key"] == orig_batch_key
            assert len(redo_res["shot"]["history"]) == 1

            # Export pack
            exp = json.loads((await session.call_tool("export_pack", {"group_key": "all"})).content[0].text)
            assert exp["file_count"] == 4

    async with httpx.AsyncClient(timeout=15.0) as dl_client:
        dl = await dl_client.get(f"{base_url}{exp['download_path']}")
        assert dl.status_code == 200
        with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
            assert "jeans/jeans-01.webp" in zf.namelist()


@pytest.mark.asyncio
async def test_agent_self_model_relay_without_cloud_api_keys(live_workbench):
    """Simulates a LAN MCP Agent (e.g. Antigravity on Windows) generating `fullbody` (4 shots)
    using its OWN built-in image model when ZERO cloud API keys are configured on the workbench!
    """
    import base64

    base_url = live_workbench["base_url"]
    token = live_workbench["token"]

    async with httpx.AsyncClient(timeout=30.0) as web_client:
        # Disable cloud channels so workbench has zero configured cloud API keys
        await web_client.put(f"{base_url}/api/channels/seedream", json={"enabled": False, "clear_key": True})
        p_res = await web_client.post(
            f"{base_url}/api/projects",
            json={"name": "智能体自带模型接力测试项目", "aspect_ratio": "3:4"},
        )
        pid = p_res.json()["project"]["project_id"]

        files_8 = [
            ("files", (f"0{i}_slot.png", _make_png_bytes((150 + i * 8, 170, 190)), "image/png"))
            for i in range(1, 9)
        ]
        await web_client.post(f"{base_url}/api/projects/{pid}/slots/batch-upload", files=files_8)

    async with streamable_http_client(f"{base_url}/mcp?token={token}") as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            # 1. Agent inspects overview -> sees effective_generation_mode == 'agent_self_model'
            ov = json.loads((await session.call_tool("workbench_overview", {})).content[0].text)
            assert ov["effective_generation_mode"] == "agent_self_model"

            # 2. Agent calls batch_start(groups=["fullbody"]) -> automatically receives anchor-01 first + pending_after_anchor!
            prep1 = json.loads((await session.call_tool("batch_start", {"groups": ["fullbody"]})).content[0].text)
            assert prep1["status"] == "agent_self_generation_required"
            assert [s["shot_id"] for s in prep1["ready_shots"]] == ["anchor-01"]
            assert prep1["pending_after_anchor"] == ["fullbody-01", "fullbody-02", "fullbody-03", "fullbody-04"]

            # Verify reference image URLs are downloadable over HTTP
            ref_url = prep1["ready_shots"][0]["reference_images"][0]["image_url"]
            async with httpx.AsyncClient(timeout=10.0) as hc:
                assert (await hc.get(ref_url)).status_code == 200

            # 3. Agent generates anchor-01 with its own model and submits Base64 back via shot_submit_from_agent
            gen_b64 = base64.b64encode(_make_png_bytes((160, 180, 205), size=(900, 1200))).decode("ascii")
            sub_anchor = json.loads(
                (
                    await session.call_tool(
                        "shot_submit_from_agent",
                        {
                            "shot_id": "anchor-01",
                            "image_base64": gen_b64,
                            "agent_model_name": "Antigravity-Nano-Banana",
                        },
                    )
                ).content[0].text
            )
            assert sub_anchor["submitted"] is True
            assert sub_anchor["project_summary"]["anchor_completed"] is True

            # 4. Agent now prepares the 4 fullbody shots -> automatically carries newly generated anchor-01 as reference!
            prep2 = json.loads(
                (
                    await session.call_tool(
                        "shot_prepare_for_agent",
                        {"shot_ids": prep1["pending_after_anchor"]},
                    )
                ).content[0].text
            )
            assert len(prep2["ready_shots"]) == 4
            fb1_roles = [r["role"] for r in prep2["ready_shots"][0]["reference_images"]]
            assert any("定妆基准锚点" in r for r in fb1_roles)
            assert any("姿态准绳" in r for r in fb1_roles)

            # 5. Agent submits all 4 fullbody shots and exports fullbody ZIP pack
            for sid in prep1["pending_after_anchor"]:
                sub = json.loads(
                    (
                        await session.call_tool(
                            "shot_submit_from_agent",
                            {"shot_id": sid, "image_base64": gen_b64, "agent_model_name": "Antigravity-Nano-Banana"},
                        )
                    ).content[0].text
                )
                assert sub["submitted"] is True

            exp_fb = json.loads((await session.call_tool("export_pack", {"group_key": "fullbody"})).content[0].text)
            assert exp_fb["file_count"] == 4
            assert set(exp_fb["files"]) == {
                "fullbody/fullbody-01.webp",
                "fullbody/fullbody-02.webp",
                "fullbody/fullbody-03.webp",
                "fullbody/fullbody-04.webp",
            }
