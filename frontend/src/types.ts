export interface LanInfo {
  lan_ips: string[];
  primary_ip: string;
  port: number;
  lan_workbench_url: string;
  local_workbench_url: string;
  mcp_token: string;
  streamable_http_url: string;
  streamable_http_url_query_auth: string;
  sse_url: string;
  sse_url_query_auth: string;
  client_configs: Record<string, unknown>;
}

export interface ChannelItem {
  provider_id: string;
  display_name: string;
  phase_status: string;
  phase_badge: string;
  enabled: boolean;
  has_api_key: boolean;
  key_hint?: string;
  base_url: string;
  model_name: string;
  aspect_ratio: string;
  resolution: string;
  concurrency: number;
  unit_price_cny: number;
  max_ref_images: number;
  currency: string;
  price_range_note: string;
  total_spent_cny: number;
  total_images: number;
  last_test_status: string;
  last_test_at: string;
  extra_config: Record<string, unknown>;
}

export interface AssetSlot {
  slot_index: number;
  slot_key: string;
  title: string;
  role_label: string;
  rule_note: string;
  category: string;
  custom_label: string;
  character_traits: string;
  file_name: string;
  file_rel_path: string;
  image_url: string;
  width: number;
  height: number;
  file_size: number;
  health_status: 'missing' | 'ok' | 'warn' | 'error';
  health_issues: string[];
  dominant_rgb: number[];
  updated_at?: string;
}

export interface PoseAngleItem {
  angle: string;
  id: string;
  thumb: string;
  img: string;
  whiteThumbUrl: string;
  whiteImgUrl: string;
  depthThumbUrl: string;
  depthImgUrl: string;
}

export interface PoseCatalogGroup {
  key: string;
  code: string;
  name: string;
  system: string;
  category: string;
  tier: number;
  tierLabel: string;
  hasDepth: boolean;
  sourceNote: string;
  angles: PoseAngleItem[];
}

export interface PoseSelectionItem {
  position: number;
  poseId: string;
  poseName: string;
  system: string;
  category: string;
  angle: string;
  viewMode: 'white' | 'depth';
  tier: number;
  tierLabel: string;
  hasDepth?: boolean;
  isRandom?: boolean;
  thumbUrl: string;
  imgUrl: string;
  highRiskRewritten?: boolean;
}

export interface PosePresetGroup {
  group_name: string;
  description: string;
  is_builtin: boolean;
  pose_count: number;
  selections: PoseSelectionItem[];
  updated_at: string;
}

export interface ShotHistoryEntry {
  id: number;
  shot_id: string;
  version: number;
  archive_rel_path: string;
  image_url: string;
  provider_id: string;
  model_name: string;
  cost_cny: number;
  auto_qc: {
    overall_status?: string;
    checks?: Record<string, { label: string; status: string; detail: string }>;
  };
  created_at: string;
}

export interface ShotItem {
  shot_id: string;
  sort_order: number;
  group_key: 'anchor' | 'jacket' | 'tshirt' | 'jeans' | 'boots' | 'fullbody';
  group_title: string;
  title: string;
  shot_kind: 'anchor' | 'detail' | 'fullbody';
  hero_slot_index: number | null;
  pose_slot_index: number;
  pose_id: string;
  pose_label: string;
  pose_thumb_url?: string;
  pose_random?: boolean;
  pose_tier?: string;
  batch_key?: string;
  pose_breakdown?: Record<string, string>;
  is_anchor: boolean;
  is_pilot_hard3: boolean;
  pilot_reason: string;
  counts_toward_20: boolean;
  status: 'pending' | 'running' | 'completed' | 'failed' | 'moderation_blocked' | 'cancelled';
  output_rel_path: string;
  image_url: string;
  version: number;
  provider_id: string;
  model_name: string;
  cost_cny: number;
  prompt_text: string;
  negative_prompt: string;
  included_refs: Array<{ ref_number: number; role: string; slot_index: number | null; source_key: string }>;
  dropped_refs: Array<{ ref_number: number; role: string; slot_index: number | null; source_key: string }>;
  error_reason: string;
  auto_qc: {
    overall_status?: 'pass' | 'warn' | 'fail';
    resolution?: string;
    checks?: Record<string, { label: string; status: string; detail: string }>;
  };
  manual_qc_verdict: 'pending' | 'approved' | 'redo' | 'discarded';
  manual_qc_note: string;
  history: ShotHistoryEntry[];
}

export interface ProjectData {
  project_id: string;
  name: string;
  project_dir: string;
  pose_mode: 'selected' | 'random';
  pose_selections: PoseSelectionItem[];
  meta: {
    aspect_ratio: string;
    framing?: 'full' | 'two-thirds' | 'upper';
    active_pose_group?: string;
    budget_limit_cny: number;
    round_spent_cny: number;
    default_provider: string;
    pipeline_stage: string;
    batch_state: string;
    last_saved_at?: string;
  };
  summary: {
    filled_slots: number;
    total_slots: number;
    all_slots_ready: boolean;
    pose_mode: 'selected' | 'random';
    selected_pose_count: number;
    active_pose_group: string;
    anchor_completed: boolean;
    pilot_3plus1_completed: boolean;
    completed_20_count: number;
    failed_count: number;
    approved_count: number;
    redo_flagged_count: number;
    round_spent_cny: number;
    budget_limit_cny: number;
    last_saved_at?: string;
  };
  slots: AssetSlot[];
  shots: ShotItem[];
}

export interface PendingConfirmation {
  confirm_id: string;
  project_id: string;
  action_type: string;
  summary: string;
  estimated_cost_cny: number;
  payload: Record<string, unknown>;
  status: string;
  created_at: string;
}

export interface ActivityLog {
  id: number;
  project_id: string;
  source: string;
  level: string;
  message: string;
  created_at: string;
}

export interface GlobalSettings {
  active_project_id: string;
  default_provider: string;
  fallback_providers: string[];
  budget_limit_cny: number;
  confirmation_mode: 'token_auto' | 'ui_confirm';
  anti_ai_style: boolean;
  default_aspect_ratio: string;
  group_provider_overrides: Record<string, string>;
}
