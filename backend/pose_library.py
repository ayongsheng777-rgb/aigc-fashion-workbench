from __future__ import annotations

import json
import random
import tempfile
import time
from pathlib import Path
from typing import Any, Literal

import httpx

from backend.config import BASE_DIR

POSE_JSON_PRIMARY = "https://raw.githubusercontent.com/anhao/ai-pose-gallery-zh/main/data/pose-zh.json"
POSE_JSON_FALLBACK = "https://cdn.jsdelivr.net/gh/anhao/ai-pose-gallery-zh@main/data/pose-zh.json"
WHITE_MODEL_BASE_URL = "https://ai-pose-gallery.pages.dev/"
DEPTH_MODEL_BASE_URL = "https://ai-pose-gallery.anhao.app/"

PRESETS_DIR = BASE_DIR / "backend" / "presets"
WAIMAO_DIR = PRESETS_DIR / "waimao_ecommerce"
CUSTOM_BACK_DIR = PRESETS_DIR / "custom_back"
POSE_DB_DIR = BASE_DIR / "backend" / "pose_db"

WHITELIST_SYSTEMS = {"全身单人・标准系", "上半身单人"}
BLACKLIST_CATEGORIES = {"性感・大胆系", "挤胸・强调事业线系"}

UPPER_TIER1_NAMES = {"头顶双臂比心", "兔耳手势", "将发丝挽至耳后", "敬礼姿势"}
FULL_TIER1_CATEGORIES = {"站姿", "坐姿", "侧坐・女孩坐"}

TIER_LABELS: dict[int, str] = {
    1: "电商主推",
    2: "全身补充",
    3: "上半身补充",
}

CUSTOM_BACK_SPECS: list[dict[str, str]] = [
    {
        "code": "CB01",
        "id": "custom-back-01",
        "name": "背面站立·双臂自然下垂",
        "extra_action": "身体正背对镜头自然站立，双臂在身体两侧自然垂放，双手明显分开。",
    },
    {
        "code": "CB02",
        "id": "custom-back-02",
        "name": "背面站立·回眸",
        "extra_action": "身体仍正背对镜头展示服装完整背面，头部向一侧肩膀上方微转露出自然侧脸回望。",
    },
    {
        "code": "CB03",
        "id": "custom-back-03",
        "name": "背面站立·一手轻抚后颈",
        "extra_action": "身体背对镜头站立，右手抬起轻触后颈发际下方，左臂沿身体左侧自然垂下，双手一高一低相距很远。",
    },
    {
        "code": "CB04",
        "id": "custom-back-04",
        "name": "背面行走·衣摆自然摆动",
        "extra_action": "身体背对镜头向前迈步自然行走，前后脚自然迈开，双臂随步伐自然微摆，衣摆自然垂动。",
    },
    {
        "code": "CB05",
        "id": "custom-back-05",
        "name": "背面坐姿·双手搭膝",
        "extra_action": "坐在凳子上、身体背对镜头挺直，左右手分别自然搭放在左右膝盖上，双手分开不交叠。",
    },
    {
        "code": "CB06",
        "id": "custom-back-06",
        "name": "背面半侧身·肩部微转",
        "extra_action": "背对镜头呈约30度半侧背身站立，肩部微转展示服装后背与侧缝剪裁，脸部不转向正面。",
    },
]

CUSTOM_BACK_BY_ID: dict[str, dict[str, str]] = {item["id"]: item for item in CUSTOM_BACK_SPECS}

# Built-in Pose Group selected directly from the white-model pose catalog matching the 4 standard e-commerce angles: 外贸电商姿势组
WAIMAO_PRESET_GROUP_NAME = "外贸电商姿势组"

