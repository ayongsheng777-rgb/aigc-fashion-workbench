from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field


@dataclass(frozen=True)
class SlotDefinition:
    slot_index: int
    slot_key: str
    title: str
    role_label: str
    rule_note: str
    category: Literal["model", "product", "accessory", "background"]
    default_product_name: str = ""
    keywords: tuple[str, ...] = ()


# 8 Reference Asset Slots (Pose slots 9..12 replaced by White-Model Pose Library & Pose Groups!)
SLOT_DEFINITIONS: list[SlotDefinition] = [
    SlotDefinition(
        slot_index=1,
        slot_key="model_face",
        title="槽位1 · 模特面部卡片",
        role_label="模特面部",
        rule_note="锁脸与发型；卡下文字作人物特征补充，自动读出、可改",
        category="model",
        keywords=("face", "head", "portrait", "模特", "面部", "脸", "头像", "slot1", "01"),
    ),
    SlotDefinition(
        slot_index=2,
        slot_key="model_pose",
        title="槽位2 · 模特基准站姿",
        role_label="模特姿势",
        rule_note="定体型比例与站姿基准（用于正面全身定妆锚点）",
        category="model",
        keywords=("base_pose", "stand", "body", "模特姿势", "基准站姿", "全身基准", "slot2", "02"),
    ),
    SlotDefinition(
        slot_index=3,
        slot_key="product_jacket",
        title="槽位3 · 主推商品：夹克",
        role_label="主推商品-夹克",
        rule_note="颜色、版型、面料、口袋/拉链等细节",
        category="product",
        default_product_name="夹克外套",
        keywords=("jacket", "coat", "outer", "夹克", "外套", "上衣1", "slot3", "03"),
    ),
    SlotDefinition(
        slot_index=4,
        slot_key="product_tshirt",
        title="槽位4 · 主推商品：T恤",
        role_label="主推商品-T恤",
        rule_note="内搭主推；拍T恤组时自动脱掉夹克，袖子完整放下",
        category="product",
        default_product_name="T恤",
        keywords=("tshirt", "tee", "shirt", "t恤", "短袖", "打底", "内搭", "slot4", "04"),
    ),
    SlotDefinition(
        slot_index=5,
        slot_key="product_jeans",
        title="槽位5 · 主推商品：牛仔裤",
        role_label="主推商品-牛仔裤",
        rule_note="水洗色、宽松直筒版型、破洞/缝线细节严禁漂移",
        category="product",
        default_product_name="牛仔裤",
        keywords=("jeans", "pants", "denim", "trousers", "牛仔裤", "裤子", "长裤", "slot5", "05"),
    ),
    SlotDefinition(
        slot_index=6,
        slot_key="product_boots",
        title="槽位6 · 主推商品：靴子",
        role_label="主推商品-靴子",
        rule_note="鞋型、鞋头、皮质与鞋底结构，脚部严禁变形",
        category="product",
        default_product_name="靴子",
        keywords=("boots", "shoes", "footwear", "靴子", "鞋", "马丁靴", "短靴", "slot6", "06"),
    ),
    SlotDefinition(
        slot_index=7,
        slot_key="accessory_glasses",
        title="槽位7 · 眼镜搭配",
        role_label="眼镜搭配",
        rule_note="固定镜框款式搭配件",
        category="accessory",
        default_product_name="眼镜",
        keywords=("glasses", "eyewear", "sunglasses", "眼镜", "墨镜", "镜框", "slot7", "07"),
    ),
    SlotDefinition(
        slot_index=8,
        slot_key="scene_bg",
        title="槽位8 · 指定影棚背景",
        role_label="指定背景",
        rule_note="只取影棚背景、地面、光线；不要图里的人和黑边",
        category="background",
        keywords=("bg", "background", "studio", "scene", "背景", "影棚", "场景", "slot8", "08"),
    ),
]

TOTAL_ASSET_SLOTS = len(SLOT_DEFINITIONS)  # 8
SLOT_BY_INDEX: dict[int, SlotDefinition] = {s.slot_index: s for s in SLOT_DEFINITIONS}
SLOT_BY_KEY: dict[str, SlotDefinition] = {s.slot_key: s for s in SLOT_DEFINITIONS}


