"use strict";

const SETTINGS_KEY = "simul-interpreter-settings-v1";
const MIC_ICON =
  '<path d="M12 4a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0V7a3 3 0 0 1 3-3Z" fill="none" stroke="currentColor" stroke-width="1.9"/>' +
  '<path d="M6 11a6 6 0 0 0 12 0M12 17v4M9 21h6" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/>';
const STOP_ICON = '<rect x="6" y="6" width="12" height="12" rx="2.4" fill="currentColor"/>';

const els = {
  banner: document.getElementById("banner"),
  bannerText: document.getElementById("bannerText"),
  bannerClose: document.getElementById("bannerClose"),
  serverPill: document.getElementById("serverPill"),
  serverPillText: document.getElementById("serverPillText"),
  stageStatus: document.getElementById("stageStatus"),
  liveDot: document.getElementById("liveDot"),
  modeChip: document.getElementById("modeChip"),
  clearBtn: document.getElementById("clearBtn"),
  transcriptWrap: document.getElementById("transcriptWrap"),
  emptyState: document.getElementById("emptyState"),
  transcript: document.getElementById("transcript"),
  meterFill: document.getElementById("meterFill"),
  micState: document.getElementById("micState"),
  playbackPill: document.getElementById("playbackPill"),
  playbackText: document.getElementById("playbackText"),
  micSelect: document.getElementById("micSelect"),
  outputSelect: document.getElementById("outputSelect"),
  refreshDevicesBtn: document.getElementById("refreshDevicesBtn"),
  previewBtn: document.getElementById("previewBtn"),
  sinkNote: document.getElementById("sinkNote"),
  sourceSelect: document.getElementById("sourceSelect"),
  targetSelect: document.getElementById("targetSelect"),
  voiceSelect: document.getElementById("voiceSelect"),
  ttsToggle: document.getElementById("ttsToggle"),
  cloneVoiceToggle: document.getElementById("cloneVoiceToggle"),
  mtNote: document.getElementById("mtNote"),
  startBtn: document.getElementById("startBtn"),
  startBtnText: document.getElementById("startBtnText"),
  startIcon: document.getElementById("startIcon"),
  stopPlaybackBtn: document.getElementById("stopPlaybackBtn"),
  shell: document.getElementById("shell"),
  modeSelect: document.getElementById("modeSelect"),
  modeSummary: document.getElementById("modeSummary"),
  modeGuideBtn: document.getElementById("modeGuideBtn"),
  modeGuidePanel: document.getElementById("modeGuidePanel"),
  modeGuideBody: document.getElementById("modeGuideBody"),
  modeGuideClose: document.getElementById("modeGuideClose"),
  gpuPanelBtn: document.getElementById("gpuPanelBtn"),
  gpuPanel: document.getElementById("gpuPanel"),
  gpuPanelMeta: document.getElementById("gpuPanelMeta"),
  gpuPanelRefresh: document.getElementById("gpuPanelRefresh"),
  gpuPanelClose: document.getElementById("gpuPanelClose"),
  gpuPool: document.getElementById("gpuPool"),
  gpuBundles: document.getElementById("gpuBundles"),
  gpuUsers: document.getElementById("gpuUsers"),
  gpuEvents: document.getElementById("gpuEvents"),
  e2eNote: document.getElementById("e2eNote"),
  brandSubtitle: document.getElementById("brandSubtitle"),
  emptyTitle: document.getElementById("emptyTitle"),
  emptyLead: document.getElementById("emptyLead"),
  emptySub: document.getElementById("emptySub"),
  footerModels: document.getElementById("footerModels"),
};

const state = {
  config: null,
  populated: false,
  phase: "idle",
  ws: null,
  micStream: null,
  audioCtx: null,
  sourceNode: null,
  workletNode: null,
  muteNode: null,
  vadActive: false,
  entries: new Map(),
  audioQueue: [],
  currentAudio: null,
  audioEpoch: 0,
  currentSpeakingId: null,
  previewBusy: false,
  currentPreview: null,
  previewUrl: null,
  previewToken: 0,
  supportsSinkId: false,
  hasDeviceLabels: false,
  sinkWarned: false,
  sourceMap: new Map(),
  targetMap: new Map(),
  voiceIds: new Set(),
  saved: null,
  bootTimer: null,
  bootInFlight: false,
  bootFailed: false,
  bootErrorNotified: false,
  bannerKind: null,
  stopTimer: null,
  streamPlayer: null,
  streamActiveIds: new Set(),
  streamMutedIds: new Set(),
  streamAudioReady: false,
  pcmStream: false,
  streamCarry: new Map(),
  ttsMode: "python",
  mode: "cascade",
  profile: "cascade",
  switching: { active: false, target: null },
  queuePosition: null,
  loading: false,
  cancelRequested: false,
  gpuPanelOpen: false,
  modeGuideOpen: false,
  gpuPanelTimer: null,
  gpuStatus: null,
  gpuActionBusy: false,
  e2eAvailable: false,
  e2eTargets: [],
  e2eTargetMap: new Map(),
  simulAvailable: false,
  simulTargets: [],
  simulTargetMap: new Map(),
  cascadeTarget: "en",
  e2eTarget: "eng",
  simulTarget: "eng",
  cosyvoiceAvailable: false,
  cosyvoiceTargets: [],
  cosyvoiceTargetMap: new Map(),
  cosyvoiceTarget: "zh",
  cloneVoice: true,
  streamAvailable: false,
};

/* ------------------------------------------------------------------ */
/* Small UI helpers                                                    */
/* ------------------------------------------------------------------ */

