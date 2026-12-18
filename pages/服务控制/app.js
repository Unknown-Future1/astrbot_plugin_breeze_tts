const state = {
  status: null,
  personalVersion: 0,
  officialVersion: 0,
  accountVersion: 0,
  keyChanging: false,
  pendingPosts: 0,
  busy: false,
  wasHealthy: null,
  voices: [],
  cloudVoices: [],
  cloudPage: 1,
  cloudPageSize: 5,
  cloudHasMore: false,
  cloudPageTokens: {},
  cloudVoiceType: "personal",
  cloudVoiceName: "",
  cloneVoicesPayload: null,
  cloneVoicesAt: 0,
  cloneLoading: false,
  entryTimer: null,
  lastBlurAt: 0,
  libraryOpened: false,
  libraryRefreshPending: false,
  missingCloudVoice: "",
  initialized: false,
  clonePendingEntry: false,
  officialBuffer: [],
  officialNextToken: "",
  officialHasMore: false,
  officialPage: 1,
  officialLoading: false,
  officialAt: 0,
  officialQuery: "",
  officialError: false,
  localPage: 1,
  localPageSize: 5,
  localQuery: "",
  timer: null,
  voicesTimer: null,
  voicesLoading: false,
  voicesCooldownUntil: 0,
  voicesAt: 0,
  previewDefaultsApplied: false,
  editVoiceId: "",
  designPreviews: [],
  designSelected: -1,
  designLocked: new Set(),
  designBusy: false,
  designPlaying: -1,
  activeNav: "service",
  keyEditing: false,
  demoMode: null,
};

/* ------------------------------------------------------------ 独立预览兜底（仅在脱离 AstrBot 直接打开 HTML 时启用） */

const DEMO_DATA = {
  "local-online": {
    status: {
      backend: "local",
      healthy: true,
      running: true,
      api: "http://127.0.0.1:8080",
      webui: "http://127.0.0.1:8080",
      port: 8080,
      pid: 18420,
      model_dir: "D:/Models/BreezeTTS",
      exe: "D:/Models/BreezeTTS/breeze-server.exe",
      model_name: "breeze-tts-q8_0.gguf",
      model_size: "1.12 GB",
      platform_ok: true,
      models: [
        { name: "breeze-tts-q8_0.gguf", size: "1.12 GB" },
        { name: "breeze-tts-f16.gguf", size: "2.15 GB" },
      ],
      voices: ["breeze-girl", "midnight-radio", "calm-narrator"],
      config: { voice_id: "breeze-girl" },
      presets: [
        { id: "auto", label: "自动生成语气指令" },
        { id: "normal", label: "自然" },
        { id: "gentle", label: "温柔（稍慢、偏轻）" },
        { id: "whisper", label: "耳语（极慢、很小声）" },
      ],
      defaults: { style_preset: "auto", custom_instruction: "" },
      downloads_dir: "C:\\Users\\User\\Downloads",
    },
    voices: [
      {
        id: "breeze-girl",
        saved: true,
        seconds: 8.45,
        description: "清亮自然的少女声线，适合日常聊天互动",
        metadata: { gender: "female", age: "young", language: "zh", use_case: "chat", tags: "自然,清亮" },
      },
      {
        id: "midnight-radio",
        saved: true,
        seconds: 12.2,
        description: "温柔低沉的深夜电台女声，略带呼吸感",
        metadata: { gender: "female", age: "adult", language: "zh", use_case: "narration", tags: "温柔,电台,治愈" },
      },
      {
        id: "calm-narrator",
        saved: false,
        seconds: 6.8,
        description: "沉稳清晰的青年男声旁白",
        metadata: { gender: "male", age: "young", language: "zh", use_case: "narration", tags: "沉稳" },
      },
    ],
  },
  "local-offline": {
    status: {
      backend: "local",
      healthy: false,
      running: false,
      api: "http://127.0.0.1:8080",
      port: 8080,
      pid: 0,
      model_dir: "D:/Models/BreezeTTS",
      exe: "D:/Models/BreezeTTS/breeze-server.exe",
      model_name: "breeze-tts-q8_0.gguf",
      model_size: "1.12 GB",
      platform_ok: true,
      models: [{ name: "breeze-tts-q8_0.gguf", size: "1.12 GB" }],
      voices: ["breeze-girl"],
      config: { voice_id: "breeze-girl" },
      presets: [
        { id: "auto", label: "自动生成语气指令" },
        { id: "normal", label: "自然" },
      ],
    },
    voices: [],
  },
  cloud: {
    status: {
      backend: "cloud",
      healthy: true,
      running: false,
      api: "https://api.breezeblue.ai/v1",
      api_key_configured: true,
      voice_id: "vc_9f82a10c",
      voice_name: "海风少女 · 晴空",
      config: { voice_id: "vc_9f82a10c" },
      cloud_voice_library_url: "https://breezeblue.ai/zh/voice-library",
      cloud_clone_url: "https://breezeblue.ai/zh/app/voice-clone",
      presets: [
        { id: "auto", label: "自动生成语气指令" },
        { id: "normal", label: "自然" },
      ],
      defaults: { style_preset: "auto", custom_instruction: "" },
    },
    personalVoices: [
      { id: "vc_9f82a10c", name: "海风少女 · 晴空", origin: "我的克隆" },
      { id: "vc_3d71e409", name: "深夜书房旁白", origin: "我的克隆" },
    ],
    officialVoices: [
      { id: "off_aurora_zh", name: "Aurora · 极光女声", origin: "官方音色" },
      { id: "off_zephyr_zh", name: "Zephyr · 温和青年", origin: "官方音色" },
      { id: "off_story_zh", name: "Storyteller · 故事讲述者", origin: "官方音色" },
    ],
  },
};

function realService() {
  return window.AstrBotPluginPage || window.AstrBotPluginView || null;
}

function createDemoBridge() {
  return {
    async apiGet(endpoint, params = {}) {
      const mode = state.demoMode || "local-online";
      const data = DEMO_DATA[mode] || DEMO_DATA["local-online"];
      if (endpoint === "status") {
        return JSON.parse(JSON.stringify(data.status));
      }
      if (endpoint === "voices") {
        if (mode === "cloud") {
          const isOfficial = params.voice_type === "default";
          const raw = isOfficial ? data.officialVoices : data.personalVoices;
          const q = String(params.search || "").trim().toLowerCase();
          const filtered = q
            ? raw.filter((v) => `${v.name} ${v.id}`.toLowerCase().includes(q))
            : raw;
          return {
            voices: JSON.parse(JSON.stringify(filtered)),
            current: data.status.config.voice_id,
            page: Number(params.page) || 1,
            has_more: false,
            next_page_token: "",
          };
        }
        return {
          voices: JSON.parse(JSON.stringify(data.voices || [])),
          current: data.status.config.voice_id,
        };
      }
      return { ok: true };
    },
    async apiPost(endpoint, body = {}) {
      const mode = state.demoMode || "local-online";
      const data = DEMO_DATA[mode];
      if (endpoint === "start") {
        state.demoMode = "local-online";
        updateDemoButtons();
        return { ok: true, ready: true, message: "（UI 预览）本地服务已模拟启动" };
      }
      if (endpoint === "stop") {
        state.demoMode = "local-offline";
        updateDemoButtons();
        return { ok: true, message: "（UI 预览）本地服务已模拟关闭" };
      }
      if (endpoint === "restart") {
        return { ok: true, ready: true, message: "（UI 预览）服务已模拟重启" };
      }
      if (endpoint === "voice" && data) {
        data.status.config.voice_id = body.voice_id || "";
        if (mode === "cloud") {
          const all = [...data.personalVoices, ...data.officialVoices];
          const found = all.find((v) => v.id === body.voice_id);
          if (found) data.status.voice_name = found.name;
        }
        return { ok: true, voice_name: data.status.voice_name, message: "（UI 预览）已切换音色" };
      }
      if (endpoint === "voice_update" && DEMO_DATA["local-online"]) {
        const target = DEMO_DATA["local-online"].voices.find((v) => v.id === body.voice_id);
        if (target) {
          target.description = body.description || "";
          target.metadata = { ...(body.metadata || {}) };
        }
        return { ok: true, message: "（UI 预览）音色信息已更新" };
      }
      if (endpoint === "voice_delete" && DEMO_DATA["local-online"]) {
        DEMO_DATA["local-online"].voices = DEMO_DATA["local-online"].voices.filter((v) => v.id !== body.id);
        return { ok: true, message: "（UI 预览）音色已移除" };
      }
      if (endpoint === "open_external" && body.url) {
        window.open(body.url, "_blank", "noopener");
        return { ok: true, message: "已在浏览器新标签页打开" };
      }
      return { ok: false, message: "当前为独立 UI 预览模式，放入 AstrBot 插件目录后即可调用真实合成接口" };
    },
  };
}

function service() {
  const real = realService();
  if (real) {
    if (state.demoMode) {
      state.demoMode = null;
      const bar = document.getElementById("demo-bar");
      if (bar) bar.hidden = true;
    }
    return real;
  }
  if (state.demoMode) return createDemoBridge();
  return null;
}

function apiGet(endpoint, params) {
  const svc = service();
  if (!svc) return Promise.reject(new Error("页面桥接没加载出来，刷新一下试试"));
  return svc.apiGet(endpoint, params || {});
}

async function apiPost(endpoint, body) {
  const svc = service();
  if (!svc) return Promise.reject(new Error("页面桥接没加载出来，刷新一下试试"));
  if (state.keyChanging && endpoint !== "cloud_api_key") throw new Error("正在更换密钥，请稍后操作");
  state.pendingPosts++;
  try { return await svc.apiPost(endpoint, body || {}); }
  finally { state.pendingPosts--; }
}

const $ = (id) => document.getElementById(id);

/* ------------------------------------------------------------ 侧边栏导航、主题与视图切换 */

const NAV_TITLES = {
  service: "服务控制",
  voices: "音色管理",
  clone: "音色克隆",
  preview: "合成试听",
  design: "音色设计",
  history: "历史保存",
};

function switchNav(navKey) {
  if (!NAV_TITLES[navKey]) return;
  state.activeNav = navKey;
  const child = ["design","history"].includes(navKey);
  ext.classList.toggle("active",child);
  drawer(child && !miniNav());
  if (navKey==="history") listHistory();
  else $("hist-list").querySelectorAll("audio").forEach(a => a.pause());

  document.querySelectorAll(".nav-item[data-nav]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.nav === navKey);
  });

  document.querySelectorAll(".view-section[data-section]").forEach((sec) => {
    const active = sec.dataset.section === navKey;
    sec.hidden = !active;
    sec.classList.toggle("active", active);
  });

  const titleNode = $("page-title");
  if (titleNode) titleNode.textContent = NAV_TITLES[navKey];

  // 关闭移动端抽屉
  closeMobileNav();

  // 如果切到了试听台，隐藏底部浮动迷你条（直接在主播放器控制）
  syncMiniPlayerDock();
}

function openMobileNav() {
  const layout = $("app-layout");
  const overlay = $("sidebar-overlay");
  if (layout) layout.classList.add("mobile-nav-open");
  if (overlay) overlay.hidden = false;
}

function closeMobileNav() {
  const layout = $("app-layout");
  const overlay = $("sidebar-overlay");
  if (layout) layout.classList.remove("mobile-nav-open");
  if (overlay) overlay.hidden = true;
}

const THEME_LABELS = {
  dark: "深海夜风",
  aurora: "极光青翠",
  nebula: "星云幻紫",
  sunset: "暮色电台",
  light: "晴空晨光",
  sakura: "樱雾微风",
};

function applyTheme(themeId) {
  const next = THEME_LABELS[themeId] ? themeId : "dark";
  document.documentElement.setAttribute("data-theme", next);
  const nameLabel = $("theme-current-name");
  if (nameLabel) nameLabel.textContent = THEME_LABELS[next];
  document.querySelectorAll("[data-theme-pick]").forEach((btn) => {
    const active = btn.dataset.themePick === next;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-checked", active ? "true" : "false");
  });
  try {
    localStorage.setItem("breeze_tts_ui_theme", next);
  } catch (_) {}
}

function closeThemePopover() {
  const pop = $("theme-popover");
  const btn = $("theme-toggle-btn");
  if (pop) pop.hidden = true;
  if (btn) btn.setAttribute("aria-expanded", "false");
}

function initThemeAndSidebar() {
  try {
    const savedTheme = localStorage.getItem("breeze_tts_ui_theme");
    applyTheme(savedTheme && THEME_LABELS[savedTheme] ? savedTheme : "dark");
    const collapsed = localStorage.getItem("breeze_tts_sidebar_collapsed") === "1";
    if (collapsed) $("app-layout")?.classList.add("sidebar-collapsed");
  } catch (_) {
    applyTheme("dark");
  }

  $("theme-toggle-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    const pop = $("theme-popover");
    if (!pop) return;
    const willOpen = pop.hidden;
    pop.hidden = !willOpen;
    $("theme-toggle-btn")?.setAttribute("aria-expanded", willOpen ? "true" : "false");
  });

  $("theme-popover")?.addEventListener("click", (e) => {
    const pick = e.target.closest("[data-theme-pick]");
    if (!pick) return;
    applyTheme(pick.dataset.themePick);
    closeThemePopover();
  });

  document.addEventListener("click", (e) => {
    const wrap = $("theme-picker-wrap");
    if (wrap && !wrap.contains(e.target)) {
      closeThemePopover();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeThemePopover();
  });

  $("sidebar-collapse-btn")?.addEventListener("click", () => {
    const layout = $("app-layout");
    if (!layout) return;
    const isCollapsed = layout.classList.toggle("sidebar-collapsed");
    try {
      localStorage.setItem("breeze_tts_sidebar_collapsed", isCollapsed ? "1" : "0");
    } catch (_) {}
  });

  $("mobile-menu-btn")?.addEventListener("click", openMobileNav);
  $("sidebar-overlay")?.addEventListener("click", closeMobileNav);

  document.querySelectorAll(".nav-item[data-nav]").forEach((btn) => {
    btn.addEventListener("click", () => switchNav(btn.dataset.nav));
  });

  document.addEventListener("click", (e) => {
    const jumpBtn = e.target.closest("[data-jump]");
    if (!jumpBtn) return;
    switchNav(jumpBtn.dataset.jump);
  });
}

/* 语速与音调滑块双向同步 */
function initSliders() {
  const speedRange = $("preview-speed-range");
  const speedInput = $("preview-speed");
  const speedBadge = $("speed-val-badge");

  const syncSpeed = (val) => {
    const num = Math.max(0.5, Math.min(2.0, Number(val) || 1.0));
    if (speedRange) speedRange.value = String(num);
    if (speedBadge) speedBadge.textContent = `${num.toFixed(2)}x`;
  };
  speedRange?.addEventListener("input", () => {
    if (speedInput) speedInput.value = speedRange.value;
    syncSpeed(speedRange.value);
  });
  speedInput?.addEventListener("input", () => syncSpeed(speedInput.value));
  speedInput?.addEventListener("change", () => {
    const num = Math.max(0.5, Math.min(2.0, Number(speedInput.value) || 1.0));
    speedInput.value = String(num);
    syncSpeed(num);
  });

  const pitchRange = $("preview-pitch-range");
  const pitchInput = $("preview-pitch");
  const pitchBadge = $("pitch-val-badge");

  const syncPitch = (val) => {
    const num = Math.max(-12, Math.min(12, Math.round(Number(val) || 0)));
    if (pitchRange) pitchRange.value = String(num);
    if (pitchBadge) pitchBadge.textContent = num > 0 ? `+${num}` : String(num);
  };
  pitchRange?.addEventListener("input", () => {
    if (pitchInput) pitchInput.value = pitchRange.value;
    syncPitch(pitchRange.value);
  });
  pitchInput?.addEventListener("input", () => syncPitch(pitchInput.value));
  pitchInput?.addEventListener("change", () => {
    const num = Math.max(-12, Math.min(12, Math.round(Number(pitchInput.value) || 0)));
    pitchInput.value = String(num);
    syncPitch(num);
  });
}

/* 浮动迷你播放条控制 */
let miniPlayerDismissed = false;

function syncMiniPlayerDock() {
  const dock = $("mini-player-dock");
  const audio = $("preview-audio");
  if (!dock || !audio) return;
  const hasAudio = Boolean(audio.getAttribute("src")) && !audio.hidden;
  const shouldShow = hasAudio && state.activeNav !== "preview" && !miniPlayerDismissed;
  dock.hidden = !shouldShow;
  const toggle = $("mini-player-toggle");
  if (toggle) toggle.textContent = audio.paused ? "播放" : "暂停";
}

function initMiniPlayer() {
  const audio = $("preview-audio");
  if (!audio) return;
  audio.addEventListener("play", () => {
    miniPlayerDismissed = false;
    syncMiniPlayerDock();
  });
  audio.addEventListener("pause", syncMiniPlayerDock);
  audio.addEventListener("ended", syncMiniPlayerDock);

  $("mini-player-toggle")?.addEventListener("click", () => {
    if (audio.paused) audio.play().catch(() => {});
    else audio.pause();
  });

  $("mini-player-close")?.addEventListener("click", () => {
    audio.pause();
    miniPlayerDismissed = true;
    syncMiniPlayerDock();
  });
}

/* ------------------------------------------------------------ 基础提示与忙闲态 */

function toast(text) {
  const box = $("toast");
  box.textContent = text;
  box.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => {
    box.hidden = true;
  }, 3200);
}

function banner(text) {
  const box = $("banner");
  box.textContent = text || "";
  box.hidden = !text;
}

function setBusy(busy, label) {
  state.busy = busy;
  document.body.classList.toggle("busy", busy);
  if (label) $("subtitle").textContent = label;
}

const cloudStates = {
  online: ["云端在线", "ok"],
  unstable: ["连接波动", "warn"],
  error: ["云端异常", "degraded"],
  config: ["配置异常", "off"],
};
function cloudReady(st) {
  return Boolean(st?.healthy || st?.connection_state === "unstable");
}
function cloudLabel(st) {
  return cloudStates[st?.connection_state] || (st?.healthy ? cloudStates.online : ["云端离线", "off"]);
}

function statusLabel(st) {
  if (st?.backend === "cloud") return cloudLabel(st);
  if (!st) return ["未知", "unknown"];
  if (st.healthy) return ["在线", "ok"];
  if (st.running) return ["进程在但没响应", "warn"];
  return ["离线", "off"];
}

function updateNavBadges(count) {
  const badgeVoices = $("nav-badge-voices");
  if (badgeVoices) {
    if (typeof count === "number" && count >= 0) {
      badgeVoices.textContent = String(count);
      badgeVoices.hidden = false;
    }
  }
}