@dataclass(frozen=True)
class ShotTemplate:
    shot_id: str
    group_key: Literal["anchor", "jacket", "tshirt", "jeans", "boots", "fullbody"]
    group_title: str
    shot_number_in_group: int  # 1..4 maps to pose position 1..4 in active pose_selections
    title: str
    shot_kind: Literal["anchor", "detail", "fullbody"]
    hero_slot_index: int | None  # Primary product slot (3..6) for detail shots
    pose_position: int  # 0 for anchor (uses Slot 2), 1..4 for the 4 active poses
    default_pose_label: str
    is_anchor: bool = False
    is_pilot_hard3: bool = False
    pilot_reason: str = ""
    counts_toward_20: bool = True


DEFAULT_4_POSE_LABELS = [
    (1, "侧面二角度"),
    (2, "侧面角度"),
    (3, "后面特写"),
    (4, "正面特写"),
]


def build_shot_templates() -> list[ShotTemplate]:
    templates: list[ShotTemplate] = [
        ShotTemplate(
            shot_id="anchor-01",
            group_key="anchor",
            group_title="定妆基准图",
            shot_number_in_group=1,
            title="正面全身定妆基准图",
            shot_kind="anchor",
            hero_slot_index=None,
            pose_position=0,
            default_pose_label="正面全身基准站姿",
            is_anchor=True,
            is_pilot_hard3=False,
            pilot_reason="3+1先验锚点：锁脸锁身，后续20张均携带此图作同一人基准",
            counts_toward_20=False,
        )
    ]

    product_groups: list[tuple[Literal["jacket", "tshirt", "jeans", "boots"], str, int]] = [
        ("jacket", "夹克细节组", 3),
        ("tshirt", "T恤细节组", 4),
        ("jeans", "牛仔裤细节组", 5),
        ("boots", "靴子细节组", 6),
    ]

    for g_key, g_title, hero_slot in product_groups:
        for pos_idx, pose_name in DEFAULT_4_POSE_LABELS:
            shot_id = f"{g_key}-{pos_idx:02d}"
            is_hard3 = False
            reason = ""
            if shot_id == "jeans-01":
                is_hard3 = True
                reason = "最难3张①：牛仔裤细节（最易变色、变版型、丢破洞位置）"
            elif shot_id == "boots-02":
                is_hard3 = True
                reason = "最难3张②：靴子侧面（脚踝与鞋头最易变形）"
            templates.append(
                ShotTemplate(
                    shot_id=shot_id,
                    group_key=g_key,
                    group_title=g_title,
                    shot_number_in_group=pos_idx,
                    title=f"{g_title.replace('细节组', '')} · 姿态{pos_idx}",
                    shot_kind="detail",
                    hero_slot_index=hero_slot,
                    pose_position=pos_idx,
                    default_pose_label=pose_name,
                    is_anchor=False,
                    is_pilot_hard3=is_hard3,
                    pilot_reason=reason,
                    counts_toward_20=True,
                )
            )

    for pos_idx, pose_name in DEFAULT_4_POSE_LABELS:
        shot_id = f"fullbody-{pos_idx:02d}"
        is_hard3 = shot_id == "fullbody-03"
        reason = "最难3张③：背面/第3姿态全身（全身背影姿势与穿搭最易漂移）" if is_hard3 else ""
        templates.append(
            ShotTemplate(
                shot_id=shot_id,
                group_key="fullbody",
                group_title="中景全身组",
                shot_number_in_group=pos_idx,
                title=f"中景全身 · 姿态{pos_idx}",
                shot_kind="fullbody",
                hero_slot_index=None,
                pose_position=pos_idx,
                default_pose_label=pose_name,
                is_anchor=False,
                is_pilot_hard3=is_hard3,
                pilot_reason=reason,
                counts_toward_20=True,
            )
        )

    return templates


SHOT_TEMPLATES: list[ShotTemplate] = build_shot_templates()
SHOT_TEMPLATE_BY_ID: dict[str, ShotTemplate] = {t.shot_id: t for t in SHOT_TEMPLATES}


