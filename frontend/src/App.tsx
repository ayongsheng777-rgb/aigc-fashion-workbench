import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ActivityLog,
  AssetSlot,
  ChannelItem,
  GlobalSettings,
  LanInfo,
  PendingConfirmation,
  PoseCatalogGroup,
  PosePresetGroup,
  PoseSelectionItem,
  ProjectData,
  ShotItem,
} from './types';

type GroupFilter = 'all' | 'pilot' | 'anchor' | 'jacket' | 'tshirt' | 'jeans' | 'boots' | 'fullbody';
type PoseTierTab = 'tier1' | 'all' | 'full' | 'upper' | 'back';
type PromptGuideTab = 'start' | 'pose' | 'batch' | 'qc';

const MCP_PROMPT_PLAYBOOK: Record<PromptGuideTab, Array<{ tag: string; title: string; prompt: string }>> = {
  start: [
    {
      tag: '🧍 单独跑全身组 (4张)',
      title: '按当前白模姿态单独生成全身组 (4)',
      prompt: '帮我按当前项目选定的白模姿态，单独生成全身组 4 张成图（groups=["fullbody"]；若工作台未配第三方云端 Key，请直接走 agent_self 接力模式调用你自身的生图模型出图并通过 shot_submit_from_agent 回传工作台，若 anchor-01 定妆图未出则先出定妆锚点），全部完成后汇报质检结果。',
    },
    {
      tag: '① 体检 + 先验 3+1',
      title: '上传完 8 张素材后一键先验',
      prompt: '我已经把 8 个槽位素材上传好了，帮我体检一下并确认当前《外贸电商姿势组》，没问题就先跑 3+1 先验，跑完把质检结果发给我。',
    },
    {
      tag: '② 仅算预算不扣费',
      title: '核算全身组或整轮 20 张成本预估',
      prompt: '帮我对当前活跃项目核算单独跑全身组（groups=["fullbody"]）以及整轮 full_20 的出图计划与费用预估，列出每张绑定的白模姿态和参考图编号，先不要开跑。',
    },
  ],
  pose: [
    {
      tag: '🎭 切回默认组合',
      title: '一键挂载《外贸电商姿势组》',
      prompt: '把当前项目的姿态切换为《外贸电商姿势组》，并保存项目。',
    },
    {
      tag: '🎲 分层随机抽白模',
      title: '从 104 组白模库抽 4 个全身主推姿态（含背面）',
      prompt: '从白模姿态库按全身取景随机抽取 4 个不重复姿态（包含 1 张背面姿态），应用到当前项目并告诉我抽到了哪几个。',
    },
    {
      tag: '✨ 检索定制新姿势组',
      title: '挑选白模另存为自定义姿势组合',
      prompt: '在白模姿态库的电商主推站姿里帮我挑选 4 个不同机位角度的姿态应用到项目，并另存为新姿势组合“秋冬画册站姿组”。',
    },
  ],
  batch: [
    {
      tag: '🧍 单独生成全身组(4)+导出',
      title: '只跑全身组 4 张并打包下载 ZIP',
      prompt: '帮我单独生成当前项目的全身组 4 张成图（batch_start 传 groups=["fullbody"], wait_for_completion=True），生成完成后调用 export_pack(group_key="fullbody") 单独打包全身组 ZIP 发我下载链接。',
    },
    {
      tag: '🚀 放行剩余 17 张',
      title: '先验通过后跑满整轮并导出 ZIP',
      prompt: '3+1 先验效果过关了，帮我放行跑完剩下的 17 张成图，全部完成后整批打包成英文命名 ZIP 发我局域网下载链接。',
    },
    {
      tag: '👖 单商品组定向出图',
      title: '只跑某一个单品细节组（夹克/T恤/牛仔裤/靴子）',
      prompt: '帮我只跑当前项目的牛仔裤细节组（groups=["jeans"] 共 4 张），跑完把牛仔裤组单独打包导出给我。',
    },
  ],
  qc: [
    {
      tag: '🩹 肢体简化安全重做',
      title: '多手/手脚重叠时一键简化姿态重做',
      prompt: 'jeans-01 的手部肢体有点别扭，帮我对 jeans-01 执行“肢体简化安全重做”（simplified_limbs=True），保留原图方便我对比。',
    },
    {
      tag: '🎯 补充细节重做 / 回退',
      title: '微调版型取景或回退旧版',
      prompt: '帮我单张重做 jacket-02，补充要求：黑色斜拉链机车皮夹克占画面 85%，袖子自然垂顺；如果不理想就回退到 v1 版本。',
    },
  ],
};