/* ------------------------------------------------------------ 音色工作台 */

function badge(text, kind) {
  const span = document.createElement("span");
  span.className = `badge ${kind || ""}`;
  span.textContent = text;
  return span;
}

function voiceMetaLabels(voice) {
  const meta = (voice && voice.metadata) || {};
  const labels = {
    female: "女声", male: "男声", neutral: "中性",
    child: "少年", teen: "青少年", young: "青年", adult: "中年", elder: "老年",
    zh: "中文", en: "英文",
    chat: "聊天", narration: "旁白", character: "角色",
  };
  const parts = [];
  for (const key of ["gender", "age", "language", "use_case"]) {
    const value = String(meta[key] || "").trim();
    if (value) parts.push(labels[value] || value);
  }
  const tags = String(meta.tags || "").trim();
  if (tags) parts.push(...tags.split(/[,，]/).map((x) => x.trim()).filter(Boolean));
  return parts;
}

function getFilteredLocalVoices(list) {
  const query = state.localQuery.trim().toLowerCase();
  if (!query) return list;
  return list.filter((v) => {
    const meta = v.metadata || {};
    return [v.id, v.description, ...Object.values(meta)]
      .join(" ")
      .toLowerCase()
      .includes(query);
  });
}

function getLiveVoiceId(fallback = "") {
  if (state.status && state.status.config && typeof state.status.config.voice_id === "string") {
    return state.status.config.voice_id;
  }
  return fallback || "";
}

function ensureStylePresets(styleSelect, rawPresets) {
  if (!styleSelect) return;
  const incoming = Array.isArray(rawPresets) ? rawPresets : [];
  const presets = incoming.some((p) => p && p.id === "auto")
    ? incoming
    : [{ id: "auto", label: "自动生成语气指令" }, ...incoming];
  const sig = presets.map((p) => `${p.id}:${p.label}`).join("|");
  if (styleSelect.dataset.sig !== sig) {
    const prev = styleSelect.value;
    styleSelect.innerHTML = "";
    presets.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = p.label;
      styleSelect.appendChild(opt);
    });
    styleSelect.dataset.sig = sig;
    if (prev && presets.some((p) => p.id === prev)) {
      styleSelect.value = prev;
    }
  }
}

function renderVoices(payload) {
  const tbody = $("voice-body");
  const list = (payload && payload.voices) || [];
  const current = (payload && typeof payload.current === "string")
    ? payload.current
    : getLiveVoiceId();
  const healthy = Boolean(state.status && state.status.healthy);
  state.voices = list;
  state.voicesAt = Date.now();
  updateNavBadges(list.length);

  const query = state.localQuery.trim().toLowerCase();
  const filtered = getFilteredLocalVoices(list);
  const pages = Math.max(1, Math.ceil(filtered.length / state.localPageSize));
  state.localPage = Math.max(1, Math.min(state.localPage || 1, pages));
  const pageList = filtered.slice((state.localPage - 1) * state.localPageSize, state.localPage * state.localPageSize);

  tbody.innerHTML = "";
  if (!pageList.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.className = "muted";
    td.textContent = query
      ? "没有匹配的音色"
      : (healthy ? "还没有音色，点右上角「+ 克隆新音色」造一个" : "服务没在线，音色库读不到");
    tr.appendChild(td);
    tbody.appendChild(tr);
  }

  pageList.forEach((v) => {
    const tr = document.createElement("tr");
    tr.dataset.id = v.id;
    const isCurrent = v.id === current;
    if (isCurrent) tr.className = "voice-row-current";

    const nameCell = document.createElement("td");
    const name = document.createElement("span");
    name.className = "voice-name";
    name.textContent = v.id;
    nameCell.appendChild(name);
    if (!v.saved) nameCell.appendChild(badge("仅内存", "warn"));

    const tagsCell = document.createElement("td");
    tagsCell.className = "voice-tags";
    const tagLabels = voiceMetaLabels(v);
    tagsCell.textContent = tagLabels.length ? tagLabels.slice(0, 4).join(" · ") : "—";
    if (tagLabels.length > 4) tagsCell.textContent += ` +${tagLabels.length - 4}`;
    if (tagLabels.length) tagsCell.title = tagLabels.join(" · ");

    const descCell = document.createElement("td");
    descCell.className = "voice-desc";
    descCell.textContent = v.description || "—";
    if (v.description) descCell.title = v.description;

    const secCell = document.createElement("td");
    secCell.className = "voice-sec";
    secCell.textContent = v.seconds ? `${v.seconds.toFixed(2)} s` : "—";

    const actCell = document.createElement("td");
    actCell.className = "voice-actions";
    const actGroup = document.createElement("div");
    actGroup.className = "voice-act-group";

    const useBtn = document.createElement("button");
    useBtn.type = "button";
    useBtn.className = isCurrent ? "tiny in-use-btn" : "tiny use-btn";
    useBtn.dataset.action = "use";
    useBtn.textContent = isCurrent ? "使用中" : "使用";
    useBtn.disabled = !healthy || isCurrent;

    const play = document.createElement("button");
    play.type = "button";
    play.className = "tiny";
    play.dataset.action = "preview";
    play.textContent = "试听";
    play.disabled = !healthy;

    const edit = document.createElement("button");
    edit.type = "button";
    edit.className = "tiny";
    edit.dataset.action = "edit";
    edit.textContent = "编辑";
    edit.disabled = !healthy;

    const del = document.createElement("button");
    del.type = "button";
    del.className = "tiny danger";
    del.dataset.action = "delete";
    del.textContent = "删除";
    del.disabled = !healthy || isCurrent;

    actGroup.append(play, edit, useBtn, del);
    actCell.appendChild(actGroup);

    tr.append(nameCell, tagsCell, descCell, secCell, actCell);
    tbody.appendChild(tr);
  });

  const info = $("local-page-info");
  if (info) info.textContent = `第 ${state.localPage} / ${pages} 页`;
  const first = $("local-first-btn");
  const prev = $("local-prev-btn");
  const next = $("local-next-btn");
  if (first) first.disabled = state.busy || state.localPage <= 1;
  if (prev) prev.disabled = state.busy || state.localPage <= 1;
  if (next) next.disabled = state.busy || state.localPage >= pages;

  // 试听区的音色下拉
  const select = $("preview-voice");
  const keep = select.value;
  select.innerHTML = "";
  if (!list.length) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "（没有可用音色）";
    select.appendChild(opt);
  }
  list.forEach((v) => {
    const opt = document.createElement("option");
    opt.value = v.id;
    opt.textContent = v.id === current ? `${v.id}（当前）` : v.id;
    select.appendChild(opt);
  });
  if (list.some((v) => v.id === keep)) select.value = keep;
  else if (list.some((v) => v.id === current)) select.value = current;
}

function fillVoiceOptions(select, list, current, currentName) {
  if (!select) return;
  const keep = select.value;
  select.innerHTML = "";
  if (!list.length) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "（没有可用音色）";
    select.appendChild(opt);
    return;
  }
  if (current && !list.some((v) => v.id === current)) {
    const opt = document.createElement("option");
    const missing = current === state.missingCloudVoice;
    opt.disabled = missing;
    opt.selected = missing;
    opt.value = missing ? "" : current;
    opt.textContent = missing ? currentName : `${currentName || current}（当前）`;
    select.appendChild(opt);
  }
  list.forEach((v) => {
    const opt = document.createElement("option");
    opt.value = v.id;
    opt.textContent = v.id === current ? `${v.name || v.id}（当前）` : (v.name || v.id);
    select.appendChild(opt);
  });
  if (list.some((v) => v.id === keep)) select.value = keep;
  else if (list.some((v) => v.id === current)) select.value = current;
}

function stopCloudPreview() {
  const audio = $("cloud-preview-audio");
  if (!audio) return;
  audio.pause();
  audio.currentTime = 0;
  audio.dataset.url = "";
  document.querySelectorAll("[data-cloud-preview]").forEach((btn) => {
    btn.textContent = "试听";
    btn.classList.remove("playing");
  });
}

function playCloudPreview(url, button) {
  const audio = $("cloud-preview-audio");
  if (!audio || !url) return;
  if (audio.dataset.url === url && !audio.paused) {
    stopCloudPreview();
    return;
  }
  stopCloudPreview();
  audio.dataset.url = url;
  if (audio.getAttribute("src") !== url || audio.error) audio.src = url;
  button.textContent = "加载中…";
  audio.play().then(() => {
    if (audio.dataset.url !== url) return;
    button.textContent = "停止";
    button.classList.add("playing");
  }).catch((err) => {
    if (err.name === "AbortError" || audio.dataset.url !== url) return;
    stopCloudPreview();
    toast(`试听失败：${err.message || err}`);
  });
}

function renderCloudVoices(payload) {
  stopCloudPreview();
  const list = (payload && payload.voices) || [];
  const hasLiveStatus = Boolean(state.status && state.status.config);
  const current = hasLiveStatus
    ? String(state.status.config.voice_id || "")
    : String((payload && payload.current) || "");
  state.cloudVoices = list;
  state.voices = list;
  state.voicesAt = Date.now();
  state.cloudPage = Number(payload && payload.page) || state.cloudPage || 1;
  state.cloudHasMore = Boolean(payload && payload.has_more);
  if (state.cloudHasMore && payload && payload.next_page_token) {
    state.cloudPageTokens[state.cloudPage + 1] = payload.next_page_token;
  } else {
    delete state.cloudPageTokens[state.cloudPage + 1];
  }

  updateNavBadges(
    state.cloudVoiceType === "default" && state.officialBuffer.length
      ? state.officialBuffer.length
      : list.length
  );

  const tbody = $("cloud-voice-body");
  if (!tbody) return;
  tbody.innerHTML = "";
  if (!list.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 4;
    td.className = "muted";
    td.textContent = state.cloudVoiceType === "personal"
      ? "还没有自己克隆的音色。可前往左侧「音色克隆」创建，保存后回到这里刷新。"
      : (state.officialError
        ? "官方音色加载失败，请点「刷新音色」重试"
        : "这一页没有官方音色");
    tr.appendChild(td);
    tbody.appendChild(tr);
  }
  list.forEach((v) => {
    const tr = document.createElement("tr");
    tr.dataset.id = v.id;
    const isCurrent = v.id === current;
    if (isCurrent) tr.className = "voice-row-current";
    const nameCell = document.createElement("td");
    const strong = document.createElement("strong");
    strong.textContent = v.name || v.id;
    nameCell.appendChild(strong);
    const idCell = document.createElement("td");
    idCell.className = "voice-id";
    idCell.textContent = v.id;
    const sourceCell = document.createElement("td");
    const source = document.createElement("span");
    source.className = "tag";
    source.textContent = v.origin || "云端";
    sourceCell.appendChild(source);
    const actCell = document.createElement("td");
    actCell.className = "voice-actions";
    const actGroup = document.createElement("div");
    actGroup.className = "voice-act-group";
    if (v.preview_url) {
      const previewBtn = document.createElement("button");
      previewBtn.type = "button";
      previewBtn.className = "tiny";
      previewBtn.dataset.cloudPreview = v.preview_url;
      previewBtn.textContent = "试听";
      actGroup.appendChild(previewBtn);
    }
    const use = document.createElement("button");
    use.type = "button";
    use.className = isCurrent ? "tiny in-use-btn" : "tiny use-btn";
    use.dataset.cloudUse = v.id;
    use.textContent = isCurrent ? "使用中" : "使用";
    use.disabled = isCurrent;
    actGroup.appendChild(use);
    actCell.appendChild(actGroup);
    tr.append(nameCell, idCell, sourceCell, actCell);
    tbody.appendChild(tr);
  });

  const currentItem = list.find((v) => v.id === current);
  if (currentItem && currentItem.name) state.cloudVoiceName = currentItem.name;
  const currentName = current && current === state.missingCloudVoice
    ? "当前音色已不在个人库，请重新选择"
    : state.cloudVoiceName || (state.status && state.status.voice_name) || "";
  $("cloud-current-voice").textContent = currentName || current || "未配置";
  fillVoiceOptions($("cloud-voice-select"), list, current, currentName);
  fillVoiceOptions($("preview-voice"), list, current, currentName);
  if ($("sidebar-current-voice")) {
    $("sidebar-current-voice").textContent = currentName || current || "未配置";
  }
  if (state.cloudVoiceType === "personal") {
    state.cloneVoicesPayload = { ...(payload || {}), voices: list, current };
    state.cloneVoicesAt = payloadTime(payload);
    setCloneStatus(cacheNotice(payload) || "克隆音色已更新");
  }
  const info = $("cloud-page-info");
  if (info) info.textContent = `第 ${state.cloudPage} 页`;
  const prev = $("cloud-prev-btn");
  const next = $("cloud-next-btn");
  const first = $("cloud-first-btn");
  if (first) first.disabled = state.busy || state.cloudPage <= 1;
  if (prev) prev.disabled = state.busy || state.cloudPage <= 1;
  if (next) next.disabled = state.busy || !state.cloudHasMore;
}

function setCloneStatus(text) {
  const node = $("cloud-voice-status");
  if (!node) return;
  node.textContent = text || "云端音色加载受网络波动或官方服务器影响，可能较慢，请耐心等待。";
}

function formatUpdateTime(ts) {
  if (!ts) return "";
  const diff = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diff < 10) return "刚刚更新";
  if (diff < 60) return `${diff} 秒前更新`;
  return `${Math.floor(diff / 60)} 分钟前更新`;
}

function payloadTime(data) {
  return Date.now() - (data?.age || 0) * 1000;
}
function cacheNotice(data) {
  if (!data?.cached) return "";
  const reason = data.revalidate ? "正在后台更新" : data.message || "已加载缓存";
  return reason + " · " + formatUpdateTime(payloadTime(data));
}
async function libraryPage(params, current, paint) {
  const data = await apiGet("voices", params);
  if (!data?.revalidate || !current()) return data;
  paint(data);
  setCloneStatus(cacheNotice(data));
  return apiGet("voices", { ...params, wait: "1" });
}

async function fetchCloneVoices(force = false, search = "", changed = false) {

  if (!state.status || state.status.backend !== "cloud" || !cloudReady(state.status)) {
    state.clonePendingEntry = Boolean(
      state.status && state.status.backend === "cloud"
    );
    return;
  }
  const version = ++state.personalVersion;
  state.voicesLoading = false;
  state.cloneLoading = true;
  state.clonePendingEntry = false;
  setCloneStatus("正在查询克隆音色…");
  try {
    const payload = await libraryPage({
      page: 1,
      page_size: state.cloudPageSize,
      search,
      voice_type: "personal",
      refresh: force ? "1" : "0",
      changed: changed ? "1" : "0",
    }, () => version === state.personalVersion, data => {
      if (state.cloudVoiceType === "personal") renderCloudVoices({...data, filtered: Boolean(search)});
    });
    if (version !== state.personalVersion) return;
    if (!payload || payload.error) {
      const reason = (payload && payload.message) || "克隆音色查询失败";
      setCloneStatus(
        state.cloneVoicesPayload
          ? `${reason}（上次更新：${formatUpdateTime(state.cloneVoicesAt)}）`
          : reason
      );
      return;
    }
    const current = getLiveVoiceId(payload.current);
    // 只在完整的个人库中判断缺失，避免把官方预设、分页和搜索结果误判为删除。
    if (payload.voices.some(v => v.id === current)) {
      state.missingCloudVoice = "";
    } else if (current && !search && !payload.has_more && !payload.cached &&
               state.cloneVoicesPayload?.voices?.some(v => v.id === current)) {
      state.missingCloudVoice = current;
    }
    state.cloneVoicesPayload = { ...payload, current, filtered: Boolean(search) };
    state.cloneVoicesAt = payloadTime(payload);
    if (state.cloudVoiceType === "personal") {
      renderCloudVoices(state.cloneVoicesPayload);
    } else {
      setCloneStatus(cacheNotice(payload) || `克隆音色已更新 · ${formatUpdateTime(state.cloneVoicesAt)}`);
    }
  } catch (err) {
    if (version !== state.personalVersion) return;
    setCloneStatus(
      state.cloneVoicesPayload
        ? `查询失败，显示上次结果（${formatUpdateTime(state.cloneVoicesAt)}）`
        : "克隆音色查询失败，请手动刷新"
    );
  } finally {
    if (version === state.personalVersion) state.cloneLoading = false;
    refreshReturnedLibrary();
  }
}

function officialPageSlice(page) {
  const start = (Math.max(1, page) - 1) * state.cloudPageSize;
  return state.officialBuffer.slice(start, start + state.cloudPageSize);
}

function renderOfficialPage(page) {
  const target = Math.max(1, page);
  const start = (target - 1) * state.cloudPageSize;
  const slice = officialPageSlice(target);
  const hasMore = start + slice.length < state.officialBuffer.length || state.officialHasMore;
  state.officialPage = target;
  renderCloudVoices({
    voices: slice,
    current: (state.status?.config?.voice_id) || "",
    page: target,
    has_more: hasMore,
    next_page_token: "",
  });
  state.officialPage = target;
  state.cloudHasMore = hasMore;
  if (state.officialNotice) {
    setCloneStatus(state.officialNotice);
  } else if (!slice.length && !state.officialHasMore) {
    setCloneStatus("这一页没有官方音色");
  } else {
    setCloneStatus(
      `官方音色已加载 ${state.officialBuffer.length} 条 · 第 ${target} 页`
    );
  }
}

