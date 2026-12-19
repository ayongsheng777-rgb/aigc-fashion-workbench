from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from backend.models import RefImageItem, SLOT_BY_INDEX, ShotTemplate
from backend.pose_library import CUSTOM_BACK_BY_ID, POSE_MANAGER, is_high_risk_pose

ANTI_AI_POSITIVE_PROMPT = (
    "真实商业服饰电商棚拍原片质感，哈苏中画幅相机85mm定焦镜头拍摄，真实自然皮肤肌理与毛孔细节，"
    "真实织物经纬纹理、自然垂坠褶皱与车缝线细节，影棚柔光箱均匀自然布光，色彩准确无偏色，高锐度对焦清晰。"
)

FIXED_ANATOMY_NEGATIVE_EN = (
    "extra limbs, extra arms, extra legs, extra hands, extra feet, extra fingers, "
    "three hands, duplicated hands, overlapping hands, merged limbs, fused fingers, "
    "missing limbs, missing fingers"
)

BASE_QUALITY_NEGATIVE_EN = "blurry, low quality, distorted face, deformed hands"

ANTI_AI_NEGATIVE_ZH = (
    "禁止AI塑料磨皮感、禁止油腻发光假皮肤、禁止多余手指或畸形手脚、禁止脚踝扭曲鞋底变形、"
    "禁止服装变色串款、禁止口袋拉链破洞位置改变、禁止画面出现乱码文字水印Logo、"
    "禁止参考背景图中的原有人物入镜、禁止画幅四周出现黑边或拼接分割线"
)

BILINGUAL_ANATOMY_GUARDRAIL = (
    "【解剖与肢体安全护栏 / Anatomical Guardrail】\n"
    "- 中文约束：画面中恰好 1 个人、恰好 2 臂 2 腿 2 手 2 脚、每手 5 指；无多余、重复、缺失或融合肢体；"
    "手脚完整清晰可见，双手位于两个相距很远的不同位置、明显分开绝无手部重叠，无肢体融合，手脚绝不与衣服、道具或背景糊在一起。\n"
    "- English Guardrail: Exactly one person, exactly 2 arms, 2 legs, 2 hands, and 2 feet, 5 fingers on each hand; "
    "no extra, duplicated, missing, or fused limbs; both hands clearly separated in two distinct far-apart locations "
    "with no overlapping hands or limb merging; hands and feet never blurred into garments, props, or background; "
    "anatomically correct hands and fingers."
)


def sanitize_base_prompt(
    base_prompt: str,
    current_pose_name: str,
    other_batch_pose_names: list[str],
    current_shot_index: int = 1,
) -> str:
    """Step 0 (`sanitizeBasePrompt` per Section 8):
    Splits base prompt by sentence punctuation and newlines:
    - Keeps segments mentioning `current_pose_name`
    - Strips segments mentioning any other pose name in the batch
    - Strips `Pose <k>` / `姿态<k>` enumerations where `k != current_shot_index`
    - Falls back to original `base_prompt` if result would be empty.
    """
    if not base_prompt.strip():
        return base_prompt
    other_clean = [n.strip() for n in other_batch_pose_names if n and n.strip() and n.strip() != current_pose_name.strip()]
    lines_out: list[str] = []
    pose_enum_pat = re.compile(r"(?:Pose|pose|姿态|姿势)\s*(\d+)")

    for raw_line in base_prompt.splitlines():
        if not raw_line.strip():
            lines_out.append(raw_line)
            continue
        segments = re.split(r"(?<=[。！？；.!?;])", raw_line)
        kept_segs: list[str] = []
        for seg in segments:
            if not seg.strip():
                continue
            if current_pose_name and current_pose_name in seg:
                kept_segs.append(seg)
                continue
            if any(other_n in seg for other_n in other_clean):
                continue
            m = pose_enum_pat.search(seg)
            if m and int(m.group(1)) != int(current_shot_index):
                continue
            kept_segs.append(seg)
        if kept_segs:
            lines_out.append("".join(kept_segs))

    cleaned = "\n".join(lines_out).strip()
    return cleaned if cleaned else base_prompt