function readSettings() {
  try {
    const raw = localStorage.getItem(SETTINGS_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

function saveSettings() {
  try {
    const currentTarget = els.targetSelect.value;
    localStorage.setItem(
      SETTINGS_KEY,
      JSON.stringify({
        mode: state.mode,
        source_lang: els.sourceSelect.value,
        target_lang: currentTarget,
        cascade_target_lang:
          state.mode === "cascade" || state.mode === "cascade-stream"
            ? currentTarget
            : state.cascadeTarget,
        e2e_target_lang: state.mode === "e2e" ? currentTarget : state.e2eTarget,
        simul_target_lang:
          state.mode === "simul" ? currentTarget : state.simulTarget,
        cosyvoice_target_lang:
          state.mode === "cosyvoice" ? currentTarget : state.cosyvoiceTarget,
        clone_voice: els.cloneVoiceToggle
          ? els.cloneVoiceToggle.checked
          : state.cloneVoice,
        speaker: els.voiceSelect.value,
        tts: els.ttsToggle.checked,
        micId: els.micSelect.value,
        sinkId: els.outputSelect.value,
      })
    );
  } catch {
    /* localStorage can be disabled; the app still works */
  }
}

function modelReady() {
  return !!(
    state.config &&
    state.config.engine &&
    state.config.engine.ready &&
    state.config.mt &&
    state.config.mt.ready
  );
}

function e2eReady() {
  return !!(state.config && state.e2eAvailable);
}

function simulReady() {
  return !!(state.config && state.simulAvailable);
}

function cosyvoiceReady() {
  return !!(state.config && state.cosyvoiceAvailable);
}

function streamingMode() {
  return state.mode === "e2e" || state.mode === "simul";
}

function pcmStreamMode() {
  if (state.pcmStream) return true;
  if (state.ttsMode === "stream" || state.ttsMode === "cosyvoice") return true;
  return state.mode === "e2e" || state.mode === "simul";
}

function streamReady() {
  return !!(state.config && state.streamAvailable);
}

function modeReady() {
  if (state.switching?.active) return false;
  // The server's modes.<mode>.available is the single source of truth; do not
  // re-derive readiness from engine/MT flags (that drifted from /api/config).
  if (state.config) {
    const entry = state.config.modes?.[state.mode];
    if (entry && typeof entry.available === "boolean") {
      if (
        !ttsEnabledForMode() &&
        typeof entry.available_without_tts === "boolean"
      ) {
        return entry.available_without_tts;
      }
      return entry.available;
    }
    return modeAvailableInConfig(state.config, state.mode);
  }
  return false;
}

function ttsEnabledForMode() {
  if (streamingMode() || state.mode === "cascade-stream") return true;
  return els.ttsToggle.checked;
}

function targetShortLabel() {
  const option = els.targetSelect.options[els.targetSelect.selectedIndex];
  if (!option) return "";
  return option.textContent.split(" · ")[0];
}

function updateE2eNote() {
  if (state.mode === "cascade-stream") {
    const target = els.targetSelect.value;
    els.e2eNote.textContent =
      `Confucius4-R2T2 在说话中增量识别，按标点或约 0.55s 稳定前缀提交；首音可在说完前出现，停止时提交剩余文本。主要优化中英文${target === "zh" || target === "en" ? "" : "；当前目标为跨语言迁移，质量未验证"}。建议使用耳机，避免 TTS 被麦克风再次拾取。`;
    return;
  }
  if (state.mode === "cosyvoice") {
    let note =
      "CosyVoice3：支持 17 种中文方言输出与源说话人音色克隆。开启“保留源说话人音色”时，会用第一段源语音作为克隆参考；关闭则使用默认参考音。不支持葡萄牙语；首音约 1–1.5 秒。";
    if (state.profile !== "cosyvoice") {
      note +=
        state.profile === "multi-gpu"
          ? " 多卡门户会按需加载/释放模型，切换模式无需刷新页面。"
          : " 切换到标准级联会释放 CosyVoice 服务并重新加载页面（约 10–30 秒）。";
    }
    els.e2eNote.textContent = note;
    return;
  }
  if (!streamingMode()) return;
  if (state.mode === "simul") {
    let note =
      "仅支持中文↔英语；选择目标语言后源语言自动确定为另一种（中文→英语 / 英语→中文）；SimulS2ST-Omni 直接生成译文语音，不提供级联的源语言、音色选择。建议使用耳机：外放扬声器时译文可能被麦克风再次拾取。";
    if (state.profile === "simul") {
      note +=
        " 切换到级联或 Seamless 会自动切换服务栈并重新加载页面（约 10–30 秒）。";
    } else if (state.profile === "multi-gpu") {
      note += " 多卡门户会按需加载/释放模型，切换模式无需刷新页面。";
    }
    els.e2eNote.textContent = note;
    return;
  }
  const target = els.targetSelect.value;
  els.e2eNote.textContent =
    target === "jpn"
      ? "源语言自动识别；当前目标为日语，SeamlessStreaming 的日语目标质量不稳定，建议使用级联。"
      : "源语言自动识别；SeamlessStreaming 直接生成译文语音，不提供级联的源语言、音色选择。";
}

function setServerPill(kind, text) {
  els.serverPill.dataset.state = kind;
  els.serverPillText.textContent = text;
}

function setStageStatus(text) {
  els.stageStatus.textContent = text;
}

function showBanner(message, kind = "general") {
  els.bannerText.textContent = message;
  els.banner.hidden = false;
  state.bannerKind = kind;
}

function hideBanner() {
  els.banner.hidden = true;
  state.bannerKind = null;
}

function formatLanguage(lang) {
  if (!lang || !lang.label) return lang ? lang.code : "";
  if (lang.code === "auto" || !lang.native || lang.label.includes(lang.native)) {
    return lang.label;
  }
  return `${lang.label} · ${lang.native}`;
}

function formatMs(ms) {
  if (!Number.isFinite(ms)) return "";
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`;
}

function updateLiveDot() {
  const live = state.phase === "active";
  els.liveDot.classList.toggle("is-live", live);
  els.liveDot.classList.toggle("is-hot", live && state.vadActive);
}

function updateMicState() {
  let text = "未开启";
  if (state.phase === "starting") {
    text =
      state.queuePosition != null
        ? "排队中"
        : state.loading
          ? "加载中"
          : state.micStream
            ? "正在采集"
            : "等待授权";
  } else if (state.phase === "active") {
    text = state.vadActive ? "检测到语音" : "正在采集";
  } else if (state.phase === "stopping") {
    text = "已停止";
  }
  els.micState.textContent = text;
}

function updatePlaybackUi() {
  const hasQueue = !!(state.currentAudio || state.audioQueue.length);
  const hasPreview = !!state.currentPreview;
  const hasStream = !!(
    state.streamPlayer && state.streamPlayer.schedule.length
  );
  const count = state.audioQueue.length + (state.currentAudio ? 1 : 0);
  els.stopPlaybackBtn.disabled = !(hasQueue || hasPreview || hasStream);
  els.playbackPill.hidden = count === 0 && !hasPreview && !hasStream;
  if (state.currentAudio) {
    els.playbackText.textContent = state.audioQueue.length
      ? `播放译文 · 队列 ${state.audioQueue.length}`
      : "正在播放译文";
  } else if (state.audioQueue.length) {
    els.playbackText.textContent = `准备播放 · ${state.audioQueue.length} 段`;
  } else if (hasStream) {
    els.playbackText.textContent = "正在播放译文";
  } else if (hasPreview) {
    els.playbackText.textContent = "试听中";
  } else {
    els.playbackText.textContent = "播放中";
  }
}

function updateSinkNote() {
  if (!state.supportsSinkId) {
    els.sinkNote.textContent = "当前浏览器只能使用系统默认输出（建议 Chrome / Edge）";
  } else if (!state.hasDeviceLabels) {
    els.sinkNote.textContent = "先点“刷新设备”允许麦克风权限，再选择耳机";
  } else if (els.outputSelect.value === "default") {
    els.sinkNote.textContent = "当前为系统默认输出；建议改为耳机";
  } else {
    els.sinkNote.textContent = "译文将从所选耳机输出";
  }
}

function refreshUi() {
  const phase = state.phase;
  const switching = !!(state.switching && state.switching.active);
  const ready = modeReady() && !state.bootFailed && !switching;
  const noConfig = !state.populated;
  const locked = phase !== "idle" || noConfig || switching;
  const streaming = streamingMode();

  // Header pill
  if (phase === "active") {
    setServerPill("active", "同传中");
  } else if (phase === "starting" || phase === "stopping") {
    setServerPill(
      "busy",
      phase === "starting"
        ? state.queuePosition != null
          ? "排队中"
          : state.loading
            ? "加载中"
            : "启动中"
        : "收尾中"
    );
  } else if (state.bootFailed) {
    setServerPill("error", "连接中断");
  } else if (switching) {
    setServerPill("busy", "切换中");
  } else if (ready) {
    setServerPill("ready", "就绪");
  } else if (state.config) {
    setServerPill("busy", "模型加载中");
  } else {
    setServerPill("busy", "加载中");
  }

  // Primary action button
  els.startBtn.classList.toggle("is-stop", phase === "active");
  els.startBtn.classList.toggle("is-busy", phase === "starting" || phase === "stopping");
  if (phase === "idle") {
    els.startBtn.disabled = !ready;
    els.startBtnText.textContent = switching ? "正在切换…" : "开始同传";
    els.startIcon.innerHTML = MIC_ICON;
  } else if (phase === "active") {
    els.startBtn.disabled = false;
    els.startBtnText.textContent = "停止同传";
    els.startIcon.innerHTML = STOP_ICON;
  } else if (phase === "starting") {
    if (state.queuePosition != null) {
      els.startBtn.disabled = false;
      els.startBtnText.textContent = "取消排队";
      els.startIcon.innerHTML = STOP_ICON;
    } else if (state.loading) {
      els.startBtn.disabled = false;
      els.startBtnText.textContent = "取消启动";
      els.startIcon.innerHTML = STOP_ICON;
    } else {
      els.startBtn.disabled = true;
      els.startBtnText.textContent = "正在启动…";
      els.startIcon.innerHTML = MIC_ICON;
    }
  } else {
    els.startBtn.disabled = true;
    els.startBtnText.textContent = "正在收尾…";
    els.startIcon.innerHTML = MIC_ICON;
  }

  // Settings
  els.sourceSelect.disabled = locked;
  els.targetSelect.disabled = locked;
  els.micSelect.disabled = locked;
  els.outputSelect.disabled = locked || !state.supportsSinkId;
  els.refreshDevicesBtn.disabled = locked;
  els.clearBtn.disabled = locked;
  els.modeSelect.disabled = locked;
  els.ttsToggle.disabled = locked || state.mode === "cascade-stream";
  els.voiceSelect.disabled = locked || !els.ttsToggle.checked;
  if (els.cloneVoiceToggle) {
    els.cloneVoiceToggle.disabled = locked || state.mode !== "cosyvoice";
  }
  els.previewBtn.disabled =
    locked ||
    streaming ||
    state.mode === "cosyvoice" ||
    state.mode === "cascade-stream" ||
    !els.ttsToggle.checked ||
    state.previewBusy ||
    !ready;
  els.previewBtn.textContent = state.previewBusy ? "合成中…" : "试听";

  // Mode chip
  const targetLabel =
    streaming || state.mode === "cosyvoice" || state.mode === "cascade-stream"
      ? targetShortLabel()
      : "";
  const streamingLabel = state.mode === "simul" ? "SimulS2ST" : "端到端";
  const prefix = streaming
    ? `${streamingLabel} → ${targetLabel} · `
    : state.mode === "cosyvoice"
      ? `方言/克隆 → ${targetLabel} · `
      : state.mode === "cascade-stream"
        ? `流式级联 → ${targetLabel} · `
        : "";
  if (phase === "active") {
    els.modeChip.textContent = `${prefix}同传中`;
  } else if (phase === "starting") {
    els.modeChip.textContent = `${prefix}${
      state.queuePosition != null
        ? "排队中"
        : state.loading
          ? "加载中"
          : "启动中"
    }`;
  } else if (phase === "stopping") {
    els.modeChip.textContent = `${prefix}收尾中`;
  } else if (switching) {
    els.modeChip.textContent = `${prefix}切换服务栈…`;
  } else if (ready) {
    els.modeChip.textContent = `${prefix}等待开始`;
  } else if (state.bootFailed) {
    els.modeChip.textContent = "未连接";
  } else {
    els.modeChip.textContent = `${prefix}加载中`;
  }

  // Idle stage message (active/stopping stages are driven by server events)
  if (phase === "idle") {
    if (switching) {
      setStageStatus(
        state.switching.target === "simul"
          ? "正在切换到 SimulS2ST-Omni 服务栈…"
          : state.switching.target === "cosyvoice"
            ? "正在切换到 CosyVoice3 方言/克隆服务栈…"
            : state.switching.target === "cascade-stream"
              ? "正在切换到流式级联服务栈…"
              : "正在切换到级联 / Seamless 服务栈…"
      );
    } else if (state.bootFailed) {
      setStageStatus("无法连接本地服务，正在重试…");
    } else if (!state.config) {
      setStageStatus("正在连接本地服务…");
    } else if (state.mode === "simul" && !state.simulAvailable) {
      setStageStatus("SimulS2ST-Omni 服务未启动");
    } else if (state.mode === "e2e" && !state.e2eAvailable) {
      setStageStatus("端到端服务未启动");
    } else if (
      state.mode === "cosyvoice" &&
      ttsEnabledForMode() &&
      !state.cosyvoiceAvailable
    ) {
      setStageStatus("CosyVoice3 方言/克隆服务未启动");
    } else if (state.mode === "cascade-stream" && !state.streamAvailable) {
      setStageStatus("流式级联服务未启动");
    } else if (state.mode === "cascade-stream") {
      setStageStatus("准备就绪（流式同传）");
    } else if (streaming) {
      setStageStatus(
        state.mode === "simul"
          ? "准备就绪（SimulS2ST-Omni）"
          : "准备就绪（端到端）"
      );
    } else if (!state.config.engine.ready) {
      setStageStatus("正在加载本地模型…");
    } else if (!state.config.mt.ready) {
      setStageStatus("翻译模型加载中…");
    } else {
      setStageStatus("准备就绪");
    }
  } else if (phase === "stopping") {
    setStageStatus("正在处理剩余语音…");
  }

  updateLiveDot();
  updateMicState();
  updateSinkNote();
  updateE2eNote();

  // Service notes
  els.mtNote.classList.remove("is-ready", "is-error");
  if (switching) {
    els.mtNote.textContent = "正在切换服务栈，释放旧模型并加载新模型…";
  } else if (state.bootFailed) {
    els.mtNote.textContent = "无法连接本地服务，正在重试…";
    els.mtNote.classList.add("is-error");
  } else if (state.mode === "simul" && ready) {
    els.mtNote.textContent = "SimulS2ST-Omni 服务已就绪";
    els.mtNote.classList.add("is-ready");
  } else if (state.mode === "simul" && state.config) {
    els.mtNote.textContent = state.simulAvailable
      ? "SimulS2ST-Omni 模型加载中…"
      : "SimulS2ST-Omni 服务未启动，请先启动 8766 服务";
    els.mtNote.classList.add("is-error");
  } else if (state.mode === "e2e" && ready) {
    els.mtNote.textContent = "端到端服务已就绪";
    els.mtNote.classList.add("is-ready");
  } else if (state.mode === "e2e" && state.config) {
    els.mtNote.textContent = state.e2eAvailable
      ? "端到端模型加载中…"
      : "端到端服务未启动，请先启动 8000 服务";
    els.mtNote.classList.add("is-error");
  } else if (state.mode === "cascade-stream" && ready) {
    els.mtNote.textContent = "流式级联服务已就绪（Confucius4-R2T2）";
    els.mtNote.classList.add("is-ready");
  } else if (state.mode === "cascade-stream" && state.config) {
    els.mtNote.textContent = state.streamAvailable
      ? "流式级联服务加载中…"
      : "流式级联服务未启动；切换模式会自动启动该服务栈";
    els.mtNote.classList.add("is-error");
  } else if (state.mode === "cosyvoice" && ready) {
    els.mtNote.textContent = ttsEnabledForMode()
      ? "CosyVoice3 方言/克隆服务已就绪"
      : state.cosyvoiceAvailable
        ? "CosyVoice3 字幕模式已就绪"
        : "CosyVoice3 字幕模式已就绪（TTS 未启动）";
    els.mtNote.classList.add("is-ready");
  } else if (state.mode === "cosyvoice" && state.config) {
    els.mtNote.textContent = state.cosyvoiceAvailable
      ? "CosyVoice3 服务加载中…"
      : "CosyVoice3 服务未启动；切换模式会自动启动该服务栈";
    els.mtNote.classList.add("is-error");
  } else if (ready) {
    els.mtNote.textContent = "翻译服务已就绪";
    els.mtNote.classList.add("is-ready");
  } else if (state.config) {
    els.mtNote.textContent = "翻译模型加载中…";
  } else {
    els.mtNote.textContent = "正在连接本地服务…";
  }

  updatePlaybackUi();
}

/* ------------------------------------------------------------------ */
/* Config, language and device setup                                   */
/* ------------------------------------------------------------------ */

function fillSelect(select, items) {
  select.replaceChildren();
  for (const item of items) {
    const option = document.createElement("option");
    option.value = item.value;
    option.textContent = item.label;
    select.append(option);
  }
}

function setSelectValue(select, value) {
  if ([...select.options].some((option) => option.value === value)) {
    select.value = value;
  }
}

function syncVoiceToTarget() {
  const target = state.targetMap.get(els.targetSelect.value);
  if (target && target.default_voice && state.voiceIds.has(target.default_voice)) {
    els.voiceSelect.value = target.default_voice;
  }
}

function fillTargetsForMode(mode) {
  let languages;
  if (mode === "e2e") {
    languages = state.e2eTargets;
  } else if (mode === "simul") {
    languages = state.simulTargets;
  } else if (mode === "cosyvoice") {
    languages = state.cosyvoiceTargets;
  } else {
    languages = state.config.target_languages;
  }
  state.targetMap = new Map(languages.map((lang) => [lang.code, lang]));
  fillSelect(
    els.targetSelect,
    languages.map((lang) => ({
      value: lang.code,
      label: formatLanguage(lang),
    }))
  );
}

function applyModeUi() {
  const streaming = streamingMode();
  const cosyvoice = state.mode === "cosyvoice";
  const cascadeStream = state.mode === "cascade-stream";
  els.shell.classList.toggle("is-e2e", streaming);
  els.shell.classList.toggle("is-cosyvoice", cosyvoice);
  els.shell.classList.toggle("is-cascade-stream", cascadeStream);
  els.e2eNote.hidden = !(streaming || cosyvoice || cascadeStream);
  els.modeSelect.value = state.mode;
  updateModeSummary();
  if (state.mode === "e2e") {
    els.brandSubtitle.textContent = "离线端到端语音翻译 · SeamlessStreaming";
    els.emptyTitle.textContent = "准备就绪（端到端）";
    els.emptyLead.innerHTML =
      "点击右侧「开始同传」，对着麦克风说话。<br />SeamlessStreaming 会自动识别源语言，并直接生成译文语音。";
    els.emptySub.textContent =
      "支持 36 种目标语音语言；中文方言仅明确支持粤语源语";
    els.footerModels.textContent =
      "SeamlessStreaming 2.5B · UnitY2 · 单调解码器 · vocoder_v2";
  } else if (state.mode === "cascade-stream") {
    els.brandSubtitle.textContent = "离线流式级联 · Confucius4-R2T2";
    els.emptyTitle.textContent = "准备就绪（流式同传）";
    els.emptyLead.innerHTML =
      "点击右侧「开始同传」，对着麦克风说话。<br />说话过程中就会按标点/稳定前缀增量翻译并播放，首音可在说完前出现。";
    els.emptySub.textContent =
      "主要优化中英文；停止时提交剩余文本；建议使用耳机，避免 TTS 被再次拾取";
    els.footerModels.textContent =
      "Confucius4-R2T2 · Hy-MT2 · Qwen3-TTS 0.6B";
  } else if (state.mode === "cosyvoice") {
    els.brandSubtitle.textContent = "离线级联 · 方言输出 / 源音色克隆";
    els.emptyTitle.textContent = "准备就绪（方言 / 音色克隆）";
    els.emptyLead.innerHTML =
      "点击右侧「开始同传」，对着麦克风说话。<br />CosyVoice3 可输出 17 种中文方言，并可用第一段源语音克隆说话人音色。";
    els.emptySub.textContent =
      "支持 9 种标准语言（无葡语）+ 17 种中文方言；首音约 1–1.5 秒；克隆参考来自第一段源语音";
    els.footerModels.textContent =
      "Qwen3-ASR · Hy-MT2 · CosyVoice3 0.5B";
  } else if (state.mode === "simul") {
    els.brandSubtitle.textContent = "离线端到端语音翻译 · SimulS2ST-Omni";
    els.emptyTitle.textContent = "准备就绪（SimulS2ST-Omni）";
    els.emptyLead.innerHTML =
      "点击右侧「开始同传」，对着麦克风说话。<br />SimulS2ST-Omni 仅支持中文↔英语，选择目标语言后自动按对应方向翻译。";
    els.emptySub.textContent =
      "仅支持中文↔英语；不保留级联的源语言、音色与字幕开关";
    els.footerModels.textContent =
      "Qwen2.5-Omni-3B · OmniTalker · VoiceBox/Vocos";
  } else {
    els.brandSubtitle.textContent = "离线语音识别 · 翻译 · 合成";
    els.emptyTitle.textContent = "准备就绪";
    els.emptyLead.innerHTML =
      "点击右侧「开始同传」，对着耳机麦克风说话。<br />一句话停顿片刻后，译文会从所选耳机输出。";
    els.emptySub.textContent =
      "支持 22 种中文方言：粤语、四川话、吴语、闽南话、东北话等";
    els.footerModels.textContent =
      "Qwen3-ASR 0.6B · Hy-MT2 1.8B · Qwen3-TTS 0.6B";
  }
}

function applySavedSelections() {
  const saved = state.saved || {};
  if (state.sourceMap.has(saved.source_lang)) {
    els.sourceSelect.value = saved.source_lang;
  }
  if (
    saved.speaker &&
    state.voiceIds.has(saved.speaker)
  ) {
    els.voiceSelect.value = saved.speaker;
  } else {
    syncVoiceToTarget();
  }
  els.ttsToggle.checked = saved.tts !== false;
  if (els.cloneVoiceToggle) {
    els.cloneVoiceToggle.checked = saved.clone_voice !== false;
    state.cloneVoice = els.cloneVoiceToggle.checked;
  }
}

function updateModeOptions(config) {
  let supported;
  if (Array.isArray(config.supported_modes)) {
    supported = new Set(config.supported_modes);
  } else if (config.modes && typeof config.modes === "object") {
    supported = new Set(
      Object.entries(config.modes)
        .filter(([, info]) => info?.supported !== false)
        .map(([code]) => code)
    );
  } else {
    supported = new Set(["cascade", "e2e", "simul", "cosyvoice", "cascade-stream"]);
  }
  for (const option of els.modeSelect.options) {
    option.disabled = !supported.has(option.value);
  }
}

function modeAvailableInConfig(config, mode) {
  const entry = config.modes?.[mode];
  if (entry && typeof entry.available === "boolean") return entry.available;
  if (mode === "e2e") return !!config.e2e?.available;
  if (mode === "simul") return !!config.simul?.available;
  return !!(config.engine?.ready && config.mt?.ready);
}

function applyRuntimeConfig(config) {
  state.config = config;
  state.profile = config.profile || state.profile;
  state.e2eAvailable = !!(
    config.e2e?.available &&
    state.e2eTargets.length
  );
  state.simulAvailable = !!(
    config.simul?.available &&
    state.simulTargets.length
  );
  state.cosyvoiceAvailable = !!(
    config.cosyvoice?.available &&
    state.cosyvoiceTargets.length
  );
  state.streamAvailable = !!config.modes?.["cascade-stream"]?.available;
  updateModeOptions(config);
  updateGpuPanelVisibility();
  refreshUi();
}

function populateConfig(config) {
  state.profile = config.profile || "cascade";
  state.sourceMap = new Map(config.source_languages.map((l) => [l.code, l]));
  state.voiceIds = new Set(config.voices.map((v) => v.id));
  state.e2eTargets = config.e2e?.target_languages || [];
  state.e2eTargetMap = new Map(
    state.e2eTargets.map((lang) => [lang.code, lang])
  );
  state.e2eAvailable = !!(
    config.e2e?.available &&
    state.e2eTargets.length
  );
  state.simulTargets = config.simul?.target_languages || [];
  state.simulTargetMap = new Map(
    state.simulTargets.map((lang) => [lang.code, lang])
  );
  state.simulAvailable = !!(
    config.simul?.available &&
    state.simulTargets.length
  );
  state.cosyvoiceTargets = config.cosyvoice?.target_languages || [];
  state.cosyvoiceTargetMap = new Map(
    state.cosyvoiceTargets.map((lang) => [lang.code, lang])
  );
  state.cosyvoiceAvailable = !!(
    config.cosyvoice?.available &&
    state.cosyvoiceTargets.length
  );
  state.streamAvailable = !!config.modes?.["cascade-stream"]?.available;
  const saved = state.saved || {};
  const cascadeMap = new Map(
    config.target_languages.map((lang) => [lang.code, lang])
  );
  let cascadeTarget = saved.cascade_target_lang;
  if (!cascadeMap.has(cascadeTarget)) {
    cascadeTarget =
      saved.mode !== "e2e" &&
      saved.mode !== "simul" &&
      cascadeMap.has(saved.target_lang)
        ? saved.target_lang
        : cascadeMap.has("en")
          ? "en"
          : config.target_languages[0].code;
  }
  state.cascadeTarget = cascadeTarget;
  let e2eTarget = saved.e2e_target_lang;
  if (!state.e2eTargetMap.has(e2eTarget)) {
    if (saved.mode === "e2e" && state.e2eTargetMap.has(saved.target_lang)) {
      e2eTarget = saved.target_lang;
    } else {
      const mapped = state.e2eTargets.find(
        (lang) => lang.cascade_code === cascadeTarget
      );
      e2eTarget =
        mapped?.code ||
        (state.e2eTargetMap.has("eng")
          ? "eng"
          : state.e2eTargets[0]?.code || "eng");
    }
  }
  state.e2eTarget = e2eTarget;
  let simulTarget = saved.simul_target_lang;
  if (!state.simulTargetMap.has(simulTarget)) {
    if (saved.mode === "simul" && state.simulTargetMap.has(saved.target_lang)) {
      simulTarget = saved.target_lang;
    } else {
      const mapped = state.simulTargets.find(
        (lang) => lang.cascade_code === cascadeTarget
      );
      simulTarget =
        mapped?.code ||
        (state.simulTargetMap.has("eng")
          ? "eng"
          : state.simulTargets[0]?.code || "eng");
    }
  }
  state.simulTarget = simulTarget;
  let cosyvoiceTarget = saved.cosyvoice_target_lang;
  if (!state.cosyvoiceTargetMap.has(cosyvoiceTarget)) {
    if (saved.mode === "cosyvoice" && state.cosyvoiceTargetMap.has(saved.target_lang)) {
      cosyvoiceTarget = saved.target_lang;
    } else {
      cosyvoiceTarget = state.cosyvoiceTargetMap.has("zh")
        ? "zh"
        : state.cosyvoiceTargets[0]?.code || "zh";
    }
  }
  state.cosyvoiceTarget = cosyvoiceTarget;
  const cascadeReady = !!(config.engine?.ready && config.mt?.ready);
  if (state.profile === "simul") {
    state.mode = "simul";
  } else if (state.profile === "cosyvoice") {
    state.mode = "cosyvoice";
  } else if (state.profile === "cascade-stream") {
    state.mode = "cascade-stream";
  } else if (saved.mode === "e2e" && state.e2eAvailable) {
    state.mode = "e2e";
  } else if (saved.mode === "cascade" && cascadeReady) {
    state.mode = "cascade";
  } else if (saved.mode === "cosyvoice") {
    state.mode = "cosyvoice";
  } else if (saved.mode === "cascade-stream") {
    state.mode = "cascade-stream";
  } else if (saved.mode === "e2e") {
    // Seamless may still be starting after a profile switch; wait for it.
    state.mode = "e2e";
  } else if (saved.mode === "cascade") {
    state.mode = "cascade";
  } else if (cascadeReady) {
    state.mode = "cascade";
  } else if (state.e2eAvailable) {
    state.mode = "e2e";
  } else {
    state.mode = "cascade";
  }

  fillSelect(
    els.sourceSelect,
    config.source_languages.map((lang) => ({
      value: lang.code,
      label: formatLanguage(lang),
    }))
  );
  fillSelect(
    els.voiceSelect,
    config.voices.map((voice) => ({ value: voice.id, label: voice.label }))
  );
  fillTargetsForMode(state.mode);

  els.sourceSelect.value = state.sourceMap.has("auto")
    ? "auto"
    : config.source_languages[0].code;
  setSelectValue(
    els.targetSelect,
    state.mode === "e2e"
      ? state.e2eTarget
      : state.mode === "simul"
        ? state.simulTarget
        : state.mode === "cosyvoice"
          ? state.cosyvoiceTarget
          : state.cascadeTarget
  );
  updateModeOptions(config);
  applyModeUi();
  syncVoiceToTarget();
  els.ttsToggle.checked = true;
  updateGpuPanelVisibility();
}

function applyModeSelection(mode) {
  state.mode = mode;
  if (mode === "e2e") {
    if (!state.e2eTargetMap.has(state.e2eTarget)) {
      const mapped = state.e2eTargets.find(
        (lang) => lang.cascade_code === state.cascadeTarget
      );
      state.e2eTarget = mapped?.code || "eng";
    }
    fillTargetsForMode("e2e");
    setSelectValue(els.targetSelect, state.e2eTarget);
  } else if (mode === "simul") {
    if (!state.simulTargetMap.has(state.simulTarget)) {
      const mapped = state.simulTargets.find(
        (lang) => lang.cascade_code === state.cascadeTarget
      );
      state.simulTarget = mapped?.code || "eng";
    }
    fillTargetsForMode("simul");
    setSelectValue(els.targetSelect, state.simulTarget);
  } else if (mode === "cosyvoice") {
    if (!state.cosyvoiceTargetMap.has(state.cosyvoiceTarget)) {
      state.cosyvoiceTarget = state.cosyvoiceTargetMap.has("zh")
        ? "zh"
        : state.cosyvoiceTargets[0]?.code || "zh";
    }
    fillTargetsForMode("cosyvoice");
    setSelectValue(els.targetSelect, state.cosyvoiceTarget);
  } else {
    fillTargetsForMode("cascade");
    setSelectValue(els.targetSelect, state.cascadeTarget);
    if (mode === "cascade-stream") {
      els.ttsToggle.checked = true;
    }
  }
  els.modeSelect.value = state.mode;
  applyModeUi();
  if (state.mode === "cascade" || state.mode === "cascade-stream") {
    syncVoiceToTarget();
  }
  saveSettings();
}

function restoreMode(previousMode) {
  if (!previousMode) return;
  applyModeSelection(previousMode);
  refreshUi();
}

async function activateMode(mode, previousMode) {
  state.switching = { active: true, target: mode };
  refreshUi();
  hideBanner();
  let data = null;
  try {
    const response = await fetch("/api/mode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode }),
    });
    if (response.ok) {
      data = await response.json();
    } else {
      let detail = `HTTP ${response.status}`;
      try {
        const payload = await response.json();
        if (payload && payload.detail) detail = payload.detail;
      } catch {
        /* ignore */
      }
      state.switching = { active: false, target: null };
      restoreMode(previousMode);
      showBanner(`切换模式失败：${detail}`, "mode");
      return;
    }
  } catch (err) {
    // The gateway may stop before sending a response during a profile switch.
    console.warn("mode switch request interrupted", err);
  }

  if (data && data.switched === false) {
    state.switching = { active: false, target: null };
    try {
      applyRuntimeConfig(await fetchConfig());
    } catch (err) {
      console.warn("config refresh after mode switch failed", err);
    }
    refreshUi();
    return;
  }

  const targetProfile =
    (data && data.target_profile) ||
    (mode === "simul"
      ? "simul"
      : mode === "cosyvoice"
        ? "cosyvoice"
        : mode === "cascade-stream"
          ? "cascade-stream"
          : "cascade");
  for (let attempt = 0; attempt < 120; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    try {
      const config = await fetchConfig();
      if (
        config.profile === targetProfile &&
        modeAvailableInConfig(config, mode)
      ) {
        window.location.reload();
        return;
      }
    } catch (err) {
      // The old gateway is stopping / the new one is still starting.
    }
  }
  state.switching = { active: false, target: null };
  restoreMode(previousMode);
  showBanner("切换服务栈超时；请检查服务状态后刷新页面。", "mode");
}

async function switchMode(mode) {
  if (mode === state.mode) return;
  if (state.phase !== "idle" || state.switching?.active) {
    els.modeSelect.value = state.mode;
    return;
  }
  const previousMode = state.mode;
  if (state.mode === "e2e") {
    state.e2eTarget = els.targetSelect.value;
  } else if (state.mode === "simul") {
    state.simulTarget = els.targetSelect.value;
  } else if (state.mode === "cosyvoice") {
    state.cosyvoiceTarget = els.targetSelect.value;
    state.cloneVoice = els.cloneVoiceToggle?.checked ?? state.cloneVoice;
  } else {
    state.cascadeTarget = els.targetSelect.value;
  }
  applyModeSelection(mode);
  await activateMode(mode, previousMode);
}

function populateDeviceSelect(select, devices, preferred, fallbackPrefix) {
  const previous = preferred || select.value;
  const options = [];
  const seen = new Set();

  for (const device of devices) {
    if (!device.deviceId || seen.has(device.deviceId)) continue;
    seen.add(device.deviceId);
    const isDefault = device.deviceId === "default";
    options.push({
      id: device.deviceId,
      label:
        device.label ||
        (isDefault ? "系统默认" : `${fallbackPrefix} ${options.length + 1}`),
    });
  }
  if (!seen.has("default")) {
    options.unshift({ id: "default", label: "系统默认" });
  }

  select.replaceChildren();
  for (const option of options) {
    const el = document.createElement("option");
    el.value = option.id;
    el.textContent = option.label;
    select.append(el);
  }
  const values = options.map((option) => option.id);
  let target = previous;
  if (!values.includes(target)) {
    target = values.includes("default") ? "default" : values[0];
  }
  select.value = target;
}

async function refreshDevices(preferredMic = null, preferredOut = null) {
  if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) {
    populateDeviceSelect(els.micSelect, [], preferredMic, "麦克风");
    populateDeviceSelect(els.outputSelect, [], preferredOut, "输出设备");
    state.hasDeviceLabels = false;
    return;
  }
  let devices = [];
  try {
    const enumerated = await Promise.race([
      navigator.mediaDevices.enumerateDevices(),
      new Promise((resolve) => setTimeout(() => resolve(null), 1500)),
    ]);
    if (Array.isArray(enumerated)) {
      devices = enumerated;
    }
  } catch (err) {
    console.error(err);
  }
  const inputs = devices.filter((device) => device.kind === "audioinput");
  const outputs = devices.filter((device) => device.kind === "audiooutput");
  state.hasDeviceLabels = devices.some((device) => !!device.label);
  populateDeviceSelect(
    els.micSelect,
    inputs,
    preferredMic ?? els.micSelect.value,
    "麦克风"
  );
  if (state.supportsSinkId) {
    populateDeviceSelect(
      els.outputSelect,
      outputs,
      preferredOut ?? els.outputSelect.value,
      "输出设备"
    );
  } else {
    els.outputSelect.replaceChildren();
    const option = document.createElement("option");
    option.value = "default";
    option.textContent = "系统默认输出";
    els.outputSelect.append(option);
  }
  updateSinkNote();
}

async function fetchConfig() {
  const response = await fetch("/api/config", { cache: "no-store" });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function setupFromConfig(config) {
  state.saved = readSettings();
  populateConfig(config);
  applySavedSelections();
  await refreshDevices(state.saved?.micId || null, state.saved?.sinkId || null);
  state.populated = true;
  refreshUi();
}

async function boot() {
  if (state.bootInFlight) return;
  if (state.switching?.active) return;
  state.bootInFlight = true;
  clearTimeout(state.bootTimer);
  state.bootTimer = null;
  try {
    const config = await fetchConfig();
    const recovered = state.bootFailed;
    state.bootFailed = false;
    state.bootErrorNotified = false;
    if (!state.populated) {
      state.config = config;
      await setupFromConfig(config);
    } else {
      applyRuntimeConfig(config);
    }
    if (recovered && state.bannerKind === "boot") {
      hideBanner();
    }
    refreshUi();
    if (!modeReady() && !state.switching?.active) {
      state.bootTimer = setTimeout(boot, 2000);
    }
  } catch (err) {
    console.error("config fetch failed", err);
    state.bootFailed = true;
    const wasPopulated = state.populated;
    refreshUi();
    if (!wasPopulated && !state.bootErrorNotified) {
      state.bootErrorNotified = true;
      showBanner("无法连接本地服务，正在自动重试。", "boot");
    }
    state.bootTimer = setTimeout(boot, 4000);
  } finally {
    state.bootInFlight = false;
  }
}

/* ------------------------------------------------------------------ */
/* Transcript rendering                                                */
/* ------------------------------------------------------------------ */

function scrollTranscriptToBottom() {
  const wrap = document.getElementById("transcriptWrap");
  if (wrap) {
    wrap.scrollTop = wrap.scrollHeight;
  }
}

function ensureEntry(id) {
  const existing = state.entries.get(id);
  if (existing) return existing;

  for (const other of state.entries.values()) {
    other.el.classList.remove("newest");
  }

  const root = document.createElement("article");
  root.className = "entry newest";
  root.dataset.id = String(id);

  const top = document.createElement("div");
  top.className = "entry-top";

  const langChip = document.createElement("span");
  langChip.className = "lang-chip";
  langChip.hidden = true;

  const sameChip = document.createElement("span");
  sameChip.className = "same-chip";
  sameChip.hidden = true;

  const audioFlag = document.createElement("span");
  audioFlag.className = "audio-flag";
  audioFlag.title = "译文语音";
  audioFlag.hidden = true;
  const bars = document.createElement("span");
  bars.className = "speaking-bars";
  bars.append(document.createElement("i"), document.createElement("i"), document.createElement("i"));
  audioFlag.append(bars, document.createTextNode("译文"));

  const time = document.createElement("span");
  time.className = "entry-time";
  time.textContent = new Date().toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });

  top.append(langChip, sameChip, audioFlag, time);

  const sourceRow = document.createElement("div");
  sourceRow.className = "source-row";
  sourceRow.hidden = true;

  const targetRow = document.createElement("div");
  targetRow.className = "target-row pending";
  targetRow.textContent = "翻译中";

  const metaRow = document.createElement("div");
  metaRow.className = "meta-row";
  metaRow.hidden = true;

  const errorLine = document.createElement("div");
  errorLine.className = "error-line";
  errorLine.hidden = true;

  root.append(top, sourceRow, targetRow, metaRow, errorLine);
  els.transcript.append(root);
  els.transcriptWrap.classList.remove("is-empty");
  els.emptyState.hidden = true;

  const rec = {
    id,
    el: root,
    langChip,
    sameChip,
    audioFlag,
    sourceRow,
    targetRow,
    metaRow,
    errorLine,
    metrics: {},
    targetPending: true,
    hasSource: false,
    hasTranslation: false,
  };
  state.entries.set(id, rec);
  scrollTranscriptToBottom();
  return rec;
}

function updateMeta(rec) {
  const m = rec.metrics;
  const parts = [];
  if (m.speech_ms) parts.push(["语音", formatMs(m.speech_ms)]);
  if (m.asr_ms != null) parts.push(["识别", formatMs(m.asr_ms)]);
  if (m.mt_ms) parts.push(["翻译", formatMs(m.mt_ms)]);
  if (m.ttft_ms) parts.push(["首音", formatMs(m.ttft_ms)]);
  if (m.tts_ms) parts.push(["合成", formatMs(m.tts_ms)]);
  if (m.total_ms) parts.push(["总计", formatMs(m.total_ms)]);
  rec.metaRow.replaceChildren();
  if (!parts.length) {
    rec.metaRow.hidden = true;
    return;
  }
  rec.metaRow.hidden = false;
  for (const [label, value] of parts) {
    const span = document.createElement("span");
    span.textContent = `${label} ${value}`;
    if (label === "总计") span.classList.add("latency");
    rec.metaRow.append(span);
  }
}

function resetTranscript() {
  state.streamCarry.clear();
  state.entries.clear();
  els.transcript.replaceChildren();
  els.transcriptWrap.classList.add("is-empty");
  els.emptyState.hidden = false;
}

function clearTranscript() {
  if (state.phase !== "idle") return;
  stopAllPlayback();
  resetTranscript();
  hideBanner();
  refreshUi();
}

function markSpeaking(id) {
  for (const other of state.entries.values()) {
    other.el.classList.toggle("speaking", other.id === id);
  }
  state.currentSpeakingId = id;
}

function clearSpeaking() {
  for (const entry of state.entries.values()) {
    entry.el.classList.remove("speaking");
  }
  state.currentSpeakingId = null;
}

/* ------------------------------------------------------------------ */
/* Audio playback (TTS output)                                         */
/* ------------------------------------------------------------------ */

function base64ToBytes(base64) {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

function base64ToBlob(base64, mime) {
  return new Blob([base64ToBytes(base64)], { type: mime || "audio/wav" });
}

async function applyOutputDevice(audioEl, resetIfDefault = false) {
  if (!state.supportsSinkId) return;
  const selection = els.outputSelect.value;
  const current =
    typeof audioEl.sinkId === "string" ? audioEl.sinkId : "";
  if (!selection || selection === "default") {
    if (!resetIfDefault) return;
    if (current === "" || current === "default") return;
    try {
      await audioEl.setSinkId("");
    } catch (err) {
      console.error("setSinkId reset failed", err);
      if (!state.sinkWarned) {
        state.sinkWarned = true;
        showBanner(
          "无法切回系统默认输出，请检查耳机设备连接。",
          "sink"
        );
      }
    }
    return;
  }
  if (current === selection) return;
  try {
    await audioEl.setSinkId(selection);
  } catch (err) {
    console.error("setSinkId failed", err);
    if (!state.sinkWarned) {
      state.sinkWarned = true;
      showBanner(
        "无法使用所选耳机输出，已回退到系统默认输出。请检查设备连接或系统权限。",
        "sink"
      );
    }
  }
}

function disposeAudioItem(item) {
  if (!item || !item.audio) return;
  item.audio.onended = null;
  item.audio.onerror = null;
  try {
    item.audio.pause();
    item.audio.removeAttribute("src");
    item.audio.load();
  } catch {
    /* ignore */
  }
  if (item.url) URL.revokeObjectURL(item.url);
}

function finishCurrentAudio(item) {
  if (state.currentAudio !== item) return;
  state.currentAudio = null;
  clearSpeaking();
  disposeAudioItem(item);
  updatePlaybackUi();
  playNextAudio();
}

function failAudioItem(item, message) {
  showBanner(message, "audio");
  if (state.currentAudio === item) {
    finishCurrentAudio(item);
    return;
  }
  const index = state.audioQueue.indexOf(item);
  if (index >= 0) state.audioQueue.splice(index, 1);
  disposeAudioItem(item);
  updatePlaybackUi();
}

async function playNextAudio() {
  if (state.currentAudio || !state.audioQueue.length) {
    updatePlaybackUi();
    return;
  }
  const epoch = state.audioEpoch;
  const item = state.audioQueue.shift();
  state.currentAudio = item;
  markSpeaking(item.id);
  try {
    await applyOutputDevice(item.audio);
    if (epoch !== state.audioEpoch || state.currentAudio !== item) {
      return;
    }
    await item.audio.play();
  } catch (err) {
    console.error("audio playback failed", err);
    if (epoch === state.audioEpoch && state.currentAudio === item) {
      failAudioItem(
        item,
        "浏览器阻止了语音播放，请点击页面后重试；已跳过这一条，继续播放后续译文。"
      );
    }
    return;
  }
  updatePlaybackUi();
}

function enqueueAudio(message) {
  try {
    const blob = base64ToBlob(message.data, message.mime || "audio/wav");
    const url = URL.createObjectURL(blob);
    const audio = new Audio();
    audio.src = url;
    audio.preload = "auto";
    const item = { id: message.id, audio, url };
    audio.onended = () => finishCurrentAudio(item);
    audio.onerror = () => failAudioItem(item, "一段译文语音播放失败。");
    state.audioQueue.push(item);
    const entry = state.entries.get(message.id);
    if (entry) {
      entry.audioFlag.hidden = false;
    }
    updatePlaybackUi();
    playNextAudio();
  } catch (err) {
    console.error("audio decode failed", err);
    showBanner("译文语音数据无法播放。", "audio");
  }
}

async function prepareStreamPlayer() {
  let sp = state.streamPlayer;
  if (!sp) {
    const Context = window.AudioContext || window.webkitAudioContext;
    if (!Context) throw new Error("当前浏览器不支持 AudioContext");
    const ctx = new Context({ latencyHint: "interactive" });
    if (typeof ctx.createMediaStreamDestination !== "function") {
      await ctx.close().catch(() => {});
      throw new Error("当前浏览器不支持流式音频输出");
    }
    const dest = ctx.createMediaStreamDestination();
    const el = document.createElement("audio");
    el.srcObject = dest.stream;
    el.autoplay = true;
    el.playsInline = true;
    el.setAttribute("aria-hidden", "true");
    el.style.display = "none";
    document.body.append(el);
    sp = { ctx, dest, el, nextTime: 0, schedule: [], timer: null };
    state.streamPlayer = sp;
  }
  if (sp.ctx.state === "suspended") await sp.ctx.resume();
  await applyOutputDevice(sp.el, true);
  if (sp.el.paused) await sp.el.play();
  return sp;
}

function stopStreamPlayback({ mute = false } = {}) {
  if (mute) {
    for (const id of state.streamActiveIds) state.streamMutedIds.add(id);
  }
  const sp = state.streamPlayer;
  if (!sp) {
    updatePlaybackUi();
    return;
  }
  for (const entry of sp.schedule) {
    try {
      entry.source.stop();
    } catch {
      /* already ended */
    }
  }
  sp.schedule = [];
  sp.nextTime = sp.ctx.currentTime;
  if (sp.timer) {
    clearInterval(sp.timer);
    sp.timer = null;
  }
  if (!state.currentAudio) clearSpeaking();
  updatePlaybackUi();
}

async function suspendStreamPlayer() {
  const sp = state.streamPlayer;
  if (!sp) return;
  stopStreamPlayback();
  try {
    if (!sp.el.paused) sp.el.pause();
    if (sp.ctx.state === "running") await sp.ctx.suspend();
  } catch (err) {
    console.warn("suspend stream player failed", err);
  }
}

function updateStreamPlayback() {
  const sp = state.streamPlayer;
  if (!sp) return;
  const now = sp.ctx.currentTime;
  if (sp.schedule.length) {
    sp.schedule = sp.schedule.filter((entry) => entry.end > now - 0.15);
  }
  let activeId = null;
  for (const entry of sp.schedule) {
    if (entry.start <= now && now < entry.end) {
      activeId = entry.id;
      break;
    }
  }
  if (!state.currentAudio) {
    if (activeId !== null) markSpeaking(activeId);
    else clearSpeaking();
  }
  if (!sp.schedule.length && sp.timer) {
    clearInterval(sp.timer);
    sp.timer = null;
    if (!state.currentAudio) clearSpeaking();
  }
  updatePlaybackUi();
}

function scheduleStreamChunk(message) {
  const sp = state.streamPlayer;
  if (!message.data || state.streamMutedIds.has(message.id)) return;
  if (!sp) {
    showBanner("实时音频输出未初始化，请刷新页面后重新开始同传。", "audio");
    return;
  }
  let bytes;
  try {
    bytes = base64ToBytes(message.data);
  } catch (err) {
    console.error("PCM decode failed", err);
    return;
  }
  // HTTP chunks can split a 16-bit sample across messages; carry one byte per
  // entry so no samples are dropped.
  const carry = state.streamCarry.get(message.id);
  if (carry && carry.length) {
    const merged = new Uint8Array(carry.length + bytes.length);
    merged.set(carry, 0);
    merged.set(bytes, carry.length);
    bytes = merged;
    state.streamCarry.delete(message.id);
  }
  if (bytes.byteLength % 2) {
    state.streamCarry.set(message.id, bytes.slice(-1));
    bytes = bytes.slice(0, -1);
  }
  const sampleCount = bytes.byteLength / 2;
  if (!sampleCount) return;
  const samples = new Float32Array(sampleCount);
  for (let i = 0; i < sampleCount; i += 1) {
    const lo = bytes[i * 2];
    const hi = bytes[i * 2 + 1];
    let value = lo | (hi << 8);
    if (value & 0x8000) value -= 0x10000;
    samples[i] = value / 32768;
  }
  const sampleRate = Number(message.sample_rate) || 24000;
  let buffer;
  try {
    buffer = sp.ctx.createBuffer(1, sampleCount, sampleRate);
    buffer.copyToChannel(samples, 0);
  } catch (err) {
    console.error("PCM buffer creation failed", err);
    return;
  }
  if (sp.ctx.state === "suspended") {
    sp.ctx.resume().catch((err) => console.warn("resume audio context failed", err));
  }
  // A previous non-streaming session may have paused the hidden <audio>; make
  // sure the MediaStreamDestination element is playing again.
  if (sp.el.paused) {
    sp.el.play().catch((err) => {
      console.warn("resume stream audio element failed", err);
      showBanner("浏览器阻止了语音播放，请点击页面后重试。", "audio");
    });
  }
  const now = sp.ctx.currentTime;
  const start = Math.max(sp.nextTime, now + 0.03);
  const source = sp.ctx.createBufferSource();
  source.buffer = buffer;
  source.connect(sp.dest);
  source.start(start);
  sp.nextTime = start + buffer.duration;
  sp.schedule.push({
    id: message.id,
    start,
    end: sp.nextTime,
    source,
  });
  const entry = state.entries.get(message.id);
  if (entry) entry.audioFlag.hidden = false;
  if (!sp.timer) {
    sp.timer = setInterval(updateStreamPlayback, 100);
  }
  updateStreamPlayback();
}

function stopAudioQueue() {
  state.audioEpoch += 1;
  state.streamCarry.clear();
  if (state.currentAudio) {
    disposeAudioItem(state.currentAudio);
    state.currentAudio = null;
  }
  for (const item of state.audioQueue) {
    disposeAudioItem(item);
  }
  state.audioQueue.length = 0;
  clearSpeaking();
  updatePlaybackUi();
}

function stopPreview() {
  state.previewToken += 1;
  state.previewBusy = false;
  if (state.currentPreview) {
    state.currentPreview.onended = null;
    state.currentPreview.onerror = null;
    try {
      state.currentPreview.pause();
      state.currentPreview.removeAttribute("src");
      state.currentPreview.load();
    } catch {
      /* ignore */
    }
    state.currentPreview = null;
  }
  if (state.previewUrl) {
    URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = null;
  }
  updatePlaybackUi();
}

function stopAllPlayback() {
  stopAudioQueue();
  stopStreamPlayback({ mute: true });
  stopPreview();
  refreshUi();
}

async function playPreview() {
  if (
    state.phase !== "idle" ||
    streamingMode() ||
    !ttsEnabledForMode() ||
    state.previewBusy
  )
    return;
  hideBanner();
  stopAllPlayback();
  const token = ++state.previewToken;
  state.previewBusy = true;
  refreshUi();
  try {
    const lang = els.targetSelect.value;
    const speaker = els.voiceSelect.value;
    const url = new URL("/api/preview", window.location.origin);
    url.searchParams.set("lang", lang);
    url.searchParams.set("speaker", speaker);
    url.searchParams.set("mode", state.mode);
    url.searchParams.set("t", String(Date.now()));
    const response = await fetch(url, { cache: "no-store" });
    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try {
        const data = await response.json();
        if (data && data.detail) detail = data.detail;
      } catch {
        /* ignore */
      }
      throw new Error(detail);
    }
    const blob = await response.blob();
    if (token !== state.previewToken || state.phase !== "idle") return;
    const objectUrl = URL.createObjectURL(blob);
    const audio = new Audio(objectUrl);
    state.currentPreview = audio;
    state.previewUrl = objectUrl;
    state.previewBusy = false;
    audio.onended = () => {
      if (state.currentPreview === audio) stopPreview();
      refreshUi();
    };
    audio.onerror = () => {
      showBanner("试听语音播放失败。", "preview");
      if (state.currentPreview === audio) stopPreview();
      refreshUi();
    };
    await applyOutputDevice(audio);
    if (token !== state.previewToken) return;
    refreshUi();
    await audio.play();
  } catch (err) {
    if (token === state.previewToken) {
      stopPreview();
      showBanner(`试听失败：${err.message || err}`, "preview");
      refreshUi();
    }
  }
}

/* ------------------------------------------------------------------ */
/* Microphone capture                                                  */
/* ------------------------------------------------------------------ */

function mediaErrorMessage(err) {
  if (!err) return "未知错误";
  if (err.name === "NotAllowedError" || err.name === "SecurityError") {
    return "麦克风权限被拒绝，请在浏览器地址栏允许麦克风后重试。";
  }
  if (err.name === "NotFoundError") {
    return "没有找到可用的麦克风。";
  }
  if (err.name === "NotReadableError") {
    return "麦克风正被其他程序占用，请关闭占用它的程序后重试。";
  }
  if (err.name === "OverconstrainedError") {
    return "所选麦克风不可用，请点击“刷新设备”重新选择。";
  }
  return err.message || String(err);
}

async function acquireMic() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    throw new Error("当前页面无法访问麦克风。请使用 http://127.0.0.1:8765 在 Chrome / Edge 中打开。");
  }
  const selected = els.micSelect.value;
  const audioConstraints = {
    channelCount: { ideal: 1 },
    sampleRate: { ideal: 16000 },
    // SimulS2ST plays translated speech while the mic is open.  Browser echo
    // cancellation is important here: a speaker-to-mic loop can be re-ingested
    // as a new utterance and recursively grow the transcript.
    echoCancellation: state.mode === "simul",
    // The official SeamlessStreaming demo enables browser noise suppression;
    // the streaming model is much more prone to repeating/hallucinating on
    // noisy input than the cascade ASR.  Keep the cascade path unchanged.
    noiseSuppression: streamingMode(),
    autoGainControl: true,
  };
  if (selected && selected !== "default") {
    audioConstraints.deviceId = { exact: selected };
  }
  try {
    return await navigator.mediaDevices.getUserMedia({ audio: audioConstraints });
  } catch (err) {
    if (
      selected &&
      selected !== "default" &&
      (err.name === "OverconstrainedError" || err.name === "NotFoundError")
    ) {
      delete audioConstraints.deviceId;
      const stream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraints });
      showBanner("找不到所选麦克风，已改用系统默认输入。", "mic");
      return stream;
    }
    throw new Error(mediaErrorMessage(err));
  }
}

async function startCapture(stream) {
  const AudioContextClass = window.AudioContext || window.webkitAudioContext;
  if (!AudioContextClass) {
    throw new Error("当前浏览器不支持 Web Audio 采集。");
  }
  let ctx;
  try {
    ctx = new AudioContextClass({ sampleRate: 16000, latencyHint: "interactive" });
  } catch (err) {
    throw new Error("浏览器无法创建 16 kHz 音频上下文，请使用最新版 Chrome / Edge。");
  }
  if (Math.round(ctx.sampleRate) !== 16000) {
    await ctx.close().catch(() => {});
    throw new Error(
      `浏览器没有提供 16 kHz 采集（当前 ${ctx.sampleRate} Hz），请使用最新版 Chrome / Edge。`
    );
  }
  try {
    await ctx.audioWorklet.addModule("/static/capture-worklet.js?v=1");
    const source = ctx.createMediaStreamSource(stream);
    const worklet = new AudioWorkletNode(ctx, "pcm-capture");
    const mute = ctx.createGain();
    mute.gain.value = 0;
    source.connect(worklet);
    worklet.connect(mute);
    mute.connect(ctx.destination);
    worklet.port.onmessage = (event) => {
      const data = event.data;
      if (!data || data.type !== "audio") return;
      updateInputLevel(data.level);
      if (
        (state.phase === "active" || state.phase === "starting") &&
        state.ws &&
        state.ws.readyState === WebSocket.OPEN
      ) {
        state.ws.send(data.buffer);
      }
    };
    await ctx.resume();
    state.audioCtx = ctx;
    state.sourceNode = source;
    state.workletNode = worklet;
    state.muteNode = mute;
  } catch (err) {
    await ctx.close().catch(() => {});
    throw new Error(`启动麦克风采集失败：${err.message || err}`);
  }
}

function stopCapture() {
  if (state.workletNode) {
    state.workletNode.port.onmessage = null;
    try {
      state.workletNode.disconnect();
    } catch {
      /* ignore */
    }
    state.workletNode = null;
  }
  if (state.sourceNode) {
    try {
      state.sourceNode.disconnect();
    } catch {
      /* ignore */
    }
    state.sourceNode = null;
  }
  if (state.muteNode) {
    try {
      state.muteNode.disconnect();
    } catch {
      /* ignore */
    }
    state.muteNode = null;
  }
  if (state.audioCtx) {
    state.audioCtx.close().catch(() => {});
    state.audioCtx = null;
  }
  if (state.micStream) {
    for (const track of state.micStream.getTracks()) {
      track.stop();
    }
    state.micStream = null;
  }
  setInputLevel(0);
}

function setInputLevel(rms) {
  let percent = 0;
  if (Number.isFinite(rms) && rms > 0.0006) {
    const db = 20 * Math.log10(rms);
    percent = Math.max(0, Math.min(1, (db + 55) / 45));
  }
  els.meterFill.style.width = `${Math.round(percent * 100)}%`;
}

function updateInputLevel(rms) {
  if (state.phase !== "active" && state.phase !== "starting") {
    setInputLevel(0);
    return;
  }
  setInputLevel(rms);
}

/* ------------------------------------------------------------------ */
/* WebSocket session                                                   */
/* ------------------------------------------------------------------ */

function websocketUrl() {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}/ws/stream`;
}

function openSession() {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(websocketUrl());
    state.ws = ws;
    let settled = false;
    const timer = setTimeout(() => {
      if (!settled) {
        settled = true;
        reject(new Error("等待本地服务就绪超时。"));
        ws.close();
      }
    }, 30000);

    ws.onopen = () => {
      if (state.ws !== ws) return;
      const target = state.targetMap.get(els.targetSelect.value);
      const cosy = state.mode === "cosyvoice";
      ws.send(
        JSON.stringify({
          type: "start",
          mode: state.mode,
          source_lang: els.sourceSelect.value,
          target_lang: cosy ? target?.mt_code || "zh" : els.targetSelect.value,
          dialect: cosy ? target?.dialect || "" : "",
          clone_voice: cosy
            ? !!(els.cloneVoiceToggle && els.cloneVoiceToggle.checked)
            : false,
          speaker: cosy ? "" : els.voiceSelect.value,
          tts: ttsEnabledForMode(),
          stream_audio:
            state.mode !== "cosyvoice" &&
            state.streamAudioReady &&
            ttsEnabledForMode(),
        })
      );
    };
    ws.onmessage = (event) => {
      if (state.ws !== ws) return;
      let message;
      try {
        message = JSON.parse(event.data);
      } catch {
        return;
      }
      if (!settled) {
        if (message.type === "queued") {
          // The server accepted the start request but another session is
          // active.  Keep this WebSocket open; the server will send ready
          // when it is our turn.
          clearTimeout(timer);
          state.loading = false;
          state.queuePosition = Number(message.position) || 1;
          const ahead = Math.max(0, state.queuePosition - 1);
          setStageStatus(
            ahead === 0
              ? "排队中：即将轮到您，请准备…"
              : `排队中：前面还有 ${ahead} 人…`
          );
          refreshUi();
          return;
        }
        if (message.type === "loading") {
          // The multi-GPU portal accepted the start but the bundle is cold
          // (or waiting for a free GPU).  Keep the socket open and replace
          // the startup timer with an explicit loading state.
          clearTimeout(timer);
          state.queuePosition = null;
          state.loading = true;
          setStageStatus(
            message.message || "正在加载模型，首次约 10–40 秒，请稍候…"
          );
          refreshUi();
          return;
        }
        if (message.type === "cancelled") {
          settled = true;
          clearTimeout(timer);
          state.queuePosition = null;
          state.loading = false;
          reject(new Error(message.message || "已取消排队。"));
          return;
        }
        if (message.type === "ready") {
          settled = true;
          clearTimeout(timer);
          state.queuePosition = null;
          state.loading = false;
          state.ttsMode = message.tts_mode || "python";
          state.pcmStream = message.pcm_stream === true;
          resolve(ws);
          return;
        }
        if (message.type === "error") {
          settled = true;
          clearTimeout(timer);
          state.queuePosition = null;
          state.loading = false;
          reject(new Error(message.message || "本地服务拒绝了连接。"));
          return;
        }
      }
      handleMessage(message);
    };
    ws.onerror = () => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        reject(new Error("无法连接到本地同传服务。"));
      }
    };
    ws.onclose = (event) => {
      state.queuePosition = null;
      state.loading = false;
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        reject(new Error("连接在就绪前关闭。"));
        return;
      }
      handleSocketClose(ws, event);
    };
  });
}