async function fetchOfficialChunk(reset = false, force = false) {
  if (state.officialLoading && !reset) return false;
  if (!state.status || state.status.backend !== "cloud" || !cloudReady(state.status)) {
    setCloneStatus("云端 API 暂不可达，稍后再试");
    return false;
  }
  if (!reset && !state.officialHasMore) return false;
  const query = ($("cloud-voice-search")?.value || "").trim();
  if (!reset && query !== state.officialQuery) {
    return fetchOfficialChunk(true);
  }
  const version = ++state.officialVersion;
  state.officialLoading = true;
  setCloneStatus("正在查询官方音色（首批 50 条）…");
  try {
    const params = {
      page: 1,
      page_size: 50,
      search: query,
      voice_type: "default",
      refresh: force ? "1" : "0",
    };
    if (!reset && state.officialNextToken) {
      params.next_page_token = state.officialNextToken;
    }
    const applyPage = data => {
      if (reset) {
        state.officialBuffer = [];
        state.officialQuery = query;
        state.officialPage = 1;
      }
      const seen = new Set(state.officialBuffer.map(v => v.id));
      for (const item of data.voices || []) {
        if (item?.id && !seen.has(item.id)) {
          seen.add(item.id);
          state.officialBuffer.push(item);
        }
      }
      state.officialNextToken = data.next_page_token || "";
      state.officialHasMore = Boolean(data.has_more);
      if (reset) state.officialAt = payloadTime(data);
      state.officialError = Boolean(data.message);
      state.officialNotice = data.message || data.revalidate ? cacheNotice(data) : "";
      renderOfficialPage(state.officialPage);
    };
    const payload = await libraryPage(params, () => version === state.officialVersion,
      data => { if (reset) applyPage(data); });
    if (version !== state.officialVersion) return false;
    if (!payload || payload.error) {
      state.officialError = true;
      const reason = (payload && payload.message) || "官方音色查询失败";
      if (state.officialBuffer.length && query === state.officialQuery) renderOfficialPage(state.officialPage);
      else if (!state.officialBuffer.length) {
        state.officialPage = 1;
        state.cloudHasMore = false;
        renderCloudVoices({
          voices: [],
          current: (state.status?.config?.voice_id) || "",
          page: 1,
          has_more: false,
          next_page_token: "",
        });
      }
      setCloneStatus(reason);
      return false;
    }
    applyPage(payload);
    return true;
  } catch (err) {
    if (version !== state.officialVersion) return false;
    state.officialError = true;
    if (!state.officialBuffer.length) {
      state.officialPage = 1;
      state.cloudHasMore = false;
      renderCloudVoices({
        voices: [],
        current: (state.status?.config?.voice_id) || "",
        page: 1,
        has_more: false,
        next_page_token: "",
      });
    }
    setCloneStatus("官方音色查询失败，请点「刷新音色」重试");
    return false;
  } finally {
    if (version === state.officialVersion) state.officialLoading = false;
  }
}

async function loadOfficialVoices(force = false) {
  const query = ($("cloud-voice-search")?.value || "").trim();
  if (!force && state.officialBuffer.length && query === state.officialQuery) {
    renderOfficialPage(state.officialPage || 1);
    if (!state.officialError && Date.now() - state.officialAt < 1800000) return;
  }
  await fetchOfficialChunk(true, force);
}

async function goOfficialPage(page) {
  const target = Math.max(1, page);
  const start = (target - 1) * state.cloudPageSize;
  if (start >= state.officialBuffer.length && state.officialHasMore) {
    if (!await fetchOfficialChunk(false) || state.cloudVoiceType !== "default") return;
  }
  if (start < state.officialBuffer.length) {
    renderOfficialPage(target);
  } else {
    setCloneStatus("没有更多官方音色了");
  }
}

function refreshReturnedLibrary() {
  if (!state.libraryRefreshPending || document.hidden || state.cloneLoading || state.voicesLoading) return;
  if (state.status?.backend !== "cloud" || !cloudReady(state.status)) return;
  state.libraryRefreshPending = false;
  const personal = state.cloudVoiceType === "personal";
  if (personal) state.cloudPageTokens = {};
  fetchCloneVoices(true, personal ? $("cloud-voice-search").value.trim() : "", true);
}

function schedulePageEnter() {
  if (!state.initialized) return;
  clearTimeout(state.entryTimer);
  state.entryTimer = setTimeout(async () => {
    if (document.hidden) return;
    if (state.libraryOpened) {
      state.libraryOpened = false;
      state.libraryRefreshPending = true;
    }
    await refresh();
    if (!state.status) return;
    if (!state.demoMode) loadTags();
    if (state.status.backend !== "cloud") {
      await loadVoices(true);
    }
  }, 300);
}

async function loadVoices(force, page, refreshFlag) {
  if (state.voicesLoading && !force) return;
  if (state.busy && !force) return;
  const fresh = Date.now() - state.voicesAt < 12000;
  if (!force && fresh) return;
  if (!force && !refreshFlag && Date.now() < state.voicesCooldownUntil) return;
  const cloud = state.status && state.status.backend === "cloud";
  const targetPage = page || state.cloudPage || 1;
  const token = cloud ? (state.cloudPageTokens[targetPage] || "") : "";
  const version = ++state.personalVersion;
  state.cloneLoading = false;
  state.voicesLoading = true;
  try {
    const payload = cloud ? await libraryPage({
      page: targetPage,
      page_size: state.cloudPageSize,
      search: ($("cloud-voice-search")?.value || "").trim(),
      voice_type: state.cloudVoiceType,
      next_page_token: token,
      refresh: refreshFlag ? "1" : "0",
    }, () => version === state.personalVersion, data => renderCloudVoices({
      ...data, filtered: Boolean($("cloud-voice-search").value.trim()),
    })) : await apiGet("voices");
    if (version !== state.personalVersion) return;
    if (cloud) {
      if (payload?.error) {
        setCloneStatus(
          `${payload.message || "查询失败"}（上次更新：${formatUpdateTime(state.cloneVoicesAt)}）`
        );
        return;
      }
      renderCloudVoices({ ...payload, filtered: Boolean($("cloud-voice-search").value.trim()) });
    } else {
      renderVoices(payload);
    }
  } catch (err) {
    if (version !== state.personalVersion) return;
    state.voicesCooldownUntil = Date.now() + 10000;
    if (cloud) {
      if (state.cloudVoiceType === "personal" && state.cloneVoicesPayload) {
        setCloneStatus(`查询失败，显示上次结果（${formatUpdateTime(state.cloneVoicesAt)}）`);
        return;
      }
      renderCloudVoices({ voices: [], current: "", page: state.cloudPage });
    } else {
      renderVoices({ voices: [], current: "" });
    }
  } finally {
    if (version === state.personalVersion) state.voicesLoading = false;
    refreshReturnedLibrary();
  }
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("读不出这个文件"));
    reader.readAsDataURL(file);
  });
}

/* ------------------------------------------------------------ 本地克隆逻辑 */

let localClonePreviewReady = false;
let localClonePreviewSnapshot = "";
let localCloneSavedId = "";
let localCloneSourceUrl = "";

function setLocalCloneStatus(text) {
  const node = $("clone-status");
  if (node) node.textContent = text || "";
}

// Keep the original audio element for automatic playback and the mini player.
function createResultPlayer(audio) {
  const preview = audio.id === "preview-audio";
  const card = document.createElement("div");
  card.className = "result-player tool-row";
  card.innerHTML = `
    <small>${preview ? "合成试听" : "克隆试听"}</small>
    <button type="button" class="ghost tiny">播放</button>
    <div class="result-track">
      <div class="candidate-wave" aria-hidden="true"></div>
      <input type="range" min="0" max="1000" value="0" aria-label="试听进度" disabled>
    </div>
    <small class="result-time"></small>
    <button type="button" class="ghost tiny">下载 WAV</button>`;
  audio.after(card);
  const [play, download] = card.querySelectorAll("button");
  const wave = card.querySelector(".candidate-wave");
  const seek = card.querySelector("input");
  const time = card.querySelector(".result-time");
  const sync = () => {
    const duration = Number.isFinite(audio.duration) ? audio.duration : 0;
    play.textContent = audio.paused || audio.ended ? "播放" : "暂停";
    seek.disabled = !duration;
    seek.value = duration ? Math.round(audio.currentTime / duration * 1000) : 0;
    wave.style.setProperty("--played", seek.value / 10 + "%");
    if (duration) time.textContent = duration.toFixed(1) + " 秒";
    seek.setAttribute("aria-valuetext", audio.currentTime.toFixed(1) + " 秒，共 " + time.textContent);
  };
  for (const event of ["play","pause","ended","timeupdate","loadedmetadata","seeked"]) {
    audio.addEventListener(event, sync);
  }
  play.onclick = () => {
    if (!audio.paused) return audio.pause();
    audio.play().catch(err => {
      if (err.name !== "AbortError") toast("这条音频无法播放");
    });
  };
  seek.oninput = () => {
    if (Number.isFinite(audio.duration)) audio.currentTime = audio.duration * seek.valueAsNumber / 1000;
    sync();
  };
  download.onclick = () => {
    const link = document.createElement("a");
    link.href = audio.src;
    link.download = "breeze-" + (preview ? "preview" : "clone") + "-" + Date.now() + ".wav";
    link.click();
  };
  new ResizeObserver(() => drawWave(wave)).observe(wave);
  return card;
}

function showResultAudio(audio, result) {
  const card = audio.parentElement.querySelector(".result-player") || createResultPlayer(audio);
  const wave = card.querySelector(".candidate-wave");
  wave.replaceChildren();
  wave.peaks = result.peaks;
  wave.style.setProperty("--played", "0%");
  card.querySelector(".result-time").textContent = result.seconds ? result.seconds.toFixed(1) + " 秒" : "";
  const seek = card.querySelector("input");
  seek.disabled = true;
  seek.value = 0;
  audio.controls = false;
  audio.hidden = false;
  audio.src = "data:audio/wav;base64," + result.audio_b64;
  drawWave(wave);
}

function resetLocalClonePlayer() {
  const audio = $("clone-preview-audio");
  if (!audio) return;
  audio.pause();
  audio.removeAttribute("src");
  audio.hidden = true;
  audio.load();
}

let localCloneVersion = 0, cloudCloneVersion = 0;
function invalidateLocalClonePreview(resetSaved = true) {
  localCloneVersion++;
  localClonePreviewReady = false;
  localClonePreviewSnapshot = "";
  if (resetSaved) localCloneSavedId = "";
  resetLocalClonePlayer();
  const save = $("clone-btn");
  if (save) {
    save.disabled = true;
    save.textContent = "保存音色";
  }
}

function localCloneNeedFile() {
  const input = $("clone-file");
  const file = input && input.files && input.files[0];
  if (!file) {
    toast("先选一段 WAV 音频");
    return null;
  }
  if (!/\.wav$/i.test(file.name)) {
    toast("目前只支持 WAV，先转成 wav 再传");
    return null;
  }
  if (file.size > 5 * 1024 * 1024) {
    toast("音频太大了（上限 5 MB）");
    return null;
  }
  return file;
}

async function clonePreview() {
  const file = localCloneNeedFile();
  if (!file) return;
  const refText = $("clone-text").value.trim();
  if (!refText) return toast("要填这段音频里说的每一个字");

  invalidateLocalClonePreview();
  const version = localCloneVersion;
  const generate = $("clone-generate-btn");
  const save = $("clone-btn");
  if (generate) generate.disabled = true;
  if (save) save.disabled = true;
  setLocalCloneStatus("正在生成预览，首次编码可能需要几秒…");

  try {
    const audioB64 = await fileToBase64(file);
    if (version !== localCloneVersion) return;
    const res = await apiPost("voice_preview", {
      audio_b64: audioB64,
      ref_text: refText,
    });
    if (version !== localCloneVersion) return;
    if (!res.ok) {
      setLocalCloneStatus(res.message || "预览生成失败");
      toast(res.message || "预览生成失败");
      return;
    }
    if (!checkCandidate(res)) throw Error("克隆试听音频异常，请重新生成");
    remember("clone",{name:$("clone-name").value},[{audio_b64:res.audio_b64, peaks:res.peaks, seconds:res.seconds}]);
    localClonePreviewReady = true;
    localClonePreviewSnapshot = refText;
    const audio = $("clone-preview-audio");
    showResultAudio(audio, res);
    audio.play().catch(() => {});
    if (save) {
      save.disabled = false;
      save.textContent = "保存音色";
    }
    setLocalCloneStatus("预览已生成，确认满意后再保存音色");
  } catch (err) {
    if (version !== localCloneVersion) return;
    setLocalCloneStatus(`预览生成失败：${err.message || err}`);
    toast(`出错了：${err.message || err}`);
  } finally {
    if (generate) generate.disabled = false;
    if (save && localClonePreviewReady) save.disabled = false;
  }
}

async function applyLocalCloneVoice() {
  if (!localCloneSavedId) return;
  const btn = $("clone-btn");
  if (btn) btn.disabled = true;
  try {
    const res = await apiPost("voice", { voice_id: localCloneSavedId });
    if (!res.ok) {
      toast(res.message || "切换音色失败");
      return;
    }
    $("clone-file").value = "";
    $("clone-name").value = "";
    $("clone-text").value = "";
    $("clone-desc").value = "";
    invalidateLocalClonePreview();
    setLocalCloneStatus("已设为当前音色");
    await refresh();
    await loadVoices(true, undefined, true);
  } catch (err) {
    toast(`出错了：${err.message || err}`);
  } finally {
    if (btn && !localCloneSavedId) btn.disabled = true;
  }
}

async function cloneVoice() {
  const fields = ["clone-file","clone-name","clone-text","clone-desc","clone-generate-btn","clone-btn"];
  fields.forEach(id => $(id).disabled = true);
  try { await commitLocalClone(); }
  finally {
    fields.forEach(id => $(id).disabled = false);
    $("clone-btn").disabled = !localClonePreviewReady && !localCloneSavedId;
  }
}

async function commitLocalClone() {
  if (localCloneSavedId) return applyLocalCloneVoice();

  const file = localCloneNeedFile();
  if (!file) return;
  const name = $("clone-name").value.trim();
  const refText = $("clone-text").value.trim();
  const desc = $("clone-desc").value.trim();

  if (!/^[A-Za-z0-9_-]{1,64}$/.test(name)) {
    return toast("名称只能用英文、数字、- 和 _");
  }
  if (!refText) return toast("要填这段音频里说的每一个字");
  if (!localClonePreviewReady || localClonePreviewSnapshot !== refText) {
    return toast("先生成预览，确认效果后再保存");
  }

  const btn = $("clone-btn");
  const generate = $("clone-generate-btn");
  if (btn) btn.disabled = true;
  if (generate) generate.disabled = true;
  setLocalCloneStatus("正在保存音色…");

  try {
    const audioB64 = await fileToBase64(file);
    const res = await apiPost("voice_add", {
      name,
      ref_text: refText,
      description: desc,
      audio_b64: audioB64,
    });
    if (!res.ok) {
      setLocalCloneStatus(res.message || "克隆失败");
      toast(res.message || "克隆失败");
      return;
    }
    localCloneSavedId = String(res.voice?.id || name);
    if (btn) {
      btn.textContent = "设为当前音色";
    }
    setLocalCloneStatus("音色已保存，点「设为当前音色」应用");
    toast(res.message || "音色已保存");
    await loadVoices(true, undefined, true);
  } catch (err) {
    setLocalCloneStatus(`保存失败：${err.message || err}`);
    toast(`出错了：${err.message || err}`);
  } finally {
    if (generate) generate.disabled = false;
    if (btn && !localCloneSavedId) btn.disabled = true;
  }
}

/* ------------------------------------------------------------ 云端克隆逻辑 */

let cloudClonePreview = null;
let cloudCloneSourceUrl = "";

function setCloudCloneStatus(text) {
  const node = $("cloud-clone-status");
  if (node) node.textContent = text || "";
}

function resetCloudClonePlayer() {
  const audio = $("cloud-clone-audio");
  if (audio) {
    audio.pause();
    audio.removeAttribute("src");
    audio.hidden = true;
    audio.load();
  }
}

function previewCloudCloneSource() {
  const fileInput = $("cloud-clone-file");
  const file = fileInput.files && fileInput.files[0];
  if (!file) return toast("先选一段 WAV 音频");
  resetCloudClonePlayer();
  if (cloudCloneSourceUrl) URL.revokeObjectURL(cloudCloneSourceUrl);
  cloudCloneSourceUrl = URL.createObjectURL(file);
  const audio = $("cloud-clone-audio");
  audio.hidden = false;
  audio.controls = true;
  audio.src = cloudCloneSourceUrl;
  audio.play().catch(() => toast("这个音频无法播放"));
  setCloudCloneStatus("正在播放：原参考音频");
}