def build_reference_bundle(
    shot: ShotTemplate,
    slots_map: dict[int, dict[str, Any]],
    anchor_image_path: str | None = None,
    pose_ref_file_path: str | None = None,
    pose_display_label: str = "",
    max_refs: int = 10,
) -> tuple[list[RefImageItem], list[RefImageItem]]:
    """Assemble numbered reference image files strictly following 8-slot + white-model pose priority rules:
    Priority order when channel max_refs is exceeded:
      1 (highest): 当前主推商品 (hero product)
      2: 模特面部 & 定妆基准锚点 (model face / anchor)
      3: 白模/预设姿态骨架参考图 (target white-model / preset pose guide)
      4: 指定影棚背景 (studio background)
      5 (lowest): 其它搭配商品 & 眼镜搭配 (secondary outfit items & glasses)
    Never drops images silently: returns (included_refs, dropped_refs).
    """
    raw_candidates: list[tuple[int, str, str, int | None, str, str]] = []

    def slot_file(idx: int) -> str | None:
        info = slots_map.get(idx)
        if info and info.get("file_path") and Path(info["file_path"]).exists():
            return str(info["file_path"])
        return None

    def slot_name(idx: int) -> str:
        info = slots_map.get(idx) or {}
        return info.get("custom_label") or SLOT_BY_INDEX[idx].default_product_name or SLOT_BY_INDEX[idx].role_label

    # 1. [PERSON] Model face (Slot 1)
    face_path = slot_file(1)
    face_traits = ((slots_map.get(1) or {}).get("character_traits") or "").strip()
    face_desc = "[PERSON] 仅提供人物身份五官脸型、肤色与发型，严格锁定同一模特"
    if face_traits:
        face_desc += f"（人物特征补充：{face_traits}）"
    if face_path:
        raw_candidates.append((2, "模特面部 [PERSON]", face_desc, 1, "model_face", face_path))

    # 2. [PERSON] Anchor image or Base model pose (Slot 2)
    if not shot.is_anchor and anchor_image_path and Path(anchor_image_path).exists():
        raw_candidates.append(
            (
                2,
                "定妆基准锚点 [PERSON]",
                "[PERSON] 严格保持与该定妆基准图完全同一模特身份、头身比例与整体穿搭基调（只换姿态，不换人）",
                None,
                "anchor_01",
                anchor_image_path,
            )
        )
    base_pose_path = slot_file(2)
    if base_pose_path and (shot.is_anchor or not anchor_image_path):
        raw_candidates.append(
            (2, "模特基准站姿 [PERSON]", "[PERSON] 锁定模特身高头身比、肩宽与自然体型比例", 2, "model_pose", base_pose_path)
        )

    # 3. [GARMENT] Hero product vs collocation products (Slots 3..6; T-shirt group removes Slot 3 jacket!)
    exclude_jacket = shot.group_key == "tshirt"
    product_slots = [4, 5, 6] if exclude_jacket else [3, 4, 5, 6]

    if shot.hero_slot_index and shot.hero_slot_index in product_slots:
        hero_path = slot_file(shot.hero_slot_index)
        hero_label = slot_name(shot.hero_slot_index)
        if hero_path:
            raw_candidates.append(
                (
                    1,
                    f"当前主推商品（{hero_label}）[GARMENT]",
                    f"[GARMENT] 本张唯一主推服装！100%还原该{hero_label}的准确颜色、水洗/面料质感、版型剪裁、领口袖口、口袋/拉链/破洞等全部细节，严禁改款变色",
                    shot.hero_slot_index,
                    SLOT_BY_INDEX[shot.hero_slot_index].slot_key,
                    hero_path,
                )
            )
        for p_idx in product_slots:
            if p_idx == shot.hero_slot_index:
                continue
            p_path = slot_file(p_idx)
            p_label = slot_name(p_idx)
            if p_path:
                raw_candidates.append(
                    (
                        5,
                        f"其它搭配商品（{p_label}）[GARMENT]",
                        f"[GARMENT] 搭配穿着该{p_label}，保持整套穿搭不串款、不变色",
                        p_idx,
                        SLOT_BY_INDEX[p_idx].slot_key,
                        p_path,
                    )
                )
    else:
        for rank_offset, p_idx in enumerate(product_slots):
            p_path = slot_file(p_idx)
            p_label = slot_name(p_idx)
            if p_path:
                prio = 1 if rank_offset < 2 else 3
                raw_candidates.append(
                    (
                        prio,
                        f"全身穿搭主推商品（{p_label}）[GARMENT]",
                        f"[GARMENT] 全身穿搭必须准确穿着该{p_label}，颜色、版型、破洞/细节与原商品图完全一致",
                        p_idx,
                        SLOT_BY_INDEX[p_idx].slot_key,
                        p_path,
                    )
                )

    # 4. [GARMENT] Glasses accessory (Slot 7)
    glasses_path = slot_file(7)
    if glasses_path:
        raw_candidates.append(
            (5, "眼镜搭配 [GARMENT]", "[GARMENT] 佩戴该款镜框眼镜作为固定配饰，镜框款式与颜色一致", 7, "accessory_glasses", glasses_path)
        )

    # 5. [SCENE] Studio background (Slot 8)
    bg_path = slot_file(8)
    if bg_path:
        raw_candidates.append(
            (
                4,
                "指定影棚背景 [SCENE]",
                "[SCENE] 只供影棚背景墙面、地面材质与环境柔光；绝对不要把背景参考图里原有人物或文字带进画面，四周严禁出现黑边",
                8,
                "scene_bg",
                bg_path,
            )
        )

    # 6. [POSE] White-model / Preset Pose Guide (for non-anchor shots)
    if not shot.is_anchor and pose_ref_file_path and Path(pose_ref_file_path).exists():
        p_label = pose_display_label or shot.default_pose_label
        pose_rule = (
            f"[POSE] 只供本张身体姿态与机位朝向（{p_label}）！严禁提取素体白模或姿势图中的灰色素体皮肤、无脸头部或参考服饰；"
            + ("细节近景组只借机位旋转角度与肢体姿态，绝不照搬远景裁切！" if shot.shot_kind == "detail" else "全身肢体方向、重心与手脚位置以此姿势为准绳！")
        )
        raw_candidates.append((3, f"姿态准绳（{p_label}）[POSE]", pose_rule, None, "white_model_pose", pose_ref_file_path))

    effective_limit = max(1, max_refs)
    if len(raw_candidates) <= effective_limit:
        kept_indices = set(range(len(raw_candidates)))
    else:
        ranked = sorted(range(len(raw_candidates)), key=lambda i: (raw_candidates[i][0], i))
        kept_indices = set(ranked[:effective_limit])

    included: list[RefImageItem] = []
    dropped: list[RefImageItem] = []
    inc_num = 1
    drop_num = 1
    for idx, (prio, role, lock_inst, s_idx, s_key, f_path) in enumerate(raw_candidates):
        if idx in kept_indices:
            included.append(
                RefImageItem(
                    ref_number=inc_num,
                    role=role,
                    lock_instruction=lock_inst,
                    slot_index=s_idx,
                    source_key=s_key,
                    file_path=f_path,
                    priority=prio,
                )
            )
            inc_num += 1
        else:
            dropped.append(
                RefImageItem(
                    ref_number=drop_num,
                    role=role,
                    lock_instruction=lock_inst,
                    slot_index=s_idx,
                    source_key=s_key,
                    file_path=f_path,
                    priority=prio,
                )
            )
            drop_num += 1

    return included, dropped