function handleMessage(message) {
  switch (message.type) {
    case "queued":
      state.loading = false;
      state.queuePosition = Number(message.position) || 1;
      setStageStatus(
        state.queuePosition <= 1
          ? "排队中：即将轮到您，请准备…"
          : `排队中：前面还有 ${state.queuePosition - 1} 人…`
      );
      refreshUi();
      break;
    case "status":
      if (state.phase === "active" || state.phase === "starting") {
        setStageStatus(message.message || "正在处理…");
      }
      break;
    case "vad":
      state.vadActive = !!message.active;
      updateLiveDot();
      updateMicState();
      break;
    case "source": {
      const rec = ensureEntry(message.id);
      rec.hasSource = true;
      rec.sourceRow.textContent = message.text || "";
      rec.sourceRow.hidden = false;
      rec.langChip.textContent = message.language || "未知语言";
      rec.langChip.hidden = false;
      rec.metrics.speech_ms = message.speech_ms;
      rec.metrics.asr_ms = message.asr_ms;
      updateMeta(rec);
      break;
    }
    case "translation": {
      const rec = ensureEntry(message.id);
      rec.targetRow.textContent = message.text || "";
      rec.targetRow.classList.remove("pending");
      rec.targetRow.classList.remove("failed");
      rec.targetPending = false;
      rec.hasTranslation = true;
      rec.metrics.mt_ms = message.mt_ms;
      rec.metrics.total_ms = message.total_ms;
      if (message.same_language) {
        rec.el.classList.add("same-language");
        rec.sameChip.hidden = false;
        rec.sameChip.textContent = els.ttsToggle.checked ? "直接朗读" : "同语言";
      } else {
        rec.el.classList.remove("same-language");
        rec.sameChip.hidden = true;
      }
      updateMeta(rec);
      break;
    }
    case "audio": {
      const rec = ensureEntry(message.id);
      rec.audioFlag.hidden = false;
      rec.metrics.tts_ms = message.tts_ms;
      rec.metrics.total_ms = message.total_ms;
      updateMeta(rec);
      enqueueAudio(message);
      break;
    }
    case "tts_start": {
      const rec = ensureEntry(message.id);
      rec.audioFlag.hidden = false;
      state.streamActiveIds.add(message.id);
      state.streamMutedIds.delete(message.id);
      break;
    }
    case "pcm": {
      scheduleStreamChunk(message);
      break;
    }
    case "tts_end": {
      const rec = ensureEntry(message.id);
      rec.metrics.tts_ms = message.tts_ms;
      rec.metrics.total_ms = message.total_ms;
      rec.metrics.ttft_ms = message.ttft_ms;
      updateMeta(rec);
      state.streamActiveIds.delete(message.id);
      state.streamMutedIds.delete(message.id);
      state.streamCarry.delete(message.id);
      updateStreamPlayback();
      break;
    }
    case "error":
      handlePipelineError(message);
      break;
    case "done":
      finishStop(false);
      break;
    default:
      break;
  }
}