async function generateCloudClonePreview() {
  const fileInput = $("cloud-clone-file");
  const file = fileInput.files && fileInput.files[0];
  const name = $("cloud-clone-name").value.trim();
  const languageCode = $("cloud-clone-language").value;
  if (!file) return toast("先选一段 WAV 音频");
  if (!/\.wav$/i.test(file.name)) return toast("目前只支持 WAV，先转成 wav 再传");
  if (file.size > 5 * 1024 * 1024) return toast("官方克隆参考音频上限约 5 MB");
  if (!name) return toast("先填音色名称");

  const version = ++cloudCloneVersion;
  const btn = $("cloud-clone-preview-btn");
  btn.disabled = true;
  btn.textContent = "生成中…";
  $("cloud-clone-save-btn").disabled = true;
  $("cloud-clone-save-btn").textContent = "保存音色";
  setCloudCloneStatus("正在请求官方生成临时音色，可能需要几十秒…");
  resetCloudClonePlayer();
  cloudClonePreview = null;
  try {
    const audioB64 = await fileToBase64(file);
    if (version !== cloudCloneVersion) return;
    const res = await apiPost("cloud_clone_preview", {
      name,
      language_code: languageCode,
      audio_b64: audioB64,
    });
    if (version !== cloudCloneVersion) return;
    if (!res.ok) {
      setCloudCloneStatus(res.message || "官方克隆预览失败");
      return;
    }
    cloudClonePreview = { ...res, language: languageCode };
    if (res.requires_verification) {
      setCloudCloneStatus("请先到官方页面完成验证，再点「已验证，保存音色」。");
      const link = document.createElement("button");
      link.className = "ghost";
      link.textContent = "前往官网验证";
      link.onclick = () => $("cloud-clone-link").click();
      $("cloud-clone-status").append(link);
      $("cloud-clone-save-btn").textContent = "已验证，保存音色";
      $("cloud-clone-save-btn").disabled = false;
      return;
    }
    if (!checkCandidate(cloudClonePreview)) {
      showMissingCloneAudio("预览已生成，暂未取得音频。可直接保存或仅获取试听。");
      $("cloud-clone-save-btn").disabled = false;
      $("cloud-clone-save-btn").textContent = "保存音色";
      return;
    }
    remember("clone",{name:$("cloud-clone-name").value},[{audio_b64:res.audio_b64, peaks:cloudClonePreview.peaks, seconds:cloudClonePreview.seconds}]);
    showResultAudio($("cloud-clone-audio"), cloudClonePreview);
    $("cloud-clone-save-btn").disabled = false;
    $("cloud-clone-save-btn").textContent = "保存音色";
    setCloudCloneStatus("预览已生成，试听满意后点「保存音色」。");
  } catch (err) {
    if (version !== cloudCloneVersion) return;
    setCloudCloneStatus(`生成失败：${err.message || err}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "生成预览";
  }
}

async function fetchExistingAudio(preview, button, clone) {
  if (!preview || preview.fetching || preview.expired) return;
  const current = () => clone ? cloudClonePreview === preview : state.designPreviews.includes(preview);
  const status = clone ? setCloudCloneStatus : designSetStatus;
  preview.fetching = button.disabled = true;
  button.textContent = "获取中…";
  try {
    const data = await apiPost("cloud_preview_audio", {preview_id: preview.preview_id});
    if (!current()) return;
    if (!data.ok || !data.audio_b64) throw new Error(data.message || "试听音频仍不可用");
    const stats = candidateStats(data.audio_b64);
    if (!stats) throw new Error("试听音频异常，已保留原候选");
    Object.assign(preview, stats, {audio_b64:data.audio_b64, audio_unavailable:false});
    if (clone) {
      remember("clone",{name:$("cloud-clone-name").value},[{audio_b64:data.audio_b64, peaks:preview.peaks, seconds:preview.seconds}]);
      showResultAudio($("cloud-clone-audio"), preview);
    } else if (owner) {
      const scope = owner;
      pendingHistory = pendingHistory.then(() => historyCall("attach", {
        preview_id:preview.preview_id, audio_b64:data.audio_b64, ...stats
      }, scope)).catch(() => toast("已获取试听，但未能更新历史"));
    }
    status("已获取原候选的试听音频");
  } catch (err) {
    if (current()) {
      if (clone) showMissingCloneAudio(err.message);
      else status(err.message || "获取试听失败，已保留原候选");
    }
  } finally {
    preview.fetching = false;
    if (!clone && current()) designRenderCandidates();
  }
}

function showMissingCloneAudio(message) {
  setCloudCloneStatus(message + " ");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "tiny";
  button.textContent = "重新获取试听";
  button.onclick = () => fetchExistingAudio(cloudClonePreview, button, true);
  $("cloud-clone-status").append(button);
}

function previewExpired(error) {
  return error?.expired || /(?:预览|preview).*(?:过期|失效|expired)/i.test(error?.message || "");
}

async function saveCloudClonePreview() {
  const fields = ["cloud-clone-file","cloud-clone-name","cloud-clone-language","cloud-clone-preview-btn","cloud-clone-source-btn"];
  fields.forEach(id => $(id).disabled = true);
  try { await commitCloudClone(); }
  finally {
    fields.forEach(id => $(id).disabled = false);
    const btn = $("cloud-clone-save-btn");
    btn.disabled = !cloudClonePreview;
    btn.textContent = cloudClonePreview?.saved_voice_id ? "设为当前音色" :
      cloudClonePreview?.requires_verification ? "已验证，保存音色" : "保存音色";
  }
}

async function commitCloudClone() {
  if (!cloudClonePreview || !cloudClonePreview.preview_id) {
    return toast("先生成预览");
  }
  const previewObj = cloudClonePreview;
  const name = $("cloud-clone-name").value.trim();
  const languageCode = previewObj.language;
  if (!name) return toast("先填音色名称");
  const btn = $("cloud-clone-save-btn");

  // 第二步：已保存过，再点一次设为当前音色。
  if (previewObj.saved_voice_id) {
    btn.disabled = true;
    btn.textContent = "切换中…";
    try {
      const res = await apiPost("voice", { voice_id: previewObj.saved_voice_id });
      if (!res.ok) {
        setCloudCloneStatus(res.message || "设为当前音色失败");
        return;
      }
      setCloudCloneStatus(res.message || "已设为当前音色");
      cloudClonePreview = null;
      resetCloudClonePlayer();
      $("cloud-clone-file").value = "";
      $("cloud-clone-name").value = "";
      await refresh();
      resetLibraryRequests();
      state.cloudVoiceType = "personal";
      document.querySelectorAll("[data-cloud-type]").forEach((tab) => {
        tab.classList.toggle("on", tab.dataset.cloudType === "personal");
      });
      await fetchCloneVoices(true);
    } catch (err) {
      setCloudCloneStatus(`切换失败：${err.message || err}`);
    } finally {
      btn.disabled = !cloudClonePreview;
      btn.textContent = "设为当前音色";
    }
    return;
  }

  // 第一步：只保存到官方账号，不自动切换。
  btn.disabled = true;
  btn.textContent = "保存中…";
  setCloudCloneStatus("正在保存到官方账号…");
  try {
    const res = await apiPost("cloud_clone_save", {
      preview_id: previewObj.preview_id,
      name,
      language_code: languageCode,
    });
    if (!res.ok) {
      if (previewExpired(res)) cloudClonePreview = null;
      setCloudCloneStatus(res.message || "保存失败");
      return;
    }
    previewObj.saved_voice_id = res.voice_id;
    btn.textContent = "设为当前音色";
    await fetchCloneVoices(true);
    setCloudCloneStatus(
      `已保存到账号：${name}。确认后点「设为当前音色」。`
    );
  } catch (err) {
    if (previewExpired(err)) cloudClonePreview = null;
    setCloudCloneStatus(`保存失败：${err.message || err}`);
  } finally {
    if (!previewObj.saved_voice_id) {
      btn.disabled = !cloudClonePreview;
      btn.textContent = "保存音色";
    }
  }
}

/* ------------------------------------------------------------ 删除与试听 */

async function deleteVoice(id) {
  if (!window.confirm(`删除音色 ${id}？\n会从服务里移除，并尝试删掉 .breeze 文件。`)) return;
  setBusy(true, `正在删除 ${id}…`);
  try {
    const res = await apiPost("voice_delete", { id });
    toast(res.message || (res.ok ? "已删除" : "删除失败"));
  } catch (err) {
    toast(`出错了：${err.message || err}`);
  } finally {
    setBusy(false);
    await refresh();
    await loadVoices(true, undefined, true);
  }
}

async function preview(resample = false, sourceBtn = null) {
  const text = $("preview-text").value.trim();
  const info = scanEvents(text);
  if (info.size > 60) return toast("试听正文最多 60 字");
  if (info.count > 6) return toast("最多插入 6 个声音事件");
  const scope = owner;
  if (!text) return toast("先写点要读的内容");
  const voice = $("preview-voice").value || "";
  const speed = Math.max(0.5, Math.min(2.0, Number($("preview-speed").value || 1.0)));
  const pitch = Math.max(-12, Math.min(12, Number($("preview-pitch").value || 0)));

  const btn = $("preview-btn");
  const resampleBtn = $("preview-resample-btn");
  btn.disabled = true;
  btn.textContent = "合成中…";
  if (resampleBtn) resampleBtn.disabled = true;
  if (sourceBtn) {
    sourceBtn.disabled = true;
    sourceBtn.textContent = "合成中…";
  }

  try {
    const meta = {
      text,
      voice_id: voice,
      speed,
      pitch,
      style_preset: state.status?.backend === "cloud" ? "auto" : $("preview-style").value || "",
      custom_instruction: $("preview-instruction").value.trim(),
      resample: Boolean(resample),
    };
    const res = await apiPost("preview",meta);
    if (scope !== owner) return;
    if (!res.ok) {
      toast(res.message || "合成失败");
      return;
    }
    if (!checkCandidate(res)) throw Error("试听音频异常，请重新合成");
    showReading(res.reading);
    remember("preview",meta,[{audio_b64:res.audio_b64, peaks:res.peaks, seconds:res.seconds}],scope);
    const audio = $("preview-audio");
    if ($("mini-player-label")) {
      $("mini-player-label").textContent = `正在试听：${voice || "默认音色"}`;
    }
    miniPlayerDismissed = false;
    showResultAudio(audio, res);
    audio.play().catch(() => {});
    syncMiniPlayerDock();
  } catch (err) {
    toast(`出错了：${err.message || err}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "合成试听";
    if (resampleBtn) resampleBtn.disabled = false;
    if (sourceBtn) {
      sourceBtn.disabled = false;
      sourceBtn.textContent = "试听";
    }
  }
}

function previewLocalFile() {
  const fileInput = $("clone-file");
  const file = fileInput && fileInput.files && fileInput.files[0];
  if (!file) return toast("先选一段 WAV 音频");
  if (localCloneSourceUrl) URL.revokeObjectURL(localCloneSourceUrl);
  localCloneSourceUrl = URL.createObjectURL(file);
  const audio = $("clone-preview-audio");
  audio.hidden = false;
  audio.controls = true;
  audio.src = localCloneSourceUrl;
  audio.play().catch(() => {});
  setLocalCloneStatus("正在播放：原参考音频");
}

/* ------------------------------------------------------------------ 状态渲染 */

function applyCloudVoiceTab() {
  document.querySelectorAll("[data-cloud-type]").forEach((btn) => {
    btn.classList.toggle("on", btn.dataset.cloudType === state.cloudVoiceType);
  });
}

function renderCloudKeyField(st) {
  const input = $("cloud-api-key-input");
  const saveBtn = $("cloud-api-key-save-btn");
  const editBtn = $("cloud-api-key-edit-btn");
  const cancelBtn = $("cloud-api-key-cancel-btn");
  if (!input || !saveBtn || !editBtn || !cancelBtn) return;
  const configured = Boolean(st.api_key_configured);
  if (state.keyEditing) {
    input.readOnly = false;
    input.classList.remove("masked");
    saveBtn.hidden = false;
    editBtn.hidden = true;
    cancelBtn.hidden = !configured;
    return;
  }
  if (configured) {
    input.value = st.api_key_masked || "已配置";
    input.readOnly = true;
    input.classList.add("masked");
    saveBtn.hidden = true;
    editBtn.hidden = false;
    cancelBtn.hidden = true;
  } else {
    if (document.activeElement !== input) input.value = "";
    input.readOnly = false;
    input.classList.remove("masked");
    saveBtn.hidden = false;
    editBtn.hidden = true;
    cancelBtn.hidden = true;
  }
}

function renderCloudStatus(st) {
  renderCloudKeyField(st);
  applyCloudVoiceTab();
  $("cloud-api").textContent = st.api || "—";
  $("cloud-key-state").textContent = st.api_key_configured ? "API Key · 已配置" : "API Key · 未配置";
  const current = (st.config && st.config.voice_id) || "";
  if (state.cloneVoicesPayload && state.cloneVoicesPayload.current !== current) {
    state.cloneVoicesPayload = { ...state.cloneVoicesPayload, current };
    if (state.cloudVoiceType === "personal") {
      renderCloudVoices(state.cloneVoicesPayload);
    }
  }
  if (st.voice_name) state.cloudVoiceName = st.voice_name;
  if (current !== state.missingCloudVoice) state.missingCloudVoice = "";
  const displayVoice = state.missingCloudVoice
    ? "当前音色已不在个人库，请重新选择"
    : st.voice_name || state.cloudVoiceName || current || "未配置";
  $("cloud-current-voice").textContent = displayVoice;
  if ($("sidebar-current-voice")) $("sidebar-current-voice").textContent = displayVoice;

  $("preview-hint").textContent = cloudReady(st)
    ? "云端合成 · 与插件共用语气、语速、音调、音量"
    : "云端 API 暂不可达，试听可能失败";
  $("preview-style-field").hidden = true;
  $("preview-instruction-label").textContent =
    "自定义语气指令（留空则由插件自动分析）";
  $("cloud-voice-select").disabled = state.busy || !cloudReady(st);
  $("cloud-test-btn").disabled = state.busy;
  $("cloud-refresh-btn").disabled = state.busy;

  const libraryLink = $("cloud-library-link");
  if (st.cloud_voice_library_url && libraryLink) {
    libraryLink.dataset.url = st.cloud_voice_library_url;
  }
  const cloneLink = $("cloud-clone-link");
  if (st.cloud_clone_url && cloneLink) {
    cloneLink.dataset.url = st.cloud_clone_url;
  }

  const styleSelect = $("preview-style");
  ensureStylePresets(styleSelect, st.presets);
  if (!state.previewDefaultsApplied) {
    styleSelect.value = (st.defaults && st.defaults.style_preset) || "auto";
    if (!styleSelect.value) styleSelect.value = "auto";
    if (!$("preview-instruction").value && st.defaults) {
      $("preview-instruction").value = st.defaults.custom_instruction || "";
    }
    state.previewDefaultsApplied = true;
  }

  const missing = [];
  if (!st.api_key_configured) missing.push("设置里还没填 Breeze Blue API Key");
  if (!current) missing.push("设置里还没填云端 voice_id");
  if (missing.length) banner(missing.join(" · "));
  else if (st.connection_state === "unstable") banner("最近一次连接检查未通过，仍可使用已有音色和手动操作。");
  else if (st.connection_state === "config") banner("云端鉴权未通过，请检查密钥和访问权限。");
  else if (!st.healthy) banner("云端连接连续异常，已保留上次音色列表。");
  else banner("");

  if (state.libraryRefreshPending) {
    refreshReturnedLibrary();
  } else if (st.healthy && state.initialized && state.clonePendingEntry) {
    state.clonePendingEntry = false;
    fetchCloneVoices(false);
  }
  state.wasHealthy = Boolean(st.healthy);
}


/* ------------------------------------------------------------ 云端音色设计 */
// 根据容器的实际像素宽度重采样，切换侧栏时保持波形线宽不变。
// null 表示音频损坏。空统计表示不绘制波形，仍交给浏览器播放。
function candidateStats(base64) {
  if (typeof base64 !== "string" || !base64) return null;
  let bytes;
  try {
    bytes = Uint8Array.from(atob(base64), c => c.charCodeAt(0));
  } catch { return null; }
  const view = new DataView(bytes.buffer);
  const u32 = offset => view.getUint32(offset, true);
  const u16 = offset => view.getUint16(offset, true);
  const tag = offset => String.fromCharCode(...bytes.subarray(offset, offset + 4));
  if (bytes.length <= 44 || tag(0) !== "RIFF" || tag(8) !== "WAVE" ||
      u32(4) + 8 > bytes.length || u32(4) < 37) return null;
  // 仅为标准单声道 PCM16 计算波形，其他布局保留原音频。
  if (tag(12) !== "fmt ") return ["LIST", "JUNK", "bext"].includes(tag(12)) ? {} : null;
  const rate = u32(24), channels = u16(22), align = u16(32);
  if (!rate || !channels || !align || u32(16) < 16 || u32(16) + 20 > u32(4) + 8) return null;
  if (u32(16) !== 16) return {};
  if (tag(36) !== "data") return ["LIST", "JUNK", "fact", "bext", "cue "].includes(tag(36)) ? {} : null;
  const length = u32(40);
  if (!length || length + 44 > u32(4) + 8) return null;
  if (u16(20) !== 1) return {};
  if (!u16(34) || align !== channels * Math.ceil(u16(34) / 8) || length % align) return null;
  if (channels !== 1 || u16(34) !== 16) return {};
  try {
    const pcm = new Int16Array(bytes.buffer, 44, length / 2);
    const peaks = [];
    const step = Math.max(1, Math.ceil(pcm.length / 512));
    for (let i = 0; i < pcm.length; i += step) {
      let peak = 0;
      for (let j = i; j < Math.min(i + step, pcm.length); j++) peak = Math.max(peak, Math.abs(pcm[j]));
      peaks.push(peak);
    }
    const max = Math.max(1, ...peaks);
    return { seconds: pcm.length / rate, peaks: peaks.map(p => p / max) };
  } catch { return {}; }
}

function checkCandidate(item) {
  const stats = candidateStats(item.audio_b64);
  delete item.peaks;
  delete item.seconds;
  if (stats) {
    Object.assign(item, stats);
    item.audio_unavailable = false;
    return true;
  }
  delete item.audio_b64;
  item.audio_unavailable = true;
  return false;
}

function drawWave(wave) {
  const peaks = wave.peaks;
  const count = Math.max(1, Math.floor(wave.clientWidth / 4));
  if (!Array.isArray(peaks) || !peaks.length || peaks.length > 512 ||
      !peaks.every(v => Number.isFinite(v) && v >= 0 && v <= 1) ||
      count === wave.childElementCount) return;
  const bars = document.createDocumentFragment();
  for (let i = 0; i < count; i++) {
    const a = Math.floor(i * peaks.length / count);
    const b = Math.ceil((i + 1) * peaks.length / count);
    const bar = document.createElement("i");
    bar.style.height = Math.round(2 + 28 * Math.max(0, ...peaks.slice(a, b))) + "px";
    bars.append(bar);
  }
  wave.replaceChildren(bars);
}

function watchCandidates(box, audio, activeIndex) {
  function update() {
    const index = activeIndex();
    box.querySelectorAll(".candidate-wave").forEach(wave => {
      drawWave(wave);
      const progress = Number(wave.dataset.slot) === index && audio.duration ? audio.currentTime / audio.duration : 0;
      wave.style.setProperty("--played", (progress * 100) + "%");
    });
  }
  audio.addEventListener("timeupdate", update);
  new ResizeObserver(update).observe(box);
  return update;
}

function candidateContent(card, p, i, selected, locked, playing, local) {
  const title = "候选 0" + (i + 1);
  const available = p.audio_b64 && !p.audio_unavailable;
  card.innerHTML = `
    <div class="design-candidate-top">
      <button class="ld-select" data-design-pick="${i}" aria-label="选择${title}" aria-pressed="${selected}"><span class="design-radio"></span></button>
      <div class="design-candidate-info"><strong>${title}</strong><small></small></div>
      <button class="design-lock ${locked ? 'locked' : ''}" data-design-lock="${i}" aria-pressed="${locked}">
        <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10" width="14" height="11" rx="3"/><path d="M8 10V7a4 4 0 0 1 8 0${locked ? 'v3' : ''}"/></svg>
        ${locked ? '已锁定' : '锁定'}
      </button>
    </div>
    ${available ? `<div class="candidate-player">
      <button class="design-play" data-design-play="${i}" aria-label="试听${title}">${playing ? 'Ⅱ' : '▶'}</button>
      <div class="candidate-wave" data-slot="${i}" aria-hidden="true"></div>
      <span class="candidate-time"></span>
    </div>` : '<small class="design-audio-missing">暂无音频，可凭预览 ID 保存</small>'}`;
  card.querySelector(".design-candidate-info small").textContent = local ? "Seed " + p.seed : p.trait || "候选声线";
  if (available) {
    const wave = card.querySelector(".candidate-wave");
    wave.peaks = p.peaks;
    card.querySelector(".candidate-time").textContent = Number.isFinite(p.seconds) && p.seconds > 0 ? p.seconds.toFixed(1) + "s" : "";
  }
}



const updateCloudWaves = watchCandidates($("design-candidates"), $("design-audio"), () => state.designPlaying);
function candidateTools(card, i, filename) {
  card.insertAdjacentHTML("beforeend", `<div class="ld-tools">
          <button class="ghost tiny" data-reuse>复用参数</button>
          <button class="ghost tiny" data-redo="${i}">重新生成</button>
          <a title="下载 WAV"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/></svg>WAV</a>
        </div>`);
  card.querySelector("a").download = filename + ".wav";
}

function reuseCloudDesign(p) {
  $("design-language").value = p.language;
  $("design-language").dispatchEvent(new Event("change"));
  $("design-style").value = p.style || "auto";
  $("design-description").value = p.params.voice_description;
  $("design-text").value = p.params.text;
  designCharCount();
  designSetStatus("已复用该候选的描述、台词、语种和风格");
}

function designCharCount() {
  const desc = $("design-description");
  const text = $("design-text");
  if ($("design-description-count") && desc) {
    $("design-description-count").textContent = `${desc.value.length} / 500 字符`;
  }
  if ($("design-text-count") && text) {
    $("design-text-count").textContent = `${text.value.length} / 500 字符`;
  }
}

function designSetStatus(text) {
  const node = $("design-status");
  if (node) node.textContent = text || "";
}

function designUpdateButtons() {
  const busy = state.designBusy || !cloudReady(state.status);
  const has = state.designPreviews.length > 0;
  if ($("design-generate-btn")) $("design-generate-btn").disabled = busy;
  if ($("design-optimize-btn")) $("design-optimize-btn").disabled = busy;
  if ($("design-regenerate-btn")) $("design-regenerate-btn").disabled = busy || !has;
  $("design-candidates").querySelectorAll(".design-candidate").forEach(card => {
    const p = state.designPreviews[Number(card.dataset.index)];
    if (!p) return;
    card.querySelector("[data-reuse]").disabled = state.designBusy || !p.params?.voice_description;
    card.querySelector("[data-redo]").disabled = busy || state.designLocked.has(p.preview_id);
  });
  if ($("design-save-btn")) {
    const { saved, expired } = state.designPreviews[state.designSelected] || {};
    $("design-save-btn").disabled = busy || state.designSelected < 0 || saved === true || Boolean(expired);
    $("design-save-btn").textContent = expired ? "已过期" : saved ? "已保存" : "保存音色";
  }
}

function designSetBusy(busy, label) {
  state.designBusy = busy;
  designUpdateButtons();
  if (label) designSetStatus(label);
}

function designRenderCandidates() {
  const box = $("design-candidates");
  if (!box) return;
  const list = state.designPreviews || [];
  if ($("design-result-count")) {
    $("design-result-count").textContent = list.length ? `${list.length} 条试听` : "0 条试听";
  }
  if (!list.length) {
    box.innerHTML = '<div class="design-empty">还没有候选音色，填写描述后点击「生成」</div>';
    designUpdateButtons();
    return;
  }
  box.innerHTML = "";
  list.forEach((preview, index) => {
    const locked = state.designLocked.has(preview.preview_id);
    const unavailable = preview.audio_unavailable || !preview.audio_b64 ||
      (!preview.peaks && !checkCandidate(preview));
    const card = document.createElement("div");
    card.className = "design-candidate" +
      (index === state.designSelected ? " selected" : "") +
      (locked ? " locked" : "");
    card.dataset.index = String(index);
    candidateContent(card, preview, index, index === state.designSelected, locked, index === state.designPlaying, false);
    if (unavailable && !preview.expired && preview.preview_id) {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "tiny fetch-preview";
      retry.dataset.fetchPreview = String(index);
      retry.disabled = Boolean(preview.fetching);
      retry.textContent = preview.fetching ? "获取中…" : "重新获取试听";
      card.querySelector(".design-audio-missing").replaceWith(retry);
    }
    if (preview.expired) {
      card.querySelector(".design-lock").disabled = true;
      card.querySelector("small").textContent = "已过期，请重新生成";
    }
    candidateTools(card, index, "breeze-cloud-" + (index + 1));
    const download = card.querySelector("a");
    if (unavailable) download.remove();
    else download.href = "data:audio/wav;base64," + preview.audio_b64;
    card.querySelector("[data-redo]").title = "按当前设置仅重新生成这一条，可能消耗云端额度";
    box.appendChild(card);
  });
  updateCloudWaves();
  designUpdatePlayButtons();
  designUpdateButtons();
}

function designUpdatePlayButtons() {
  updateCloudWaves();
  document.querySelectorAll("#design-candidates .design-play").forEach((btn) => {
    const index = Number(btn.dataset.designPlay);
    btn.textContent = state.designPlaying === index ? "⏸" : "▶";
  });
}

function designSelect(index) {
  if (index < 0 || index >= state.designPreviews.length) return;
  if (state.designPlaying !== index) {
    $("design-audio").pause();
    state.designPlaying = -1;
  }
  state.designSelected = index;
  designRenderCandidates();
  const preview = state.designPreviews[index];
  designSetStatus(`已选择候选 0${index + 1} · ${preview.expired ? "已过期，请重新生成" : preview.saved ? "已保存到云端" : "待确认保存"}`);
}

function designToggleLock(index) {
  if (state.designBusy) return;
  const preview = state.designPreviews[index];
  if (!preview || preview.expired) return;
  if (state.designLocked.has(preview.preview_id)) {
    state.designLocked.delete(preview.preview_id);
    designSetStatus("已解除锁定");
  } else {
    state.designLocked.add(preview.preview_id);
    designSetStatus("已锁定该候选；重新生成时会保留");
  }
  designRenderCandidates();
}

function designPlay(index) {
  const preview = state.designPreviews[index];
  const audio = $("design-audio");
  if (!preview || !audio) return;
  if (preview.audio_unavailable || !preview.audio_b64) {
    toast("这条候选暂时没有试听音频，但仍可保存预览 ID");
    return;
  }
  designSelect(index);
  if (state.designPlaying === index && !audio.paused) {
    audio.pause();
    state.designPlaying = -1;
    designUpdatePlayButtons();
    return;
  }
  audio.pause();
  audio.src = `data:${preview.mime || "audio/wav"};base64,${preview.audio_b64}`;
  state.designPlaying = index;
  designUpdatePlayButtons();
  audio.play().catch(err => {
    if (err.name === "AbortError" || state.designPlaying !== index) return;
    state.designPlaying = -1;
    designUpdatePlayButtons();
    if (err.name === "NotSupportedError" && state.designPreviews[index] === preview) {
      preview.audio_unavailable = true;
      delete preview.audio_b64;
      delete preview.peaks;
      delete preview.seconds;
      designRenderCandidates();
    }
    toast("这条候选音频无法播放");
  });
}

async function designGenerate(initial = true, single = null) {
  if (state.designBusy) return;
  const target = state.designPreviews[single];
  if (single !== null && (!target || state.designLocked.has(target.preview_id))) return;
  if (!state.status || state.status.backend !== "cloud") {
    toast("音色设计当前只支持云端模式");
    return;
  }
  const description = $("design-description").value.trim();
  const line = $("design-text");
  if (!line.value.trim()) {
    line.value = line.dataset.sample;
    designCharCount();
  }
  const text = line.value.trim();
  if (description.length < 3 || description.length > 500) {
    toast("音色描述需在 3~500 个字符之间");
    return;
  }
  if (text.length < 3 || text.length > 500) {
    toast("试听台词需在 3~500 个字符之间");
    return;
  }
  const desired = Math.max(1, Math.min(3, Number($("design-count").value) || 3));
  const language = $("design-language").value || "zh";
  const locked = state.designPreviews.filter(p => state.designLocked.has(p.preview_id));
  const needed = single === null ? desired - locked.length : 1;
  if (needed <= 0) {
    toast("全部候选都已锁定，先解除一条再重新生成");
    return;
  }
  designSetBusy(true, initial ? "正在生成候选音色，官方生成可能需要几分钟，请耐心等待…" : "正在重新生成候选音色，请稍候…");
  const started = Date.now();
  const timer = setInterval(() => designSetStatus("正在生成候选音色，已等待 " +
    Math.floor((Date.now() - started) / 1000) + " 秒…"), 1000);
  try {
    const scope = owner;
    const style = $("design-style").value || "auto";
    const res = await apiPost("cloud_design_preview", {
      voice_description: description,
      text,
      language_code: language,
      style: $("design-style").value || "auto",
      preview_count: needed,
    });
    if (!res.ok) {
      designSetStatus(res.message || "音色设计预览失败");
      toast(res.message || "音色设计预览失败");
      return;
    }
    if (scope !== owner) return;
    const fresh = (res.previews || []).map(p => ({ ...p, language, style, params:{voice_description:description,text} }));
    if (!fresh.length) return designSetStatus("没有生成可用的候选，已保留上次结果");
    const combined = [];
    if (target) {
      if (state.designPreviews[single] !== target) return;
      combined.push(...state.designPreviews);
      combined[single] = fresh[0];
    } else {
      const remaining = [...fresh];
      for (const old of state.designPreviews) {
        if (locked.includes(old)) combined.push(old);
        else if (remaining.length) combined.push(remaining.shift());
      }
      combined.push(...remaining);
    }
    $("design-audio").pause();
    const previous = state.designPreviews[state.designSelected];
    state.designPreviews = combined;
    state.designSelected = single ?? combined.indexOf(locked.includes(previous) ? previous : fresh[0]);
    state.designPlaying = -1;
    designRenderCandidates();
    remember("design",{selected:state.designSelected,language,description,text,style},
      combined.map(p=>({...p,locked:state.designLocked.has(p.preview_id)})),scope);
    designSetStatus(
      target ? `已重新生成候选 0${single + 1}，其余候选已保留`
        : `已生成 ${combined.length} 条候选音色，点击卡片试听对比后可保存`
    );
    if (res.message) toast(res.message);
  } catch (err) {
    designSetStatus(`生成失败：${err.message || err}`);
    toast(`出错了：${err.message || err}`);
  } finally {
    clearInterval(timer);
    designSetBusy(false);
  }
}

const designPresets = [
  { zh: "温和低沉的青年女声，语速偏慢，尾音略带呼吸感，像深夜电台的主持人。", en: "A young woman with a warm low voice, unhurried rhythm and a soft, airy finish, like a late-night radio host." },
  { zh: "成熟沉稳的男声，中低音饱满，吐字清晰，节奏从容，像在讲述一段往事。", en: "A mature male narrator with a rich low register, clear diction and a measured pace." },
  { zh: "明亮清澈的年轻女声，语调轻快，带着笑意和好奇，像在分享一个好消息。", en: "A bright young woman with a clear, lively voice and a curious, smiling delivery." },
];

function bindDesignPresets(selector, input, language, count) {
  document.querySelectorAll(selector).forEach((btn, i) => {
    btn.onclick = () => {
      input.value = designPresets[i][language.value];
      count();
      input.focus();
    };
  });
  let previous = language.value;
  language.addEventListener("change", () => {
    const preset = designPresets.find(p => p[previous] === input.value);
    if (preset) input.value = preset[language.value];
    previous = language.value;
    count();
  });
}

async function optimizeDesign(input, language, count, setBusy, status) {
  const description = input.value.trim();
  const language_code = language.value;
  if (!description) return toast("先写一些声音特征");
  if (description.length > 300) return toast("AI 优化支持最多 300 字，请先精简描述");
  setBusy(true);
  status("正在调用聊天模型优化描述…");
  try {
    const res = await apiPost("design_optimize_prompt", { description, language_code });
    if (!res.ok) throw new Error(res.message || "描述优化失败");
    if (input.value.trim() !== description || language.value !== language_code) {
      return status("描述或语种已更改，已保留当前输入");
    }
    input.value = res.description;
    count();
    status("描述已优化，可继续编辑");
  } catch (err) {
    status(err.message);
    toast(err.message);
  } finally {
    setBusy(false);
  }
}

function openDesignSaveModal() {
  if (state.designSelected < 0 || !state.designPreviews[state.designSelected]) {
    toast("请先选择一条候选音色");
    return;
  }
  const preview = state.designPreviews[state.designSelected];
  const langLabel = Array.from($("design-language").options).find(o => o.value === preview.language)?.textContent;
  $("design-audio").pause();
  state.designPlaying = -1;
  designUpdatePlayButtons();
  const audio = $("design-save-audio");
  audio.hidden = !preview.audio_b64;
  if (!audio.hidden) audio.src = "data:audio/wav;base64," + preview.audio_b64;
  $("design-save-confirm").disabled = false;
  $("design-save-current").checked = false;
  $("design-save-message").textContent = preview.audio_b64 ? "可再次试听确认，保存后将写入个人云端音色库。" : "暂无试听音频，确认后将凭预览 ID 保存到云端。";
  $("design-save-modal").hidden = false;
  document.querySelector(".workspace").inert = $("sidebar").inert = true;
  if ($("design-save-candidate")) {
    $("design-save-candidate").textContent = `候选 0${state.designSelected + 1}${preview.trait ? `（${preview.trait}）` : ""}`;
  }
  if ($("design-save-language")) $("design-save-language").textContent = langLabel;
  if ($("design-save-name")) {
    $("design-save-name").value = "";
    $("design-save-name").focus();
  }
}

function closeDesignSaveModal() {
  if ($("design-save-cancel").disabled) return;
  $("design-save-audio").pause();
  $("design-save-modal").hidden = true;
  document.querySelector(".workspace").inert = $("sidebar").inert = false;
  $("design-save-btn").focus();
}

async function saveDesignVoice() {
  const name = $("design-save-name").value.trim();
  if (!name || name.length > 80) {
    toast("音色名称需要 1~80 个字符");
    $("design-save-name").focus();
    return;
  }
  if (state.designSelected < 0 || !state.designPreviews[state.designSelected]) {
    toast("请先选择一条候选音色");
    return;
  }
  const preview = state.designPreviews[state.designSelected];
  const language = preview.language;
  const setCurrent = Boolean($("design-save-current").checked);
  const btn = $("design-save-confirm");
  const message = $("design-save-message");
  const fields = $("design-save-modal").querySelectorAll("button,input");
  if (btn.disabled || preview.saved || preview.expired) return;
  fields.forEach(node => node.disabled = true);
  message.textContent = "正在保存到云端…";
  let result = "";
  try {
    const res = await apiPost("cloud_clone_save", { preview_id: preview.preview_id, name, language_code: language });
    if (!res.ok) throw res;
    preview.saved = true;
    markHistory(preview);
    result = "已保存到云端：" + name;
    if (setCurrent && res.voice_id) {
      try {
        const applied = await apiPost("voice", { voice_id: res.voice_id });
        if (!applied.ok) throw new Error(applied.message || "请到音色管理中切换");
        result += "，已设为默认音色";
      } catch (err) { result += "，切换默认音色失败：" + err.message; }
    }
  } catch (err) {
    if (previewExpired(err)) {
      preview.expired = true;
      markHistory(preview);
      state.designLocked.delete(preview.preview_id);
      designRenderCandidates();
      designSetStatus("候选已过期，请重新生成");
    }
    message.textContent = err.message || "保存失败，请先检查音色库";
    return;
  } finally {
    fields.forEach(node => node.disabled = false);
    btn.disabled = Boolean(preview.expired);
  }
  closeDesignSaveModal();
  designUpdateButtons();
  designSetStatus(result);
  toast(result);
  await refresh();
  await fetchCloneVoices(true);
}

function initDesignUI() {
  const language = $("design-language");
  const line = $("design-text");
  const samples = {
    zh: line.defaultValue,
    en: "The night has grown quiet. I hope my voice can keep you company for a little while. Close your eyes, take a slow breath, and let the day slip away. Good night, and sweet dreams.",
  };
  const drafts = new Map();
  let activeLanguage = language.value;
  line.dataset.sample = samples[activeLanguage];
  if (line.value === samples.zh) line.value = samples[activeLanguage];
  language.addEventListener("change", () => {
    drafts.set(activeLanguage, line.value.trim() ? line.value : samples[activeLanguage]);
    activeLanguage = language.value;
    line.dataset.sample = samples[activeLanguage];
    line.value = drafts.get(activeLanguage) ?? samples[activeLanguage];
    designCharCount();
  });
  ["design-description", "design-text"].forEach((id) => {
    const node = $(id);
    if (node) node.addEventListener("input", designCharCount);
  });
  bindDesignPresets("[data-design-preset]", $("design-description"), language, designCharCount);
  const candidates = $("design-candidates");
  if (candidates) {
    candidates.addEventListener("click", (e) => {
      const tools = e.target.closest(".ld-tools");
      if (tools) {
        const index = Number(tools.parentElement.dataset.index);
        if (e.target.closest("[data-reuse]")) reuseCloudDesign(state.designPreviews[index]);
        if (e.target.closest("[data-redo]")) designGenerate(false, index);
        return;
      }
      const retry = e.target.closest("[data-fetch-preview]");
      if (retry) {
        const preview = state.designPreviews[Number(retry.dataset.fetchPreview)];
        fetchExistingAudio(preview, retry, false);
        return;
      }
      const lock = e.target.closest("[data-design-lock]");
      if (lock) {
        designToggleLock(Number(lock.dataset.designLock));
        return;
      }
      const play = e.target.closest("[data-design-play]");
      if (play) {
        designPlay(Number(play.dataset.designPlay));
        return;
      }
      const pick = e.target.closest("[data-design-pick]");
      const card = e.target.closest(".design-candidate");
      if (pick) {
        designSelect(Number(pick.dataset.designPick));
        return;
      }
      if (card) designSelect(Number(card.dataset.index));
    });
  }
  const audio = $("design-audio");
  if (audio) {
    audio.addEventListener("ended", () => {
      state.designPlaying = -1;
      designUpdatePlayButtons();
    });
  }
  if ($("design-generate-btn")) {
    $("design-generate-btn").addEventListener("click", () => designGenerate(true));
  }
  if ($("design-regenerate-btn")) {
    $("design-regenerate-btn").addEventListener("click", () => designGenerate(false));
  }
  if ($("design-optimize-btn")) {
    $("design-optimize-btn").addEventListener("click", () =>
      optimizeDesign($("design-description"), language, designCharCount, designSetBusy, designSetStatus)
    );
  }
  if ($("design-save-btn")) {
    $("design-save-btn").addEventListener("click", openDesignSaveModal);
  }
  for (const id of ["design-save-close", "design-save-cancel"]) {
    if ($(id)) $(id).addEventListener("click", closeDesignSaveModal);
  }
  if ($("design-save-confirm")) {
    $("design-save-confirm").addEventListener("click", saveDesignVoice);
  }
  if ($("design-save-modal")) {
    $("design-save-modal").addEventListener("click", (e) => {
      if (e.target === $("design-save-modal")) closeDesignSaveModal();
    });
  }
  designCharCount();
  designUpdateButtons();
}

/* 本地音色设计。每个候选持有独立的台词、参数与 WAV 快照。 */
function initLocalDesign() {
  const el = (id) => $("ld-" + id);
  const exampleLines = { zh: "海面上的月光很亮，风也慢慢停了。今天过得怎么样？我想和你说一声晚安。", en: "The moon is bright tonight, and the wind has finally settled. How was your day?" };
  const verifyLines = { zh: "今天有什么有趣的事吗？慢慢说吧，我在听呢。", en: "Tell me something interesting about your day. I'm listening." };
  const player = el("player");
  const status = (message) => { el("status").textContent = message; };
  const message = (value) => { el("message").textContent = value; };
  const customKeys = ["temperature", "top_k", "top_p", "repetition_penalty"];
  let slots = [], selected = null, playing = null, busy = false, stop = false;
  let online = false, verifying = false, verified = false, saving = false;
  let language = "zh";

  function showDialog(open) {
    el("dialog").hidden = !open;
    document.querySelector(".workspace").inert = open;
    $("sidebar").inert = open;
  }

  function controls() {
    el("inputs").disabled = busy;
    el("generate").disabled = !online;
    el("redo").disabled = busy || !online || !slots.length;
    el("make").disabled = busy || !online || !selected;
    el("confirm-fields").disabled = saving || verifying;
    el("save").disabled = saving || verifying || !verified || !online;
    el("verify").disabled = !online;
    el("close").disabled = el("cancel").disabled = verifying || saving;
    el("candidates").querySelectorAll("[data-redo]").forEach(btn => {
      btn.disabled = busy || !online || slots[btn.dataset.redo].locked;
    });
  }

  function updateStatus(cloud, offline) {
    online = !cloud && !offline;
    el("offline").hidden = !offline;
    if (cloud) {
      stop = true;
      player.pause();
      el("original").pause();
      el("verified").pause();
      if (!el("dialog").hidden) showDialog(false);
    }
    controls();
  }

  function counters() {
    for (const id of ["desc", "text"]) {
      el(id + "-count").textContent = el(id).value.length + " / " + el(id).maxLength + " 字符";
    }
  }
  el("text").value = exampleLines.zh;
  el("lang").onchange = () => {
    const next = el("lang").value;
    if (el("text").value === exampleLines[language]) el("text").value = exampleLines[next];
    language = next;
    counters();
  };
  bindDesignPresets("#local-design .design-preset", el("desc"), el("lang"), counters);
  el("desc").oninput = el("text").oninput = counters;
  counters();

  function showSettings() {
    const mode = el("mode").value;
    el("sampling").hidden = mode !== "custom";
    el("seed").disabled = mode === "random";
    el("seed").required = mode === "fixed";
    if (mode === "random") el("seed").value = "";
    el("summary").textContent = "CFG " + el("cfg").value + " · " +
      (el("seed").value ? "种子 " + el("seed").value : "随机种子");
  }
  el("mode").onchange = () => {
    if (el("mode").value === "fixed" && !el("seed").value) el("seed").value = selected?.seed ?? 42;
    if (el("mode").value !== "random") el("advanced").open = true;
    showSettings();
  };
  el("slider").oninput = () => { el("cfg").value = el("slider").value; showSettings(); };
  el("cfg").oninput = () => { el("slider").value = el("cfg").value; showSettings(); };
  el("seed").oninput = showSettings;
  el("reset").onclick = () => {
    el("mode").value = "random";
    el("advanced").querySelectorAll("input").forEach(n => { n.value = n.defaultValue; });
    showSettings();
  };
  showSettings();

  async function post(endpoint, body) {
    const res = await apiPost(endpoint, body);
    if (!res.ok) throw new Error(res.message || "请求失败");
    return res;
  }
  el("optimize").onclick = () => optimizeDesign(
    el("desc"), el("lang"), counters, value => { busy = value; controls(); }, status
  );

  const updateWaves = watchCandidates(el("candidates"), player, () => slots.indexOf(playing));
  const src = p => "data:audio/wav;base64," + p.audio_b64;
  function reuse(p) {
    el("lang").value = p.lang;
    el("lang").dispatchEvent(new Event("change"));
    el("desc").value = p.params.voice_description;
    el("text").value = p.ref_text;
    el("cfg").value = el("slider").value = p.params.cfg_scale;
    el("seed").value = p.seed;
    el("mode").value = p.params.top_k ? "custom" : "fixed";
    for (const key of customKeys) el(key).value = p.params[key] ?? el(key).defaultValue;
    const kept = slots.filter(slot => slot.locked).length;
    el("count").value = Math.min(3, kept + 1);
    el("advanced").open = true;
    counters();
    showSettings();
    status(kept === 3 ? "参数已带入，请先解锁一条候选" : "已带入描述、台词和参数，可微调后生成一条新样音。");
  }
  function render() {
    const box = el("candidates");
    box.replaceChildren();
    if (!slots.length) box.innerHTML = '<div class="design-empty">填写描述或选择上方示例，生成第一段样音</div>';
    slots.forEach((p, i) => {
      const card = document.createElement("div");
      box.append(card);
      card.className = "design-candidate" + (p === selected ? " selected" : "") + (p.locked ? " locked" : "");
      const title = "候选 0" + (i + 1);
      if (!p.audio_b64) {
        card.classList.add("ld-waiting");
        card.textContent = title + " · " + p.notice;
        if (!busy) {
          const retry = document.createElement("button");
          retry.className = "ghost tiny";
          retry.dataset.redo = i;
          retry.textContent = "重新生成";
          retry.onclick = () => generate(i);
          card.append(retry);
        }
        return;
      }
      candidateContent(card, p, i, p === selected, p.locked, playing === p, true);
      candidateTools(card, i, "breeze-" + p.seed);
      card.querySelector("a").href = src(p);
      card.onclick = e => {
        if (e.target.closest("button:not(.ld-select),a")) return;
        if (playing !== p) { player.pause(); playing = null; }
        selected = p;
        render();
      };
      const lock = card.querySelector(".design-lock");
      lock.disabled = busy;
      lock.onclick = () => { p.locked = !p.locked; render(); };
      card.querySelector("[data-reuse]").disabled = busy;
      card.querySelector("[data-reuse]").onclick = () => reuse(p);
      card.querySelector("[data-redo]").onclick = () => generate(i);
      card.querySelector(".design-play").onclick = () => {
        selected = p;
        player.pause();
        if (playing === p) playing = null;
        else {
          playing = p;
          player.src = src(p);
          player.play().catch(err => {
            if (playing === p && err.name !== "AbortError") { playing = null; render(); toast("样音无法播放"); }
          });
        }
        render();
      };
      if (p.notice) {
        const note = document.createElement("small");
        note.textContent = p.notice;
        card.append(note);
      }
    });
    updateWaves();
    controls();
  }
  player.onpause = () => { if (player.paused && playing) { playing = null; render(); } };
  player.onended = () => { playing = null; render(); };

  async function generate(single) {
    if (busy || !online) return;
    const params = { voice_description: el("desc").value.trim(), text: el("text").value.trim() };
    if (params.voice_description.length < 3) return toast("请填写至少 3 字的音色描述");
    if (params.text.length < 2) return toast("请填写至少 2 字的试听台词");
    const keys = el("mode").value === "custom" ? customKeys : [];
    for (const id of ["cfg", "seed", ...keys]) {
      if (!el(id).checkValidity()) {
        el("advanced").open = true;
        el(id).reportValidity();
        return;
      }
    }
    params.cfg_scale = Number(el("cfg").value);
    for (const key of keys) params[key] = Number(el(key).value);
    const seed = el("seed").value;
    const count = Number(el("count").value);
    if (single === undefined) {
      const locked = slots.filter(p => p.locked);
      if (locked.length >= count) return toast("请先解锁一条候选，或增加候选数量");
      if (slots.length !== count) {
        slots = [...locked, ...slots.filter(p => !p.locked)].slice(0, count);
        while (slots.length < count) slots.push({});
      }
    }
    const queue = slots.filter((p, i) => !p.locked && (single === undefined || i === single));
    if (!queue.length) return;
    if (!slots.includes(selected)) selected = null;
    if (!slots.includes(playing)) { player.pause(); playing = null; }
    busy = true;
    stop = false;
    el("stop").hidden = queue.length < 2;
    el("stop").disabled = false;
    queue.forEach(p => { p.notice = "等待生成"; });
    let success = 0;
    try {
      for (const [offset, old] of queue.entries()) {
        if (stop) break;
        const index = slots.indexOf(old);
        old.notice = "正在生成…";
        status("正在生成第 " + (offset + 1) + " / " + queue.length + " 条样音…");
        render();
        try {
          const res = await post("local_design_preview", {
            ...params, seed: seed === "" ? null : (Number(seed) + (single !== undefined && old.baseSeed !== seed ? 0 : index)) % 2147483648,
          });
          const next = { ...res, baseSeed: seed, params, lang: language };
          if (!checkCandidate(next)) throw new Error("试听音频异常，请重新生成");
          slots[index] = next;
          if (playing === old) { player.pause(); playing = null; }
          if (!selected || selected === old) selected = next;
          success++;
        } catch (err) {
          old.notice = (old.audio_b64 ? "已保留原样音 · " : "") + err.message;
        }
      }
    } finally {
      for (const p of slots) if (p.notice === "等待生成") p.notice = p.audio_b64 ? "" : "已停止";
      if (success) {
        const items = slots.filter(p=>p.audio_b64);
        remember("design",{selected:items.indexOf(selected),description:params.voice_description,seed,mode:el("mode").value},items,"local");
      }
      busy = false;
      el("stop").hidden = true;
      status((stop ? "后续生成已停止，" : "") + "本次生成 " + success + " / " + queue.length + " 条样音");
      render();
    }
  }
  el("generate").onclick = el("redo").onclick = () => generate();
  el("stop").onclick = () => {
    stop = true;
    el("stop").disabled = true;
    status("当前样音完成后停止");
  };

  function invalidate() {
    verified = false;
    el("verified").pause();
    el("verified").hidden = true;
    message("请先生成验证试听。保存时将用原始样音克隆，效果可能有所变化。");
    controls();
  }
  el("transcript").oninput = el("line").oninput = invalidate;
  el("make").onclick = () => {
    const p = selected;
    player.pause();
    playing = null;
    render();
    el("original-label").textContent = "原始样音 · 候选 0" + (slots.indexOf(p) + 1) + " · " + p.seconds.toFixed(1) + " 秒";
    el("original").src = src(p);
    el("transcript").value = p.ref_text;
    el("line").value = verifyLines[p.lang];
    el("id").value = "";
    el("note").value = p.params.voice_description;
    el("tags").value = ["温柔", "低沉", "明亮", "清澈", "沉稳", "气声", "电台", "旁白", "活泼"]
      .filter(tag => p.params.voice_description.includes(tag)).join(", ");
    el("current").checked = false;
    invalidate();
    showDialog(true);
    el("close").focus();
  };
  function close() {
    if (saving || verifying) return;
    showDialog(false);
    el("original").pause();
    el("verified").pause();
    el("make").focus();
  }
  el("close").onclick = el("cancel").onclick = close;
  el("dialog").onclick = e => { if (e.target === el("dialog")) close(); };
  document.addEventListener("keydown", e => {
    if (!el("dialog").hidden && e.key === "Escape") close();
  });
  el("original").onplay = () => el("verified").pause();
  el("verified").onplay = () => el("original").pause();
  const reference = () => ({ audio_b64: selected.audio_b64, ref_text: el("transcript").value.trim() });
  el("verify").onclick = async () => {
    const verify_text = el("line").value.trim();
    if (!reference().ref_text || verify_text.length < 2 || verify_text === reference().ref_text) {
      return message("请填写准确的参考台词，并用另一句台词验证");
    }
    verifying = true;
    invalidate();
    message("正在用原始样音克隆并试读新台词…");
    try {
      const res = await post("voice_preview", { ...reference(), verify_text });
      el("verified").src = src(res);
      el("verified").hidden = false;
      verified = true;
      message("验证试听已生成。请对比两段声音，确认后保存到本地音色库。");
    } catch (err) { message(err.message); }
    finally { verifying = false; controls(); }
  };
  el("save").onclick = async () => {
    if (saving || !verified || !online) return;
    const name = el("id").value.trim();
    if (!/^[a-zA-Z0-9_-]{1,64}$/.test(name)) {
      el("id").focus();
      return message("音色 ID 需为 1~64 位英文、数字、- 或 _");
    }
    saving = true;
    controls();
    message("正在保存音色…");
    try {
      await post("voice_add", {
        ...reference(), name, description: el("note").value.trim(), source: "local_design",
        tags: el("tags").value.trim(), language: selected.lang,
      });
    } catch (err) {
      saving = false;
      controls();
      message(err.message);
      return;
    }
    let result = "已保存本地音色 " + name;
    if (el("current").checked) {
      try {
        await post("voice", { voice_id: name, source: "local_design" });
        result += "，已设为默认音色";
      } catch (err) { result += "，切换默认音色失败：" + err.message; }
    }
    saving = false;
    controls();
    close();
    status(result);
    toast(result);
    await refresh();
    await loadVoices(true, 1, true);
  };
  render();
  function restore(items,m) {
    if (busy || verifying || saving) return toast("请等待当前任务完成");
    if ((slots.length || el("desc").value.trim()) && !confirm("用历史候选替换当前设计？")) return false;
    player.pause();
    playing = null;
    slots = items;
    selected = items[m.selected] || items[0];
    reuse(selected);
    el("count").value = items.length;
    el("seed").value = m.seed ?? "";
    el("mode").value = m.mode || (m.seed ? "fixed" : "random");
    showSettings();
    el("advanced").open = false;
    render();
    status("已恢复候选，可试听或确认保存");
    return true;
  }
  return { updateStatus, restore };
}

function renderStatus(st) {
  state.status = st;
  historyStatus(st);
  updatePreviewLength();
  designUpdateButtons();
  const cloud = st.backend === "cloud";
  const [, kind] = statusLabel(st);
  $("state-pill").className = `pill ${kind}`;
  $("state-text").textContent = cloud
    ? cloudLabel(st)[0]
    : (st.healthy ? "本地在线" : "本地离线");
  $("backend-pill").textContent = cloud ? "云端 API" : "本地部署";

  // 分区 1：服务控制
  $("local-service-card").hidden = cloud;
  $("cloud-service-card").hidden = !cloud;

  // 分区 2：音色管理（离线引导 vs 工作台）
  const localOffline = !cloud && !st.healthy;
  if ($("voices-offline-card")) $("voices-offline-card").hidden = !localOffline;
  $("local-studio-card").hidden = cloud || !st.healthy;
  $("cloud-voices-card").hidden = !cloud;

  // 分区 3：音色克隆（离线引导 vs 克隆台）
  if ($("clone-offline-card")) $("clone-offline-card").hidden = !localOffline;
  if ($("local-clone-card")) $("local-clone-card").hidden = cloud || !st.healthy;
  if ($("cloud-clone-card")) $("cloud-clone-card").hidden = !cloud;

  // 分区 4：合成试听（离线引导 vs 试听台）
  if ($("preview-offline-card")) $("preview-offline-card").hidden = !localOffline;
  $("preview-card").hidden = cloud ? false : !st.healthy;

  // 侧边栏辅助状态徽章
  if ($("nav-badge-clone")) $("nav-badge-clone").hidden = !localOffline;
  if ($("nav-badge-preview")) $("nav-badge-preview").hidden = !localOffline;
  $("nav-design").hidden = false;
  $("design-card").hidden = !cloud;
  $("local-design").hidden = cloud;
  localDesign.updateStatus(cloud, localOffline);

  const resampleBtn = $("preview-resample-btn");
  if (resampleBtn) resampleBtn.hidden = cloud;

  if (cloud) {
    renderCloudStatus(st);
    return;
  }

  $("fact-port").textContent = st.port || "—";
  $("fact-pid").textContent = st.pid ? `PID ${st.pid}` : "—";
  $("fact-model").textContent = st.model_name
    ? `${st.model_name}${st.model_size ? `（${st.model_size}）` : ""}`
    : "没找到 .gguf";

  $("service-hint").textContent = st.healthy
    ? `服务在 ${st.api} 上正常响应`
    : st.running
      ? "进程还在，但 /health 没响应，可能正在加载模型"
      : "服务没在运行";

  const select = $("model-select");
  const models = st.models || [];
  const current = select.value;
  const wanted = st.model_name || (models[0] && models[0].name) || "";
  select.innerHTML = "";
  if (!models.length) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "（目录里没有 .gguf）";
    select.appendChild(opt);
  } else {
    models.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m.name;
      opt.textContent = `${m.name} · ${m.size}`;
      select.appendChild(opt);
    });
    select.value = models.some((m) => m.name === current) ? current : wanted;
  }

  $("start-btn").disabled = state.busy || Boolean(st.healthy);
  $("stop-btn").disabled = state.busy || !st.running;
  $("restart-btn").disabled = state.busy;

  // 音色下拉：服务端列表优先，没有就用本地 .breeze 文件名兜底
  const voiceSelect = $("voice-select");
  const voices = (st.voices && st.voices.length) ? st.voices : (st.voice_files || []);
  const currentVoice = (st.config && st.config.voice_id) || "";
  voiceSelect.innerHTML = "";
  const autoOpt = document.createElement("option");
  autoOpt.value = "";
  autoOpt.textContent = "自动（用服务端第一个音色）";
  voiceSelect.appendChild(autoOpt);
  voices.forEach((id) => {
    const opt = document.createElement("option");
    opt.value = id;
    opt.textContent = id;
    voiceSelect.appendChild(opt);
  });
  if (currentVoice && !voices.includes(currentVoice)) {
    const opt = document.createElement("option");
    opt.value = currentVoice;
    opt.textContent = `${currentVoice}（服务端未加载）`;
    voiceSelect.appendChild(opt);
  }
  if (document.activeElement !== voiceSelect) {
    voiceSelect.value = currentVoice;
  }
  voiceSelect.disabled = state.busy || !st.healthy;

  if ($("sidebar-current-voice")) {
    $("sidebar-current-voice").textContent = currentVoice || (voices[0] ? `${voices[0]} (自动)` : "自动");
  }

  // 原生界面兜底链接
  const native = $("native-link");
  const url = st.webui || st.api || "";
  native.dataset.url = url;
  native.hidden = !url;

  // 运行中进程的启动参数和当前配置不一致
  const warn = $("args-warn");
  const runningDir = st.voices_dir_running || "";
  const expectDir = st.voices_dir || "";
  if (runningDir && expectDir && runningDir !== expectDir) {
    warn.textContent = `服务还在用旧参数跑着（音色目录 ${runningDir}），点「重启」后会切到 ${expectDir} 并自动迁移旧音色。`;
    warn.hidden = false;
  } else {
    warn.hidden = true;
  }

  // 风格预设下拉：选项来自后端，首次加载时套用插件当前设置
  $("preview-style-field").hidden = false;
  $("preview-instruction-label").textContent =
    "自定义语气指令（留空则使用下面的风格预设）";
  const styleSelect = $("preview-style");
  ensureStylePresets(styleSelect, st.presets);
  if (!state.previewDefaultsApplied) {
    styleSelect.value = (st.defaults && st.defaults.style_preset) || "auto";
    if (!styleSelect.value) styleSelect.value = "auto";
    if (!$("preview-instruction").value && st.defaults) {
      $("preview-instruction").value = st.defaults.custom_instruction || "";
    }
    state.previewDefaultsApplied = true;
  }

  // 从离线变在线时刷新音色库
  if (st.healthy && state.wasHealthy !== true) loadVoices(true);
  state.wasHealthy = Boolean(st.healthy);

  const missing = [];
  if (!st.model_dir) missing.push("设置里还没填「本地模型目录」");
  else if (!st.exe) missing.push("目录里没找到 breeze-server.exe");
  if (st.model_dir && !st.model_name) missing.push("目录里没找到 .gguf 模型");
  if (missing.length && !st.healthy) banner(missing.join(" · "));
  else if (!st.platform_ok) banner("本地服务管理只在 Windows 上可用，其他系统请自己跑服务。");
  else banner("");
}