WAIMAO_PRESET_POSES: list[dict[str, Any]] = [
    {
        "poseId": "full_single_P017_diag",
        "code": "P017",
        "poseName": "站立・回眸顾盼",
        "system": "全身单人・标准系",
        "category": "站姿",
        "angle": "斜侧",
        "viewMode": "white",
    },
    {
        "poseId": "full_single_P018_side",
        "code": "P018",
        "poseName": "站立・双手扶腰",
        "system": "全身单人・标准系",
        "category": "站姿",
        "angle": "侧面",
        "viewMode": "white",
    },
    {
        "poseId": "custom-back-06",
        "code": "CB06",
        "poseName": "背面半侧身·肩部微转",
        "system": "自定义背面",
        "category": "背面展示",
        "angle": "背面",
        "viewMode": "white",
    },
    {
        "poseId": "full_single_P015_front",
        "code": "P015",
        "poseName": "站立・对立式平衡・手扶腰",
        "system": "全身单人・标准系",
        "category": "站姿",
        "angle": "正面",
        "viewMode": "white",
    },
]

WAIMAO_BY_ID: dict[str, dict[str, Any]] = {}


def pose_tier_of(system: str, category: str, name: str) -> int:
    """Single canonical tier classifier per Section 4 of white-model migration spec:
    1 = 电商主推, 2 = 全身补充, 3 = 上半身补充.
    """
    if system in ("自定义背面", "外贸电商组合"):
        return 1
    if system == "上半身单人":
        return 1 if name in UPPER_TIER1_NAMES else 3
    if system == "全身单人・标准系":
        return 1 if category in FULL_TIER1_CATEGORIES else 2
    return 3


def is_high_risk_pose(pose_id: str, pose_name: str) -> bool:
    """Section 8 deterministic high-risk sitting pose check (`P014` or `握脚踝`)."""
    return ("P014" in (pose_id or "")) or ("握脚踝" in (pose_name or ""))


HIGH_RISK_SAFE_BREAKDOWN: dict[str, str] = {
    "leftArm": "Left arm relaxed, left hand resting flat palm-down on top of left knee, fingers relaxed and not gripping, far away from ankles",
    "rightArm": "Right arm extended behind right side of body, right palm placed flat on floor/seat for support, far from both feet and left hand",
    "leftLeg": "Left leg bent at knee upright with left foot planted flat on ground",
    "rightLeg": "Right leg extended straight forward on ground, right foot relaxed with toes pointing naturally upward",
    "head": "Head tilted slightly toward camera with calm natural expression; both hands are in two completely separate far-apart locations and neither hand touches any ankle",
}

SIMPLIFIED_REDO_BREAKDOWN: dict[str, str] = {
    "leftArm": "Left arm naturally bent at side, left hand resting flat on left upper thigh with palm relaxed and fully visible",
    "rightArm": "Right arm positioned distinctly away on right side (resting cleanly at right hip/side or supporting surface), far apart from left hand",
    "leftLeg": "Left leg poised naturally with left foot planted flat on studio floor",
    "rightLeg": "Right leg positioned clearly apart from left leg with natural balanced stance, both feet fully visible without overlap",
    "head": "Head facing or slightly angled toward camera with calm natural expression; pose is intentionally simplified with hands and feet widely separated",
}