def compose_shared_base_prompt(
    shot: ShotTemplate,
    included_refs: list[RefImageItem],
    slots_map: dict[int, dict[str, Any]],
    anti_ai_style: bool = True,
    aspect_ratio: str = "3:4",
    framing: str = "full",
) -> str:
    """Build shared base prompt (`basePrompt` per Section 8):
    Contains ONLY character, garments, studio scene, lighting, and lens/framing — ZERO individual pose actions!
    """
    role_lines = ["【共享底稿 · 多参考图编号清单】"]
    for ref in included_refs:
        role_lines.append(f"- 图{ref.ref_number}【{ref.role}】：{ref.lock_instruction}。")

    framing_desc_map = {
        "full": "全身构图（full-body framing）",
        "two-thirds": "三分之二身构图（膝盖/小腿以上 two-thirds framing）",
        "upper": "上半身构图（腰胯以上 upper-body framing）",
    }
    framing_tag = framing_desc_map.get(framing, "全身构图")

    if shot.is_anchor:
        framing_block = (
            f"【镜头与取景规格（画幅 {aspect_ratio} · 正面全身定妆基准）】\n"
            "- 模特从头顶发丝到鞋底100%完整入镜，居中自然站立，头顶与脚底各留8%-10%呼吸空间，严禁切头或切脚；\n"
            "- 全身夹克、内搭T恤、牛仔裤、靴子及眼镜清晰呈现，作为整批拍摄的同一人物与穿搭锚点。"
        )
    elif shot.shot_kind == "detail":
        hero_idx = shot.hero_slot_index or 3
        hero_name = (slots_map.get(hero_idx) or {}).get("custom_label") or SLOT_BY_INDEX[hero_idx].default_product_name
        if shot.group_key == "boots":
            detail_rule = "双脚及靴子必须100%完整处于画面核心区域（占画面80%–85%），含小腿下段与牛仔裤裤脚衔接，鞋头、鞋帮、鞋跟与脚踝挺括自然、绝不变形；面部不入镜。"
        elif shot.group_key == "jeans":
            detail_rule = "腰部裤头到裤脚鞋面完整入镜，牛仔裤占画面80%–90%，水洗浅蓝、宽松直筒裤腿与破洞位置1:1对齐商品原图；上半身仅拍到腰腹下缘，面部可不入镜。"
        elif shot.group_key == "tshirt":
            detail_rule = "颈部下缘至腰胯部近景取景，T恤主体占画面80%–90%完整入镜，领口、胸前印花、袖长与面料肌理清晰；脸部可半裁或不入镜。"
        else:
            detail_rule = f"颈肩至胯部近景取景，{hero_name}占画面80%–90%完整入镜，翻领、拉链、门襟、袖口与口袋细节完整清晰；面部可不入镜。"
        framing_block = f"【镜头与取景规格（细节近景组 · 画幅 {aspect_ratio}）】\n- 本张唯一主角商品：【{hero_name}】，{detail_rule}"
    else:
        framing_block = (
            f"【镜头与取景规格（中景全身组 · {framing_tag} · 画幅 {aspect_ratio}）】\n"
            "- 从头顶最高处到靴子鞋底完整入镜（若选三分之二身则头顶至膝下完整入镜），严禁异常切头切脚。"
        )

    if shot.group_key == "tshirt":
        outfit_block = (
            "【穿搭防串款规则】\n"
            "- T恤组强制规则：必须脱掉外层夹克外套，单穿主推T恤搭配同款牛仔裤、靴子与眼镜；T恤双袖自然完整放下。"
        )
    else:
        outfit_block = (
            "【穿搭防串款规则】\n"
            "- 整套穿搭包含主推夹克、内搭T恤、牛仔裤、靴子与眼镜配饰，各单品颜色、明暗、图案与剪裁严格锁定对应参考图。"
        )

    scene_block = (
        "【影棚背景与布光】\n"
        "- 仅提取指定背景图的影棚纯净墙地面色调与柔光方向，彻底剔除背景参考图中的原有人物、球拍杂物与角落文字，四周严禁出现黑边。"
    )
    style_block = f"【摄影质感基调】\n- {ANTI_AI_POSITIVE_PROMPT}" if anti_ai_style else ""
    return "\n\n".join(b for b in ["\n".join(role_lines), framing_block, outfit_block, scene_block, style_block] if b)