let statusVersion = 0, statusPending = 0;
async function refresh(forceHealth = false) {
  if (state.busy || state.keyChanging) return;
  const version = ++statusVersion;
  statusPending++;
  const account = state.accountVersion;
  try {
    const st = await apiGet("status", forceHealth === true ? { check: "1" } : {});
    if (version !== statusVersion || account !== state.accountVersion || state.keyChanging) return;
    const prefix = state.demoMode ? "【UI 独立预览】" : "";
    $("subtitle").textContent = prefix + (
      st.backend === "cloud"
        ? (st.healthy ? `云端 API 已连接 · ${st.api || ""}` : cloudLabel(st)[0] + " · 请查看服务控制")
        : (st.healthy ? `服务运行中 · ${st.api}` : "服务未运行，点下面的按钮启动")
    );
    renderStatus(st);
    return st;
  } catch (err) {
    if (version !== statusVersion || account !== state.accountVersion || state.keyChanging) return;
    $("subtitle").textContent = `读取状态失败：${err.message || err}`;
  } finally {
    statusPending--;
  }
}

async function withBusy(label, fn) {
  if (state.busy) return;
  setBusy(true, label);
  try {
    await fn();
  } catch (err) {
    toast(`出错了：${err.message || err}`);
  } finally {
    setBusy(false);
    await refresh();
  }
}