class PoseCatalogManager:
    """Manages 6-hour cached ai-pose-gallery-zh catalog (98 safe + 6 custom back = 104 groups),
    built-in 外贸电商姿势组, random stratified draw, framing validation, and on-demand white-model ref cache.
    """

    def __init__(self) -> None:
        self._cache_data: dict[str, Any] | None = None
        self._cache_ts: float = 0.0
        self._ttl_seconds: float = 6 * 3600.0
        self._thumb_cache_dir = Path(tempfile.gettempdir()) / "aigc_fashion_wb_pose_cache"
        self._thumb_cache_dir.mkdir(parents=True, exist_ok=True)

    async def get_pose_catalog(self, force_refresh: bool = False) -> dict[str, Any]:
        """`getPoseCatalog` per Section 2, 3, 4, 5, 10:
        Returns `{ poses, systems, categories, attribution }` with exact 104 groups (46 Tier 1, 37 Tier 2, 21 Tier 3).
        """
        now = time.monotonic()
        if not force_refresh and self._cache_data and (now - self._cache_ts) < self._ttl_seconds:
            return self._cache_data

        raw_rows: list[Any] | None = None
        local_json_path = POSE_DB_DIR / "pose-zh.json"
        if local_json_path.exists():
            try:
                parsed = json.loads(local_json_path.read_text(encoding="utf-8"))
                if isinstance(parsed, list) and len(parsed) >= 400:
                    raw_rows = parsed
            except Exception:
                raw_rows = None

        if raw_rows is None:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                for url in (POSE_JSON_PRIMARY, POSE_JSON_FALLBACK):
                    try:
                        resp = await client.get(url)
                        if resp.status_code == 200:
                            parsed = resp.json()
                            if isinstance(parsed, list) and len(parsed) > 100:
                                raw_rows = parsed
                                break
                    except Exception:
                        continue

        if raw_rows is None:
            raise RuntimeError("姿态库目录暂时拉不到，请稍后再试")

        required_fields = ("id", "体系", "姿势编号", "分类", "姿势名称", "角度", "缩略图", "原图")
        grouped: dict[str, dict[str, Any]] = {}
        systems_seen: list[str] = []
        categories_seen: list[str] = []

        for row in raw_rows:
            if not isinstance(row, dict):
                continue
            if not all(isinstance(row.get(k), str) and row.get(k).strip() for k in required_fields):
                continue

            sys_name = row["体系"].strip()
            cat_name = row["分类"].strip()
            if sys_name not in WHITELIST_SYSTEMS:
                continue
            if cat_name in BLACKLIST_CATEGORIES:
                continue

            code = row["姿势编号"].strip()
            name = row["姿势名称"].strip()
            group_key = f"{sys_name}|{code}"
            tier = pose_tier_of(sys_name, cat_name, name)

            if sys_name not in systems_seen:
                systems_seen.append(sys_name)
            if cat_name not in categories_seen:
                categories_seen.append(cat_name)

            if group_key not in grouped:
                grouped[group_key] = {
                    "key": group_key,
                    "code": code,
                    "name": name,
                    "system": sys_name,
                    "category": cat_name,
                    "tier": tier,
                    "tierLabel": TIER_LABELS[tier],
                    "hasDepth": True,
                    "sourceNote": "ai-pose-gallery-zh · 原作者 ギア(@giaaibusi) · 维护者 anhao",
                    "angles": [],
                }

            pose_id = row["id"].strip()
            thumb_rel = row["缩略图"].strip().lstrip("/")
            img_rel = row["原图"].strip().lstrip("/")
            local_w_thumb = (POSE_DB_DIR / "thumbs" / f"{pose_id}.jpg").exists()
            local_w_img = (POSE_DB_DIR / "img" / f"{pose_id}.webp").exists()
            local_d_thumb = (POSE_DB_DIR / "thumbs" / "depth" / f"{pose_id}.webp").exists()
            local_d_img = (POSE_DB_DIR / "img" / "depth" / f"{pose_id}.webp").exists()
            grouped[group_key]["angles"].append(
                {
                    "angle": row["角度"].strip(),
                    "id": pose_id,
                    "thumb": thumb_rel,
                    "img": img_rel,
                    "whiteThumbUrl": f"/api/pose-db/thumbs/{pose_id}.jpg" if local_w_thumb else f"{WHITE_MODEL_BASE_URL}{thumb_rel}",
                    "whiteImgUrl": f"/api/pose-db/img/{pose_id}.webp" if local_w_img else f"{WHITE_MODEL_BASE_URL}{img_rel}",
                    "depthThumbUrl": f"/api/pose-db/thumbs/depth/{pose_id}.webp" if local_d_thumb else f"{DEPTH_MODEL_BASE_URL}thumbs/depth/{pose_id}.webp",
                    "depthImgUrl": f"/api/pose-db/img/depth/{pose_id}.webp" if local_d_img else f"{DEPTH_MODEL_BASE_URL}img/depth/{pose_id}.webp",
                }
            )

        poses_list = list(grouped.values())

        # Append the 6 Custom Back groups (CB01..CB06) per Section 5
        if "自定义背面" not in systems_seen:
            systems_seen.append("自定义背面")
        if "背面展示" not in categories_seen:
            categories_seen.append("背面展示")

        for cb in CUSTOM_BACK_SPECS:
            tier = pose_tier_of("自定义背面", "背面展示", cb["name"])
            g_key = f"自定义背面|{cb['code']}"
            poses_list.append(
                {
                    "key": g_key,
                    "code": cb["code"],
                    "name": cb["name"],
                    "system": "自定义背面",
                    "category": "背面展示",
                    "tier": tier,
                    "tierLabel": TIER_LABELS[tier],
                    "hasDepth": True,
                    "sourceNote": "背面白模与3D几何深度参考图",
                    "angles": [
                        {
                            "angle": "背面",
                            "id": cb["id"],
                            "thumb": "",
                            "img": "",
                            "whiteThumbUrl": f"/api/pose-assets/custom_back/{cb['id']}-thumb.jpg",
                            "whiteImgUrl": f"/api/pose-assets/custom_back/{cb['id']}.jpg",
                            "depthThumbUrl": f"/api/pose-assets/custom_back/{cb['id']}-depth-thumb.webp",
                            "depthImgUrl": f"/api/pose-assets/custom_back/{cb['id']}-depth.webp",
                        }
                    ],
                }
            )

        result = {
            "poses": poses_list,
            "systems": systems_seen,
            "categories": categories_seen,
            "counts": {
                "total_groups": len(poses_list),
                "tier1_main": sum(1 for p in poses_list if p["tier"] == 1),
                "tier2_full_extra": sum(1 for p in poses_list if p["tier"] == 2),
                "tier3_upper_extra": sum(1 for p in poses_list if p["tier"] == 3),
                "upper_pool": sum(1 for p in poses_list if p["system"] == "上半身单人"),
                "custom_back": sum(1 for p in poses_list if p["system"] == "自定义背面"),
            },
            "attribution": {
                "dataset": "ai-pose-gallery-zh",
                "original_author": "ギア (@giaaibusi)",
                "maintainer": "anhao",
                "site_url": "https://ai-pose-gallery.pages.dev/",
                "repo_url": "https://github.com/anhao/ai-pose-gallery-zh",
                "custom_back_note": "自定义背面（CB01–CB06）含素体白模与配套 3D Z-Buffer Depth 深度图",
                "waimao_preset_note": "《外贸电商姿势组》来自本项目归档的 4 个标准外贸电商实拍姿态",
            },
        }
        self._cache_data = result
        self._cache_ts = now
        return result

    def check_framing_compatibility(
        self,
        system: str,
        framing: Literal["full", "two-thirds", "upper"] = "full",
    ) -> tuple[bool, str]:
        """Section 7 framing alignment check:
        - `upper`: ONLY `上半身单人` allowed
        - `full` / `two-thirds`: ONLY full-body systems (`全身单人・标准系`, `自定义背面`, `外贸电商组合`) allowed;
          pure `上半身单人` closeups rejected!
        """
        if framing == "upper":
            if system != "上半身单人":
                return False, f"当前取景为【上半身(upper)】，不能使用全身姿态体系「{system}」，请改选上半身姿态或切换全身取景。"
            return True, ""
        # full or two-thirds
        if system == "上半身单人":
            return False, f"当前取景为【{'全身(full)' if framing == 'full' else '三分之二身(two-thirds)'}】，禁止拿「上半身单人」特写姿态冒充，请改选全身姿态。"
        return True, ""

    async def draw_random_poses(
        self,
        count: int = 4,
        include_back: bool = False,
        framing: Literal["full", "two-thirds", "upper"] = "full",
        allowed_pose_ids: list[str] | None = None,
        rng_seed: int | None = None,
    ) -> dict[str, Any]:
        """`drawRandomPoses` per Section 5, 7, 10:
        - Custom back poses sit in their own back pool (never mixed into the 3 normal tier pools).
        - If `include_back=True` (and framing != 'upper'): `<6` includes exact 1 back pose, `>=6` includes exact 2 distinct back poses placed at the END!
        - Remaining poses drawn via Fisher-Yates shuffle across Tier 1 -> Tier 2 -> Tier 3 pools matching `framing`.
        - Tier 1 prefers `正面` / `斜侧` angles; other tiers pick random available angle; back fixed to `背面`.
        - Never pads with mismatched poses if filtered pool is smaller than `count`!
        """
        if count < 1 or count > 10:
            raise ValueError("随机抽取张数必须在 1–10 之间")

        catalog = await self.get_pose_catalog()
        allowed_set = set(allowed_pose_ids) if allowed_pose_ids else None
        rng = random.Random(rng_seed)

        back_quota = 0
        if include_back and framing != "upper":
            back_quota = 1 if count < 6 else 2
        normal_needed = count - back_quota

        tier_pools: dict[int, list[dict[str, Any]]] = {1: [], 2: [], 3: []}
        back_pool: list[dict[str, Any]] = []

        for grp in catalog["poses"]:
            ok_frame, _ = self.check_framing_compatibility(grp["system"], framing)
            if not ok_frame:
                continue

            valid_angles = [
                a for a in grp["angles"] if (allowed_set is None or a["id"] in allowed_set)
            ]
            if not valid_angles:
                continue

            entry = {**grp, "valid_angles": valid_angles}
            if grp["system"] == "自定义背面":
                back_pool.append(entry)
            else:
                tier_pools[int(grp["tier"])].append(entry)

        avail_normal = sum(len(p) for p in tier_pools.values())
        if avail_normal < normal_needed:
            raise ValueError(
                f"当前取景【{framing}】下可用正面/侧面姿态仅 {avail_normal} 组，不足所需 {normal_needed} 张（还差 {normal_needed - avail_normal} 张），请减少张数或切换取景。"
            )
        if len(back_pool) < back_quota:
            raise ValueError(
                f"可用自定义背面姿态仅 {len(back_pool)} 组，不足背面配额 {back_quota} 张。"
            )

        # Fisher-Yates shuffle each pool independently
        for t in (1, 2, 3):
            rng.shuffle(tier_pools[t])
        rng.shuffle(back_pool)

        ordered_normal_groups = (tier_pools[1] + tier_pools[2] + tier_pools[3])[:normal_needed]
        chosen_back_groups = back_pool[:back_quota]

        drawn: list[dict[str, Any]] = []
        pos = 1

        for grp in ordered_normal_groups:
            v_angles = grp["valid_angles"]
            if grp["tier"] == 1:
                preferred = [a for a in v_angles if a["angle"] in ("正面", "斜侧")]
                chosen_angle = rng.choice(preferred if preferred else v_angles)
            else:
                chosen_angle = rng.choice(v_angles)
            drawn.append(self._format_pose_selection_item(pos, grp, chosen_angle, is_random=True))
            pos += 1

        # Back poses strictly placed at the END per Section 5 & Section 12 #5
        for grp in chosen_back_groups:
            chosen_angle = grp["valid_angles"][0]
            drawn.append(self._format_pose_selection_item(pos, grp, chosen_angle, is_random=True))
            pos += 1

        return {"poses": drawn, "framing": framing, "includeBack": include_back}

    def _format_pose_selection_item(
        self,
        position: int,
        grp: dict[str, Any],
        angle_obj: dict[str, Any],
        is_random: bool = False,
        view_mode: str = "white",
    ) -> dict[str, Any]:
        tier = pose_tier_of(grp["system"], grp["category"], grp["name"])
        eff_view = view_mode if view_mode in ("white", "depth") else "white"
        thumb_url = (
            angle_obj.get("depthThumbUrl")
            if eff_view == "depth" and angle_obj.get("depthThumbUrl")
            else angle_obj.get("whiteThumbUrl", "")
        )
        img_url = (
            angle_obj.get("depthImgUrl")
            if eff_view == "depth" and angle_obj.get("depthImgUrl")
            else angle_obj.get("whiteImgUrl", "")
        )
        return {
            "position": position,
            "poseId": angle_obj["id"],
            "poseName": grp["name"],
            "system": grp["system"],
            "category": grp["category"],
            "angle": angle_obj["angle"],
            "viewMode": eff_view,
            "tier": tier,
            "tierLabel": TIER_LABELS[tier],
            "isRandom": is_random,
            "thumbUrl": thumb_url,
            "imgUrl": img_url,
            "highRiskRewritten": is_high_risk_pose(angle_obj["id"], grp["name"]),
        }

    def normalize_selection_readback(self, item: dict[str, Any]) -> dict[str, Any]:
        """Normalize readback of persisted pose selections:
        - Enforces CB05 current canonical name (`背面坐姿·双手搭膝`), never stale drafts
        - Computes `tier` & `tierLabel` dynamically via `pose_tier_of`
        - Attaches `thumbUrl`, `imgUrl`, `hasDepth` without fabricating depth maps on back/preset poses!
        """
        pid = item["poseId"]
        sys_name = item["system"]
        cat_name = item["category"]
        p_name = item["poseName"]
        angle = item["angle"]
        view_mode = item.get("viewMode", "white")

        if pid in CUSTOM_BACK_BY_ID:
            p_name = CUSTOM_BACK_BY_ID[pid]["name"]
            sys_name = "自定义背面"
            cat_name = "背面展示"
            angle = "背面"
            view_mode = view_mode if view_mode in ("white", "depth") else "white"
            has_depth = True
            if view_mode == "depth":
                thumb_url = f"/api/pose-assets/custom_back/{pid}-depth-thumb.webp"
                img_url = f"/api/pose-assets/custom_back/{pid}-depth.webp"
            else:
                thumb_url = f"/api/pose-assets/custom_back/{pid}-thumb.jpg"
                img_url = f"/api/pose-assets/custom_back/{pid}.jpg"
        elif pid in WAIMAO_BY_ID:
            wm = WAIMAO_BY_ID[pid]
            p_name = wm["poseName"]
            sys_name = wm["system"]
            cat_name = wm["category"]
            angle = wm["angle"]
            view_mode = "white"
            thumb_url = wm["thumb_url"]
            img_url = wm["img_url"]
            has_depth = False
        else:
            has_depth = True
            if view_mode == "depth":
                local_dt = (POSE_DB_DIR / "thumbs" / "depth" / f"{pid}.webp").exists()
                local_di = (POSE_DB_DIR / "img" / "depth" / f"{pid}.webp").exists()
                thumb_url = f"/api/pose-db/thumbs/depth/{pid}.webp" if local_dt else f"{DEPTH_MODEL_BASE_URL}thumbs/depth/{pid}.webp"
                img_url = f"/api/pose-db/img/depth/{pid}.webp" if local_di else f"{DEPTH_MODEL_BASE_URL}img/depth/{pid}.webp"
            else:
                local_wt = (POSE_DB_DIR / "thumbs" / f"{pid}.jpg").exists()
                local_wi = (POSE_DB_DIR / "img" / f"{pid}.webp").exists()
                thumb_url = f"/api/pose-db/thumbs/{pid}.jpg" if local_wt else f"{WHITE_MODEL_BASE_URL}thumbs/{pid}.jpg"
                img_url = f"/api/pose-db/img/{pid}.webp" if local_wi else f"{WHITE_MODEL_BASE_URL}img/{pid}.png"

        tier = pose_tier_of(sys_name, cat_name, p_name)
        return {
            "position": int(item["position"]),
            "poseId": pid,
            "poseName": p_name,
            "system": sys_name,
            "category": cat_name,
            "angle": angle,
            "viewMode": view_mode,
            "tier": tier,
            "tierLabel": TIER_LABELS[tier],
            "hasDepth": has_depth,
            "isRandom": bool(item.get("isRandom", False)),
            "thumbUrl": thumb_url,
            "imgUrl": img_url,
            "highRiskRewritten": is_high_risk_pose(pid, p_name),
        }

    def build_five_line_breakdown(self, pose_sel: dict[str, Any], simplified: bool = False) -> dict[str, str]:
        """Produce structured 5-line limb breakdown (`leftArm`, `rightArm`, `leftLeg`, `rightLeg`, `head`)
        with zero hand-overlap, high-risk `P014`/`握脚踝` deterministic safe rewrite, and simplified redo support.
        """
        pid = pose_sel.get("poseId", "")
        pname = pose_sel.get("poseName", "")
        cat = pose_sel.get("category", "")
        angle = pose_sel.get("angle", "正面")

        if simplified and angle != "背面":
            return dict(SIMPLIFIED_REDO_BREAKDOWN)

        if is_high_risk_pose(pid, pname):
            return dict(HIGH_RISK_SAFE_BREAKDOWN)

        if pid in WAIMAO_BY_ID:
            return dict(WAIMAO_BY_ID[pid]["breakdown"])

        if pid in CUSTOM_BACK_BY_ID:
            cb = CUSTOM_BACK_BY_ID[pid]
            if pid == "custom-back-02":
                return {
                    "leftArm": "Left arm hanging naturally down along left side of torso, left hand relaxed near outer left thigh",
                    "rightArm": "Right arm hanging naturally down along right side of torso, right hand relaxed far from left hand",
                    "leftLeg": "Left leg standing straight seen from behind, left foot planted flat",
                    "rightLeg": "Right leg standing poised with slight natural separation seen from behind",
                    "head": "Torso and shoulders facing away from camera (true back view), head turning gently over one shoulder showing subtle side-face glance",
                }
            if pid == "custom-back-03":
                return {
                    "leftArm": "Left arm hanging straight down along left side, left hand relaxed near left thigh",
                    "rightArm": "Right arm raised with elbow out to right side, right hand lightly touching back of nape below hairline, far from left hand",
                    "leftLeg": "Left leg standing upright seen from behind",
                    "rightLeg": "Right leg standing relaxed apart seen from behind",
                    "head": "Seen from behind facing away from camera, face completely hidden, back of hairstyle clearly shown",
                }
            if pid == "custom-back-04":
                return {
                    "leftArm": "Left arm swinging naturally slightly forward-left beside waist during walk",
                    "rightArm": "Right arm swinging naturally slightly back-right beside hip, clearly apart from left hand",
                    "leftLeg": "Left leg stepping forward seen from behind",
                    "rightLeg": "Right leg trailing half-stride behind with heel slightly lifting, natural walking motion",
                    "head": "True back view walking away from camera, back of head visible, face not visible, garment hem flowing naturally",
                }
            if pid == "custom-back-05":
                return {
                    "leftArm": "Left arm extending down from left shoulder with left hand resting gently on left knee",
                    "rightArm": "Right arm extending down from right shoulder with right hand resting gently on right knee, apart from left hand",
                    "leftLeg": "Left leg seated on stool bent at knee, seen from behind",
                    "rightLeg": "Right leg seated on stool bent at knee apart from left leg, seen from behind",
                    "head": f"Seated on stool facing away from camera ({cb['extra_action']}), back of head visible, face hidden",
                }
            if pid == "custom-back-06":
                return {
                    "leftArm": "Left arm hanging relaxed along left side of body",
                    "rightArm": "Right arm relaxed at right side with slight 30-degree shoulder rotation, hands far apart",
                    "leftLeg": "Left leg standing straight in three-quarter back view",
                    "rightLeg": "Right leg standing poised slightly apart in three-quarter back view",
                    "head": "Back three-quarter view with shoulders turned 30 degrees, camera behind model, face not turning to front",
                }
            return {
                "leftArm": "Left arm hanging naturally straight down at left side, left hand relaxed",
                "rightArm": "Right arm hanging naturally straight down at right side, far from left hand",
                "leftLeg": "Left leg standing upright seen from behind, foot flat on floor",
                "rightLeg": "Right leg standing upright naturally apart from left leg seen from behind",
                "head": "True back view facing straight away from camera, back of head and hair visible, face not visible",
            }

        # Standard ai-pose-gallery poses: tailor clean 5-line separated breakdown by category/name/angle
        angle_en = {
            "正面": "front-facing camera view",
            "斜侧": "three-quarter 45-degree angled camera view",
            "侧面": "clean 90-degree side profile camera view",
            "俯视": "high-angle slightly top-down camera perspective",
            "仰视": "low-angle slightly upward heroic camera perspective",
        }.get(angle, "balanced studio camera angle")

        if "比心" in pname:
            la = "Left arm raised gracefully above head forming left half of heart gesture above crown"
            ra = "Right arm raised symmetrically above head forming right half of heart gesture, elbows wide open not blocking collar or chest"
        elif "兔耳" in pname:
            la = "Left arm raised beside left temple making playful two-finger bunny-ear gesture above head, away from neckline"
            ra = "Right arm raised beside right temple making symmetrical gesture, torso and collar completely unobstructed"
        elif "挽至耳后" in pname:
            la = "Left arm relaxed down along left side near waist, far from face"
            ra = "Right hand raised delicately tucking hair strand behind right ear without covering collar or garment front"
        elif "敬礼" in pname:
            la = "Left arm hanging straight and relaxed along left side of body"
            ra = "Right hand raised cleanly to right brow temple in crisp salute gesture, chest and collar fully unobstructed"
        elif "叉腰" in pname:
            la = "Left arm bent outward with left hand resting cleanly on left waist hip"
            ra = "Right arm hanging naturally relaxed down along right thigh, far apart from left hand"
        elif "抱臂" in pname or "交叉" in pname:
            la = "Left arm folded comfortably across mid-torso, left hand resting near right elbow"
            ra = "Right arm folded across torso with right hand positioned distinctly near left forearm, hands clearly separated"
        elif "坐" in cat or "坐" in pname:
            la = "Left arm resting naturally with left hand placed flat on left thigh, palm relaxed"
            ra = "Right arm positioned separately on right side supporting on seat surface far from left hand"
        else:
            la = f"Left arm positioned naturally following pose '{pname}' on left side of body, left hand completely visible"
            ra = f"Right arm positioned distinctly on right side following pose '{pname}', both hands clearly separated in two far-apart positions"

        if pose_sel.get("system") == "上半身单人":
            ll = "Upper-body framing above hips; lower torso poised steady and upright"
            rl = "Balanced lower stance outside upper-body crop frame"
        elif "坐" in cat or "坐" in pname:
            ll = f"Left leg seated cleanly following '{pname}' posture, left foot clearly positioned"
            rl = f"Right leg seated distinctly apart from left leg following '{pname}', zero limb merging"
        else:
            ll = f"Left leg standing naturally bearing balanced weight in '{pname}' ({angle_en})"
            rl = f"Right leg positioned cleanly apart from left leg following '{pname}', natural footwear alignment"

        hd = f"Head and gaze aligned naturally with '{pname}' in {angle_en}, calm editorial expression"
        return {"leftArm": la, "rightArm": ra, "leftLeg": ll, "rightLeg": rl, "head": hd}

    async def resolve_pose_reference_file(self, pose_sel: dict[str, Any]) -> str | None:
        """Resolve local reference file path for a pose selection (supporting both white-model and depth viewMode)."""
        pid = pose_sel.get("poseId", "")
        vmode = pose_sel.get("viewMode", "white")
        if pid in WAIMAO_BY_ID:
            p = Path(WAIMAO_BY_ID[pid]["local_file"])
            return str(p) if p.exists() else None
        if pid in CUSTOM_BACK_BY_ID:
            p = CUSTOM_BACK_DIR / (f"{pid}-depth.webp" if vmode == "depth" else f"{pid}.jpg")
            return str(p) if p.exists() else None
        if not pid:
            return None

        # Prefer bundled offline pose_db first (zero network latency!)
        local_db_file = (
            POSE_DB_DIR / "img" / "depth" / f"{pid}.webp"
            if vmode == "depth"
            else POSE_DB_DIR / "img" / f"{pid}.webp"
        )
        if local_db_file.exists():
            return str(local_db_file)
        local_db_thumb = (
            POSE_DB_DIR / "thumbs" / "depth" / f"{pid}.webp"
            if vmode == "depth"
            else POSE_DB_DIR / "thumbs" / f"{pid}.jpg"
        )
        if local_db_thumb.exists():
            return str(local_db_thumb)

        ext = "webp" if vmode == "depth" else "jpg"
        cached_file = self._thumb_cache_dir / f"{pid}_{vmode}.{ext}"
        if cached_file.exists() and cached_file.stat().st_size > 200:
            return str(cached_file)

        url = (
            f"{DEPTH_MODEL_BASE_URL}thumbs/depth/{pid}.webp"
            if vmode == "depth"
            else f"{WHITE_MODEL_BASE_URL}thumbs/{pid}.jpg"
        )
        try:
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
                r = await client.get(url)
                if r.status_code == 200 and len(r.content) > 200:
                    cached_file.write_bytes(r.content)
                    return str(cached_file)
        except Exception:
            pass
        return None


POSE_MANAGER = PoseCatalogManager()