function handlePipelineError(message) {
  if (message.id == null) {
    showBanner(message.message || "本地服务发生错误。", "server");
    return;
  }
  const rec = ensureEntry(message.id);
  if (rec.targetPending) {
    rec.targetRow.textContent = "未完成";
    rec.targetRow.classList.remove("pending");
    rec.targetRow.classList.add("failed");
    rec.targetPending = false;
  }
  rec.el.classList.add("has-error");
  rec.errorLine.textContent = message.message || "处理失败。";
  rec.errorLine.hidden = false;
}

function handleSocketClose(ws, event) {
  if (state.ws !== ws) return;
  state.ws = null;
  if (state.phase === "starting") {
    return;
  }
  clearTimeout(state.stopTimer);
  state.stopTimer = null;
  if (state.phase !== "active" && state.phase !== "stopping") {
    return;
  }
  const wasStopping = state.phase === "stopping";
  stopCapture();
  state.vadActive = false;
  state.phase = "idle";
  refreshUi();
  if (!wasStopping) {
    showBanner("与本地服务的连接已断开，请重新开始同传。", "network");
  } else {
    showBanner("连接在收尾前断开，可能还有结果未返回。", "network");
  }
  state.bootTimer = setTimeout(boot, 1200);
}

async function startSession() {
  if (state.phase !== "idle") return;
  if (!modeReady() || state.bootFailed) {
    showBanner("模型尚未就绪，请稍候再试。", "start");
    return;
  }
  hideBanner();
  stopAllPlayback();
  state.streamMutedIds.clear();
  state.streamActiveIds.clear();
  state.streamCarry.clear();
  state.streamAudioReady = false;
  state.pcmStream = false;
  state.phase = "starting";
  state.vadActive = false;
  state.queuePosition = null;
  state.loading = false;
  state.cancelRequested = false;
  setStageStatus("正在准备音频输出…");
  refreshUi();

  if (ttsEnabledForMode()) {
    try {
      await prepareStreamPlayer();
      state.streamAudioReady = true;
    } catch (err) {
      console.warn(
        "streaming audio unavailable; using full-segment synthesis",
        err
      );
    }
  }
  setStageStatus("正在连接本地服务…");
  refreshUi();

  try {
    // Queue first, then request the microphone only when it is our turn.
    // This avoids holding an open mic (and permission prompt) while waiting.
    const ws = await openSession();
    if (state.ws !== ws || ws.readyState !== WebSocket.OPEN) {
      throw new Error("本地服务连接已断开。");
    }
    if (state.phase !== "starting") {
      throw new Error("已取消启动。");
    }
    if (pcmStreamMode() && !state.streamAudioReady) {
      throw new Error("浏览器未能初始化实时音频流，无法播放 PCM 译文。");
    }
    if (!pcmStreamMode() && state.streamAudioReady) {
      await suspendStreamPlayer();
    }
    setStageStatus("正在请求麦克风权限…");
    refreshUi();
    const stream = await acquireMic();
    state.micStream = stream;
    await refreshDevices();
    refreshUi();
    if (state.phase !== "starting") {
      throw new Error("已取消启动。");
    }
    if (state.ws !== ws || ws.readyState !== WebSocket.OPEN) {
      throw new Error("本地服务连接已断开。");
    }
    setStageStatus("正在启动音频采集…");
    resetTranscript();
    await startCapture(stream);
    if (state.ws !== ws || ws.readyState !== WebSocket.OPEN) {
      throw new Error("本地服务连接已断开。");
    }
    state.phase = "active";
    state.queuePosition = null;
    state.loading = false;
    refreshUi();
    saveSettings();
  } catch (err) {
    const cancelled = state.cancelRequested;
    state.cancelRequested = false;
    cleanupFailedStart();
    if (cancelled) {
      // User pressed "取消排队": closing the socket rejects openSession by design.
      hideBanner();
    } else {
      console.error("start failed", err);
      showBanner(err.message || String(err), "start");
    }
  }
}

