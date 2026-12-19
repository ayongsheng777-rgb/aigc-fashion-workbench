from __future__ import annotations

import base64
import io
import mimetypes
import re
import time
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw

from backend.models import ProviderResult, RefImageItem, ShotTemplate


MODERATION_KEYWORDS = (
    "safety",
    "moderation",
    "content_policy",
    "content_filter",
    "sensitive",
    "prohibited",
    "violat",
    "DataInspectionFailed",
    " Risk",
    "审核",
    "违规",
    "敏感",
    "拦截",
    "IMAGE_SAFETY",
)


def _is_moderation_error(text: str) -> bool:
    low = text.lower()
    return any(k.lower() in low for k in MODERATION_KEYWORDS)


def _trim_black_letterbox(im: Image.Image) -> Image.Image:
    """Automatically crop top/bottom phone screenshot black letterbox bars (even when white status-bar
    clock/battery icons sit inside the black bar) so cloud models never copy black borders.
    """
    rgb = im.convert("RGB")
    w, h = rgb.size
    if h < 200:
        return im
    gray = rgb.convert("L")
    px = gray.load()
    sample_xs = list(range(0, w, max(1, w // 80)))
    n_samples = len(sample_xs)

    def _is_black_bar_row(y: int) -> bool:
        dark_count = sum(1 for x in sample_xs if px[x, y] < 28)
        return (dark_count / n_samples) >= 0.82

    top = 0
    while top < int(h * 0.30) and _is_black_bar_row(top):
        top += 1
    bottom = h - 1
    while bottom > int(h * 0.70) and _is_black_bar_row(bottom):
        bottom -= 1
    if top > int(h * 0.02) or (h - 1 - bottom) > int(h * 0.02):
        if bottom - top >= int(h * 0.45):
            return rgb.crop((0, top, w, bottom + 1))
    return im


def _encode_ref_file(file_path: str, max_edge: int = 1536) -> tuple[str, str, bytes]:
    """Read local reference image file, trim mobile screenshot black bars, normalize size, return (mime_type, b64_str, raw_bytes)."""
    p = Path(file_path)
    if not p.exists():
        raise FileNotFoundError(f"参考图原文件不存在: {file_path}")
    raw = p.read_bytes()
    with Image.open(io.BytesIO(raw)) as im:
        trimmed = _trim_black_letterbox(im)
        w, h = trimmed.size
        was_trimmed = (w, h) != im.size
        if was_trimmed or max(w, h) > max_edge or trimmed.mode not in ("RGB", "RGBA"):
            im_copy = trimmed.convert("RGB")
            im_copy.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            im_copy.save(buf, format="JPEG", quality=92)
            out_bytes = buf.getvalue()
            mime = "image/jpeg"
        else:
            out_bytes = raw
            mime = mimetypes.guess_type(p.name)[0] or "image/png"
    return mime, base64.b64encode(out_bytes).decode("ascii"), out_bytes


async def _download_image_url(client: httpx.AsyncClient, url: str) -> bytes:
    resp = await client.get(url, follow_redirects=True)
    resp.raise_for_status()
    return resp.content


async def test_channel_connection(channel: dict[str, Any], api_key: str) -> dict[str, Any]:
    """Zero-cost connection & API key validation per PDF Page 7:
    Only tests network reachability & key authentication without silently charging generation credits.
    """
    pid = channel["provider_id"]
    base_url = channel["base_url"].rstrip("/")
    model = channel["model_name"]

    if pid == "agent_self":
        return {
            "ok": True,
            "charged": False,
            "message": "MCP 智能体自身生图接力通道已就绪：未配云端 Key 时，接入 MCP 的智能体将自动用自身生图模型出图并回传工作台质检",
        }

    if pid == "mock_demo":
        return {
            "ok": True,
            "charged": False,
            "message": "本地沙盒真读图演练通道就绪（0元联调，无需外部网络）",
        }

    if pid == "comfyui_local":
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                r = await client.get(f"{base_url}/system_stats")
                if r.status_code == 200:
                    return {"ok": True, "charged": False, "message": f"已检测到本地 ComfyUI 服务 ({base_url})，状态：三期待接通工作流"}
                return {"ok": False, "charged": False, "message": f"ComfyUI 响应状态码 {r.status_code}"}
        except Exception as e:
            return {"ok": False, "charged": False, "message": f"未检测到本机 ComfyUI ({base_url}): {e}"}

    if not api_key:
        return {"ok": False, "charged": False, "message": "尚未填写 API Key（请在通道卡片输入并保存加密密钥）"}

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            if pid == "gemini_image":
                r = await client.get(
                    f"{base_url}/models/{model}",
                    headers={"x-goog-api-key": api_key},
                )
                if r.status_code == 200:
                    data = r.json()
                    return {
                        "ok": True,
                        "charged": False,
                        "message": f"Gemini 连通成功（0元元数据校验）：模型 {data.get('displayName') or model} 可访问",
                    }
                return {"ok": False, "charged": False, "message": f"Gemini 鉴权或模型校验失败 ({r.status_code}): {r.text[:220]}"}

            if pid == "qwen_image":
                probe_url = "https://dashscope.aliyuncs.com/compatible-mode/v1/models"
                r = await client.get(probe_url, headers={"Authorization": f"Bearer {api_key}"})
                if r.status_code == 200:
                    return {"ok": True, "charged": False, "message": f"阿里百炼 DashScope Key 校验通过（0元查询），目标模型：{model}"}
                return {"ok": False, "charged": False, "message": f"阿里百炼鉴权失败 ({r.status_code}): {r.text[:220]}"}

            # Volcengine Ark Seedream / OpenAI / Custom OpenAI compatible
            r = await client.get(f"{base_url}/models", headers={"Authorization": f"Bearer {api_key}"})
            if r.status_code == 200:
                note = "（三期配置位预留，一期尚未启用出图）" if channel["phase_status"] == "phase3_pending" else ""
                return {"ok": True, "charged": False, "message": f"{channel['display_name']} 接口与 Key 校验通过（0元测连）{note}"}
            return {"ok": False, "charged": False, "message": f"接口测连返回 ({r.status_code}): {r.text[:220]}"}
    except Exception as e:
        return {"ok": False, "charged": False, "message": f"网络连接异常: {e}"}


async def generate_with_provider(
    channel: dict[str, Any],
    api_key: str,
    shot: ShotTemplate,
    included_refs: list[RefImageItem],
    dropped_refs: list[RefImageItem],
    prompt: str,
    negative_prompt: str,
    aspect_ratio: str,
) -> ProviderResult:
    """Unified multi-reference image generation adapter.
    Every active channel physically reads and uploads the included reference image files.
    """
    t0 = time.monotonic()
    pid = channel["provider_id"]
    model_name = channel["model_name"]
    unit_price = float(channel.get("unit_price_cny", 0.0))

    inc_meta = [
        {"ref_number": r.ref_number, "role": r.role, "slot_index": r.slot_index, "source_key": r.source_key}
        for r in included_refs
    ]
    drop_meta = [
        {"ref_number": r.ref_number, "role": r.role, "slot_index": r.slot_index, "source_key": r.source_key}
        for r in dropped_refs
    ]

    if channel.get("phase_status") == "phase3_pending":
        return ProviderResult(
            success=False,
            provider_id=pid,
            model_name=model_name,
            included_refs=inc_meta,
            dropped_refs=drop_meta,
            error_reason=f"通道【{channel['display_name']}】在方案中标注为“待接通/待实测（三期）”，一期请选用火山 Seedream、阿里 Qwen-Image、Google Gemini Image、自定义兼容接口或本地沙盒演练通道。",
        )

    if pid == "agent_self":
        return ProviderResult(
            success=False,
            provider_id=pid,
            model_name=model_name,
            included_refs=inc_meta,
            dropped_refs=drop_meta,
            error_reason="当前处于【MCP 智能体自身生图模型】接力模式：请直接向已连接 MCP 的 AI 智能体下达生成任务（智能体会调自身模型生图并自动回传工作台），或在右上角【⚙️ 模型与密钥】填入云端 API Key 后从网页直接开跑。",
        )

    if pid == "mock_demo":
        img_bytes = _render_local_proof_composite(shot, included_refs, dropped_refs, aspect_ratio)
        return ProviderResult(
            success=True,
            image_bytes=img_bytes,
            mime_type="image/png",
            actual_cost_cny=0.0,
            provider_id=pid,
            model_name=model_name,
            included_refs=inc_meta,
            dropped_refs=drop_meta,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )

    if not api_key:
        return ProviderResult(
            success=False,
            provider_id=pid,
            model_name=model_name,
            included_refs=inc_meta,
            dropped_refs=drop_meta,
            error_reason=f"通道【{channel['display_name']}】尚未配置 API Key，请在工作台右上角“通道设置”中填入加密 Key。",
        )

    try:
        if pid == "seedream":
            img_bytes = await _call_seedream(channel, api_key, included_refs, prompt, negative_prompt)
        elif pid == "qwen_image":
            img_bytes = await _call_qwen_image(channel, api_key, included_refs, prompt, negative_prompt)
        elif pid == "gemini_image":
            img_bytes = await _call_gemini_image(channel, api_key, included_refs, prompt, negative_prompt, aspect_ratio)
        elif pid == "custom_openai":
            img_bytes = await _call_custom_openai(channel, api_key, included_refs, prompt, negative_prompt)
        else:
            raise ValueError(f"不支持的通道标识: {pid}")

        return ProviderResult(
            success=True,
            image_bytes=img_bytes,
            mime_type="image/png",
            actual_cost_cny=unit_price,
            provider_id=pid,
            model_name=model_name,
            included_refs=inc_meta,
            dropped_refs=drop_meta,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
    except Exception as exc:
        err_msg = str(exc)
        mod_blocked = _is_moderation_error(err_msg)
        return ProviderResult(
            success=False,
            actual_cost_cny=0.0,  # Failed / moderation-intercepted requests do not bill local round ledger
            provider_id=pid,
            model_name=model_name,
            included_refs=inc_meta,
            dropped_refs=drop_meta,
            is_moderation_blocked=mod_blocked,
            error_reason=f"{'[审核拦截，不自动重试] ' if mod_blocked else ''}{err_msg}",
            latency_ms=int((time.monotonic() - t0) * 1000),
        )


async def _call_seedream(
    channel: dict[str, Any],
    api_key: str,
    included_refs: list[RefImageItem],
    prompt: str,
    negative_prompt: str,
) -> bytes:
    """Volcengine Ark Doubao-Seedream multi-reference image fusion API."""
    base_url = channel["base_url"].rstrip("/")
    data_uris: list[str] = []
    for ref in included_refs:
        mime, b64, _ = _encode_ref_file(ref.file_path)
        data_uris.append(f"data:{mime};base64,{b64}")

    full_prompt = f"{prompt}\n\n【负面约束】：{negative_prompt}"
    extra = channel.get("extra_config") or {}
    payload: dict[str, Any] = {
        "model": channel["model_name"],
        "prompt": full_prompt,
        "size": channel.get("resolution") or "1536x2048",
        "response_format": extra.get("response_format", "b64_json"),
        "watermark": bool(extra.get("watermark", False)),
    }
    if len(data_uris) == 1:
        payload["image"] = data_uris[0]
    elif len(data_uris) > 1:
        payload["image"] = data_uris

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            f"{base_url}/images/generations",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Seedream API 错误 ({resp.status_code}): {resp.text[:360]}")
        body = resp.json()
        item = (body.get("data") or [{}])[0]
        if item.get("b64_json"):
            return base64.b64decode(item["b64_json"])
        if item.get("url"):
            return await _download_image_url(client, item["url"])
        raise RuntimeError(f"Seedream 返回未包含图像数据: {str(body)[:280]}")


async def _call_qwen_image(
    channel: dict[str, Any],
    api_key: str,
    included_refs: list[RefImageItem],
    prompt: str,
    negative_prompt: str,
) -> bytes:
    """Alibaba Bailian DashScope Qwen-Image multi-reference image edit API."""
    base_url = channel["base_url"].rstrip("/")
    content_parts: list[dict[str, Any]] = []
    for ref in included_refs:
        mime, b64, _ = _encode_ref_file(ref.file_path)
        content_parts.append({"image": f"data:{mime};base64,{b64}"})
    content_parts.append({"text": prompt})

    payload: dict[str, Any] = {
        "model": channel["model_name"],
        "input": {
            "messages": [
                {
                    "role": "user",
                    "content": content_parts,
                }
            ]
        },
        "parameters": {
            "negative_prompt": negative_prompt,
            "watermark": False,
        },
    }
    res_size = (channel.get("resolution") or "").replace("x", "*")
    if "*" in res_size:
        payload["parameters"]["size"] = res_size

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            f"{base_url}/services/aigc/multimodal-generation/generation",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Qwen-Image API 错误 ({resp.status_code}): {resp.text[:360]}")
        body = resp.json()
        choices = ((body.get("output") or {}).get("choices")) or []
        if choices:
            parts = ((choices[0].get("message") or {}).get("content")) or []
            for p in parts:
                img_val = p.get("image")
                if img_val:
                    if img_val.startswith("data:"):
                        return base64.b64decode(img_val.split(",", 1)[1])
                    return await _download_image_url(client, img_val)
        results = (body.get("output") or {}).get("results") or []
        if results and results[0].get("url"):
            return await _download_image_url(client, results[0]["url"])
        raise RuntimeError(f"Qwen-Image 返回未包含图像URL: {str(body)[:300]}")


async def _call_gemini_image(
    channel: dict[str, Any],
    api_key: str,
    included_refs: list[RefImageItem],
    prompt: str,
    negative_prompt: str,
    aspect_ratio: str,
) -> bytes:
    """Google Gemini Image multimodal generateContent API (interleaves numbered labels + raw inline_data bytes)."""
    base_url = channel["base_url"].rstrip("/")
    model = channel["model_name"]

    parts: list[dict[str, Any]] = [
        {"text": "请严格根据以下带编号的参考图原文件生成真实服饰电商成图："}
    ]
    for ref in included_refs:
        mime, b64, _ = _encode_ref_file(ref.file_path)
        parts.append({"text": f"【图{ref.ref_number} · {ref.role}】参考原图如下："})
        parts.append({"inline_data": {"mime_type": mime, "data": b64}})

    parts.append({"text": f"{prompt}\n\n【负面要求】：{negative_prompt}"})

    payload_with_aspect = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "responseModalities": ["TEXT", "IMAGE"],
            "imageConfig": {"aspectRatio": aspect_ratio},
        },
    }

    url = f"{base_url}/models/{model}:generateContent"
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(url, headers=headers, json=payload_with_aspect)
        if resp.status_code == 400 and "imageConfig" in resp.text:
            # Fallback if a specific Gemini model endpoint doesn't accept imageConfig field
            fallback_payload = {
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
            }
            resp = await client.post(url, headers=headers, json=fallback_payload)

        if resp.status_code >= 400:
            raise RuntimeError(f"Gemini Image API 错误 ({resp.status_code}): {resp.text[:380]}")

        body = resp.json()
        prompt_fb = body.get("promptFeedback") or {}
        if prompt_fb.get("blockReason"):
            raise RuntimeError(f"Gemini 安全审核拦截 (IMAGE_SAFETY): {prompt_fb['blockReason']}")

        candidates = body.get("candidates") or []
        if not candidates:
            raise RuntimeError(f"Gemini 未返回候选结果: {str(body)[:300]}")
        finish_reason = candidates[0].get("finishReason", "")
        if "SAFETY" in finish_reason or "PROHIBITED" in finish_reason:
            raise RuntimeError(f"Gemini 安全策略拦截 (IMAGE_SAFETY): {finish_reason}")

        cand_parts = ((candidates[0].get("content") or {}).get("parts")) or []
        for cp in cand_parts:
            inline = cp.get("inlineData") or cp.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"])
        raise RuntimeError(f"Gemini 响应中未找到图像 inlineData (请确认所填模型如 gemini-2.5-flash-image 支持生图且账号已开通付费档): {str(body)[:300]}")


async def _call_custom_openai(
    channel: dict[str, Any],
    api_key: str,
    included_refs: list[RefImageItem],
    prompt: str,
    negative_prompt: str,
) -> bytes:
    """Custom OpenAI-compatible multimodal chat or /images/edits endpoint."""
    base_url = channel["base_url"].rstrip("/")
    mode = (channel.get("extra_config") or {}).get("api_mode", "chat_multimodal")

    async with httpx.AsyncClient(timeout=120.0) as client:
        if mode == "images_edits":
            files = []
            for ref in included_refs:
                mime, _, out_bytes = _encode_ref_file(ref.file_path)
                ext = "jpg" if "jpeg" in mime else "png"
                files.append(("image[]", (f"ref_{ref.ref_number}.{ext}", out_bytes, mime)))
            data = {
                "model": channel["model_name"],
                "prompt": f"{prompt}\n负面约束：{negative_prompt}",
                "size": channel.get("resolution") or "1024x1536",
            }
            resp = await client.post(
                f"{base_url}/images/edits",
                headers={"Authorization": f"Bearer {api_key}"},
                data=data,
                files=files,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"自定义 images/edits 错误 ({resp.status_code}): {resp.text[:340]}")
            body = resp.json()
            item = (body.get("data") or [{}])[0]
            if item.get("b64_json"):
                return base64.b64decode(item["b64_json"])
            if item.get("url"):
                return await _download_image_url(client, item["url"])
            raise RuntimeError(f"自定义接口未返回图像: {str(body)[:260]}")

        # Default: OpenAI chat/completions multimodal format
        content: list[dict[str, Any]] = []
        for ref in included_refs:
            mime, b64, _ = _encode_ref_file(ref.file_path)
            content.append({"type": "text", "text": f"图{ref.ref_number}（{ref.role}）："})
            content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
        content.append({"type": "text", "text": f"{prompt}\n\n负面约束：{negative_prompt}"})

        resp = await client.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": channel["model_name"], "messages": [{"role": "user", "content": content}]},
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"自定义兼容接口错误 ({resp.status_code}): {resp.text[:340]}")
        body = resp.json()
        msg_content = (((body.get("choices") or [{}])[0]).get("message") or {}).get("content", "")
        if isinstance(msg_content, str):
            m_b64 = re.search(r"data:image/[a-zA-Z0-9.+-]+;base64,([A-Za-z0-9+/=\r\n]+)", msg_content)
            if m_b64:
                return base64.b64decode(m_b64.group(1))
            m_url = re.search(r"https?://[^\s)\"'>]+\.(?:png|jpg|jpeg|webp)(?:\?[^\s)\"'>]*)?", msg_content, re.I)
            if m_url:
                return await _download_image_url(client, m_url.group(0))
        raise RuntimeError(f"自定义兼容接口响应中未解析出图片数据: {str(msg_content)[:260]}")


def _render_local_proof_composite(
    shot: ShotTemplate,
    included_refs: list[RefImageItem],
    dropped_refs: list[RefImageItem],
    aspect_ratio: str,
) -> bytes:
    """Zero-cost local compositor that physically opens the uploaded reference image files
    and produces a clean 3:4 studio visual proof sheet so the entire 12-slot -> 3+1 -> 20-shot -> QC -> ZIP
    pipeline can be verified locally or over LAN MCP before spending cloud credits.
    """
    ratios = {"3:4": (900, 1200), "1:1": (1024, 1024), "9:16": (810, 1440), "4:5": (960, 1200)}
    W, H = ratios.get(aspect_ratio, (900, 1200))

    # Use Slot 8 background if present
    bg_ref = next((r for r in included_refs if r.slot_index == 8), None)
    if bg_ref and Path(bg_ref.file_path).exists():
        with Image.open(bg_ref.file_path) as bim:
            canvas = bim.convert("RGB").resize((W, H), Image.Resampling.LANCZOS)
    else:
        canvas = Image.new("RGB", (W, H), (238, 237, 233))

    draw = ImageDraw.Draw(canvas)

    # Place primary subject reference at 84% framing occupancy so QC color/framing check inspects real uploaded pixels
    hero_ref = None
    if shot.hero_slot_index:
        hero_ref = next((r for r in included_refs if r.slot_index == shot.hero_slot_index), None)
    if not hero_ref:
        hero_ref = next((r for r in included_refs if r.slot_index in (3, 5, 2, 1)), None) or (included_refs[0] if included_refs else None)

    if hero_ref and Path(hero_ref.file_path).exists():
        with Image.open(hero_ref.file_path) as him:
            h_rgb = him.convert("RGB")
            target_w = int(W * 0.76)
            target_h = int(H * 0.70)
            h_rgb.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
            px = (W - h_rgb.width) // 2
            py = int(H * 0.10)
            # Soft shadow card frame
            draw.rounded_rectangle(
                (px - 8, py - 8, px + h_rgb.width + 8, py + h_rgb.height + 8),
                radius=18,
                fill=(252, 252, 250),
                outline=(15, 118, 110),
                width=3,
            )
            canvas.paste(h_rgb, (px, py))

    # Top header badge
    badge_bg = (15, 118, 110) if not shot.is_pilot_hard3 else (180, 83, 9)
    if shot.is_anchor:
        badge_bg = (29, 78, 216)
    draw.rounded_rectangle((28, 22, W - 28, 86), radius=12, fill=badge_bg)
    header_txt = f"[SANDBOX PROOF] {shot.shot_id.upper()} | {shot.default_pose_label} | REFS LOCKED: {len(included_refs)}"
    draw.text((46, 46), header_txt, fill=(255, 255, 255))

    # Bottom Reference Lock Audit Strip (thumbnails of actual files passed as 图1..图N)
    strip_y = H - 154
    draw.rounded_rectangle((24, strip_y, W - 24, H - 20), radius=14, fill=(255, 255, 255), outline=(203, 213, 225), width=2)
    thumb_x = 38
    for ref in included_refs[:8]:
        if Path(ref.file_path).exists():
            with Image.open(ref.file_path) as tim:
                t_rgb = tim.convert("RGB").resize((76, 96), Image.Resampling.LANCZOS)
                canvas.paste(t_rgb, (thumb_x, strip_y + 12))
                draw.rectangle((thumb_x, strip_y + 12, thumb_x + 76, strip_y + 108), outline=(15, 118, 110), width=2)
                draw.text((thumb_x + 6, strip_y + 112), f"#{ref.ref_number}", fill=(15, 23, 42))
                thumb_x += 96

    if dropped_refs:
        draw.text((38, strip_y - 22), f"Dropped ({len(dropped_refs)}) due to channel limit", fill=(185, 28, 28))

    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()