function selectedModel() {
  return $("model-select").value || "";
}

/* ------------------------------------------------------------------ 事件绑定 */

$("refresh-btn").addEventListener("click", async () => {
  document.body.classList.add("refreshing");
  try {
    await refresh();
    if (state.status?.backend === "cloud") {
      if (state.cloudVoiceType === "default") await loadOfficialVoices(true);
      else await fetchCloneVoices(true);
    } else {
      await loadVoices(true, state.localPage, true);
    }
  } finally {
    setTimeout(() => document.body.classList.remove("refreshing"), 350);
  }
});

$("start-btn").addEventListener("click", () =>
  withBusy("正在启动服务（首次加载模型要几秒）…", async () => {
    const res = await apiPost("start", { model: selectedModel() });
    toast(res.message || "已发出启动请求");
    if (res.ok && !res.ready) {
      await new Promise((r) => setTimeout(r, 4000));
    }
  })
);

$("stop-btn").addEventListener("click", () => {
  if (!window.confirm("确定关闭本地服务吗？显存会被释放，语音功能会暂时不可用。")) return;
  withBusy("正在关闭服务…", async () => {
    const res = await apiPost("stop", {});
    toast(res.message || "已发出关闭请求");
  });
});

$("restart-btn").addEventListener("click", () =>
  withBusy("正在重启服务…", async () => {
    const res = await apiPost("restart", { model: selectedModel() });
    toast(res.message || "已发出重启请求");
  })
);