function cleanupFailedStart() {
  clearTimeout(state.stopTimer);
  state.stopTimer = null;
  stopCapture();
  const ws = state.ws;
  state.ws = null;
  if (ws) {
    ws.onmessage = null;
    ws.onclose = null;
    ws.onerror = null;
    try {
      ws.close();
    } catch {
      /* ignore */
    }
  }
  state.vadActive = false;
  state.queuePosition = null;
  state.loading = false;
  state.phase = "idle";
  refreshUi();
  void suspendStreamPlayer();
}

function cancelStarting() {
  if (state.phase !== "starting") return;
  state.cancelRequested = true;
  const ws = state.ws;
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    try {
      ws.close(1000);
    } catch {
      /* ignore */
    }
  } else {
    cleanupFailedStart();
    state.cancelRequested = false;
    hideBanner();
  }
}

async function stopSession() {
  if (state.phase !== "active") return;
  state.phase = "stopping";
  state.vadActive = false;
  stopCapture();
  setStageStatus("正在处理剩余语音…");
  refreshUi();
  const ws = state.ws;
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: "stop" }));
    state.stopTimer = setTimeout(() => finishStop(true), 60000);
  } else {
    finishStop(false);
  }
}

function finishStop(timedOut) {
  clearTimeout(state.stopTimer);
  state.stopTimer = null;
  stopCapture();
  const ws = state.ws;
  state.ws = null;
  if (ws) {
    ws.onmessage = null;
    ws.onclose = null;
    ws.onerror = null;
    try {
      if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
        ws.close(1000);
      }
    } catch {
      /* ignore */
    }
  }
  state.vadActive = false;
  state.queuePosition = null;
  state.loading = false;
  state.phase = "idle";
  refreshUi();
  if (timedOut) {
    showBanner("等待收尾超时，已断开当前连接。", "stop");
  }
}