def compose_single_pose_shot_prompt(
    shot: ShotTemplate,
    included_refs: list[RefImageItem],
    slots_map: dict[int, dict[str, Any]],
    pose_sel: dict[str, Any] | None,
    other_batch_pose_names: list[str] | None = None,
    shot_index_in_batch: int = 1,
    total_in_batch: int = 1,
    anti_ai_style: bool = True,
    aspect_ratio: str = "3:4",
    framing: str = "full",
    simplified_redo: bool = False,
    existing_base_prompt: str = "",
    extra_note: str = "",
) -> dict[str, Any]:
    """Assemble per-shot isolated prompt strictly following Section 8's mandatory 8-step sequence (0..7)!
    Guarantees every shot in a batch has its own distinct `promptUsed` containing ONLY its single assigned pose.
    Returns `{ prompt_used, negative_prompt, base_prompt, pose_breakdown, high_risk_rewritten }`.
    """
    pose_id = (pose_sel or {}).get("poseId", "anchor-base")
    pose_name = (pose_sel or {}).get("poseName", shot.default_pose_label)
    pose_sys = (pose_sel or {}).get("system", "基准定妆")
    pose_cat = (pose_sel or {}).get("category", "站姿")
    pose_angle = (pose_sel or {}).get("angle", "正面")

    raw_base = existing_base_prompt.strip() or compose_shared_base_prompt(
        shot=shot,
        included_refs=included_refs,
        slots_map=slots_map,
        anti_ai_style=anti_ai_style,
        aspect_ratio=aspect_ratio,
        framing=framing,
    )

    # Step 0 & 1: Sanitize cross-pose leakage from shared base prompt
    clean_base = sanitize_base_prompt(
        base_prompt=raw_base,
        current_pose_name=pose_name,
        other_batch_pose_names=other_batch_pose_names or [],
        current_shot_index=shot_index_in_batch,
    )

    # Step 2: Strict Reference Role Separation ([PERSON] / [GARMENT] / [SCENE] / [POSE])
    role_separation_block = (
        "【参考角色严格分离 / Reference Role Separation】\n"
        "- `[PERSON]` 只供人物身份、长相、发色发型与体型比例；\n"
        "- `[GARMENT]` 只供服装款式、颜色、水洗破洞与配饰细节并严格锁定；\n"
        "- `[SCENE]` 只供影棚地点、背景墙地面与环境柔光；\n"
        "- `[POSE]` 只供本张唯一身体姿势与机位角度（严禁把白模灰色素体表面或姿势图人物脸/衣服混入成片）；\n"
        "- 各司其职、绝不跨角色合并或意外复制多余的人、肢体与物件。"
    )

    # Step 3: "只换姿态、其余保留"
    only_change_pose_block = (
        "【只换姿态、其余全保留】\n"
        "- 只改变模特身体姿态与本张指定机位，镜头焦段质感、影棚背景色调布光、人物长相发型体型、服装款式颜色面料图案全部保留；"
        "不美化改款、不风格化重绘，如同同一模特在同一影棚连续拍摄的另一张原片。"
    )

    # Step 4: Single Pose Block (Back-View Fixed Rule vs Simplified Redo vs High-Risk Safe Rewrite vs Normal 5-Line Breakdown)
    if shot.is_anchor:
        breakdown = {
            "leftArm": "Left arm hanging naturally relaxed along left side of body, left hand completely visible",
            "rightArm": "Right arm hanging naturally relaxed along right side of body, clearly separated from left hand",
            "leftLeg": "Left leg standing straight bearing balanced weight, foot flat forward",
            "rightLeg": "Right leg standing straight shoulder-width apart from left leg, foot flat forward",
            "head": "Front-facing upright posture looking calmly straight at camera",
        }
        high_risk = False
    else:
        breakdown = POSE_MANAGER.build_five_line_breakdown(pose_sel or {}, simplified=simplified_redo)
        high_risk = is_high_risk_pose(pose_id, pose_name)

    breakdown_lines = (
        f"  • Left Arm (左臂/左手): {breakdown['leftArm']}\n"
        f"  • Right Arm (右臂/右手): {breakdown['rightArm']}\n"
        f"  • Left Leg (左腿/左脚): {breakdown['leftLeg']}\n"
        f"  • Right Leg (右腿/右脚): {breakdown['rightLeg']}\n"
        f"  • Head & Gaze (头部/视线): {breakdown['head']}"
    )

    if pose_angle == "背面" and not shot.is_anchor:
        is_cb02_lookback = pose_id == "custom-back-02" or "回眸" in pose_name
        face_clause = (
            "例外许可（回眸姿态）：允许头部向一侧肩膀上方微转露出自然侧脸回望，但躯干与服装必须保持正背对镜头！"
            if is_cb02_lookback
            else "严禁露出正脸或侧脸，人物面部完全背对镜头不可见！"
        )
        cb_extra = CUSTOM_BACK_BY_ID.get(pose_id, {}).get("extra_action", "")
        single_pose_block = (
            f"【本张唯一背面姿态指令 · {pose_name}（机位：背面）】\n"
            "- BACK VIEW, SEEN FROM BEHIND：相机位于人物正后方，整件服装背面完整入镜，背面剪裁是绝对主体；\n"
            "- 服饰背面严格锁定：同款式同颜色同面料，后领口、后背肩线、后口袋、后下摆按该款真实背面结构呈现，绝不把正面门襟/正面图案贴到后背，不许镜像翻转冒充背面，不许转过来面对镜头；\n"
            f"- 发型背面发色与发长与正面定妆图严格一致；{face_clause}\n"
            + (f"- 动作细则：{cb_extra}\n" if cb_extra else "")
            + f"- 五线肢体分工（Five-Line Limb Breakdown）：\n{breakdown_lines}"
        )
    elif simplified_redo and not shot.is_anchor:
        single_pose_block = (
            f"【本张简化安全重做姿态 · 原姿态：{pose_name}（只重做这一张）】\n"
            "- 说明：上一版出现局部肢体偏差，本次故意采用动作减半、手脚分得最开的简化安全姿态；双手相距很远且完整清晰可见：\n"
            f"- 五线简化分工：\n{breakdown_lines}"
        )
    else:
        safety_rewrite_note = (
            "\n- [高危坐姿安全改写已生效]：为杜绝手脚重叠融合，双手已强制分离至两个相距很远的位置（左手平搭左膝上方远离脚踝、右手于右后方撑地，没有任何一只手触碰脚踝）。"
            if high_risk
            else ""
        )
        framing_borrow_note = (
            "\n- 注意：本张为细节近景组，只借该白模姿态的身体旋转机位角度与四肢相对摆放，绝不借远景全身裁切！"
            if shot.shot_kind == "detail"
            else ""
        )
        single_pose_block = (
            f"【本张唯一目标姿态 · {pose_name}（体系：{pose_sys} / 分类：{pose_cat} / 机位：{pose_angle}）】\n"
            "- 以本张姿态准绳 `[POSE]` 与下方五线肢体分工为最高执行依据（躯干倾角、双臂双手位置、双腿重心、头部朝向视线均以此为准）："
            f"{safety_rewrite_note}{framing_borrow_note}\n"
            f"- 五线肢体分工（Five-Line Limb Breakdown）：\n{breakdown_lines}"
        )

    # Step 5: Batch Consistency Lock Block
    back_turn_note = "（本张机位转至人物背后，发型背面与正面一致）" if pose_angle == "背面" else ""
    consistency_block = (
        f"【同批一致性锁定】\n"
        f"- 本批共 {total_in_batch} 张中的第 {shot_index_in_batch} 张（镜头 `{shot.shot_id}`）："
        f"完全相同的人物身份、完全相同的服装搭配与影棚布光，唯一变化是本张姿态【{pose_name}】{back_turn_note}。"
    )

    # Step 6: Bilingual Anatomical Guardrail
    guardrail_block = BILINGUAL_ANATOMY_GUARDRAIL

    ordered_sections = [
        clean_base,
        role_separation_block,
        only_change_pose_block,
        single_pose_block,
        consistency_block,
        guardrail_block,
    ]
    if extra_note.strip():
        ordered_sections.append(f"【单张人工修正补充要求】\n- {extra_note.strip()}")

    prompt_used = "\n\n".join(ordered_sections)

    # Step 7: Negative Prompt with Mandatory 15-Term Anatomy Exclusion List
    if simplified_redo:
        negative_prompt = f"Strictly avoid: {FIXED_ANATOMY_NEGATIVE_EN}, {BASE_QUALITY_NEGATIVE_EN}"
    else:
        negative_prompt = (
            f"Strictly avoid: {ANTI_AI_NEGATIVE_ZH}; "
            f"{FIXED_ANATOMY_NEGATIVE_EN}, {BASE_QUALITY_NEGATIVE_EN}"
        )

    return {
        "prompt_used": prompt_used,
        "negative_prompt": negative_prompt,
        "base_prompt": clean_base,
        "pose_breakdown": {
            "poseId": pose_id,
            "poseName": pose_name,
            **breakdown,
        },
        "high_risk_rewritten": high_risk,
    }