async function searchLocalVoices() {
  state.localQuery = $("local-voice-search").value.trim();
  state.localPage = 1;
  await loadVoices(true, 1, true);
}

$("local-voice-search-btn").addEventListener("click", searchLocalVoices);
$("local-voice-search").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    searchLocalVoices();
  }
});

$("voice-select").addEventListener("change", async (e) => {
  const value = e.target.value;
  e.target.disabled = true;
  try {
    const res = await apiPost("voice", { voice_id: value });
    toast(res.message || (res.ok ? "音色已切换" : "切换失败"));
    await loadVoices(true, undefined, true);
    await refresh();
  } catch (err) {
    toast(`出错了：${err.message || err}`);
    await refresh();
  } finally {
    e.target.disabled = false;
  }
});

function openVoiceEditor(id) {
  const voice = state.voices.find((v) => v.id === id);
  if (!voice) return;
  state.editVoiceId = id;
  const meta = voice.metadata || {};
  $("voice-edit-title").textContent = `编辑音色 · ${id}`;
  $("voice-edit-description").value = voice.description || "";
  $("voice-edit-gender").value = meta.gender || "";
  $("voice-edit-age").value = meta.age || "";
  $("voice-edit-language").value = meta.language || "";
  $("voice-edit-use-case").value = meta.use_case || "";
  $("voice-edit-tags").value = meta.tags || "";
  $("voice-edit-modal").hidden = false;
  $("voice-edit-description").focus();
}

function closeVoiceEditor() {
  state.editVoiceId = "";
  $("voice-edit-modal").hidden = true;
}