@dataclass
class RefImageItem:
    ref_number: int  # 图1, 图2, ...
    role: str
    lock_instruction: str
    slot_index: int | None  # None when generated anchor-01 or white-model pose ref
    source_key: str
    file_path: str
    priority: int  # 1 (highest: current hero product) .. 5 (lowest: secondary collocation)


@dataclass
class ProviderResult:
    success: bool
    image_bytes: bytes = b""
    mime_type: str = "image/png"
    actual_cost_cny: float = 0.0
    provider_id: str = ""
    model_name: str = ""
    included_refs: list[dict[str, Any]] = field(default_factory=list)
    dropped_refs: list[dict[str, Any]] = field(default_factory=list)
    is_moderation_blocked: bool = False
    error_reason: str = ""
    latency_ms: int = 0
    raw_meta: dict[str, Any] = field(default_factory=dict)


class PoseSelectionInput(BaseModel):
    poseId: str = Field(..., min_length=1, max_length=80)
    poseName: str = Field(..., min_length=1, max_length=120)
    system: str = Field(..., min_length=1, max_length=40)
    category: str = Field(..., min_length=1)
    angle: str = Field(..., min_length=1)
    viewMode: Literal["white", "depth"] = "white"
    isRandom: bool = False


class SavePoseSelectionsRequest(BaseModel):
    selections: list[PoseSelectionInput] = Field(..., max_length=10)
    active_group_name: str | None = None


class SavePoseGroupRequest(BaseModel):
    group_name: str = Field(..., min_length=1, max_length=60)
    description: str = ""
    selections: list[PoseSelectionInput] = Field(..., min_length=1, max_length=10)


class DrawRandomPosesRequest(BaseModel):
    count: int = Field(4, ge=1, le=10)
    includeBack: bool = False
    framing: Literal["full", "two-thirds", "upper"] = "full"
    allowedPoseIds: list[str] | None = None
    apply_to_project: bool = False


class CreateProjectRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    custom_dir: str | None = None
    aspect_ratio: str = "3:4"
    budget_limit_cny: float | None = None
    default_provider: str | None = None


class SaveProjectRequest(BaseModel):
    name: str | None = None
    aspect_ratio: str | None = None
    budget_limit_cny: float | None = None
    default_provider: str | None = None
    framing: Literal["full", "two-thirds", "upper"] | None = None
    character_traits: str | None = None
    slot_labels: dict[int, str] | None = None


class UpdateSlotMetaRequest(BaseModel):
    custom_label: str | None = None
    character_traits: str | None = None


class ChannelUpdateRequest(BaseModel):
    enabled: bool | None = None
    api_key: str | None = None
    clear_key: bool = False
    base_url: str | None = None
    model_name: str | None = None
    aspect_ratio: str | None = None
    resolution: str | None = None
    concurrency: int | None = None
    unit_price_cny: float | None = None
    max_ref_images: int | None = None
    extra_config: dict[str, Any] | None = None


class GlobalSettingsUpdateRequest(BaseModel):
    default_provider: str | None = None
    fallback_providers: list[str] | None = None
    budget_limit_cny: float | None = None
    confirmation_mode: Literal["token_auto", "ui_confirm"] | None = None
    anti_ai_style: bool | None = None
    default_aspect_ratio: str | None = None
    group_provider_overrides: dict[str, str] | None = None


class BatchStartRequest(BaseModel):
    mode: Literal["pilot_3plus1", "remaining_17", "full_20", "anchor_only", "custom"] = "pilot_3plus1"
    shot_ids: list[str] | None = None
    groups: list[str] | None = None
    provider_id: str | None = None
    force_regenerate: bool = False
    raise_budget_to_cny: float | None = None


class ImageRetryRequest(BaseModel):
    shot_id: str
    provider_id: str | None = None
    pose_id: str | None = None
    simplified_limbs: bool = False
    extra_prompt_note: str = ""
    raise_budget_to_cny: float | None = None


class QcDecisionRequest(BaseModel):
    verdict: Literal["approved", "redo", "discarded", "pending"]
    note: str = ""