export default function App() {
  const [lanInfo, setLanInfo] = useState<LanInfo | null>(null);
  const [settings, setSettings] = useState<GlobalSettings | null>(null);
  const [channels, setChannels] = useState<ChannelItem[]>([]);
  const [poseGroups, setPoseGroups] = useState<PosePresetGroup[]>([]);
  const [projects, setProjects] = useState<Array<{ project_id: string; name: string; is_active: boolean }>>([]);
  const [project, setProject] = useState<ProjectData | null>(null);
  const [confirmations, setConfirmations] = useState<PendingConfirmation[]>([]);
  const [logs, setLogs] = useState<ActivityLog[]>([]);

  const [groupFilter, setGroupFilter] = useState<GroupFilter>('all');
  const [promptTab, setPromptTab] = useState<PromptGuideTab>('start');
  const [toast, setToast] = useState<string>('');
  const [copiedBadge, setCopiedBadge] = useState<string>('');
  const [busyMsg, setBusyMsg] = useState<string>('');

  // Modals
  const [showMcpModal, setShowMcpModal] = useState(false);
  const [showChannelsModal, setShowChannelsModal] = useState(false);
  const [showNewProjModal, setShowNewProjModal] = useState(false);
  const [showPoseModal, setShowPoseModal] = useState(false);
  const [inspectShotId, setInspectShotId] = useState<string | null>(null);
  const [zoomPoseImg, setZoomPoseImg] = useState<{ title: string; url: string } | null>(null);

  // White-Model Pose Studio State
  const [catalogPoses, setCatalogPoses] = useState<PoseCatalogGroup[]>([]);
  const [catalogCategories, setCatalogCategories] = useState<string[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [poseTierTab, setPoseTierTab] = useState<PoseTierTab>('tier1');
  const [poseSearch, setPoseSearch] = useState('');
  const [poseCatFilter, setPoseCatFilter] = useState('');
  const [poseAngleFilter, setPoseAngleFilter] = useState<string>('正面');
  const [poseViewMode, setPoseViewMode] = useState<'white' | 'depth'>('white');
  const [draftSelections, setDraftSelections] = useState<PoseSelectionItem[]>([]);
  const [newGroupName, setNewGroupName] = useState('');
  const [quickSaveGroupOpen, setQuickSaveGroupOpen] = useState(false);
  const [quickGroupName, setQuickGroupName] = useState('');
  const [randomCount, setRandomCount] = useState(4);
  const [randomIncludeBack, setRandomIncludeBack] = useState(false);

  // New project form
  const [newProjName, setNewProjName] = useState('');
  const [newProjDir, setNewProjDir] = useState('');

  // Export state
  const [exportGroup, setExportGroup] = useState<string>('all');
  const [onlyApproved, setOnlyApproved] = useState<boolean>(false);

  // Single shot redo state
  const [redoNote, setRedoNote] = useState('');
  const [redoProvider, setRedoProvider] = useState<string>('');

  // Channel key drafts
  const [keyDrafts, setKeyDrafts] = useState<Record<string, string>>({});
  const [testingChannel, setTestingChannel] = useState<string>('');
  const [mcpConfigTab, setMcpConfigTab] = useState<
    'streamable_http_bearer' | 'streamable_http_url_token' | 'sse_lan' | 'local_stdio'
  >('streamable_http_bearer');

  const batchInputRef = useRef<HTMLInputElement | null>(null);

  const notify = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((prev) => (prev === msg ? '' : prev));
    }, 4400);
  }, []);

  const loadBootstrap = useCallback(async (projId?: string) => {
    const qs = projId ? `?project_id=${encodeURIComponent(projId)}` : '';
    const res = await fetch(`/api/bootstrap${qs}`);
    if (!res.ok) return;
    const data = await res.json();
    setLanInfo(data.lan_info);
    setSettings(data.settings);
    setChannels(data.channels);
    setPoseGroups(data.pose_groups || []);
    setProjects(data.projects);
    setProject(data.active_project);
    setConfirmations(data.pending_confirmations || []);
    setLogs(data.activity_logs || []);
  }, []);

  useEffect(() => {
    loadBootstrap();
  }, [loadBootstrap]);

  // Live 2.5s sync so LAN MCP operations appear immediately on screen
  useEffect(() => {
    const timer = window.setInterval(async () => {
      try {
        const res = await fetch('/api/bootstrap');
        if (!res.ok) return;
        const data = await res.json();
        setProjects(data.projects);
        setPoseGroups(data.pose_groups || []);
        setProject(data.active_project);
        setConfirmations(data.pending_confirmations || []);
        setLogs(data.activity_logs || []);
      } catch {
        // ignore
      }
    }, 2500);
    return () => window.clearInterval(timer);
  }, []);

  // Explicit Save Project handler + Cmd/Ctrl+S shortcut
  const handleSaveProject = useCallback(async () => {
    if (!project) return;
    setBusyMsg('正在保存项目配置与姿态快照...');
    try {
      const res = await fetch(`/api/projects/${project.project_id}/save`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: project.name,
          aspect_ratio: project.meta.aspect_ratio,
          framing: project.meta.framing || 'full',
          budget_limit_cny: project.summary.budget_limit_cny,
          default_provider: project.meta.default_provider,
        }),
      });
      if (res.ok) {
        const data = await res.json();
        setProject(data.project);
        setProjects(data.projects);
        notify(`💾 项目《${data.project.name}》已完整保存（含 8 槽位配置与姿态组合快照）`);
      }
    } finally {
      setBusyMsg('');
    }
  }, [project, notify]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
        e.preventDefault();
        handleSaveProject();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [handleSaveProject]);

  // Load White-Model Pose Catalog when opening Pose Studio Modal
  const openPoseStudio = async () => {
    setDraftSelections(project?.pose_selections || []);
    setShowPoseModal(true);
    if (catalogPoses.length === 0) {
      setCatalogLoading(true);
      try {
        const res = await fetch('/api/poses/catalog');
        const data = await res.json();
        if (res.ok) {
          setCatalogPoses(data.poses || []);
          setCatalogCategories(data.categories || []);
          if (data.pose_groups) setPoseGroups(data.pose_groups);
        } else {
          notify(data.detail || '姿态库目录暂时拉不到，请稍后再试');
        }
      } finally {
        setCatalogLoading(false);
      }
    }
  };

  const filteredCatalogPoses = useMemo(() => {
    const kw = poseSearch.trim().toLowerCase();
    return catalogPoses.filter((p) => {
      if (poseAngleFilter === '背面' && p.system !== '自定义背面') return false;
      if (poseTierTab === 'tier1' && p.tier !== 1) return false;
      if (poseTierTab === 'full' && p.system !== '全身单人・标准系') return false;
      if (poseTierTab === 'upper' && p.system !== '上半身单人') return false;
      if (poseTierTab === 'back' && p.system !== '自定义背面') return false;
      if (poseCatFilter && p.category !== poseCatFilter) return false;
      if (kw && !p.name.toLowerCase().includes(kw) && !p.code.toLowerCase().includes(kw)) return false;
      return true;
    });
  }, [catalogPoses, poseTierTab, poseSearch, poseCatFilter, poseAngleFilter]);

  const inspectedShot: ShotItem | null = useMemo(() => {
    if (!project || !inspectShotId) return null;
    return project.shots.find((s) => s.shot_id === inspectShotId) || null;
  }, [project, inspectShotId]);

  const filteredShots: ShotItem[] = useMemo(() => {
    if (!project) return [];
    return project.shots.filter((s) => {
      if (groupFilter === 'all') return true;
      if (groupFilter === 'pilot') return s.is_anchor || s.is_pilot_hard3;
      return s.group_key === groupFilter;
    });
  }, [project, groupFilter]);

  const activeChannel = useMemo(() => {
    const pid = project?.meta.default_provider || settings?.default_provider || 'seedream';
    return channels.find((c) => c.provider_id === pid) || channels[0];
  }, [channels, project, settings]);

  const estimatedRemaining20Cost = useMemo(() => {
    if (!project || !activeChannel) return { count: 0, base: 0, withReserve: 0 };
    const remaining = project.shots.filter((s) => s.status !== 'completed' || s.manual_qc_verdict === 'redo').length;
    const base = remaining * (activeChannel.unit_price_cny || 0);
    return {
      count: remaining,
      base: Number(base.toFixed(2)),
      withReserve: Number((base * 1.15).toFixed(2)),
    };
  }, [project, activeChannel]);

  // Handlers
  const handleSwitchProject = async (pid: string) => {
    const res = await fetch(`/api/projects/${pid}/activate`, { method: 'POST' });
    if (res.ok) {
      await loadBootstrap(pid);
      notify('已切换活跃项目（局域网 MCP 智能体已自动同步指向该项目）');
    }
  };

  const handleCreateProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newProjName.trim()) return;
    const res = await fetch('/api/projects', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        name: newProjName.trim(),
        custom_dir: newProjDir.trim() || null,
        aspect_ratio: project?.meta.aspect_ratio || '3:4',
      }),
    });
    if (res.ok) {
      setNewProjName('');
      setNewProjDir('');
      setShowNewProjModal(false);
      await loadBootstrap();
      notify('新项目已创建并默认绑定《外贸电商姿势组》');
    }
  };

  const handleUploadSingleSlot = async (slotIndex: number, file: File) => {
    if (!project) return;
    setBusyMsg(`正在导入并体检槽位 ${slotIndex}...`);
    try {
      const fd = new FormData();
      fd.append('file', file);
      const res = await fetch(`/api/projects/${project.project_id}/slots/${slotIndex}/upload`, {
        method: 'POST',
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        notify(`导入失败: ${data.detail || '图片格式异常'}`);
      } else {
        setProject(data.project);
        notify(`槽位 ${slotIndex} 已导入并通过体检`);
      }
    } finally {
      setBusyMsg('');
    }
  };

  const handleBatchUpload = async (fileList: FileList | null) => {
    if (!project || !fileList || fileList.length === 0) return;
    setBusyMsg(`正在智能匹配归位 ${fileList.length} 张核心参考图...`);
    try {
      const fd = new FormData();
      Array.from(fileList).forEach((f) => fd.append('files', f));
      const res = await fetch(`/api/projects/${project.project_id}/slots/batch-upload`, {
        method: 'POST',
        body: fd,
      });
      const data = await res.json();
      if (res.ok) {
        setProject(data.project);
        notify(`已自动归位 ${data.imported_count} 个核心槽位素材（姿势由白模库《${data.project.summary.active_pose_group}》驱动）`);
      } else {
        notify(`批量导入失败: ${data.detail}`);
      }
    } finally {
      setBusyMsg('');
    }
  };

  const handleUpdateSlotMeta = async (slotIndex: number, updates: { custom_label?: string; character_traits?: string }) => {
    if (!project) return;
    const res = await fetch(`/api/projects/${project.project_id}/slots/${slotIndex}/meta`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(updates),
    });
    if (res.ok) {
      const data = await res.json();
      setProject(data.project);
    }
  };

  const handleUpdateProjectMeta = async (updates: Record<string, unknown>) => {
    if (!project) return;
    const res = await fetch(`/api/projects/${project.project_id}/meta`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(updates),
    });
    if (res.ok) {
      const data = await res.json();
      setProject(data.project);
    }
  };

  const handleApplyPoseGroup = async (groupName: string) => {
    if (!project || !groupName) return;
    const res = await fetch(`/api/projects/${project.project_id}/poses/apply-group`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ group_name: groupName }),
    });
    const data = await res.json();
    if (res.ok) {
      setProject(data.project);
      setDraftSelections(data.pose_selections);
      notify(`已套用白模姿势组合《${groupName}》`);
    }
  };

  const handleToggleSelectCatalogPose = (grp: PoseCatalogGroup) => {
    const targetAngle = grp.system === '自定义背面' ? '背面' : poseAngleFilter === '背面' ? '正面' : poseAngleFilter;
    const angleObj = grp.angles.find((a) => a.angle === targetAngle) || grp.angles[0];
    if (!angleObj) return;

    const existingIdx = draftSelections.findIndex((s) => s.poseId === angleObj.id);
    if (existingIdx >= 0) {
      const next = draftSelections.filter((_, i) => i !== existingIdx).map((s, idx) => ({ ...s, position: idx + 1 }));
      setDraftSelections(next);
      return;
    }

    if (draftSelections.length >= 10) {
      notify('多选姿态上限为 10 个，请先移除部分已选姿态后再添加（不静默截断）');
      return;
    }

    const effView = grp.hasDepth ? poseViewMode : 'white';
    const newItem: PoseSelectionItem = {
      position: draftSelections.length + 1,
      poseId: angleObj.id,
      poseName: grp.name,
      system: grp.system,
      category: grp.category,
      angle: angleObj.angle,
      viewMode: effView,
      tier: grp.tier,
      tierLabel: grp.tierLabel,
      hasDepth: grp.hasDepth,
      thumbUrl: effView === 'depth' && angleObj.depthThumbUrl ? angleObj.depthThumbUrl : angleObj.whiteThumbUrl,
      imgUrl: effView === 'depth' && angleObj.depthImgUrl ? angleObj.depthImgUrl : angleObj.whiteImgUrl,
    };
    setDraftSelections([...draftSelections, newItem]);
  };

  const handleMoveDraftPose = (index: number, delta: number) => {
    const target = index + delta;
    if (target < 0 || target >= draftSelections.length) return;
    const copy = [...draftSelections];
    const [moved] = copy.splice(index, 1);
    copy.splice(target, 0, moved);
    setDraftSelections(copy.map((item, idx) => ({ ...item, position: idx + 1 })));
  };

  const handleChangeDraftAngle = (index: number, newAngle: string) => {
    const cur = draftSelections[index];
    const grp = catalogPoses.find((g) => g.system === cur.system && g.name === cur.poseName);
    const angleObj = grp?.angles.find((a) => a.angle === newAngle);
    if (!grp || !angleObj) return;
    const copy = [...draftSelections];
    copy[index] = {
      ...cur,
      poseId: angleObj.id,
      angle: angleObj.angle,
      thumbUrl: cur.viewMode === 'depth' && angleObj.depthThumbUrl ? angleObj.depthThumbUrl : angleObj.whiteThumbUrl,
      imgUrl: cur.viewMode === 'depth' && angleObj.depthImgUrl ? angleObj.depthImgUrl : angleObj.whiteImgUrl,
    };
    setDraftSelections(copy);
  };

  const handleCommitPoseSelections = async (selectionsToSave: PoseSelectionItem[], groupLabel?: string) => {
    if (!project) return;
    const res = await fetch(`/api/projects/${project.project_id}/poses/selections`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        selections: selectionsToSave.map((s) => ({
          poseId: s.poseId,
          poseName: s.poseName,
          system: s.system,
          category: s.category,
          angle: s.angle,
          viewMode: s.viewMode,
          isRandom: !!s.isRandom,
        })),
        active_group_name: groupLabel || (selectionsToSave.length === 0 ? '随机白模模式' : '自定义白模选姿'),
      }),
    });
    const data = await res.json();
    if (res.ok) {
      setProject(data.project);
      setDraftSelections(data.pose_selections);
      notify(selectionsToSave.length > 0 ? `已保存 ${selectionsToSave.length} 个白模姿态并应用到项目` : '已切换为随机白模抽取模式');
    } else {
      notify(data.detail || '保存姿态失败');
    }
  };

  const handleSaveAsNewPoseGroup = async (customName?: string, customSels?: PoseSelectionItem[]) => {
    const gName = (customName ?? newGroupName).trim();
    const sels = customSels ?? draftSelections;
    if (!gName || sels.length === 0) {
      notify('请先选择至少 1 个白模姿态并输入新姿势组合名称');
      return;
    }
    const res = await fetch(`/api/poses/groups?project_id=${encodeURIComponent(project?.project_id || '')}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        group_name: gName,
        description: `自选一键套用组合（共 ${sels.length} 个姿态）`,
        selections: sels.map((s) => ({
          poseId: s.poseId,
          poseName: s.poseName,
          system: s.system,
          category: s.category,
          angle: s.angle,
          viewMode: s.viewMode,
        })),
      }),
    });
    const data = await res.json();
    if (res.ok) {
      setPoseGroups(data.pose_groups);
      if (data.project) setProject(data.project);
      setNewGroupName('');
      setQuickGroupName('');
      setQuickSaveGroupOpen(false);
      notify(`★ 已新增一键套用姿势组合《${data.group.group_name}》并应用到当前项目`);
    } else {
      notify(data.detail || '保存姿势组合失败');
    }
  };

  const handleDeletePoseGroup = async (groupName: string) => {
    const res = await fetch(`/api/poses/groups/${encodeURIComponent(groupName)}`, {
      method: 'DELETE',
    });
    const data = await res.json();
    if (res.ok) {
      setPoseGroups(data.pose_groups);
      notify(`已移除自选姿势组合《${groupName}》`);
    } else {
      notify(data.detail || '无法删除该姿势组');
    }
  };

  const handleDrawRandomPoses = async (applyDirectly: boolean) => {
    if (!project) return;
    const framing = (project.meta.framing as 'full' | 'two-thirds' | 'upper') || 'full';
    const res = await fetch(`/api/projects/${project.project_id}/poses/draw-random`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        count: randomCount,
        includeBack: randomIncludeBack,
        framing,
        apply_to_project: applyDirectly,
      }),
    });
    const data = await res.json();
    if (res.ok) {
      setDraftSelections(data.poses);
      if (applyDirectly) {
        setProject(data.project);
        notify(`🎲 已按【${framing}】分层随机抽取 ${data.poses.length} 个不重复白模姿态并应用`);
      } else {
        notify(`🎲 已换一批随机白模姿态（共 ${data.poses.length} 个），点击“应用到项目”即可锁定`);
      }
    } else {
      notify(data.detail || '随机抽取姿态失败');
    }
  };

  const handleUpdateGlobalSettings = async (updates: Partial<GlobalSettings>) => {
    const res = await fetch('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(updates),
    });
    if (res.ok) {
      const data = await res.json();
      setSettings(data.settings);
      await loadBootstrap(project?.project_id);
      notify('全局设置已保存');
    }
  };

  const handleStartBatch = async (mode: 'pilot_3plus1' | 'remaining_17' | 'full_20', groups?: string[]) => {
    if (!project) return;
    setBusyMsg('正在核验 8 槽位素材、白模取景对齐与预算护栏...');
    try {
      const res = await fetch(`/api/projects/${project.project_id}/batch/start`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          mode,
          groups: groups || null,
          provider_id: project.meta.default_provider,
        }),
      });
      const data = await res.json();
      notify(data.message || (data.started ? '生图队列已启动' : '未能启动，请检查素材或 API Key'));
      await loadBootstrap(project.project_id);
    } finally {
      setBusyMsg('');
    }
  };

  const handleBatchControl = async (action: 'pause' | 'cancel') => {
    if (!project) return;
    await fetch(`/api/projects/${project.project_id}/batch/control`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action }),
    });
    await loadBootstrap(project.project_id);
    notify(action === 'pause' ? '已暂停生图队列' : '已取消当前生图队列');
  };

  const handleQcVerdict = async (shotId: string, verdict: 'approved' | 'redo' | 'discarded') => {
    if (!project) return;
    const res = await fetch(`/api/projects/${project.project_id}/shots/${shotId}/qc`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ verdict }),
    });
    if (res.ok) {
      const data = await res.json();
      setProject(data.project);
    }
  };

  const handleSingleRetry = async (shotId: string, simplifiedLimbs = false) => {
    if (!project) return;
    setBusyMsg(
      simplifiedLimbs
        ? `正在对 ${shotId} 执行【肢体简化安全重做】（原图保留在 history/ 供对比）...`
        : `正在单张重做 ${shotId}（原图保留在 history/）...`
    );
    try {
      const res = await fetch(`/api/projects/${project.project_id}/shots/${shotId}/retry`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          shot_id: shotId,
          provider_id: redoProvider || null,
          simplified_limbs: simplifiedLimbs,
          extra_prompt_note: simplifiedLimbs ? '' : redoNote,
        }),
      });
      const data = await res.json();
      if (res.ok && data.retried) {
        setProject(data.project);
        notify(`${shotId} 重做完成！原图已保留在历史版本中可随时对比回退`);
      } else {
        notify(data.message || data.detail || '重做未执行');
        await loadBootstrap(project.project_id);
      }
    } finally {
      setBusyMsg('');
    }
  };

  const handleRollbackVersion = async (shotId: string, version: number) => {
    if (!project) return;
    const res = await fetch(`/api/projects/${project.project_id}/shots/${shotId}/rollback/${version}`, {
      method: 'POST',
    });
    if (res.ok) {
      const data = await res.json();
      setProject(data.project);
      notify(`已将 ${shotId} 回退至历史版本 v${version}`);
    }
  };

  const handleResolveConfirmation = async (confirmId: string, approved: boolean, suggestedBudget?: number) => {
    const res = await fetch(`/api/confirmations/${confirmId}/resolve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        approved,
        new_budget_limit_cny: approved ? suggestedBudget : undefined,
      }),
    });
    if (res.ok) {
      await loadBootstrap(project?.project_id);
      notify(approved ? '已确认放行并继续执行任务' : '已取消该待确认请求');
    }
  };

  const handleExportZip = async () => {
    if (!project) return;
    setBusyMsg('正在打包英文编号 WebP 成图 ZIP...');
    try {
      const res = await fetch(`/api/projects/${project.project_id}/export`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          group_key: exportGroup,
          only_approved: onlyApproved,
          overwrite: true,
        }),
      });
      const data = await res.json();
      if (res.ok) {
        notify(`已导出 ${data.file_count} 张成图：${data.zip_path}`);
        window.open(data.download_path, '_blank');
      } else {
        notify(`导出失败: ${data.detail}`);
      }
    } finally {
      setBusyMsg('');
    }
  };

  const handleSaveChannel = async (ch: ChannelItem, patch: Record<string, unknown>) => {
    const draftKey = keyDrafts[ch.provider_id];
    const body = { ...patch };
    if (draftKey && draftKey.trim()) {
      body.api_key = draftKey.trim();
    }
    const res = await fetch(`/api/channels/${ch.provider_id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (res.ok) {
      const data = await res.json();
      setChannels(data.channels);
      setKeyDrafts((prev) => ({ ...prev, [ch.provider_id]: '' }));
      notify(`已保存【${ch.display_name}】配置（密钥已加密存储）`);
    }
  };

  const handleTestChannel = async (providerId: string) => {
    setTestingChannel(providerId);
    try {
      const res = await fetch(`/api/channels/${providerId}/test`, { method: 'POST' });
      const data = await res.json();
      if (res.ok) {
        await loadBootstrap(project?.project_id);
        notify(data.result.message);
      }
    } finally {
      setTestingChannel('');
    }
  };

  const copyText = async (txt: string, label: string) => {
    let ok = false;
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(txt);
        ok = true;
      } catch {
        ok = false;
      }
    }
    if (!ok) {
      // Reliable fallback for LAN HTTP origins (e.g. http://192.168.x.x:8765) where navigator.clipboard is disabled
      const ta = document.createElement('textarea');
      ta.value = txt;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.top = '0';
      ta.style.left = '-9999px';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      ta.setSelectionRange(0, txt.length);
      try {
        ok = document.execCommand('copy');
      } catch {
        ok = false;
      }
      document.body.removeChild(ta);
    }
    if (ok) {
      setCopiedBadge(label);
      window.setTimeout(() => {
        setCopiedBadge((prev) => (prev === label ? '' : prev));
      }, 2200);
      notify(`✓ 已复制 ${label} 到剪贴板`);
    } else {
      notify(`浏览器拦截自动复制，请手动框选下方内容按 Ctrl+C / ⌘C 复制`);
    }
  };

  const stepStates = useMemo(() => {
    const s = project?.summary;
    const s1 = s?.all_slots_ready ? 'done' : 'active';
    const s2 = s?.anchor_completed ? 'done' : s?.all_slots_ready ? 'active' : '';
    const s3 = s?.pilot_3plus1_completed ? 'done' : s?.anchor_completed ? 'active' : '';
    const s4 = (s?.completed_20_count || 0) >= 20 ? 'done' : s?.pilot_3plus1_completed ? 'active' : '';
    const s5 = project?.meta.pipeline_stage === 'exported' ? 'done' : (s?.completed_20_count || 0) > 0 ? 'active' : '';
    return [s1, s2, s3, s4, s5];
  }, [project]);

  const heroSlotForInspected: AssetSlot | null = useMemo(() => {
    if (!project || !inspectedShot) return null;
    const idx = inspectedShot.hero_slot_index || (inspectedShot.is_anchor ? 1 : 3);
    return project.slots.find((sl) => sl.slot_index === idx) || null;
  }, [project, inspectedShot]);

  const spentRatio = project
    ? Math.min(100, ((project.summary.round_spent_cny || 0) / Math.max(0.01, project.summary.budget_limit_cny || 20)) * 100)
    : 0;

  return (
    <div className="workbench-shell">
      {/* Editorial Top Header */}
      <header className="topbar">
        <div className="brand-group">
          <span className="brand-monogram">ATELIER</span>
          <div className="brand-title-stack">
            <span className="brand-kicker">Multi-Reference · White-Model Pose · LAN MCP</span>
            <span className="brand-title">AIGC 服饰电商视觉工作台</span>
          </div>

          <select
            className="project-select"
            value={project?.project_id || ''}
            onChange={(e) => handleSwitchProject(e.target.value)}
          >
            {projects.map((p) => (
              <option key={p.project_id} value={p.project_id}>
                ✦ {p.name}
              </option>
            ))}
          </select>

          <button className="btn btn-sm btn-primary" onClick={handleSaveProject} title="保存项目配置与姿态组合快照 (⌘S / Ctrl+S)">
            💾 保存项目
          </button>
          <button className="btn btn-sm" onClick={() => setShowNewProjModal(true)}>
            + 新建
          </button>
        </div>

        {/* 5-step Pipeline Ribbon */}
        <div className="pipeline-steps">
          <span className={`step-pill ${stepStates[0]}`}>
            1. 核心素材 ({project?.summary.filled_slots || 0}/{project?.summary.total_slots || 8})
          </span>
          <span className="step-arrow">→</span>
          <span className={`step-pill ${stepStates[1]}`}>2. 定妆锚点</span>
          <span className="step-arrow">→</span>
          <span className={`step-pill ${stepStates[2]}`}>3. 3+1 先验</span>
          <span className="step-arrow">→</span>
          <span className={`step-pill ${stepStates[3]}`}>4. 20张成片 ({project?.summary.completed_20_count || 0}/20)</span>
          <span className="step-arrow">→</span>
          <span className={`step-pill ${stepStates[4]}`}>5. 质检导出</span>
        </div>

        <div className="topbar-actions">
          <button className="btn btn-bronze" onClick={openPoseStudio}>
            🎭 白模姿态馆 ({project?.summary.active_pose_group || '外贸电商姿势组'})
          </button>
          <button className="btn btn-mcp" onClick={() => setShowMcpModal(true)}>
            ✦ 局域网 MCP ({lanInfo?.primary_ip || '127.0.0.1'})
          </button>
          <button className="btn" onClick={() => setShowChannelsModal(true)}>
            ⚙️ 模型与密钥
          </button>
        </div>
      </header>

      {/* Notification Banner */}
      {(toast || busyMsg) && (
        <div
          style={{
            background: busyMsg ? '#1b433c' : '#1c1917',
            color: '#f6efe2',
            padding: '6px 20px',
            fontSize: '12px',
            fontWeight: 600,
            display: 'flex',
            justifyContent: 'space-between',
            letterSpacing: '0.2px',
          }}
        >
          <span>{busyMsg || toast}</span>
          {toast && (
            <span style={{ cursor: 'pointer', opacity: 0.8 }} onClick={() => setToast('')}>
              ✕
            </span>
          )}
        </div>
      )}

      {/* Main 3-Column Horizontal Atelier Layout */}
      <main className="workbench-columns">
        {/* LEFT COLUMN: Widened 8-Slot Reference Archive (Zero Horizontal Scroll, No Demo Button, No Pose Uploads) */}
        <section className="panel-col">
          <div className="panel-header">
            <div>
              <span className="panel-kicker">01 / Reference Archive · 真传原图锁款</span>
              <div className="panel-title">
                <span>8 个核心参考图槽位</span>
                <span className={`status-tag ${project?.summary.all_slots_ready ? 'ok' : 'error'}`}>
                  {project?.summary.all_slots_ready
                    ? '全部就绪'
                    : `已上传 ${project?.summary.filled_slots || 0}/${project?.summary.total_slots || 8}`}
                </span>
              </div>
            </div>
            <span style={{ fontSize: '11px', color: 'var(--ink-muted)' }}>姿势由白模库驱动</span>
          </div>

          <div className="panel-body">
            <div
              className="batch-drop-banner"
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                handleBatchUpload(e.dataTransfer.files);
              }}
            >
              <div style={{ fontSize: '11.5px', color: '#7c5329', fontWeight: 600, lineHeight: 1.4 }}>
                支持一次性拖入 8 张模特/商品/背景原图，按文件名智能归位并自动裁除背景黑边
              </div>
              <input
                ref={batchInputRef}
                type="file"
                accept="image/*"
                multiple
                style={{ display: 'none' }}
                onChange={(e) => handleBatchUpload(e.target.files)}
              />
              <button className="btn btn-sm btn-bronze" onClick={() => batchInputRef.current?.click()}>
                批量导入
              </button>
            </div>

            <div className="slots-grid">
              {project?.slots.map((slot) => (
                <div
                  key={slot.slot_index}
                  className={`slot-card ${slot.health_status} ${slot.slot_index === 1 ? 'full-span' : ''}`}
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => {
                    e.preventDefault();
                    if (e.dataTransfer.files?.[0]) {
                      handleUploadSingleSlot(slot.slot_index, e.dataTransfer.files[0]);
                    }
                  }}
                >
                  <div className="slot-head">
                    <span className="slot-name">{slot.title}</span>
                    <span className={`status-tag ${slot.health_status}`}>
                      {slot.health_status === 'ok'
                        ? '已锁图'
                        : slot.health_status === 'warn'
                        ? '提示'
                        : slot.health_status === 'error'
                        ? '需更换'
                        : '待上传'}
                    </span>
                  </div>

                  <label className="slot-thumb-box" title={slot.rule_note}>
                    <input
                      type="file"
                      accept="image/*"
                      style={{ display: 'none' }}
                      onChange={(e) => {
                        if (e.target.files?.[0]) {
                          handleUploadSingleSlot(slot.slot_index, e.target.files[0]);
                        }
                      }}
                    />
                    {slot.image_url ? (
                      <img src={slot.image_url} alt={slot.title} />
                    ) : (
                      <div className="slot-placeholder">
                        点击或拖拽上传原图
                        <br />
                        <span style={{ fontSize: '10.5px', opacity: 0.8 }}>{slot.role_label}</span>
                      </div>
                    )}
                  </label>

                  {slot.category === 'product' && (
                    <input
                      className="form-input"
                      style={{ padding: '4px 7px', fontSize: '11.5px' }}
                      key={`${project.project_id}_lbl_${slot.slot_index}_${slot.custom_label}`}
                      defaultValue={slot.custom_label}
                      placeholder="输入精确款式说明（如：黑色斜拉链皮夹克）"
                      onBlur={(e) => {
                        if (e.target.value !== slot.custom_label) {
                          handleUpdateSlotMeta(slot.slot_index, { custom_label: e.target.value });
                        }
                      }}
                    />
                  )}

                  {slot.slot_index === 1 && (
                    <div>
                      <div style={{ fontSize: '11px', color: 'var(--ink-secondary)', fontWeight: 600, marginBottom: 3 }}>
                        模特特征锁定描述（随图1 `[PERSON]` 注入提示词，可随时编辑）：
                      </div>
                      <textarea
                        className="slot-traits-input"
                        key={`${project.project_id}_${slot.character_traits}`}
                        defaultValue={slot.character_traits}
                        placeholder="如：欧美女性模特 Christina，金色偏分大波浪长卷发，白皙肤色，高级清冷气质..."
                        onBlur={(e) => {
                          if (e.target.value !== slot.character_traits) {
                            handleUpdateSlotMeta(1, { character_traits: e.target.value });
                          }
                        }}
                      />
                    </div>
                  )}

                  {slot.health_issues.length > 0 && slot.health_status !== 'ok' && (
                    <div className="slot-issue-text">{slot.health_issues[0]}</div>
                  )}
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* MIDDLE COLUMN: Active White-Model Pose Strip + 20+1 Lookbook Contact Sheet */}
        <section className="panel-col">
          <div className="panel-header">
            <div>
              <span className="panel-kicker">02 / Editorial Contact Sheet · 单姿态隔离出片</span>
              <div className="group-tabs" style={{ marginTop: 3 }}>
                {[
                  { key: 'all', label: `全部 (${project?.shots.length || 21})` },
                  { key: 'pilot', label: '✦ 先验 3+1' },
                  { key: 'anchor', label: '定妆锚点 (1)' },
                  { key: 'jacket', label: '夹克组 (4)' },
                  { key: 'tshirt', label: 'T恤组 (4)' },
                  { key: 'jeans', label: '牛仔裤组 (4)' },
                  { key: 'boots', label: '靴子组 (4)' },
                  { key: 'fullbody', label: '全身组 (4)' },
                ].map((tab) => (
                  <button
                    key={tab.key}
                    className={`tab-btn ${groupFilter === tab.key ? 'active' : ''}`}
                    onClick={() => setGroupFilter(tab.key as GroupFilter)}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
            </div>

            <span style={{ fontSize: '11.5px', color: 'var(--ink-secondary)', whiteSpace: 'nowrap' }}>
              已通过 <b>{project?.summary.approved_count || 0}</b> · 待重做 <b>{project?.summary.redo_flagged_count || 0}</b>
            </span>
          </div>

          <div className="panel-body">
            {/* Active White-Model Pose Combination Strip */}
            <div className="pose-strip-bar">
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, flex: 1 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  <span style={{ fontFamily: 'var(--font-serif)', fontWeight: 700, fontSize: '13px', color: 'var(--atelier-pine)' }}>
                    ★ 一键套用姿势组：
                  </span>
                  {poseGroups.map((pg) => {
                    const isActive = project?.summary.active_pose_group === pg.group_name;
                    return (
                      <span
                        key={pg.group_name}
                        style={{ display: 'inline-flex', alignItems: 'center', gap: 2 }}
                      >
                        <button
                          className={`tab-btn ${isActive ? 'active' : ''}`}
                          onClick={() => handleApplyPoseGroup(pg.group_name)}
                          title={pg.description || `${pg.pose_count} 个白模姿态`}
                        >
                          {pg.is_builtin ? '★ ' : '✦ '}
                          {pg.group_name} ({pg.pose_count})
                        </button>
                        {!pg.is_builtin && (
                          <button
                            className="btn btn-sm"
                            style={{ padding: '1px 5px', fontSize: '10px', color: 'var(--ink-muted)' }}
                            title={`删除自选组合《${pg.group_name}》`}
                            onClick={() => handleDeletePoseGroup(pg.group_name)}
                          >
                            ✕
                          </button>
                        )}
                      </span>
                    );
                  })}

                  <button className="btn btn-sm btn-bronze" onClick={openPoseStudio}>
                    🎭 白模馆自选 / 新建组合
                  </button>
                  <button className="btn btn-sm" onClick={() => handleDrawRandomPoses(true)}>
                    🎲 随机抽 4 姿
                  </button>

                  {project && project.pose_selections.length > 0 && (
                    !quickSaveGroupOpen ? (
                      <button
                        className="btn btn-sm"
                        onClick={() => setQuickSaveGroupOpen(true)}
                        title="把当前项目正在使用的姿态序列保存为一个新的一键套用组合按钮"
                      >
                        + 存为一键套用组合
                      </button>
                    ) : (
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                        <input
                          className="form-input"
                          style={{ width: 138, padding: '3px 7px', fontSize: '11.5px' }}
                          value={quickGroupName}
                          onChange={(e) => setQuickGroupName(e.target.value)}
                          placeholder="输入组合名..."
                          autoFocus
                        />
                        <button
                          className="btn btn-sm btn-primary"
                          onClick={() => handleSaveAsNewPoseGroup(quickGroupName, project.pose_selections)}
                        >
                          保存
                        </button>
                        <button className="btn btn-sm" onClick={() => setQuickSaveGroupOpen(false)}>
                          取消
                        </button>
                      </span>
                    )
                  )}
                </div>

                <div className="pose-mini-cards">
                  {project?.pose_selections.length ? (
                    project.pose_selections.map((ps) => (
                      <div
                        key={`${ps.position}_${ps.poseId}`}
                        className="pose-mini-pill"
                        onClick={() => setZoomPoseImg({ title: `姿态${ps.position}：${ps.poseName} (${ps.angle})`, url: ps.imgUrl })}
                        style={{ cursor: 'pointer' }}
                        title="点击放大查看白模姿态准绳原图"
                      >
                        {ps.thumbUrl && <img src={ps.thumbUrl} alt={ps.poseName} />}
                        <div style={{ fontSize: '11px', lineHeight: 1.3 }}>
                          <div style={{ fontWeight: 700, color: 'var(--ink-primary)' }}>
                            #{ps.position} {ps.poseName}
                          </div>
                          <div style={{ color: 'var(--bronze)', fontSize: '10px', fontWeight: 600 }}>
                            机位：{ps.angle} · {ps.tierLabel}
                          </div>
                        </div>
                      </div>
                    ))
                  ) : (
                    <span style={{ fontSize: '11.5px', color: 'var(--ink-muted)' }}>
                      当前为【随机白模模式】，启动生成时将按取景分层抽取不重复安全白模姿态
                    </span>
                  )}
                </div>
              </div>
            </div>

            {/* 20+1 Contact Sheet Grid */}
            <div className="shots-grid">
              {filteredShots.map((shot) => {
                const checks = shot.auto_qc?.checks || {};
                return (
                  <div key={shot.shot_id} className={`shot-card verdict-${shot.manual_qc_verdict}`}>
                    <div
                      className="shot-preview"
                      onClick={() => {
                        setInspectShotId(shot.shot_id);
                        setRedoNote('');
                        setRedoProvider('');
                      }}
                      title="点击放大对比原商品图、查看五线肢体分工与历史版本"
                    >
                      <div className="shot-badges-top">
                        <span className="code-pill">
                          {shot.shot_id} {shot.version > 0 ? `v${shot.version}` : ''}
                        </span>
                        {shot.is_anchor && <span className="anchor-pill">定妆锚点</span>}
                        {shot.is_pilot_hard3 && <span className="pilot-pill">先验必测</span>}
                      </div>

                      {shot.image_url ? (
                        <img className="main-shot-img" src={shot.image_url} alt={shot.title} />
                      ) : (
                        <div className="shot-pose-watermark">
                          {shot.status === 'running' ? (
                            <span style={{ color: 'var(--atelier-pine)', fontWeight: 700 }}>⏳ 正在按白模姿态生成...</span>
                          ) : shot.status === 'moderation_blocked' ? (
                            <span style={{ color: 'var(--danger)', fontWeight: 600, fontSize: '11px' }}>
                              🚫 审核拦截（不自动重试）
                              <br />
                              {shot.error_reason.slice(0, 54)}
                            </span>
                          ) : shot.status === 'failed' ? (
                            <span style={{ color: 'var(--danger)', fontSize: '11px' }}>
                              ❌ 未完成：{shot.error_reason.slice(0, 54)}
                            </span>
                          ) : (
                            <>
                              {shot.pose_thumb_url && <img src={shot.pose_thumb_url} alt={shot.pose_label} />}
                              <div style={{ fontSize: '11px', color: 'var(--ink-secondary)', fontWeight: 600 }}>
                                {shot.is_anchor ? '正面全身定妆基准' : shot.pose_label}
                              </div>
                            </>
                          )}
                        </div>
                      )}
                    </div>

                    <div className="shot-info">
                      <div className="shot-title-row">
                        <span className="shot-title" title={shot.title}>
                          {shot.title}
                        </span>
                        <span style={{ fontSize: '11px', color: 'var(--atelier-pine)', fontWeight: 700 }}>
                          {shot.version > 0 ? `¥${shot.cost_cny.toFixed(2)}` : ''}
                        </span>
                      </div>
                      <div className="shot-pose-sub" title={shot.pose_label}>
                        {shot.pose_label}
                      </div>

                      {shot.status === 'completed' && (
                        <div className="qc-dots">
                          {Object.entries(checks).map(([k, item]) => (
                            <span key={k} className={`qc-chip ${item.status}`} title={item.detail}>
                              {k === 'framing'
                                ? '取景'
                                : k === 'color_fidelity'
                                ? '色准'
                                : k === 'pose_anatomy'
                                ? '肢体'
                                : '背景'}
                            </span>
                          ))}
                        </div>
                      )}

                      <div className="shot-actions">
                        <button
                          className={`qc-btn ${shot.manual_qc_verdict === 'approved' ? 'active-approve' : ''}`}
                          onClick={() => handleQcVerdict(shot.shot_id, 'approved')}
                        >
                          通过
                        </button>
                        <button
                          className={`qc-btn ${shot.manual_qc_verdict === 'redo' ? 'active-redo' : ''}`}
                          onClick={() => {
                            setInspectShotId(shot.shot_id);
                            setRedoNote('');
                          }}
                        >
                          重做
                        </button>
                        <button
                          className={`qc-btn ${shot.manual_qc_verdict === 'discarded' ? 'active-discard' : ''}`}
                          onClick={() => handleQcVerdict(shot.shot_id, 'discarded')}
                        >
                          废弃
                        </button>
                      </div>

                      {/* Section 9 mandatory entry on card: 「肢体有问题？只重做这一张」 */}
                      {shot.status === 'completed' && !shot.is_anchor && (
                        <div
                          className="simplified-redo-link"
                          onClick={() => handleSingleRetry(shot.shot_id, true)}
                          title="动作减半、双手双脚强制远距离分离，保留原图供对比"
                        >
                          肢体有问题？只重做这一张
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </section>

        {/* RIGHT COLUMN: Director Console + MCP Prompt Playbook + Export */}
        <section className="panel-col">
          <div className="panel-header">
            <div>
              <span className="panel-kicker">03 / Director Console · 场记总控与 MCP 指令</span>
              <div className="panel-title">出图总控 · 预算护栏</div>
            </div>
            <span className={`status-tag ${project?.meta.batch_state === 'running' ? 'running' : 'ok'}`}>
              {project?.meta.batch_state === 'running'
                ? '拍摄进行中'
                : project?.meta.batch_state === 'paused_budget_exceeded'
                ? '预算触顶暂停'
                : '待命'}
            </span>
          </div>

          <div className="panel-body">
            {confirmations.map((cfm) => {
              const suggested = Number(
                (cfm.payload?.suggested_new_budget as number) || (project?.summary.budget_limit_cny || 20) + 10
              );
              return (
                <div key={cfm.confirm_id} className="confirm-alert">
                  <div style={{ fontWeight: 700, color: '#92400e', marginBottom: 4 }}>⚠️ 成本护栏待确认</div>
                  <div style={{ fontSize: '11.5px', color: '#78350f', marginBottom: 8 }}>{cfm.summary}</div>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <button
                      className="btn btn-sm btn-primary"
                      onClick={() => handleResolveConfirmation(cfm.confirm_id, true, suggested)}
                    >
                      {cfm.action_type.startsWith('budget_') ? `上调至 ¥${suggested} 并继续` : '确认执行'}
                    </button>
                    <button
                      className="btn btn-sm btn-danger"
                      onClick={() => handleResolveConfirmation(cfm.confirm_id, false)}
                    >
                      取消拦截
                    </button>
                  </div>
                </div>
              );
            })}

            {/* Channel, Framing & Cost Guardrail */}
            <div className="console-section">
              <div className="console-section-title">
                <span>1. 生图引擎与取景规格</span>
                <span
                  style={{ fontSize: '11.5px', color: 'var(--bronze)', cursor: 'pointer', fontFamily: 'var(--font-sans)' }}
                  onClick={() => setShowChannelsModal(true)}
                >
                  配置 API Key →
                </span>
              </div>

              <div className="form-row">
                <label>当前生图通道</label>
                <select
                  className="form-input"
                  value={project?.meta.default_provider || channels[0]?.provider_id || 'seedream'}
                  onChange={(e) => handleUpdateProjectMeta({ default_provider: e.target.value })}
                >
                  {channels.map((ch) => (
                    <option key={ch.provider_id} value={ch.provider_id}>
                      {ch.display_name} ({ch.unit_price_cny > 0 ? `¥${ch.unit_price_cny}/张` : '免工作台扣费'})
                      {ch.provider_id === 'agent_self'
                        ? ' [智能体自带模型]'
                        : ch.phase_status === 'phase3_pending'
                        ? ' [三期待接通]'
                        : !ch.has_api_key
                        ? ' [待填Key]'
                        : ' [已配Key]'}
                    </option>
                  ))}
                </select>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 6 }}>
                <div className="form-row">
                  <label>画幅比例</label>
                  <select
                    className="form-input"
                    value={project?.meta.aspect_ratio || '3:4'}
                    onChange={(e) => handleUpdateProjectMeta({ aspect_ratio: e.target.value })}
                  >
                    <option value="3:4">3:4 竖版</option>
                    <option value="4:5">4:5 详情</option>
                    <option value="1:1">1:1 方图</option>
                    <option value="9:16">9:16 全屏</option>
                  </select>
                </div>

                <div className="form-row">
                  <label>全身取景对齐</label>
                  <select
                    className="form-input"
                    value={project?.meta.framing || 'full'}
                    onChange={(e) => handleUpdateProjectMeta({ framing: e.target.value })}
                  >
                    <option value="full">全身 (full)</option>
                    <option value="two-thirds">七分身</option>
                    <option value="upper">上半身</option>
                  </select>
                </div>

                <div className="form-row">
                  <label>单轮上限(元)</label>
                  <input
                    type="number"
                    step="1"
                    min="0"
                    className="form-input"
                    key={`${project?.project_id}_${project?.summary.budget_limit_cny}`}
                    defaultValue={project?.summary.budget_limit_cny ?? 20}
                    onBlur={(e) => handleUpdateProjectMeta({ budget_limit_cny: Number(e.target.value || 20) })}
                  />
                </div>
              </div>

              <div style={{ fontSize: '11.5px', display: 'flex', justifyContent: 'space-between', marginTop: 2 }}>
                <span>
                  本轮已花：<b style={{ color: 'var(--atelier-pine)' }}>¥{(project?.summary.round_spent_cny || 0).toFixed(2)}</b>
                </span>
                <span>预算上限：¥{(project?.summary.budget_limit_cny || 20).toFixed(2)}</span>
              </div>
              <div className="budget-meter">
                <div className={`budget-fill ${spentRatio >= 95 ? 'danger' : ''}`} style={{ width: `${spentRatio}%` }} />
              </div>
              <div style={{ fontSize: '11px', color: 'var(--ink-secondary)' }}>
                待出 {estimatedRemaining20Cost.count} 张预估：<b>¥{estimatedRemaining20Cost.base.toFixed(2)}</b>（含15%重做预留约 ¥
                {estimatedRemaining20Cost.withReserve.toFixed(2)}）
              </div>
            </div>

            {/* Pipeline Execution Buttons */}
            <div className="console-section">
              <div className="console-section-title">2. 3+1 先验与整轮流水线</div>
              <div className="action-stack">
                <button
                  className="btn btn-primary"
                  disabled={project?.meta.batch_state === 'running'}
                  onClick={() => handleStartBatch('pilot_3plus1')}
                >
                  ① 先跑 3+1 先验（定妆锚点 + 最难 3 张）
                </button>
                <button
                  className="btn"
                  disabled={project?.meta.batch_state === 'running'}
                  onClick={() => handleStartBatch('full_20', ['fullbody'])}
                >
                  🧍 单独生成全身组 (4 张)
                </button>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
                  <button
                    className="btn"
                    disabled={project?.meta.batch_state === 'running'}
                    onClick={() => handleStartBatch('remaining_17')}
                  >
                    ② 放行剩余 17 张
                  </button>
                  <button
                    className="btn btn-bronze"
                    disabled={project?.meta.batch_state === 'running'}
                    onClick={() => handleStartBatch('full_20')}
                  >
                    ⚡ 一键跑满 20+1
                  </button>
                </div>

                {project?.meta.batch_state === 'running' && (
                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
                    <button className="btn btn-danger" onClick={() => handleBatchControl('pause')}>
                      ⏸ 暂停队列
                    </button>
                    <button className="btn btn-danger" onClick={() => handleBatchControl('cancel')}>
                      ⏹ 取消止损
                    </button>
                  </div>
                )}
              </div>
            </div>

            {/* NEW: Built-in Artistic MCP Agent Operation Prompt Playbook right on the main screen! */}
            <div className="mcp-playbook-card">
              <div className="console-section-title" style={{ marginBottom: 6 }}>
                <span>✦ MCP 智能体操作提示词说明</span>
                <span
                  style={{ fontSize: '11px', color: 'var(--bronze)', cursor: 'pointer', fontFamily: 'var(--font-sans)' }}
                  onClick={() => setShowMcpModal(true)}
                >
                  接入配置 →
                </span>
              </div>
              <div style={{ fontSize: '11px', color: 'var(--ink-secondary)', marginBottom: 8, lineHeight: 1.4 }}>
                点击任意指令卡即可复制，直接发送给局域网已连 MCP 的 AI 助手（自动定位当前活跃项目）：
              </div>

              <div className="group-tabs" style={{ marginBottom: 8 }}>
                {[
                  { key: 'start', label: '体检先验' },
                  { key: 'pose', label: '白模换姿' },
                  { key: 'batch', label: '批量导出' },
                  { key: 'qc', label: '肢体精修' },
                ].map((t) => (
                  <button
                    key={t.key}
                    className={`tab-btn ${promptTab === t.key ? 'active' : ''}`}
                    style={{ padding: '2px 9px', fontSize: '11px' }}
                    onClick={() => setPromptTab(t.key as PromptGuideTab)}
                  >
                    {t.label}
                  </button>
                ))}
              </div>

              <div>
                {MCP_PROMPT_PLAYBOOK[promptTab].map((item, idx) => (
                  <div
                    key={idx}
                    className="prompt-pill-item"
                    onClick={() => copyText(item.prompt, `指令「${item.title}」`)}
                    title="点击一键复制该条 MCP 提示词"
                  >
                    <div className="prompt-pill-head">
                      <span>
                        {item.tag} · {item.title}
                      </span>
                      <span style={{ color: 'var(--bronze)', fontSize: '10.5px' }}>复制 ⧉</span>
                    </div>
                    <div className="prompt-pill-body">“{item.prompt}”</div>
                  </div>
                ))}
              </div>
            </div>

            {/* Export ZIP Pack */}
            <div className="console-section">
              <div className="console-section-title">3. 质检打包导出（英文编号 WebP）</div>
              <div style={{ display: 'flex', gap: 6, marginBottom: 7 }}>
                <select className="form-input" value={exportGroup} onChange={(e) => setExportGroup(e.target.value)}>
                  <option value="all">整批导出全部成片 (all)</option>
                  <option value="jacket">夹克细节组 (jacket)</option>
                  <option value="tshirt">T恤细节组 (tshirt)</option>
                  <option value="jeans">牛仔裤细节组 (jeans)</option>
                  <option value="boots">靴子细节组 (boots)</option>
                  <option value="fullbody">中景全身组 (fullbody)</option>
                </select>
                <button className="btn btn-primary" onClick={handleExportZip}>
                  📦 导出 ZIP
                </button>
              </div>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '11px', color: 'var(--ink-secondary)' }}>
                <input type="checkbox" checked={onlyApproved} onChange={(e) => setOnlyApproved(e.target.checked)} />
                仅打包已标记“通过”的成图
              </label>
            </div>

            {/* Live Activity & MCP Call Stream */}
            <div>
              <div style={{ fontWeight: 700, fontSize: '11.5px', marginBottom: 5, display: 'flex', justifyContent: 'space-between' }}>
                <span>场记日志 & 局域网 MCP 实时回执</span>
                <span style={{ fontSize: '10.5px', color: 'var(--bronze)' }}>LIVE</span>
              </div>
              <div className="log-box">
                {logs.length === 0 ? (
                  <div style={{ opacity: 0.6 }}>等待操作或局域网 MCP 指令...</div>
                ) : (
                  logs.map((lg) => (
                    <div key={lg.id} className={`log-line ${lg.level}`}>
                      <span className="log-tag">[{lg.source.toUpperCase()}]</span>
                      <span>{lg.message}</span>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        </section>
      </main>

      {/* MODAL 1: White-Model Pose Gallery & Pose Combination Studio */}
      {showPoseModal && (
        <div className="modal-backdrop" onClick={() => setShowPoseModal(false)}>
          <div className="modal-card" style={{ width: 'min(1220px, 96vw)' }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <div>
                <div style={{ fontFamily: 'var(--font-serif)', fontWeight: 800, fontSize: '17px' }}>
                  🎭 素体白模姿态馆 & 姿势组合工作台
                </div>
                <div style={{ fontSize: '12px', color: 'var(--ink-secondary)', marginTop: 2 }}>
                  安全过滤 104 组电商白模（电商主推 46 / 全身补充 37 / 上半身补充 21，含 6 个自定义背面）· 单张单姿态五线肢体分工防多手
                </div>
              </div>
              <button className="btn btn-sm" onClick={() => setShowPoseModal(false)}>
                关闭
              </button>
            </div>

            <div className="modal-body">
              {/* Top Quick Preset Groups Bar */}
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 10,
                  padding: '9px 12px',
                  background: 'var(--bronze-soft)',
                  border: '1px solid #dfd0bc',
                  borderRadius: 10,
                  marginBottom: 14,
                  flexWrap: 'wrap',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  <span style={{ fontWeight: 700, color: '#7c5329' }}>★ 一键套用姿势组合：</span>
                  {poseGroups.map((pg) => (
                    <span key={pg.group_name} style={{ display: 'inline-flex', alignItems: 'center', gap: 2 }}>
                      <button
                        className={`btn btn-sm ${
                          project?.summary.active_pose_group === pg.group_name ? 'btn-primary' : ''
                        }`}
                        onClick={() => handleApplyPoseGroup(pg.group_name)}
                      >
                        {pg.is_builtin ? '★ ' : '✦ '}
                        {pg.group_name} ({pg.pose_count}姿)
                      </button>
                      {!pg.is_builtin && (
                        <button
                          className="btn btn-sm btn-danger"
                          style={{ padding: '2px 6px' }}
                          title={`删除组合《${pg.group_name}》`}
                          onClick={() => handleDeletePoseGroup(pg.group_name)}
                        >
                          ✕
                        </button>
                      )}
                    </span>
                  ))}
                </div>

                {/* Random Stratified Draw Bar */}
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span style={{ fontSize: '11.5px', fontWeight: 600 }}>随机抽：</span>
                  <select
                    className="form-input"
                    style={{ width: 68, padding: '3px 6px' }}
                    value={randomCount}
                    onChange={(e) => setRandomCount(Number(e.target.value))}
                  >
                    {[1, 2, 3, 4, 5, 6, 8, 10].map((n) => (
                      <option key={n} value={n}>
                        {n} 姿
                      </option>
                    ))}
                  </select>
                  <label style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: '11.5px' }}>
                    <input
                      type="checkbox"
                      checked={randomIncludeBack}
                      onChange={(e) => setRandomIncludeBack(e.target.checked)}
                    />
                    含背面
                  </label>
                  <button className="btn btn-sm" onClick={() => handleDrawRandomPoses(false)}>
                    🎲 换一批随机姿态
                  </button>
                </div>
              </div>

              <div className="pose-studio-layout">
                {/* Left: 104-Group White-Model Catalog Browser */}
                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
                    <div className="group-tabs">
                      {[
                        { key: 'tier1', label: '电商主推 (46)' },
                        { key: 'all', label: '全部安全池 (104)' },
                        { key: 'full', label: '全身标准 (73)' },
                        { key: 'upper', label: '上半身 (25)' },
                        { key: 'back', label: '自定义背面 (6)' },
                      ].map((t) => (
                        <button
                          key={t.key}
                          className={`tab-btn ${poseTierTab === t.key ? 'active' : ''}`}
                          onClick={() => {
                            setPoseTierTab(t.key as PoseTierTab);
                            if (t.key === 'back') setPoseAngleFilter('背面');
                            else if (poseAngleFilter === '背面') setPoseAngleFilter('正面');
                          }}
                        >
                          {t.label}
                        </button>
                      ))}
                    </div>

                    {/* White vs Depth Preview Switch (Full 104 groups including Back support Depth!) */}
                    <div className="group-tabs">
                      <button
                        className={`tab-btn ${poseViewMode === 'white' ? 'active' : ''}`}
                        onClick={() => setPoseViewMode('white')}
                      >
                        素体白模
                      </button>
                      <button
                        className={`tab-btn ${poseViewMode === 'depth' ? 'active' : ''}`}
                        onClick={() => setPoseViewMode('depth')}
                        title="标准姿态加载自 anhao.app，背面姿态加载本地 3D Z-Buffer Depth 深度图"
                      >
                        Depth 深度图
                      </button>
                    </div>
                  </div>

                  {/* Search + Category + 6-Angle Switcher */}
                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 160px auto', gap: 8, marginBottom: 10 }}>
                    <input
                      className="form-input"
                      value={poseSearch}
                      onChange={(e) => setPoseSearch(e.target.value)}
                      placeholder="搜索姿态名称或编号（如：手扶腰、回眸、坐姿、P015）..."
                    />
                    <select
                      className="form-input"
                      value={poseCatFilter}
                      onChange={(e) => setPoseCatFilter(e.target.value)}
                    >
                      <option value="">全部分类</option>
                      {catalogCategories.map((cat) => (
                        <option key={cat} value={cat}>
                          {cat}
                        </option>
                      ))}
                    </select>
                    <div className="group-tabs">
                      {['正面', '斜侧', '侧面', '俯视', '仰视', '背面'].map((ang) => (
                        <button
                          key={ang}
                          className={`tab-btn ${poseAngleFilter === ang ? 'active' : ''}`}
                          style={{ padding: '4px 9px' }}
                          onClick={() => {
                            setPoseAngleFilter(ang);
                          }}
                        >
                          {ang}
                        </button>
                      ))}
                    </div>
                  </div>

                  {catalogLoading ? (
                    <div style={{ padding: 48, textAlign: 'center', color: 'var(--ink-secondary)' }}>
                      正在按需拉取 ai-pose-gallery-zh 安全过滤姿态目录...
                    </div>
                  ) : (
                    <div className="pose-catalog-grid">
                      {filteredCatalogPoses.map((grp) => {
                        const targetAng =
                          grp.system === '自定义背面' ? '背面' : poseAngleFilter === '背面' ? '正面' : poseAngleFilter;
                        const angObj = grp.angles.find((a) => a.angle === targetAng) || grp.angles[0];
                        if (!angObj) return null;
                        const isSelected = draftSelections.some((s) => s.poseId === angObj.id);
                        const thumbSrc =
                          poseViewMode === 'depth' && grp.hasDepth && angObj.depthThumbUrl
                            ? angObj.depthThumbUrl
                            : angObj.whiteThumbUrl;
                        const fullSrc =
                          poseViewMode === 'depth' && grp.hasDepth && angObj.depthImgUrl
                            ? angObj.depthImgUrl
                            : angObj.whiteImgUrl;

                        return (
                          <div
                            key={grp.key}
                            className={`pose-lib-card ${isSelected ? 'selected' : ''}`}
                            onClick={() => handleToggleSelectCatalogPose(grp)}
                          >
                            <div className="pose-lib-thumb">
                              {grp.tier === 1 && (
                                <span className="tier-corner-badge">
                                  {grp.system === '自定义背面' ? '自定义背面' : '电商主推'}
                                </span>
                              )}
                              <img src={thumbSrc} alt={grp.name} loading="lazy" />
                            </div>
                            <div style={{ fontWeight: 700, fontSize: '11.5px', lineHeight: 1.3 }}>
                              {grp.code} · {grp.name}
                            </div>
                            <div
                              style={{
                                display: 'flex',
                                justifyContent: 'space-between',
                                alignItems: 'center',
                                fontSize: '10.5px',
                                color: 'var(--ink-muted)',
                              }}
                            >
                              <span>
                                {grp.category} · {angObj.angle}
                                {!grp.hasDepth && poseViewMode === 'depth' ? ' (无深度图)' : ''}
                              </span>
                              <span
                                style={{ color: 'var(--bronze)', fontWeight: 700 }}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setZoomPoseImg({ title: `${grp.code} ${grp.name} (${angObj.angle})`, url: fullSrc });
                                }}
                              >
                                放大
                              </span>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {/* Mandatory Attribution Footer per Section 2 & 6 */}
                  <div style={{ marginTop: 10, fontSize: '11px', color: 'var(--ink-muted)', lineHeight: 1.5 }}>
                    姿态库来源：<a href="https://ai-pose-gallery.pages.dev/" target="_blank" rel="noreferrer">ai-pose-gallery-zh</a> ·
                    原作者 ギア（@giaaibusi）· 维护者 anhao（<a href="https://github.com/anhao/ai-pose-gallery-zh" target="_blank" rel="noreferrer">GitHub 仓库</a>，按需加载不整库转存）｜
                    自定义背面（CB01–CB06）已补齐配套素体白模与 3D Z-Buffer Depth 深度图。
                  </div>
                </div>

                {/* Right: Selected Poses Tray (1-10) & Save as Pose Combination */}
                <div className="console-section" style={{ marginBottom: 0, display: 'flex', flexDirection: 'column' }}>
                  <div className="console-section-title">
                    <span>已选姿态序列 ({draftSelections.length}/10)</span>
                    {draftSelections.length > 0 && (
                      <button
                        className="btn btn-sm"
                        onClick={() => handleCommitPoseSelections([], '随机白模模式')}
                        title="清空已选后自动进入随机白模抽取模式"
                      >
                        清空回随机
                      </button>
                    )}
                  </div>

                  <div style={{ fontSize: '11px', color: 'var(--ink-secondary)', marginBottom: 8 }}>
                    标准 20 张流水线默认循环使用前 4 个机位姿态（序号 1–4 对应每组商品的第 1–4 张）；也可最多选 10 个并保存为组合。
                  </div>

                  <div style={{ flex: 1, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 7, maxHeight: '42vh' }}>
                    {draftSelections.length === 0 ? (
                      <div style={{ padding: 24, textAlign: 'center', color: 'var(--ink-muted)', fontSize: '12px' }}>
                        当前未手选姿态（随机抽取模式）。点击左侧白模卡可加入序列，或点上方《外贸电商姿势组》。
                      </div>
                    ) : (
                      draftSelections.map((sel, idx) => (
                        <div
                          key={`${sel.poseId}_${idx}`}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            gap: 8,
                            background: '#fff',
                            border: '1px solid var(--border-hairline)',
                            borderRadius: 8,
                            padding: 6,
                          }}
                        >
                          <span
                            style={{
                              width: 20,
                              height: 20,
                              borderRadius: 99,
                              background: 'var(--atelier-pine)',
                              color: '#fff',
                              fontSize: '11px',
                              fontWeight: 700,
                              display: 'inline-flex',
                              alignItems: 'center',
                              justifyContent: 'center',
                              flexShrink: 0,
                            }}
                          >
                            {idx + 1}
                          </span>
                          {sel.thumbUrl && (
                            <img
                              src={sel.thumbUrl}
                              alt={sel.poseName}
                              style={{ width: 34, height: 45, objectFit: 'contain', borderRadius: 5, background: '#f8fafc' }}
                            />
                          )}
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <div style={{ fontWeight: 700, fontSize: '11.5px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                              {sel.isRandom ? `随机·${sel.tierLabel}：` : ''}
                              {sel.poseName}
                            </div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginTop: 3 }}>
                              {sel.system === '自定义背面' ? (
                                <span style={{ fontSize: '10.5px', color: 'var(--bronze)', fontWeight: 600 }}>固定背面</span>
                              ) : (
                                <select
                                  className="form-input"
                                  style={{ padding: '1px 4px', fontSize: '10.5px', width: 64 }}
                                  value={sel.angle}
                                  onChange={(e) => handleChangeDraftAngle(idx, e.target.value)}
                                >
                                  {['正面', '斜侧', '侧面', '俯视', '仰视'].map((a) => (
                                    <option key={a} value={a}>
                                      {a}
                                    </option>
                                  ))}
                                </select>
                              )}
                            </div>
                          </div>
                          <div style={{ display: 'flex', gap: 3 }}>
                            <button className="btn btn-sm" style={{ padding: '2px 5px' }} onClick={() => handleMoveDraftPose(idx, -1)}>
                              ↑
                            </button>
                            <button className="btn btn-sm" style={{ padding: '2px 5px' }} onClick={() => handleMoveDraftPose(idx, 1)}>
                              ↓
                            </button>
                            <button
                              className="btn btn-sm btn-danger"
                              style={{ padding: '2px 6px' }}
                              onClick={() =>
                                setDraftSelections(
                                  draftSelections.filter((_, i) => i !== idx).map((item, n) => ({ ...item, position: n + 1 }))
                                )
                              }
                            >
                              ✕
                            </button>
                          </div>
                        </div>
                      ))
                    )}
                  </div>

                  <div style={{ borderTop: '1px solid var(--border-hairline)', paddingTop: 10, marginTop: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
                    <button
                      className="btn btn-primary"
                      style={{ width: '100%' }}
                      onClick={() => handleCommitPoseSelections(draftSelections)}
                    >
                      ✓ 仅应用到当前项目
                    </button>

                    <div
                      style={{
                        background: 'var(--bronze-soft)',
                        border: '1px solid #dfd0bc',
                        borderRadius: 9,
                        padding: '8px 9px',
                      }}
                    >
                      <div style={{ fontSize: '11.5px', fontWeight: 700, color: '#7c5329', marginBottom: 5 }}>
                        ★ 将自选序列新增为“一键套用姿势组合”：
                      </div>
                      <div style={{ display: 'flex', gap: 6 }}>
                        <input
                          className="form-input"
                          value={newGroupName}
                          onChange={(e) => setNewGroupName(e.target.value)}
                          placeholder="如：春夏街拍姿势组 / 全背面细节组"
                        />
                        <button className="btn btn-bronze" onClick={() => handleSaveAsNewPoseGroup()}>
                          + 存为一键套用
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Zoom Single White-Model Pose Modal */}
      {zoomPoseImg && (
        <div className="modal-backdrop" onClick={() => setZoomPoseImg(null)}>
          <div className="modal-card" style={{ width: 520 }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <span style={{ fontWeight: 700 }}>{zoomPoseImg.title}</span>
              <button className="btn btn-sm" onClick={() => setZoomPoseImg(null)}>
                关闭
              </button>
            </div>
            <div className="modal-body" style={{ textAlign: 'center' }}>
              <img src={zoomPoseImg.url} alt={zoomPoseImg.title} style={{ maxWidth: '100%', maxHeight: '72vh', borderRadius: 8 }} />
            </div>
          </div>
        </div>
      )}

      {/* MODAL 2: LAN MCP Hub & Prompt Guide */}
      {showMcpModal && lanInfo && (
        <div className="modal-backdrop" onClick={() => setShowMcpModal(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <div>
                <div style={{ fontFamily: 'var(--font-serif)', fontWeight: 800, fontSize: '17px' }}>
                  ✦ 局域网 MCP 智能体接入与操作提示词手册
                </div>
                <div style={{ fontSize: '12px', color: 'var(--ink-secondary)', marginTop: 2 }}>
                  上传好 8 个核心素材后，在局域网任意电脑/AI 客户端直接用自然语言指挥体检、切换白模姿态组、3+1 先验、简化重做与导出
                </div>
              </div>
              <button className="btn btn-sm" onClick={() => setShowMcpModal(false)}>
                关闭
              </button>
            </div>

            <div className="modal-body">
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, marginBottom: 14 }}>
                <div className="console-section" style={{ marginBottom: 0 }}>
                  <div className="console-section-title">局域网端点与访问令牌</div>
                  <div style={{ fontSize: '12px', lineHeight: 1.85 }}>
                    <div>
                      <b>局域网网页工作台：</b>{' '}
                      <a href={lanInfo.lan_workbench_url} target="_blank" rel="noreferrer">
                        {lanInfo.lan_workbench_url}
                      </a>
                    </div>
                    <div>
                      <b>Streamable HTTP (推荐)：</b> <code>{lanInfo.streamable_http_url}</code>{' '}
                      <button className="btn btn-sm" onClick={() => copyText(lanInfo.streamable_http_url, 'MCP URL')}>
                        复制
                      </button>
                    </div>
                    <div>
                      <b>SSE 兼容端点：</b> <code>{lanInfo.sse_url}</code>{' '}
                      <button className="btn btn-sm" onClick={() => copyText(lanInfo.sse_url, 'SSE URL')}>
                        复制
                      </button>
                    </div>
                    <div style={{ marginTop: 4 }}>
                      <b>Bearer 令牌：</b>{' '}
                      <code style={{ background: '#efe8dc', padding: '2px 6px', borderRadius: 4 }}>{lanInfo.mcp_token}</code>{' '}
                      <button className="btn btn-sm" onClick={() => copyText(lanInfo.mcp_token, 'MCP Token')}>
                        复制令牌
                      </button>{' '}
                      <button
                        className="btn btn-sm"
                        onClick={async () => {
                          const r = await fetch('/api/mcp-token/rotate', { method: 'POST' });
                          if (r.ok) {
                            const d = await r.json();
                            setLanInfo(d.lan_info);
                            notify('已轮换生成新 MCP 令牌');
                          }
                        }}
                      >
                        重置令牌
                      </button>
                    </div>
                  </div>
                </div>

                <div className="console-section" style={{ marginBottom: 0 }}>
                  <div className="console-section-title">MCP 授权执行策略与安全护栏</div>
                  <div className="form-row">
                    <label>花钱生图执行策略</label>
                    <select
                      className="form-input"
                      value={settings?.confirmation_mode || 'token_auto'}
                      onChange={(e) =>
                        handleUpdateGlobalSettings({
                          confirmation_mode: e.target.value as 'token_auto' | 'ui_confirm',
                        })
                      }
                    >
                      <option value="token_auto">
                        ⚡ Token 授权全自动直跑（持有效令牌直接执行，受单轮预算上限硬保护）
                      </option>
                      <option value="ui_confirm">🛡️ 严格界面弹窗确认（每次 MCP 启动生图均需在网页点击确认）</option>
                    </select>
                  </div>
                  <div style={{ fontSize: '11.5px', color: 'var(--ink-secondary)', lineHeight: 1.55 }}>
                    • <b>免填项目 ID</b>：所有 16 个 MCP 工具自动定位当前活跃项目《{project?.name}》；
                    <br />• <b>硬红线保护</b>：单轮花费触顶（¥{project?.summary.budget_limit_cny}）自动停跑；API Key 绝不经 MCP 返回。
                  </div>
                </div>
              </div>

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                <div className="group-tabs">
                  <button
                    className={`tab-btn ${mcpConfigTab === 'streamable_http_bearer' ? 'active' : ''}`}
                    onClick={() => setMcpConfigTab('streamable_http_bearer')}
                  >
                    局域网 Streamable HTTP (Bearer)
                  </button>
                  <button
                    className={`tab-btn ${mcpConfigTab === 'streamable_http_url_token' ? 'active' : ''}`}
                    onClick={() => setMcpConfigTab('streamable_http_url_token')}
                  >
                    免 Header 直连 (?token=)
                  </button>
                  <button
                    className={`tab-btn ${mcpConfigTab === 'sse_lan' ? 'active' : ''}`}
                    onClick={() => setMcpConfigTab('sse_lan')}
                  >
                    局域网 SSE 兼容模式
                  </button>
                  <button
                    className={`tab-btn ${mcpConfigTab === 'local_stdio' ? 'active' : ''}`}
                    onClick={() => setMcpConfigTab('local_stdio')}
                  >
                    本机 stdio 模式
                  </button>
                </div>
                <button
                  className="btn btn-sm btn-primary"
                  onClick={() =>
                    copyText(JSON.stringify(lanInfo.client_configs[mcpConfigTab], null, 2), 'MCP 客户端 JSON 配置')
                  }
                >
                  {copiedBadge === 'MCP 客户端 JSON 配置' ? '✓ 已复制到剪贴板！' : '📋 一键复制 JSON 配置'}
                </button>
              </div>

              <pre className="code-pre">{JSON.stringify(lanInfo.client_configs[mcpConfigTab], null, 2)}</pre>
            </div>
          </div>
        </div>
      )}

      {/* MODAL 3: Multi-Model Channel Configuration Cards */}
      {showChannelsModal && (
        <div className="modal-backdrop" onClick={() => setShowChannelsModal(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <div>
                <div style={{ fontFamily: 'var(--font-serif)', fontWeight: 800, fontSize: '17px' }}>
                  ⚙️ 全模型生图通道配置与单独记账
                </div>
                <div style={{ fontSize: '12px', color: 'var(--ink-secondary)', marginTop: 2 }}>
                  API Key 采用系统加密保险箱存储（Windows DPAPI / 本地主密钥加密），绝不明文写配置、绝不进日志、绝不经 MCP 返回
                </div>
              </div>
              <button className="btn btn-sm" onClick={() => setShowChannelsModal(false)}>
                关闭
              </button>
            </div>

            <div className="modal-body">
              <div className="channel-cards-grid">
                {channels.map((ch) => (
                  <div key={ch.provider_id} className={`channel-card ${ch.enabled ? 'enabled' : ''}`}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                      <div>
                        <span style={{ fontWeight: 800, fontSize: '14px' }}>{ch.display_name}</span>
                        <div style={{ fontSize: '11px', color: 'var(--atelier-pine)', fontWeight: 600 }}>{ch.phase_badge}</div>
                      </div>
                      <label style={{ display: 'flex', alignItems: 'center', gap: 5, fontWeight: 700 }}>
                        <input
                          type="checkbox"
                          checked={ch.enabled}
                          onChange={(e) => handleSaveChannel(ch, { enabled: e.target.checked })}
                        />
                        启用
                      </label>
                    </div>

                    <div style={{ fontSize: '11px', color: 'var(--ink-muted)', marginBottom: 8 }}>
                      {ch.price_range_note} · 累计记账：<b>{ch.total_images} 张 / ¥{ch.total_spent_cny.toFixed(2)}</b>
                    </div>

                    {ch.provider_id === 'agent_self' ? (
                      <div
                        style={{
                          background: 'var(--atelier-pine-soft)',
                          color: 'var(--atelier-pine)',
                          padding: '8px 10px',
                          borderRadius: 8,
                          fontSize: '11.5px',
                          fontWeight: 600,
                          marginBottom: 8,
                          lineHeight: 1.5,
                        }}
                      >
                        ✓ 免填 API Key · 当其它云端通道未启用/未填 Key 时自动生效：你在局域网向 MCP 智能体下达任务后，智能体将自动下载参考图、调用其自身生图模型出图并回传工作台质检展示。
                      </div>
                    ) : (
                      <div className="form-row">
                        <label>
                          API Key 加密保险箱{' '}
                          {ch.has_api_key ? (
                            <span style={{ color: 'var(--ok)' }}>（已存加密密钥 {ch.key_hint || ''}）</span>
                          ) : (
                            <span style={{ color: 'var(--danger)' }}>（未配置）</span>
                          )}
                        </label>
                        <div style={{ display: 'flex', gap: 6 }}>
                          <input
                            type="password"
                            className="form-input"
                            placeholder={ch.has_api_key ? '如需更换请输入新 API Key...' : '填入平台 API Key...'}
                            value={keyDrafts[ch.provider_id] || ''}
                            onChange={(e) => setKeyDrafts((p) => ({ ...p, [ch.provider_id]: e.target.value }))}
                          />
                          <button className="btn btn-sm btn-primary" onClick={() => handleSaveChannel(ch, { enabled: true })}>
                            加密保存
                          </button>
                        </div>
                      </div>
                    )}

                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                      <div className="form-row">
                        <label>接口 Base URL</label>
                        <input
                          className="form-input"
                          defaultValue={ch.base_url}
                          onBlur={(e) => {
                            if (e.target.value !== ch.base_url) handleSaveChannel(ch, { base_url: e.target.value });
                          }}
                        />
                      </div>
                      <div className="form-row">
                        <label>模型名称 / Endpoint ID</label>
                        <input
                          className="form-input"
                          defaultValue={ch.model_name}
                          onBlur={(e) => {
                            if (e.target.value !== ch.model_name) handleSaveChannel(ch, { model_name: e.target.value });
                          }}
                        />
                      </div>
                    </div>

                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8 }}>
                      <div className="form-row">
                        <label>单张预估价 (元)</label>
                        <input
                          type="number"
                          step="0.01"
                          className="form-input"
                          defaultValue={ch.unit_price_cny}
                          onBlur={(e) => handleSaveChannel(ch, { unit_price_cny: Number(e.target.value) })}
                        />
                      </div>
                      <div className="form-row">
                        <label>并发路数</label>
                        <input
                          type="number"
                          min="1"
                          max="8"
                          className="form-input"
                          defaultValue={ch.concurrency}
                          onBlur={(e) => handleSaveChannel(ch, { concurrency: Number(e.target.value) })}
                        />
                      </div>
                      <div className="form-row">
                        <label>多参考图上限</label>
                        <input
                          type="number"
                          min="1"
                          max="14"
                          className="form-input"
                          defaultValue={ch.max_ref_images}
                          onBlur={(e) => handleSaveChannel(ch, { max_ref_images: Number(e.target.value) })}
                        />
                      </div>
                    </div>

                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 4 }}>
                      <button
                        className="btn btn-sm"
                        disabled={testingChannel === ch.provider_id}
                        onClick={() => handleTestChannel(ch.provider_id)}
                      >
                        {testingChannel === ch.provider_id ? '测连中...' : '🔌 0元连接与Key校验'}
                      </button>
                      <span
                        style={{
                          fontSize: '11px',
                          color: 'var(--ink-secondary)',
                          maxWidth: 260,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                        title={ch.last_test_status}
                      >
                        {ch.last_test_status || '尚未测连'}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* MODAL 4: Side-by-Side Lightbox Comparison, Simplified Redo & History Rollback */}
      {inspectedShot && project && (
        <div className="modal-backdrop" onClick={() => setInspectShotId(null)}>
          <div className="modal-card" style={{ width: 'min(1180px, 96vw)' }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <div>
                <span style={{ fontFamily: 'var(--font-serif)', fontWeight: 800, fontSize: '16px' }}>
                  🔍 {inspectedShot.shot_id} · {inspectedShot.title}
                </span>
                <span style={{ marginLeft: 10, fontSize: '12px', color: 'var(--atelier-pine)', fontWeight: 600 }}>
                  姿态：{inspectedShot.pose_label} · 版本 v{inspectedShot.version} · 花费 ¥{inspectedShot.cost_cny.toFixed(2)}
                </span>
              </div>
              <button className="btn btn-sm" onClick={() => setInspectShotId(null)}>
                关闭
              </button>
            </div>

            <div className="modal-body">
              <div className="compare-grid">
                <div className="compare-img-frame">
                  <div style={{ fontWeight: 700, marginBottom: 6 }}>成片预览 ({inspectedShot.output_rel_path || '待生成'})</div>
                  {inspectedShot.image_url ? (
                    <img src={inspectedShot.image_url} alt={inspectedShot.shot_id} />
                  ) : (
                    <div style={{ padding: 60, color: 'var(--ink-muted)' }}>尚未生成图像</div>
                  )}
                </div>

                <div className="compare-img-frame">
                  <div style={{ fontWeight: 700, marginBottom: 6 }}>
                    原参考图对比（{heroSlotForInspected?.title || '主推商品槽位'}）
                  </div>
                  {heroSlotForInspected?.image_url ? (
                    <img src={heroSlotForInspected.image_url} alt={heroSlotForInspected.title} />
                  ) : (
                    <div style={{ padding: 60, color: 'var(--ink-muted)' }}>对应槽位未上传图片</div>
                  )}
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <div className="console-section" style={{ marginBottom: 0 }}>
                    <div className="console-section-title">四维自动初筛质检</div>
                    {inspectedShot.auto_qc?.checks ? (
                      Object.entries(inspectedShot.auto_qc.checks).map(([k, item]) => (
                        <div key={k} style={{ fontSize: '11.5px', marginBottom: 5 }}>
                          <span className={`qc-chip ${item.status}`} style={{ marginRight: 5 }}>
                            {item.label}
                          </span>
                          <span>{item.detail}</span>
                        </div>
                      ))
                    ) : (
                      <div style={{ fontSize: '11.5px', color: 'var(--ink-muted)' }}>生成后自动输出质检结论</div>
                    )}
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 5, marginTop: 8 }}>
                      <button
                        className={`qc-btn ${inspectedShot.manual_qc_verdict === 'approved' ? 'active-approve' : ''}`}
                        onClick={() => handleQcVerdict(inspectedShot.shot_id, 'approved')}
                      >
                        ✓ 通过
                      </button>
                      <button
                        className={`qc-btn ${inspectedShot.manual_qc_verdict === 'redo' ? 'active-redo' : ''}`}
                        onClick={() => handleQcVerdict(inspectedShot.shot_id, 'redo')}
                      >
                        ↻ 标待重做
                      </button>
                      <button
                        className={`qc-btn ${inspectedShot.manual_qc_verdict === 'discarded' ? 'active-discard' : ''}`}
                        onClick={() => handleQcVerdict(inspectedShot.shot_id, 'discarded')}
                      >
                        ✕ 废弃
                      </button>
                    </div>
                  </div>

                  {/* Single Image Retry & Section 9 Simplified Redo */}
                  <div className="console-section" style={{ marginBottom: 0 }}>
                    <div className="console-section-title">单张重做与肢体修复（保留原图）</div>
                    {!inspectedShot.is_anchor && (
                      <button
                        className="btn btn-bronze"
                        style={{ width: '100%', marginBottom: 8 }}
                        disabled={!!busyMsg}
                        onClick={() => handleSingleRetry(inspectedShot.shot_id, true)}
                      >
                        🩹 肢体有问题？只重做这一张（简化安全姿态）
                      </button>
                    )}

                    <div className="form-row">
                      <label>可切换生图通道</label>
                      <select className="form-input" value={redoProvider} onChange={(e) => setRedoProvider(e.target.value)}>
                        <option value="">跟随项目默认通道</option>
                        {channels
                          .filter((c) => c.phase_status !== 'phase3_pending')
                          .map((c) => (
                            <option key={c.provider_id} value={c.provider_id}>
                              {c.display_name} (¥{c.unit_price_cny})
                            </option>
                          ))}
                      </select>
                    </div>
                    <div className="form-row">
                      <label>补充修正提示词</label>
                      <textarea
                        className="slot-traits-input"
                        value={redoNote}
                        onChange={(e) => setRedoNote(e.target.value)}
                        placeholder="如：袖子自然垂下、牛仔裤破洞位置严格对齐原图..."
                      />
                    </div>
                    <button
                      className="btn btn-primary"
                      style={{ width: '100%' }}
                      disabled={!!busyMsg}
                      onClick={() => handleSingleRetry(inspectedShot.shot_id, false)}
                    >
                      🔄 按当前白模姿态重做此张
                    </button>
                  </div>

                  <div className="console-section" style={{ marginBottom: 0 }}>
                    <div className="console-section-title">本张真传参考图角色编号 ({inspectedShot.included_refs.length} 张)</div>
                    <div style={{ fontSize: '11px', lineHeight: 1.6, color: 'var(--ink-secondary)' }}>
                      {inspectedShot.included_refs.map((r) => (
                        <div key={r.ref_number}>
                          • <b>图{r.ref_number}</b>：{r.role}
                        </div>
                      ))}
                      {inspectedShot.dropped_refs.length > 0 && (
                        <div style={{ color: 'var(--danger)', marginTop: 4 }}>
                          ⚠️ 超通道上限按优先级未带：{inspectedShot.dropped_refs.map((d) => d.role).join('、')}
                        </div>
                      )}
                    </div>
                  </div>

                  {inspectedShot.history.length > 0 && (
                    <div className="console-section" style={{ marginBottom: 0 }}>
                      <div className="console-section-title">历史版本对比回退 ({inspectedShot.history.length})</div>
                      {inspectedShot.history.map((h) => (
                        <div
                          key={h.id}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            fontSize: '11.5px',
                            padding: '4px 0',
                            borderBottom: '1px solid var(--border-hairline)',
                          }}
                        >
                          <span>
                            v{h.version} ({h.provider_id})
                          </span>
                          <div style={{ display: 'flex', gap: 4 }}>
                            {h.image_url && (
                              <a href={h.image_url} target="_blank" rel="noreferrer" className="btn btn-sm">
                                看旧图
                              </a>
                            )}
                            <button
                              className="btn btn-sm"
                              onClick={() => handleRollbackVersion(inspectedShot.shot_id, h.version)}
                            >
                              一键回退
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* MODAL 5: Create New Project */}
      {showNewProjModal && (
        <div className="modal-backdrop" onClick={() => setShowNewProjModal(false)}>
          <div className="modal-card" style={{ width: 460 }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <span style={{ fontFamily: 'var(--font-serif)', fontWeight: 800 }}>✦ 新建服饰拍摄项目</span>
              <button className="btn btn-sm" onClick={() => setShowNewProjModal(false)}>
                关闭
              </button>
            </div>
            <form className="modal-body" onSubmit={handleCreateProject}>
              <div className="form-row">
                <label>项目名称（必填）</label>
                <input
                  className="form-input"
                  required
                  value={newProjName}
                  onChange={(e) => setNewProjName(e.target.value)}
                  placeholder="如：2026秋冬机车皮衣牛仔系列"
                />
              </div>
              <div className="form-row">
                <label>自定义存储文件夹路径（选填，如 Windows 填 D:\FashionProjects\Shoot01）</label>
                <input
                  className="form-input"
                  value={newProjDir}
                  onChange={(e) => setNewProjDir(e.target.value)}
                  placeholder="留空则保存在 workspace_data/projects/ 下"
                />
              </div>
              <div style={{ fontSize: '11.5px', color: 'var(--ink-secondary)', marginBottom: 12, lineHeight: 1.5 }}>
                新建项目只需上传 <b>8 张核心素材</b>（模特/服饰/配饰/背景），默认自动绑定白模姿态库的<b>《外贸电商姿势组》</b>。
              </div>
              <button type="submit" className="btn btn-primary" style={{ width: '100%' }}>
                创建并切换为活跃项目
              </button>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