/* ------------------------------------------------------------------ */
/* Mode guide: backend explainer                                       */
/* ------------------------------------------------------------------ */

const MODE_GUIDES = [
  {
    id: "cascade",
    name: "级联（标准）",
    tag: "默认 · 稳定",
    short: "VAD 切段 → 整段 ASR → MT → 流式 TTS；最稳、可回退。",
    steps: [
      ["浏览器 16kHz PCM", false],
      ["Silero VAD 400ms", true],
      ["Qwen3-ASR 1.7B", true],
      ["Hy-MT2 7B Q4", true],
      ["audio.cpp Qwen3-TTS 0.6B", true],
      ["耳机", false],
    ],
    backend:
      "网关进程内 Qwen3-ASR 1.7B + Python TTS 回退；Hy-MT2 7B 经 Ollama；audio.cpp 流式 TTS；Seamless 同栈可选。",
    latency: "首音 P50 约 0.73s / P90 约 0.74s；VAD 400ms 是最大的固定等待。",
    langs: "10 种目标语言、23 种源语言（含 22 种中文方言输入）、9 种音色。",
    best: "通用会议、需要稳定/可回退、多语言或固定音色。",
    cost: "等一段说完才出音；长句 5.5s 硬切；显存约 19–21GB（含 Seamless）。",
  },
  {
    id: "cascade-stream",
    name: "流式级联（实验）",
    tag: "边说边出音",
    short: "Confucius4-R2T2 增量识别 + 标点/稳定前缀提交；7.44s 中文 3.47s 出首音。",
    steps: [
      ["浏览器 PCM", false],
      ["Confucius4-R2T2 流式 ASR", true],
      ["标点 / 0.55s 稳定提交", true],
      ["Hy-MT2 7B Q4", true],
      ["audio.cpp TTS", true],
      ["耳机", false],
    ],
    backend:
      "audio.cpp 流式 ASR（320ms chunk）+ 增量 MT + 流式 TTS；无 VAD 断句，改为稳定前缀提交；与标准级联共用 MT/TTS/术语/音色。",
    latency: "首音可早于说完：7.44s 中文音频约 3.47s 出音（早约 3.95s）；4.14s 短句只早 0.066s。",
    langs: "10 目标 / 23 源语言；主要优化中英文，其他目标为跨语言迁移、未验证。",
    best: "中英长句、追求最低首音、能接受按短句提交的实验场景。",
    cost: "译文可能碎片化；无未提交 partial 字幕/重译；无 VAD 保护，外放易回采；Confucius 权重为 NetEase 许可。",
  },
  {
    id: "e2e",
    name: "端到端 SeamlessStreaming",
    tag: "36 目标 · 实验",
    short: "语音直接 → 译文语音；无独立 ASR/MT，源语言自动识别。",
    steps: [
      ["浏览器 PCM（200ms 聚合）", false],
      ["SeamlessStreaming 2.5B", true],
      ["译文语音 PCM", true],
      ["耳机", false],
    ],
    backend:
      "独立 Python 3.9 / fairseq2 服务（Socket.IO）；网关把 32ms 帧聚合成 200ms 送入模型，直接产出译文语音；无独立 ASR 文本和 MT 步骤。",
    latency: "模型流式输出（本页未纳入统一首音基准）；只显示译文，没有双语原文行。",
    langs: "36 种目标语音语言；源语言自动识别（中文方言明确支持粤语源语）。",
    best: "多语种探索、研究演示；需要直接语音翻译而不要求音色控制。",
    cost: "无源语言/音色/TTS 开关；日语目标在当前权重不稳定；权重 CC-BY-NC-4.0（非商用）；与级联同栈约 21GB。",
  },
  {
    id: "simul",
    name: "端到端 SimulS2ST-Omni（中英）",
    tag: "中英 · 真同传节奏",
    short: "VAD 分段直接语音→语音；约 2s 缓冲，仅中↔英。",
    steps: [
      ["浏览器 PCM", false],
      ["Silero VAD 分段", true],
      ["Qwen2.5-Omni-3B + OmniTalker", true],
      ["VoiceBox / Vocos 24kHz PCM", true],
      ["耳机", false],
    ],
    backend:
      "官方 SimulS2ST-Omni demo server（Qwen2.5-Omni-3B Thinker + OmniTalker + VoiceBox/Vocos）；网关按 VAD 段建上游会话、200ms 批量、段尾发 EOS。",
    latency: "首音约 2.78s（含约 2s 模型缓冲）；中文→英文实测翻译正常。",
    langs: "仅中文↔英语；选择目标语言即确定方向；无源语言/音色选择。",
    best: "中英双向、想体验真正“同时传译”节奏的演示或会议。",
    cost: "仅中英；无级联回退；外放回声/长静音需注意；整栈约 15GB；上游为外部工作区。",
  },
  {
    id: "cosyvoice",
    name: "级联（CosyVoice 方言 / 克隆）",
    tag: "17 方言 · 音色克隆",
    short: "级联 ASR/MT + CosyVoice3 TTS；首段源音克隆，支持 17 种中文方言。",
    steps: [
      ["浏览器 PCM", false],
      ["Silero VAD", true],
      ["Qwen3-ASR 0.6B", true],
      ["Hy-MT2 7B Q4", true],
      ["CosyVoice3 0.5B（方言/克隆）", true],
      ["耳机", false],
    ],
    backend:
      "仍是级联；TTS 换成 CosyVoice3-0.5B；方言 = 标准中文译文 + 方言口音；克隆用第一段源语音做零样本参考（可关）。",
    latency: "TTS 首块约 1.26–1.61s、完整 1.4–2.5s；首音明显慢于标准级联（实测首音 7.4–8.9s）。",
    langs: "9 种标准语言（无葡语）+ 17 种中文方言；源语言仍用原 23 种。",
    best: "需要方言输出、保留源说话人音色；能接受更高首音。",
    cost: "TTS 首块慢；单说话人/只取第一段；17 方言未全量听感；克隆开启每段 prompt 临时落盘（即删）；约 14.5GB。",
  },
];