async function saveVoiceEditor() {
  const id = state.editVoiceId;
  if (!id) return;
  const btn = $("voice-edit-save");
  btn.disabled = true;
  btn.textContent = "保存中…";
  try {
    const res = await apiPost("voice_update", {
      voice_id: id,
      description: $("voice-edit-description").value,
      metadata: {
        gender: $("voice-edit-gender").value,
        age: $("voice-edit-age").value,
        language: $("voice-edit-language").value,
        use_case: $("voice-edit-use-case").value,
        tags: $("voice-edit-tags").value,
      },
    });
    if (!res.ok) {
      toast(res.message || "保存失败");
      return;
    }
    toast(res.message || "已保存");
    closeVoiceEditor();
    await loadVoices(true, undefined, true);
    await refresh();
  } catch (err) {
    toast(`出错了：${err.message || err}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "保存";
  }
}

// 音色库表格：事件委托
$("voice-body").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-action]");
  if (!btn) return;
  const row = btn.closest("tr");
  const id = row && row.dataset.id;
  if (!id) return;
  if (btn.dataset.action === "use") {
    btn.disabled = true;
    btn.textContent = "切换中…";
    await setVoice(id);
  } else if (btn.dataset.action === "preview") {
    $("preview-voice").value = id;
    preview(false, btn);
  } else if (btn.dataset.action === "edit") {
    openVoiceEditor(id);
  } else if (btn.dataset.action === "delete") {
    deleteVoice(id);
  }
});

$("voice-edit-save").addEventListener("click", saveVoiceEditor);
$("voice-edit-close").addEventListener("click", closeVoiceEditor);
$("voice-edit-cancel").addEventListener("click", closeVoiceEditor);
$("voice-edit-modal").addEventListener("click", (e) => {
  if (e.target === $("voice-edit-modal")) closeVoiceEditor();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !$("voice-edit-modal").hidden) closeVoiceEditor();
  if (e.key === "Escape" && $("design-save-modal") && !$("design-save-modal").hidden) closeDesignSaveModal();
});

$("clone-btn").addEventListener("click", cloneVoice);
$("clone-preview-btn").addEventListener("click", previewLocalFile);
$("clone-generate-btn").addEventListener("click", clonePreview);
$("clone-file").addEventListener("change", () => {
  invalidateLocalClonePreview();
  setLocalCloneStatus("参考音频已更换，请重新生成预览");
});
$("clone-text").addEventListener("input", () => {
  if (localClonePreviewReady || localCloneSavedId || $("clone-generate-btn").disabled) {
    invalidateLocalClonePreview();
    setLocalCloneStatus("逐字文本已修改，请重新生成预览");
  }
});

function invalidateCloudClone() {
  cloudCloneVersion++;
  cloudClonePreview = null;
  resetCloudClonePlayer();
  $("cloud-clone-save-btn").disabled = true;
  $("cloud-clone-save-btn").textContent = "保存音色";
  setCloudCloneStatus("参考音频或语种已更换，请重新生成预览");
}
$("cloud-clone-file").addEventListener("change", invalidateCloudClone);
$("cloud-clone-language").addEventListener("change", invalidateCloudClone);
$("cloud-clone-preview-btn").addEventListener("click", generateCloudClonePreview);
$("cloud-clone-source-btn").addEventListener("click", previewCloudCloneSource);
$("cloud-clone-save-btn").addEventListener("click", saveCloudClonePreview);

const ext = $("ext-toggle"), menu = $("ext-menu");
function miniNav() {
  return innerWidth > 900 && $("app-layout").classList.contains("sidebar-collapsed");
}
function drawer(open) {
  const floating = open && miniNav();
  if (floating) {
    const rect = ext.getBoundingClientRect();
    document.body.append(menu);
    menu.style.left = rect.right + 12 + "px";
    menu.style.top = Math.max(8, Math.min(rect.top, innerHeight - 148)) + "px";
  } else if (menu.parentNode !== ext.parentNode) ext.after(menu);
  menu.classList.toggle("floating", floating);
  menu.classList.toggle("expanded", open);
  menu.inert = !open;
  ext.setAttribute("aria-expanded", String(open));
}
ext.onclick = () => drawer(menu.inert);
document.addEventListener("click", e => {
  if (menu.classList.contains("floating") && !ext.contains(e.target) && !menu.contains(e.target)) drawer(false);
});
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && !menu.inert) { drawer(false); ext.focus(); }
});
$("sidebar-collapse-btn").addEventListener("click", () => drawer(false));
window.addEventListener("resize", () => { if (menu.classList.contains("floating") || miniNav()) drawer(false); });

function element(tag, text, parent) {
  const node = document.createElement(tag);
  node.textContent = text;
  parent.append(node);
  return node;
}
function actionBtn(parent, title, handler) {
  const btn = element("button", title, parent);
  btn.type = "button";
  btn.className = "ghost tiny";
  btn.onclick = async () => {
    btn.disabled = true;
    try { await handler(); } catch (err) { toast(err.message || "操作失败"); }
    finally { btn.disabled = false; }
  };
  return btn;
}
let eventPattern, eventGroups, adjacentTags;
const field = $("preview-text");
async function loadTags() {
  try {
    const catalog = await apiGet("event_catalog");
    if (!catalog.groups || !catalog.tags?.length) return;
    const tokens = new Set(catalog.tags);
    for (const t of catalog.tags) if (t.startsWith("[")) tokens.add("【"+t.slice(1,-1)+"】");
    const escaped = [...tokens].map(t => t.replace(/[.*+?^{}$()|[\]\\]/g, "\\$&"));
    adjacentTags = new RegExp("^(?:" + escaped.join("|") + "){2}$", "i");
    const protectedText = /\x60{3}[\s\S]*?(?:\x60{3}|$)|~~~[\s\S]*?(?:~~~|$)|\x60[^\x60\n]*(?:\x60|$)|\\[\[(][^\]\)\r\n]*[\]\)]|\[[^\]\r\n]*\]\([^)\r\n]*\)/;
    eventPattern = new RegExp(protectedText.source + "|(" + escaped.join("|") + ")", "gi");
    eventGroups = catalog.groups;
    renderTags("zh");
    updatePreviewLength();
  } catch (_) { toast("声音事件表暂不可用"); }
}
function scanEvents(text) {
  let count = 0;
  const plain = eventPattern ? text.replace(eventPattern, (all, tag) => {
    if (!tag && adjacentTags.test(all)) { count += 2; return ""; }
    if (!tag) return all;
    count++;
    return "";
  }) : text;
  const body = plain.replace(/^\s*\[(?:语气|tone|style|話し方)\s*[:：]\s*[^\[\]]{1,200}\]\s*(?=\S)/i,"");
  return { count, plain, size: Array.from(body.trim()).length };
}
function updatePreviewLength() {
  const local = state.status?.backend === "local";
  const {size, count} = scanEvents(field.value);
  $("events-toggle").hidden = !local || !eventGroups;
  $("events-clear").hidden = !count;
  $("event-panel").hidden = !local || $("events-toggle").getAttribute("aria-expanded") !== "true";
  $("preview-length").textContent = size + " / 60" + (count ? " · " + count + " 个事件" +
    (!local ? "（云端忽略）" : count > 6 ? "，最多 6 个" : count > 3 ? "，建议减少以保持自然" : "") : "");
}
function editSpeech(start, end, text) {
  field.focus();
  field.setSelectionRange(start, end);
  if (!document.execCommand("insertText", false, text)) field.setRangeText(text, start, end, "end");
  updatePreviewLength();
}
function renderTags(lang) {
  for (const id of ["zh","en"]) $("evt-"+id).setAttribute("aria-pressed", String(id === lang));
  const box = $("evt-groups");
  box.replaceChildren();
  for (const [name, pairs] of Object.entries(eventGroups)) {
    const manual = name === "手动控制";
    const group = element(manual ? "details" : "div", "", box);
    element(manual ? "summary" : "small", name, group);
    const row = element("div", "", group);
    row.className = "tool-row";
    for (const [zh, en] of Object.entries(pairs)) {
      const tag = lang === "zh" ? zh : en;
      actionBtn(row, tag.slice(1,-1), () => {
        if (scanEvents(field.value).count >= 6) return toast("最多插入 6 个声音事件");
        if (field.value.length + tag.length > field.maxLength) return toast("请先缩短文本");
        editSpeech(field.selectionStart, field.selectionStart, tag);
      }).title = tag;
    }
  }
}
$("events-toggle").onclick = () => {
  $("events-toggle").setAttribute("aria-expanded", String($("event-panel").hidden));
  updatePreviewLength();
};
$("events-clear").onclick = () => editSpeech(0, field.value.length, scanEvents(field.value).plain);
$("evt-zh").onclick = () => renderTags("zh");
$("evt-en").onclick = () => renderTags("en");
function showReading(data) {
  $("reading").hidden = !data;
  if (!data) return;
  $("read-tone").textContent = "语气 · " + data.source + "　" + (data.tone || "自然");
  $("read-events").hidden = !data.local;
  $("read-events").textContent = "声音事件 · " + (data.events.length ?
    (data.manual ? "手动插入 " : "自动添加 ") + data.events.map(e => e[1]).join(" ") : data.note || "无");
  const out = $("read-text");
  out.replaceChildren();
  const chars = Array.from(data.text);
  let last = 0, inserted = 0;
  for (const [offset, tag] of data.events) {
    const start = offset + inserted;
    out.append(chars.slice(last,start).join(""));
    element("mark", tag, out);
    last = start + Array.from(tag).length;
    inserted = last - offset;
  }
  out.append(chars.slice(last).join(""));
  $("read-copy").onclick = async () => {
    try { await navigator.clipboard.writeText(data.text); toast("已复制"); }
    catch (_) { const range = document.createRange(); range.selectNodeContents(out); getSelection().removeAllRanges(); getSelection().addRange(range); toast("文本已选中，请手动复制"); }
  };
}

const kinds = { all: "全部", preview: "合成试听", clone: "音色克隆", design: "音色设计" };
let owner, rows = [], filterKind = "all", listVersion = 0;
function historyStatus(st) {
  if (owner === st.history_scope) return;
  listVersion++;
  owner = st.history_scope;
  filterKind = "all";
  rows = [];
  showReading(null);
  $("hist-info").textContent = (owner === "local" ? "本地" : "当前云端账号") +
    " · 最近 12 小时，最多 10 条，所有音频共用 50 MB。仅保存服务页生成结果。" +
    (owner === "local" ? "" : "云端预览有效期由官方决定。");
  renderHistory();
  if (owner) listHistory();
}
async function historyCall(action, payload = {}, scope = owner) {
  if (!scope || owner !== scope) throw Error("历史暂不可用，请刷新页面");
  const res = await apiPost("history", {scope, action, ...payload});
  if (owner !== scope) throw Error("账号已变更");
  if (!res.ok) throw Error(res.message || "历史操作失败");
  return res;
}
async function listHistory() {
  if (!owner) return;
  const version = ++listVersion;
  try {
    const data = await historyCall("list");
    if (version !== listVersion || !Array.isArray(data.rows)) return;
    rows = data.rows;
    renderHistory();
  } catch (err) { if (version === listVersion) toast(err.message); }
}
let pendingHistory = Promise.resolve();
function remember(kind, meta, items, scope = owner) {
  if (!scope) return;
  const snapshot = items.map(p => {
    const item = {...p};
    if (item.audio_unavailable) delete item.audio_b64;
    if (!item.peaks || !item.audio_b64) checkCandidate(item);
    return item;
  }).filter(item => item.audio_b64 || (scope !== "local" && item.preview_id));
  if (!snapshot.length) return;
  pendingHistory = pendingHistory.then(async () => {
    const data = await historyCall("save", {kind, meta, items:snapshot}, scope);
    $("hist-count").textContent = data.count || "";
    await listHistory();
  }).catch(() => toast("生成成功，临时历史未能保存"));
}
function markHistory(preview) {
  const scope = owner;
  if (!scope) return;
  pendingHistory = pendingHistory.then(() => historyCall("mark", {
    preview_id: preview.preview_id, expired: Boolean(preview.expired)
  }, scope)).catch(() => toast("历史状态更新失败"));
}
async function restoreRow(row) {
  const m = {...row.meta};
  let selected = 0;
  if (row.kind === "preview") {
    if (owner === "local" && !state.status.healthy) return toast("请先启动本地服务");
    if (field.value !== field.defaultValue && field.value !== m.text && !confirm("用历史文本和设置替换当前试听内容？")) return;
    field.value = m.text;
    updatePreviewLength();
    for (const [id,key] of Object.entries({speed:"speed",pitch:"pitch",instruction:"custom_instruction",style:"style_preset",voice:"voice_id"})) {
      const input = $("preview-"+id);
      input.value = m[key] ?? "";
      if (id === "voice" && !input.value && m[key]) toast("原音色不在列表，请重新选择");
      input.dispatchEvent(new Event("input"));
    }
    switchNav("preview");
    return;
  }
  if (state.designBusy) return toast("请等待当前任务完成");
  const scope = owner;
  const items = [];
  for (const [index,item] of row.items.entries()) {
    const candidate = {...item};
    if (item.available) {
      try {
        candidate.audio_b64 = (await historyCall("audio", {id:row.id,index}, scope)).audio_b64;
      } catch {
        if (scope !== owner) return;
      }
    }
    if (checkCandidate(candidate) || (scope !== "local" && item.preview_id)) {
      if (index === m.selected) selected = items.length;
      items.push(candidate);
    }
  }
  if (!items.length) return toast("没有可恢复的候选音频");
  m.selected = selected;
  if (scope !== owner || state.activeNav !== "history" || state.designBusy || !rows.some(r=>r.id===row.id)) return;
  if (owner === "local") {
    if (!localDesign.restore(items,m)) return;
  } else {
    if ((state.designPreviews.length || $("design-description").value.trim()) && !confirm("用历史候选替换当前设计？")) return;
    $("design-audio").pause();
    state.designPreviews = items;
    state.designSelected = m.selected >= 0 && m.selected < items.length ? m.selected : 0;
    state.designPlaying = -1;
    state.designLocked = new Set(items.filter(p => p.locked && !p.expired).map(p=>p.preview_id));
    $("design-language").value = m.language;
    $("design-language").dispatchEvent(new Event("change"));
    $("design-count").value = items.length;
    $("design-style").value = m.style;
    $("design-description").value = m.description;
    $("design-text").value = m.text;
    designCharCount();
    designRenderCandidates();
    designSetStatus("已恢复候选。云端预览过期后需重新生成才能保存。");
  }
  switchNav("design");
}
function renderHistory() {
  const box = $("hist-list"), filters = $("hist-filter");
  box.querySelectorAll("audio").forEach(a => a.pause());
  box.replaceChildren();
  filters.replaceChildren();
  $("hist-clear").disabled = !rows.length;
  $("hist-count").textContent = rows.length || "";
  const subset = kind => rows.filter(r => kind === "all" || kind === r.kind);
  for (const [key,label] of Object.entries(kinds)) {
    actionBtn(filters,label+" "+subset(key).length, () => { filterKind = key; renderHistory(); })
      .setAttribute("aria-pressed", String(key===filterKind));
  }
  if (!subset(filterKind).length) {
    const empty = element("div",owner ? "暂无记录　" : "连接服务后可查看历史",box);
    empty.className = "design-empty";
    if (owner) actionBtn(empty,"去合成试听",()=>switchNav("preview"));
  }
  for (const row of subset(filterKind)) {
    const card = element("div","",box);
    card.className = "history-card";
    const header = element("div","",card);
    header.className = "tool-row";
    element("strong",kinds[row.kind],header);
    element("small",new Date(row.time*1000).toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit"}),header);
    if (row.kind !== "clone") actionBtn(header,row.kind==="design"?"恢复设计":"带回试听",()=>restoreRow(row));
    actionBtn(header,"删除",async () => {
      if (!confirm("删除这条临时记录？不会影响音色库。")) return;
      await historyCall("delete",{id:row.id});
      await listHistory();
    });
    element("p",row.meta.description || row.meta.text || row.meta.name || "克隆试听",card);
    for (const [index,item] of row.items.entries()) {
      const line = element("div","",card);
      line.className = "tool-row hist-sound";
      if (row.kind === "design") element("small","候选 0"+(index+1)+(item.saved?" · 已保存":item.expired?" · 已过期":""),line);
      if (!item.available) { element("small","暂无缓存音频",line); continue; }
      const audio = element("audio","",card);
      const src = async () => {
        if (!audio.src) {
          const {audio_b64} = await historyCall("audio",{id:row.id,index});
          if (!candidateStats(audio_b64)) throw Error("缓存音频异常");
          audio.src = "data:audio/wav;base64," + audio_b64;
        }
        return audio.src;
      };
      const play = actionBtn(line,"播放",async () => {
        if (!audio.paused) return audio.pause();
        await src();
        if (audio.isConnected && state.activeNav==="history") await audio.play();
      });
      audio.onplay = () => play.textContent="暂停";
      audio.onpause = () => play.textContent="播放";
      const wave = element("div","",line);
      audio.ontimeupdate = () => wave.style.setProperty("--played", (audio.duration ? audio.currentTime/audio.duration*100 : 0)+"%");
      wave.className = "candidate-wave";
      wave.peaks = item.peaks;
      if (Number.isFinite(item.seconds) && item.seconds > 0) element("small",Number(item.seconds).toFixed(1)+" 秒",line);
      actionBtn(line,"下载 WAV",async () => {
        const a = document.createElement("a");
        a.href = await src();
        a.download = kinds[row.kind]+"-"+Math.floor(row.time)+"-"+(index+1)+".wav";
        a.click();
      });
    }
  }
  drawHistory();
}
function drawHistory() {
  if (state.activeNav==="history") $("hist-list").querySelectorAll(".candidate-wave").forEach(drawWave);
}
new ResizeObserver(drawHistory).observe($("hist-list"));
$("hist-clear").onclick = async () => {
  if (!confirm("清空当前服务或账号的全部临时历史？不会影响音色库。")) return;
  const scope = owner;
  try { await pendingHistory; await historyCall("clear",{},scope); await listHistory(); }
  catch (err) { toast(err.message); }
};
setInterval(() => {
  if (rows.some(r => Date.now()/1000-r.time >= 43200)) listHistory();
},60000);

$("preview-text").addEventListener("input", updatePreviewLength);
updatePreviewLength();
document.addEventListener("play", event => {
  if (!(event.target instanceof HTMLAudioElement)) return;
  document.querySelectorAll("audio").forEach(audio => {
    if (audio !== event.target && !audio.paused) {
      audio.pause();
      if (audio.id === "cloud-preview-audio") stopCloudPreview();
      if (audio.id === "design-audio") {
        state.designPlaying = -1;
        designUpdatePlayButtons();
      }
    }
  });
}, true);

$("preview-btn").addEventListener("click", () => preview(false));
$("preview-resample-btn").addEventListener("click", () => preview(true));

$("local-first-btn").addEventListener("click", () => {
  state.localPage = 1;
  renderVoices({ voices: state.voices, current: (state.status?.config?.voice_id) || "" });
});
$("local-prev-btn").addEventListener("click", () => {
  if (state.localPage > 1) {
    state.localPage -= 1;
    renderVoices({ voices: state.voices, current: (state.status?.config?.voice_id) || "" });
  }
});
$("local-next-btn").addEventListener("click", () => {
  const filtered = getFilteredLocalVoices(state.voices);
  const pages = Math.max(1, Math.ceil(filtered.length / state.localPageSize));
  if (state.localPage < pages) {
    state.localPage += 1;
    renderVoices({ voices: state.voices, current: (state.status?.config?.voice_id) || "" });
  }
});

async function setVoice(id) {
  if (!id) return;
  try {
    const res = await apiPost("voice", { voice_id: id });
    if (res && res.ok === false) {
      toast(res.message || "切换失败");
      await refresh();
      return;
    }
    if (res.voice_name) {
      state.cloudVoiceName = res.voice_name;
    } else {
      const hit = [...state.cloudVoices, ...state.officialBuffer].find((v) => v.id === id);
      if (hit && hit.name) state.cloudVoiceName = hit.name;
    }
    if (state.status && state.status.config) {
      state.status.config.voice_id = id;
    }
    if (state.cloneVoicesPayload) {
      state.cloneVoicesPayload = { ...state.cloneVoicesPayload, current: id };
    }
    toast(res.message || "音色已切换");
    await refresh();
    if (state.status?.backend === "cloud") {
      if (state.cloudVoiceType === "default") {
        renderOfficialPage(state.officialPage || 1);
      } else if (state.cloneVoicesPayload) {
        renderCloudVoices(state.cloneVoicesPayload);
      } else {
        await loadVoices(true, undefined, true);
      }
    } else {
      renderVoices({ voices: state.voices, current: id });
      await loadVoices(true, state.localPage, true);
    }
  } catch (err) {
    toast(`出错了：${err.message || err}`);
    await refresh();
  }
}

$("cloud-voice-select").addEventListener("change", (e) => setVoice(e.target.value));
$("cloud-voice-body").addEventListener("click", (e) => {
  const previewBtn = e.target.closest("[data-cloud-preview]");
  if (previewBtn) {
    playCloudPreview(previewBtn.dataset.cloudPreview, previewBtn);
    return;
  }
  const btn = e.target.closest("[data-cloud-use]");
  if (btn) setVoice(btn.dataset.cloudUse);
});

const cloudPreviewAudio = $("cloud-preview-audio");
if (cloudPreviewAudio) {
  cloudPreviewAudio.addEventListener("ended", stopCloudPreview);
  cloudPreviewAudio.addEventListener("error", () => {
    stopCloudPreview();
    toast("这段试听音频无法播放");
  });
}

$("cloud-voice-search").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    state.cloudPageTokens = {};
    if (state.cloudVoiceType === "default") loadOfficialVoices(false);
    else loadVoices(true, 1, false);
  }
});

document.querySelectorAll("[data-cloud-type]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const next = btn.dataset.cloudType;
    if (next === state.cloudVoiceType) return;
    resetLibraryRequests();
    state.cloudVoiceType = next;
    renderCloudVoicesForTab();
    applyCloudVoiceTab();
    if (next === "personal") {
      if (state.cloneVoicesPayload && !state.cloneVoicesPayload.filtered && state.cloneVoicesPayload.page === 1) {
        renderCloudVoices({
          ...state.cloneVoicesPayload,
          current: getLiveVoiceId(state.cloneVoicesPayload.current),
        });
        if (Date.now() - state.cloneVoicesAt >= 60000 || state.cloneVoicesPayload.message) fetchCloneVoices(false);
      } else {
        fetchCloneVoices(false);
      }
    } else {
      loadOfficialVoices(false);
    }
  });
});

$("cloud-voice-search-btn").addEventListener("click", () => {
  state.cloudPageTokens = {};
  if (state.cloudVoiceType === "default") loadOfficialVoices(false);
  else loadVoices(true, 1, false);
});
$("cloud-refresh-btn").addEventListener("click", () => {
  if (state.cloudVoiceType === "default") loadOfficialVoices(true);
  else loadVoices(true, state.cloudPage, true);
});
$("cloud-first-btn").addEventListener("click", () => {
  if (state.cloudVoiceType === "default") goOfficialPage(1);
  else loadVoices(true, 1, false);
});
$("cloud-prev-btn").addEventListener("click", () => {
  if (state.cloudPage > 1) {
    if (state.cloudVoiceType === "default") goOfficialPage(state.cloudPage - 1);
    else loadVoices(true, state.cloudPage - 1, false);
  }
});
$("cloud-next-btn").addEventListener("click", () => {
  if (!state.cloudHasMore) return;
  if (state.cloudVoiceType === "default") goOfficialPage(state.cloudPage + 1);
  else loadVoices(true, state.cloudPage + 1, false);
});
$("cloud-test-btn").addEventListener("click", async () => {
  const button = $("cloud-test-btn");
  button.disabled = true;
  try {
    const result = await refresh(true);
    toast(result ? cloudLabel(result)[0] : "未取得连接检测结果");
  } finally {
    button.disabled = false;
  }
});

$("cloud-api-key-edit-btn").addEventListener("click", () => {
  state.keyEditing = true;
  const input = $("cloud-api-key-input");
  input.value = "";
  renderCloudKeyField(state.status || {});
  input.focus();
});
$("cloud-api-key-cancel-btn").addEventListener("click", () => {
  state.keyEditing = false;
  renderCloudKeyField(state.status || {});
});
function renderCloudVoicesForTab() {
  // Never display personal rows as official rows (or vice versa) during a slow query.
  $("cloud-voice-body").replaceChildren();
  for (const id of ["cloud-first-btn", "cloud-prev-btn", "cloud-next-btn"]) $(id).disabled = true;
  $("cloud-page-info").textContent = "…";
  stopCloudPreview();
}

function resetLibraryRequests() {
  state.personalVersion++;
  state.officialVersion++;
  state.officialLoading = state.voicesLoading = state.cloneLoading = false;
  state.cloudPageTokens = {};
  state.cloudPage = 1;
  $("cloud-voice-search").value = "";
}

function resetCloudAccount() {
  state.accountVersion++;
  resetLibraryRequests();
  Object.assign(state, {
    cloudVoiceType: "personal", cloudVoiceName: "", missingCloudVoice: "",
    cloneVoicesPayload: null, cloneVoicesAt: 0, clonePendingEntry: true,
    officialBuffer: [], officialNextToken: "", officialPage: 1, officialQuery: "",
    officialHasMore: false, officialAt: 0, officialNotice: "", voicesCooldownUntil: 0,
    designPreviews: [], designSelected: -1, designPlaying: -1,
    libraryOpened: false, libraryRefreshPending: false, status: null,
  });
  historyStatus({history_scope:""});
  state.designLocked.clear();
  for (const id of ["design-audio","design-save-audio","preview-audio","cloud-preview-audio"]) {
    const audio = $(id);
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
  }
  $("preview-audio").hidden = true;
  syncMiniPlayerDock();
  invalidateCloudClone();
  setCloudCloneStatus("密钥已变更，请重新生成预览");
  designRenderCandidates();
  designSetStatus("");
  renderCloudVoices({voices: [], current: "", page: 1});
  state.cloneVoicesPayload = null;
  $("cloud-current-voice").textContent = $("sidebar-current-voice").textContent = "待刷新";
}

$("cloud-api-key-save-btn").addEventListener("click", async () => {
  const input = $("cloud-api-key-input");
  const key = input.value.trim();
  if (!key) return toast("先粘贴 API Key");
  if (state.pendingPosts || state.designBusy || state.keyChanging || state.busy ||
      $("cloud-clone-preview-btn").disabled) return toast("请等待当前操作结束再更换密钥");
  state.keyChanging = true;
  input.disabled = $("cloud-api-key-cancel-btn").disabled = true;
  const btn = $("cloud-api-key-save-btn");
  btn.disabled = true;
  btn.textContent = "保存中…";
  try {
    const res = await apiPost("cloud_api_key", { api_key: key });
    if (!res.ok) {
      toast(res.message || "保存失败");
      return;
    }
    state.keyEditing = false;
    input.value = "";
    resetCloudAccount();
    state.keyChanging = false;
    toast(res.message || "API Key 已保存");
    await refresh();
  } catch (err) {
    toast(`出错了：${err.message || err}`);
  } finally {
    state.keyChanging = false;
    input.disabled = $("cloud-api-key-cancel-btn").disabled = false;
    btn.disabled = false;
    btn.textContent = "保存密钥";
  }
});

for (const id of ["cloud-clone-link", "cloud-api-key-link", "cloud-delete-link"]) {
  const link = $(id);
  if (!link) continue;
  link.addEventListener("click", async () => {
    const url = link.dataset.url;
    if (!url) return;
    const library = id === "cloud-clone-link" || id === "cloud-delete-link";
    if (library) {
      clearTimeout(state.entryTimer);
      state.libraryOpened = true;
    }
    try {
      const res = await apiPost("open_external", { url });
      if (!res.ok) throw new Error(res.message || "打开失败");
      toast(id === "cloud-clone-link"
        ? "已打开官方页面，返回后自动刷新个人音色库"
        : id === "cloud-delete-link"
          ? "已打开官方音色管理页面，返回后自动刷新个人音色库"
          : (res.message || "已在浏览器打开 API Key 页面"));
    } catch (err) {
      if (library) state.libraryOpened = false;
      toast(`打开失败：${err.message || err}`);
    }
  });
}

$("native-link").addEventListener("click", async (e) => {
  e.preventDefault();
  const link = $("native-link");
  link.textContent = "正在打开…";
  try {
    const res = await apiPost("open_webui", {});
    toast(res.message || (res.ok ? "已打开" : "打开失败"));
  } catch (err) {
    toast(`出错了：${err.message || err}`);
  } finally {
    link.textContent = "在浏览器中打开模型界面";
  }
});

/* ------------------------------------------------------------------ 独立预览栏绑定 */

function updateDemoButtons() {
  document.querySelectorAll("[data-demo]").forEach((btn) => {
    btn.classList.toggle("active-demo", btn.dataset.demo === state.demoMode);
  });
}

function initDemoFallback() {
  if (realService() || window.location.protocol !== "file:") return;
  const bar = $("demo-bar");
  if (!bar) return;
  bar.hidden = false;
  state.demoMode = "local-online";
  updateDemoButtons();

  bar.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-demo]");
    if (!btn) return;
    state.demoMode = btn.dataset.demo;
    state.wasHealthy = null;
    state.officialBuffer = [];
    state.cloneVoicesPayload = null;
    updateDemoButtons();
    await refresh();
    if (state.status?.backend === "cloud") {
      await fetchCloneVoices(true);
      if (state.cloudVoiceType === "default") await loadOfficialVoices(true);
    } else {
      await loadVoices(true, 1, true);
    }
  });
}

/* ------------------------------------------------------------------ 生命周期与轮询 */

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) schedulePageEnter();
});

window.addEventListener("blur", () => {
  state.lastBlurAt = Date.now();
});

window.addEventListener("focus", () => {
  if (state.libraryOpened || !state.lastBlurAt || Date.now() - state.lastBlurAt > 1000) {
    schedulePageEnter();
  }
});

window.addEventListener("pageshow", () => schedulePageEnter());

// 部分宿主只恢复外层窗口焦点，内嵌页面首次交互时补一次返回事件。
document.addEventListener("pointerdown", () => {
  if (state.libraryOpened) schedulePageEnter();
}, true);

initThemeAndSidebar();
initSliders();
initMiniPlayer();
initDesignUI();
const localDesign = initLocalDesign();
initDemoFallback();

(async () => {
  try {
    await refresh();
    if (!state.status) return;
    if (state.status.backend === "cloud") {
      await fetchCloneVoices(false);
      if (state.cloudVoiceType === "default" && !state.officialBuffer.length) {
        await loadOfficialVoices(false);
      }
    } else {
      await loadVoices(true);
    }
  } finally {
    state.initialized = true;
  }
})();

state.timer = setInterval(() => {
  if (!document.hidden && !statusPending) refresh();
}, 3000);

state.voicesTimer = setInterval(() => {
  if (document.hidden || state.busy || state.voicesLoading || $("preview-btn").disabled) return;
  if (!state.status || !state.status.healthy) return;
  if (state.status.backend === "cloud") return;
  loadVoices(true, state.localPage);
}, 3000);