function updateModeSummary() {
  if (!els.modeSummary) return;
  const guide = MODE_GUIDES.find((item) => item.id === state.mode);
  els.modeSummary.textContent = guide ? `${guide.name}：${guide.short}` : "";
}

function renderModeGuide() {
  if (!els.modeGuideBody) return;
  els.modeGuideBody.replaceChildren();
  const intro = gpuEl("div", "mode-guide-intro");
  intro.innerHTML =
    "五种模式共用同一个页面、麦克风、耳机和队列；<strong>区别在后端模型与出音方式</strong>。" +
    "标准级联与流式级联是“ASR → MT → TTS”的模块化链路，端到端模式直接由模型生成译文语音，CosyVoice 则是在级联上替换 TTS。" +
    "多卡门户下每种模式的后端按需加载，空闲后按 TTL 卸载；首音数据来自本机 RTX 3090 实测，远程还需加网络 RTT。" +
    (state.config && state.config.shared_infra
      ? "<br /><strong>当前布局：共享推理层（Ollama + MT + TTS 共用）。</strong>cascade/stream/cosy 只启动各自的 ASR/Seamless/Cosy 与网关，因此更省显存；3 张卡即可容纳全部四套后端（需按页面显示的预算排布）。"
      : "<br /><strong>当前布局：每模式自包含后端。</strong>每个模式自带 Ollama/MT/TTS；一卡一套，3 张卡最多 3 套热后端，空闲/压力时驱逐。");
  els.modeGuideBody.append(intro);
  const list = gpuEl("div", "mode-guide-list");
  for (const guide of MODE_GUIDES) {
    const card = gpuEl("section", "mode-guide-card");
    if (guide.id === state.mode) card.classList.add("is-current");
    const head = gpuEl("div", "mode-guide-head");
    head.append(gpuEl("h3", "", guide.name));
    head.append(gpuEl("span", "mode-guide-tag", guide.tag));
    card.append(head);
    const flow = gpuEl("div", "mode-flow");
    guide.steps.forEach(([label, isModel], index) => {
      flow.append(gpuEl("span", `mode-step${isModel ? " is-model" : ""}`, label));
      if (index < guide.steps.length - 1) flow.append(gpuEl("span", "mode-arrow", "→"));
    });
    card.append(flow);
    const dl = gpuEl("dl", "mode-guide-kv");
    for (const [label, value] of [
      ["后端", guide.backend],
      ["首音", guide.latency],
      ["语言", guide.langs],
      ["适合", guide.best],
      ["代价", guide.cost],
    ]) {
      dl.append(gpuEl("dt", "", label));
      dl.append(gpuEl("dd", "", value));
    }
    card.append(dl);
    list.append(card);
  }
  els.modeGuideBody.append(list);
}

function openModeGuide() {
  if (!els.modeGuidePanel) return;
  renderModeGuide();
  state.modeGuideOpen = true;
  els.modeGuidePanel.hidden = false;
}

function closeModeGuide() {
  state.modeGuideOpen = false;
  if (els.modeGuidePanel) els.modeGuidePanel.hidden = true;
}

function toggleModeGuide() {
  if (state.modeGuideOpen) closeModeGuide();
  else openModeGuide();
}

/* ------------------------------------------------------------------ */
/* Multi-GPU management panel                                          */
/* ------------------------------------------------------------------ */

const GPU_STATE_LABELS = {
  stopped: "未加载",
  loading: "加载中",
  ready: "就绪",
  stopping: "停止中",
  failed: "失败",
};

const GPU_BUNDLE_LABELS = {
  cascade: "cascade（级联 + Seamless）",
  stream: "stream（流式级联）",
  cosy: "cosy（CosyVoice）",
  simul: "simul（SimulS2ST）",
};

const GPU_EVENT_LABELS = {
  load_started: "开始加载",
  bundle_ready: "Bundle 就绪",
  load_failed: "加载失败",
  unload_started: "开始卸载",
  bundle_stopped: "已卸载",
  gpu_pool_changed: "GPU 池变化",
  acquire_timeout: "等待 GPU 超时",
  prewarm_requested: "预加载请求",
  failed_cleared: "清除失败状态",
};

const GPU_REASON_LABELS = {
  pressure: "压力驱逐",
  ttl: "空闲超时",
  gpu_removed: "GPU 移出",
  manual: "手动卸载",
  failed: "加载失败",
};

function gpuEl(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function updateGpuPanelVisibility() {
  if (!els.gpuPanelBtn) return;
  const isMulti = state.profile === "multi-gpu";
  els.gpuPanelBtn.hidden = !isMulti;
  if (!isMulti && state.gpuPanelOpen) closeGpuPanel();
}

function closeGpuPanel() {
  state.gpuPanelOpen = false;
  if (state.gpuPanelTimer) {
    clearInterval(state.gpuPanelTimer);
    state.gpuPanelTimer = null;
  }
  if (els.gpuPanel) els.gpuPanel.hidden = true;
}

function openGpuPanel() {
  if (!els.gpuPanel) return;
  state.gpuPanelOpen = true;
  els.gpuPanel.hidden = false;
  void refreshGpuPanel();
  if (state.gpuPanelTimer) clearInterval(state.gpuPanelTimer);
  state.gpuPanelTimer = setInterval(() => {
    if (state.gpuPanelOpen && !document.hidden) void refreshGpuPanel();
  }, 2000);
}

function toggleGpuPanel() {
  if (state.gpuPanelOpen) closeGpuPanel();
  else openGpuPanel();
}

function gpuStateText(stateName) {
  return GPU_STATE_LABELS[stateName] || stateName || "未知";
}

function gpuTtlText(info, queue) {
  if (!info) return "";
  if (info.state !== "ready") {
    if (info.state === "failed" && info.error) {
      return `错误：${String(info.error).slice(0, 240)}`;
    }
    if (info.state === "loading" && info.last_stop_reason) {
      return "正在加载，完成后将自动进入就绪";
    }
    return "尚未加载";
  }
  const busy = (info.refcount || 0) > 0 || (queue && queue.active > 0);
  if (busy) return "使用中（TTL 暂停）";
  if (queue && queue.waiting > 0) return "有排队用户（TTL 暂停）";
  if (typeof info.ttl_remaining_seconds === "number") {
    return `空闲 TTL 剩余约 ${Math.ceil(info.ttl_remaining_seconds)}s`;
  }
  if (info.ttl_seconds === 0) return "不自动卸载（TTL=0）";
  return "空闲计时中";
}

function renderGpuPanel(data) {
  state.gpuStatus = data;
  if (els.gpuPanelMeta) {
    const user = data.user || "anonymous";
    els.gpuPanelMeta.textContent =
      `当前身份：${user} · 预算口径展示，不等同于 nvidia-smi 实时占用`;
  }
  // GPU pool summary
  if (els.gpuPool) {
    els.gpuPool.replaceChildren();
    const pool = gpuEl("div", "gpu-summary");
    const allowed = (data.gpus && data.gpus.allowed) || [];
    if (!allowed.length) {
      pool.append(gpuEl("span", "gpu-chip", "没有允许使用的 GPU（检查 SIMUL_GPU_POOL / 文件）"));
    } else {
      for (const gpu of allowed) {
        const total = ((data.gpus.memory_mb || {})[gpu] || 0) / 1024;
        const alloc = ((data.gpus.allocated_mb || {})[gpu] || 0) / 1024;
        const reserved = ((data.gpus.reserved_mb || {})[gpu] || 0) / 1024;
        const free = ((data.gpus.free_mb || {})[gpu] || 0) / 1024;
        const chip = gpuEl("span", "gpu-chip");
        chip.append(gpuEl("strong", "", `GPU ${gpu}`));
        chip.append(document.createTextNode(
          reserved > 0
            ? ` 已分配 ${alloc.toFixed(1)} + 预留 ${reserved.toFixed(1)} / ${total.toFixed(1)} GB · 余 ${free.toFixed(1)} GB`
            : ` 已分配 ${alloc.toFixed(1)} / ${total.toFixed(1)} GB · 余 ${free.toFixed(1)} GB`
        ));
        pool.append(chip);
      }
      const waiters = data.gpus.waiting || 0;
      if (waiters > 0) pool.append(gpuEl("span", "gpu-chip", `等待 GPU/加载：${waiters}`));
    }
    els.gpuPool.append(pool);
  }
  // Bundle cards
  if (els.gpuBundles) {
    els.gpuBundles.replaceChildren();
    if (data.shared_infra && data.infra) {
      const infra = data.infra;
      const infraCard = gpuEl("div", `gpu-card${infra.ready ? " is-active" : ""}`);
      const infraHead = gpuEl("div", "gpu-card-head");
      infraHead.append(gpuEl("strong", "", "infra（共享推理层）"));
      infraHead.append(
        gpuEl("span", `gpu-state gpu-state-${infra.ready ? "ready" : "stopped"}`,
          infra.ready ? "就绪" : "未启动")
      );
      infraCard.append(infraHead);
      const infraMeta = gpuEl("div", "gpu-kv");
      infraMeta.append(gpuEl("strong", "", infra.gpu != null ? `GPU ${infra.gpu}` : "未占用 GPU"));
      infraMeta.append(document.createTextNode(
        ` · 预算 ${((infra.memory_mb || 0) / 1024).toFixed(1)}GB · ${(infra.services || []).join(" + ")} 共用`
      ));
      infraCard.append(infraMeta);
      let infraTtl = "按需启动";
      if (infra.ready) {
        if (typeof infra.ttl_remaining_seconds === "number") {
          infraTtl = `空闲 TTL 剩余约 ${Math.ceil(infra.ttl_remaining_seconds)}s`;
        } else {
          infraTtl = "使用中（TTL 暂停）";
        }
      }
      infraCard.append(gpuEl("div", "gpu-kv", infraTtl));
      els.gpuBundles.append(infraCard);
    }
    for (const bundle of ["cascade", "stream", "cosy", "simul"]) {
      const info = (data.bundles || {})[bundle];
      if (!info) continue;
      const queue = (data.queues || {})[bundle] || { waiting: 0, active: 0, max: 0 };
      const card = gpuEl("div", "gpu-card");
      if (info.state === "ready" || info.state === "loading") card.classList.add("is-active");
      if (info.state === "failed") card.classList.add("is-failed");
      const head = gpuEl("div", "gpu-card-head");
      head.append(gpuEl("strong", "", GPU_BUNDLE_LABELS[bundle] || bundle));
      head.append(gpuEl("span", `gpu-state gpu-state-${info.state || "stopped"}`, gpuStateText(info.state)));
      card.append(head);
      const meta = gpuEl("div", "gpu-kv");
      meta.append(gpuEl("strong", "", info.gpu != null ? `GPU ${info.gpu}` : "未占用 GPU"));
      meta.append(document.createTextNode(
        ` · 预算 ${((info.memory_mb || 0) / 1024).toFixed(1)}GB · 活跃 ${info.refcount || 0} · 排队 ${queue.waiting || 0}/${queue.max || 0}`
      ));
      card.append(meta);
      card.append(gpuEl("div", "gpu-kv", gpuTtlText(info, queue)));
      if (info.last_stop_reason && info.state === "stopped") {
        card.append(gpuEl("div", "gpu-kv", `上次卸载：${GPU_REASON_LABELS[info.last_stop_reason] || info.last_stop_reason}`));
      }
      const actions = gpuEl("div", "gpu-card-actions");
      const prewarm = gpuEl("button", "small-btn", "预加载");
      prewarm.type = "button";
      prewarm.dataset.action = "prewarm";
      prewarm.dataset.bundle = bundle;
      prewarm.disabled = state.gpuActionBusy || ["ready", "loading", "stopping"].includes(info.state);
      const unload = gpuEl("button", "ghost-btn", info.state === "failed" ? "清除失败" : "卸载");
      unload.type = "button";
      unload.dataset.action = "unload";
      unload.dataset.bundle = bundle;
      const active = (info.refcount || 0) > 0 || (queue.active || 0) > 0 || (queue.waiting || 0) > 0;
      unload.disabled = state.gpuActionBusy || !(info.state === "ready" || info.state === "failed") || (info.state === "ready" && active);
      actions.append(prewarm, unload);
      card.append(actions);
      els.gpuBundles.append(card);
    }
  }
  // Quotas / users
  if (els.gpuUsers) {
    els.gpuUsers.replaceChildren();
    els.gpuUsers.append(gpuEl("h3", "", "用户与配额"));
    const quota = data.quota || {};
    const users = data.users || {};
    const names = Object.keys(users);
    if (!quota.enabled) {
      els.gpuUsers.append(gpuEl("div", "gpu-kv", "未配置 SIMUL_USER_TOKENS：共享 token / 本机模式下不限制每人会话数（管理员身份）。"));
    } else {
      els.gpuUsers.append(gpuEl("div", "gpu-kv", `每人最多 ${quota.max_sessions || 1} 个活跃或排队会话（当前身份：${data.user || "anonymous"}）。`));
      for (const name of names) {
        const info = users[name] || { active: 0, queued: 0 };
        els.gpuUsers.append(gpuEl("div", "gpu-kv", `${name}：活跃 ${info.active || 0} · 排队 ${info.queued || 0}`));
      }
    }
  }
  // Events
  if (els.gpuEvents) {
    els.gpuEvents.replaceChildren();
    const events = (data.events || []).slice().reverse().slice(0, 20);
    if (!events.length) {
      els.gpuEvents.append(gpuEl("div", "gpu-event-text", "暂无调度事件"));
    }
    for (const ev of events) {
      const row = gpuEl("div", "gpu-event");
      let timeText = "";
      if (typeof ev.ts === "number") {
        timeText = new Date(ev.ts * 1000).toLocaleTimeString("zh-CN", { hour12: false });
      }
      row.append(gpuEl("span", "gpu-event-time", timeText));
      let text = GPU_EVENT_LABELS[ev.type] || ev.type || "事件";
      if (ev.bundle) text += ` · ${ev.bundle}`;
      if (ev.gpu != null) text += ` · GPU ${ev.gpu}`;
      if (ev.reason) text += ` · ${GPU_REASON_LABELS[ev.reason] || ev.reason}`;
      if (ev.error) text += ` · ${String(ev.error).slice(0, 160)}`;
      row.append(gpuEl("span", "gpu-event-text", text));
      els.gpuEvents.append(row);
    }
  }
}

async function refreshGpuPanel() {
  if (!state.gpuPanelOpen) return;
  try {
    const response = await fetch("/api/multi-gpu/status", { cache: "no-store" });
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }
    const data = await response.json();
    if (state.gpuPanelOpen) renderGpuPanel(data);
  } catch (err) {
    if (els.gpuPanelMeta) {
      els.gpuPanelMeta.textContent = `无法读取调度状态：${err.message || err}`;
    }
  }
}

async function gpuPanelAction(action, bundle) {
  if (state.gpuActionBusy) return;
  state.gpuActionBusy = true;
  try {
    const response = await fetch(`/api/multi-gpu/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ bundle }),
    });
    let detail = "";
    if (!response.ok) {
      try {
        const data = await response.json();
        detail = data.detail || `HTTP ${response.status}`;
      } catch {
        detail = `HTTP ${response.status}`;
      }
      throw new Error(detail);
    }
    hideBanner();
  } catch (err) {
    showBanner(`调度操作失败：${err.message || err}`, "general");
  } finally {
    state.gpuActionBusy = false;
    await refreshGpuPanel();
  }
}

/* ------------------------------------------------------------------ */
/* Event binding                                                       */
/* ------------------------------------------------------------------ */

function bindEvents() {
  els.startBtn.addEventListener("click", () => {
    if (state.phase === "active") {
      stopSession();
    } else if (state.phase === "idle") {
      startSession();
    } else if (
      state.phase === "starting" &&
      (state.queuePosition != null || state.loading)
    ) {
      cancelStarting();
    }
  });

  els.stopPlaybackBtn.addEventListener("click", () => {
    stopAllPlayback();
  });

  els.clearBtn.addEventListener("click", clearTranscript);

  els.refreshDevicesBtn.addEventListener("click", async () => {
    if (state.phase !== "idle") return;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      for (const track of stream.getTracks()) track.stop();
    } catch (err) {
      showBanner(`无法访问麦克风：${mediaErrorMessage(err)}`, "mic");
      return;
    }
    await refreshDevices();
    refreshUi();
  });

  els.previewBtn.addEventListener("click", playPreview);

  els.sourceSelect.addEventListener("change", saveSettings);
  els.voiceSelect.addEventListener("change", saveSettings);
  els.micSelect.addEventListener("change", saveSettings);
  els.outputSelect.addEventListener("change", () => {
    state.sinkWarned = false;
    saveSettings();
    updateSinkNote();
  });
  els.targetSelect.addEventListener("change", () => {
    if (state.mode === "cascade" || state.mode === "cascade-stream") {
      state.cascadeTarget = els.targetSelect.value;
      syncVoiceToTarget();
    } else if (state.mode === "e2e") {
      state.e2eTarget = els.targetSelect.value;
    } else if (state.mode === "simul") {
      state.simulTarget = els.targetSelect.value;
    } else if (state.mode === "cosyvoice") {
      state.cosyvoiceTarget = els.targetSelect.value;
    } else {
      state.cascadeTarget = els.targetSelect.value;
    }
    saveSettings();
    refreshUi();
  });
  els.modeSelect.addEventListener("change", () => {
    switchMode(els.modeSelect.value);
  });
  els.ttsToggle.addEventListener("change", () => {
    saveSettings();
    refreshUi();
  });
  if (els.cloneVoiceToggle) {
    els.cloneVoiceToggle.addEventListener("change", () => {
      state.cloneVoice = els.cloneVoiceToggle.checked;
      saveSettings();
      refreshUi();
    });
  }

  if (els.modeGuideBtn) {
    els.modeGuideBtn.addEventListener("click", toggleModeGuide);
  }
  if (els.modeGuideClose) {
    els.modeGuideClose.addEventListener("click", closeModeGuide);
  }
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeModeGuide();
      if (state.gpuPanelOpen) closeGpuPanel();
    }
  });
  if (els.gpuPanelBtn) {
    els.gpuPanelBtn.addEventListener("click", toggleGpuPanel);
  }
  if (els.gpuPanelClose) {
    els.gpuPanelClose.addEventListener("click", closeGpuPanel);
  }
  if (els.gpuPanelRefresh) {
    els.gpuPanelRefresh.addEventListener("click", () => void refreshGpuPanel());
  }
  if (els.gpuBundles) {
    els.gpuBundles.addEventListener("click", (event) => {
      const target = event.target instanceof Element ? event.target.closest("button[data-action]") : null;
      if (!target || target.disabled) return;
      const action = target.dataset.action;
      const bundle = target.dataset.bundle;
      if (action && bundle) void gpuPanelAction(action, bundle);
    });
  }

  els.bannerClose.addEventListener("click", hideBanner);

  window.addEventListener("beforeunload", () => {
    const ws = state.ws;
    state.ws = null;
    if (ws) {
      try {
        ws.close();
      } catch {
        /* ignore */
      }
    }
    stopCapture();
  });
}

/* ------------------------------------------------------------------ */
/* Boot                                                               */
/* ------------------------------------------------------------------ */

async function init() {
  state.supportsSinkId = "setSinkId" in HTMLMediaElement.prototype;
  bindEvents();
  refreshUi();
  await boot();
}

init();
