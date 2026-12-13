const state = {
  status: null,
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
  cloneOpenedAt: 0,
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
};

function service() {
  return window.AstrBotPluginPage || window.AstrBotPluginView || null;
}

function apiGet(endpoint, params) {
  const svc = service();
  if (!svc) return Promise.reject(new Error("页面桥接没加载出来，刷新一下试试"));
  return svc.apiGet(endpoint, params || {});
}

function apiPost(endpoint, body) {
  const svc = service();
  if (!svc) return Promise.reject(new Error("页面桥接没加载出来，刷新一下试试"));
  return svc.apiPost(endpoint, body || {});
}

const $ = (id) => document.getElementById(id);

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

function statusLabel(st) {
  if (!st) return ["未知", "unknown"];
  if (st.healthy) return ["在线", "ok"];
  if (st.running) return ["进程在但没响应", "warn"];
  return ["离线", "off"];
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

function renderVoices(payload) {
  const tbody = $("voice-body");
  const list = (payload && payload.voices) || [];
  const current = (payload && payload.current) || "";
  const healthy = Boolean(state.status && state.status.healthy);
  state.voices = list;
  state.voicesAt = Date.now();
  const query = state.localQuery.trim().toLowerCase();
  const filtered = query
    ? list.filter((v) => {
        const meta = v.metadata || {};
        return [v.id, v.description, ...Object.values(meta)]
          .join(" ")
          .toLowerCase()
          .includes(query);
      })
    : list;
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
      : (healthy ? "还没有音色，用下面的「克隆新音色」造一个" : "服务没在线，音色库读不到");
    tr.appendChild(td);
    tbody.appendChild(tr);
  }

  pageList.forEach((v) => {
    const tr = document.createElement("tr");
    tr.dataset.id = v.id;

    const nameCell = document.createElement("td");
    const name = document.createElement("span");
    name.className = "voice-name";
    name.textContent = v.id;
    nameCell.appendChild(name);
    if (v.id === current) nameCell.appendChild(badge("使用中", "ok"));
    if (!v.saved) nameCell.appendChild(badge("仅内存", "warn"));

    const tagsCell = document.createElement("td");
    tagsCell.className = "voice-tags";
    const tagLabels = voiceMetaLabels(v);
    tagsCell.textContent = tagLabels.length ? tagLabels.slice(0, 4).join(" · ") : "—";
    if (tagLabels.length > 4) tagsCell.textContent += ` +${tagLabels.length - 4}`;

    const secCell = document.createElement("td");
    secCell.textContent = v.seconds ? `${v.seconds.toFixed(2)} s` : "—";

    const descCell = document.createElement("td");
    descCell.className = "voice-desc";
    descCell.textContent = v.description || "—";

    const actCell = document.createElement("td");
    actCell.className = "voice-actions";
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
    del.disabled = !healthy || v.id === current;
    actCell.append(play, edit, del);

    tr.append(nameCell, tagsCell, descCell, secCell, actCell);
    tbody.appendChild(tr);
  });

  const info = $("local-page-info");
  if (info) info.textContent = `第 ${state.localPage} 页`;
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
    opt.value = current;
    opt.textContent = `${currentName || current}（当前）`;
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
  audio.src = url;
  button.textContent = "加载中…";
  audio.play().then(() => {
    button.textContent = "停止";
    button.classList.add("playing");
  }).catch((err) => {
    stopCloudPreview();
    toast(`试听失败：${err.message || err}`);
  });
}

function renderCloudVoices(payload) {
  stopCloudPreview();
  const list = (payload && payload.voices) || [];
  const current = (payload && payload.current) || "";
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

  const tbody = $("cloud-voice-body");
  if (!tbody) return;
  tbody.innerHTML = "";
  if (!list.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 4;
    td.className = "muted";
    td.textContent = state.cloudVoiceType === "personal"
      ? "还没有自己克隆的音色。点「去克隆音色」，保存后回到这里刷新。"
      : (state.officialError
        ? "官方音色加载失败，请点「刷新音色」重试"
        : "这一页没有官方音色");
    tr.appendChild(td);
    tbody.appendChild(tr);
  }
  list.forEach((v) => {
    const tr = document.createElement("tr");
    tr.dataset.id = v.id;
    if (v.id === current) tr.className = "voice-row-current";
    const nameCell = document.createElement("td");
    const strong = document.createElement("strong");
    strong.textContent = v.name || v.id;
    nameCell.appendChild(strong);
    if (v.id === current) nameCell.appendChild(badge("使用中", "ok"));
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
    if (v.preview_url) {
      const preview = document.createElement("button");
      preview.type = "button";
      preview.className = "ghost tiny";
      preview.dataset.cloudPreview = v.preview_url;
      preview.textContent = "试听";
      actCell.appendChild(preview);
    }
    const use = document.createElement("button");
    use.type = "button";
    use.className = "ghost";
    use.dataset.cloudUse = v.id;
    use.textContent = v.id === current ? "使用中" : "使用";
    use.disabled = v.id === current;
    actCell.appendChild(use);
    tr.append(nameCell, idCell, sourceCell, actCell);
    tbody.appendChild(tr);
  });

  const currentItem = list.find((v) => v.id === current);
  if (currentItem && currentItem.name) state.cloudVoiceName = currentItem.name;
  const currentName = state.cloudVoiceName || (state.status && state.status.voice_name) || "";
  fillVoiceOptions($("cloud-voice-select"), list, current, currentName);
  fillVoiceOptions($("preview-voice"), list, current, currentName);
  if (state.cloudVoiceType === "personal") {
    state.cloneVoicesPayload = payload;
    state.cloneVoicesAt = Date.now();
    setCloneStatus("克隆音色已更新");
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

async function fetchCloneVoices(force = false) {
  if (state.cloneLoading) return;
  if (!state.status || state.status.backend !== "cloud" || !state.status.healthy) {
    state.clonePendingEntry = Boolean(
      state.status && state.status.backend === "cloud"
    );
    return;
  }
  state.cloneLoading = true;
  state.clonePendingEntry = false;
  setCloneStatus("正在查询克隆音色…");
  try {
    const payload = await apiGet("voices", {
      page: 1,
      page_size: state.cloudPageSize,
      search: "",
      voice_type: "personal",
      refresh: force ? "1" : "0",
    });
    if (!payload || payload.error) {
      const reason = (payload && payload.message) || "克隆音色查询失败";
      setCloneStatus(
        state.cloneVoicesPayload
          ? `${reason}（上次更新：${formatUpdateTime(state.cloneVoicesAt)}）`
          : reason
      );
      return;
    }
    state.cloneVoicesPayload = payload;
    state.cloneVoicesAt = Date.now();
    if (state.cloudVoiceType === "personal") {
      renderCloudVoices(payload);
    } else {
      setCloneStatus(`克隆音色已更新 · ${formatUpdateTime(state.cloneVoicesAt)}`);
    }
  } catch (err) {
    setCloneStatus(
      state.cloneVoicesPayload
        ? `查询失败，显示上次结果（${formatUpdateTime(state.cloneVoicesAt)}）`
        : "克隆音色查询失败，请手动刷新"
    );
  } finally {
    state.cloneLoading = false;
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
  if (!slice.length && !state.officialHasMore) {
    setCloneStatus("这一页没有官方音色");
  } else {
    setCloneStatus(
      `官方音色已加载 ${state.officialBuffer.length} 条 · 第 ${target} 页`
    );
  }
}

async function fetchOfficialChunk(reset = false) {
  if (state.officialLoading) return false;
  if (!state.status || state.status.backend !== "cloud" || !state.status.healthy) {
    setCloneStatus("云端 API 暂不可达，稍后再试");
    return false;
  }
  if (reset) {
    state.officialBuffer = [];
    state.officialNextToken = "";
    state.officialHasMore = true;
    state.officialPage = 1;
    state.officialQuery = ($("cloud-voice-search")?.value || "").trim();
    state.officialError = false;
  }
  if (!state.officialHasMore) return false;
  const query = ($("cloud-voice-search")?.value || "").trim();
  if (!reset && query !== state.officialQuery) {
    return fetchOfficialChunk(true);
  }
  state.officialLoading = true;
  setCloneStatus("正在查询官方音色（首批 50 条）…");
  try {
    const params = {
      page: 1,
      page_size: 50,
      search: state.officialQuery,
      voice_type: "default",
      refresh: reset ? "1" : "0",
    };
    if (!reset && state.officialNextToken) {
      params.next_page_token = state.officialNextToken;
    }
    let payload = await apiGet("voices", params);
    if ((!payload || payload.error) && reset) {
      await new Promise((resolve) => setTimeout(resolve, 700));
      payload = await apiGet("voices", params);
    }
    if (!payload || payload.error) {
      state.officialError = true;
      const reason = (payload && payload.message) || "官方音色查询失败";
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
      setCloneStatus(reason);
      return false;
    }
    const incoming = Array.isArray(payload.voices) ? payload.voices : [];
    const seen = new Set(state.officialBuffer.map((v) => v.id));
    for (const item of incoming) {
      if (item && item.id && !seen.has(item.id)) {
        seen.add(item.id);
        state.officialBuffer.push(item);
      }
    }
    state.officialNextToken = payload.next_page_token || "";
    state.officialHasMore = Boolean(payload.has_more);
    state.officialAt = Date.now();
    state.officialError = false;
    renderOfficialPage(reset ? 1 : state.officialPage);
    return true;
  } catch (err) {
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
    state.officialLoading = false;
  }
}

async function loadOfficialVoices(force = false) {
  const query = ($("cloud-voice-search")?.value || "").trim();
  if (!force && state.officialBuffer.length && query === state.officialQuery) {
    renderOfficialPage(state.officialPage || 1);
    return;
  }
  state.officialQuery = query;
  await fetchOfficialChunk(true);
}

async function goOfficialPage(page) {
  const target = Math.max(1, page);
  const start = (target - 1) * state.cloudPageSize;
  if (start >= state.officialBuffer.length && state.officialHasMore) {
    await fetchOfficialChunk(false);
  }
  if (start < state.officialBuffer.length) {
    renderOfficialPage(target);
  } else {
    setCloneStatus("没有更多官方音色了");
  }
}

function schedulePageEnter() {
  if (!state.initialized) return;
  clearTimeout(state.entryTimer);
  state.entryTimer = setTimeout(async () => {
    state.cloneOpenedAt = 0;
    await refresh();
    if (!state.status) return;
    if (state.status.backend !== "cloud") {
      await loadVoices(true);
    }
  }, 300);
}

async function loadVoices(force, page, refresh) {
  if (state.voicesLoading) return;
  if (state.busy && !force) return;
  const fresh = Date.now() - state.voicesAt < 12000;
  if (!force && fresh) return;
  if (!refresh && Date.now() < state.voicesCooldownUntil) return;
  const cloud = state.status && state.status.backend === "cloud";
  const targetPage = page || state.cloudPage || 1;
  const token = cloud ? (state.cloudPageTokens[targetPage] || "") : "";
  state.voicesLoading = true;
  try {
    const payload = await apiGet("voices", cloud ? {
      page: targetPage,
      page_size: state.cloudPageSize,
      search: ($("cloud-voice-search")?.value || "").trim(),
      voice_type: state.cloudVoiceType,
      next_page_token: token,
      refresh: refresh ? "1" : "0",
    } : {});
    if (cloud) {
      if (payload && payload.error && state.cloudVoiceType === "personal" && state.cloneVoicesPayload) {
        setCloneStatus(
          `${payload.message || "查询失败"}（上次更新：${formatUpdateTime(state.cloneVoicesAt)}）`
        );
        return;
      }
      renderCloudVoices(payload);
    } else {
      renderVoices(payload);
    }
  } catch (err) {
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
    state.voicesLoading = false;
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

let localClonePreviewReady = false;
let localClonePreviewSnapshot = "";
let localCloneSavedId = "";
let localCloneSourceUrl = "";

function setLocalCloneStatus(text) {
  const node = $("clone-status");
  if (node) node.textContent = text || "";
}

function resetLocalClonePlayer() {
  const audio = $("clone-preview-audio");
  if (!audio) return;
  audio.pause();
  audio.removeAttribute("src");
  audio.hidden = true;
  audio.load();
}

function invalidateLocalClonePreview(resetSaved = true) {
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

  const generate = $("clone-generate-btn");
  const save = $("clone-btn");
  if (generate) generate.disabled = true;
  if (save) save.disabled = true;
  setLocalCloneStatus("正在生成预览，首次编码可能需要几秒…");

  try {
    const audioB64 = await fileToBase64(file);
    const res = await apiPost("voice_preview", {
      audio_b64: audioB64,
      ref_text: refText,
    });
    if (!res.ok) {
      setLocalCloneStatus(res.message || "预览生成失败");
      toast(res.message || "预览生成失败");
      return;
    }
    localClonePreviewReady = true;
    localClonePreviewSnapshot = refText;
    const audio = $("clone-preview-audio");
    audio.hidden = false;
    audio.src = `data:${res.mime || "audio/wav"};base64,${res.audio_b64}`;
    audio.play().catch(() => {});
    if (save) {
      save.disabled = false;
      save.textContent = "保存音色";
    }
    setLocalCloneStatus("预览已生成，确认满意后再保存音色");
  } catch (err) {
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
      btn.disabled = false;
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

function showCloudClonePlayer(audioB64) {
  const audio = $("cloud-clone-audio");
  if (!audio) return;
  audio.src = `data:audio/wav;base64,${audioB64}`;
  audio.hidden = false;
}

function previewCloudCloneSource() {
  const fileInput = $("cloud-clone-file");
  const file = fileInput.files && fileInput.files[0];
  if (!file) return toast("先选一段 WAV 音频");
  resetCloudClonePlayer();
  cloudCloneSourceUrl = URL.createObjectURL(file);
  const audio = $("cloud-clone-audio");
  audio.hidden = false;
  audio.src = cloudCloneSourceUrl;
  audio.play().catch(() => toast("这个音频无法播放"));
  setCloudCloneStatus("正在播放：原参考音频");
}

async function generateCloudClonePreview() {
  const fileInput = $("cloud-clone-file");
  const file = fileInput.files && fileInput.files[0];
  const name = $("cloud-clone-name").value.trim();
  const languageCode = "zh";
  if (!file) return toast("先选一段 WAV 音频");
  if (!/\.wav$/i.test(file.name)) return toast("目前只支持 WAV，先转成 wav 再传");
  if (file.size > 5 * 1024 * 1024) return toast("官方克隆参考音频上限约 5 MB");
  if (!name) return toast("先填音色名称");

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
    const res = await apiPost("cloud_clone_preview", {
      name,
      language_code: languageCode,
      audio_b64: audioB64,
    });
    if (!res.ok) {
      setCloudCloneStatus(res.message || "官方克隆预览失败");
      return;
    }
    cloudClonePreview = res;
    if (res.requires_verification) {
      setCloudCloneStatus(
        "预览已生成，但官方要求先完成验证；请点下方「去官方页面看看」完成验证后再保存。"
      );
      return;
    }
    if (!res.audio_b64) {
      setCloudCloneStatus(
        "预览已生成，但试听音频暂时不可用；可以点「保存音色」直接保存。"
      );
      $("cloud-clone-save-btn").disabled = false;
      $("cloud-clone-save-btn").textContent = "保存音色";
      return;
    }
    showCloudClonePlayer(res.audio_b64);
    $("cloud-clone-save-btn").disabled = false;
    $("cloud-clone-save-btn").textContent = "保存音色";
    setCloudCloneStatus("预览已生成，试听满意后点「保存音色」。");
  } catch (err) {
    setCloudCloneStatus(`生成失败：${err.message || err}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "生成预览";
  }
}

async function saveCloudClonePreview() {
  if (!cloudClonePreview || !cloudClonePreview.preview_id) {
    return toast("先生成预览");
  }
  const preview = cloudClonePreview;
  const name = $("cloud-clone-name").value.trim();
  const languageCode = "zh";
  if (!name) return toast("先填音色名称");
  const btn = $("cloud-clone-save-btn");

  // 第二步：已保存过，再点一次设为当前音色。
  if (preview.saved_voice_id) {
    btn.disabled = true;
    btn.textContent = "切换中…";
    try {
      const res = await apiPost("voice", { voice_id: preview.saved_voice_id });
      if (!res.ok) {
        setCloudCloneStatus(res.message || "设为当前音色失败");
        return;
      }
      setCloudCloneStatus(res.message || "已设为当前音色");
      cloudClonePreview = null;
      resetCloudClonePlayer();
      $("cloud-clone-file").value = "";
      $("cloud-clone-name").value = "";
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
      preview_id: preview.preview_id,
      name,
      language_code: languageCode,
    });
    if (!res.ok) {
      setCloudCloneStatus(res.message || "保存失败");
      return;
    }
    preview.saved_voice_id = res.voice_id;
    btn.textContent = "设为当前音色";
    btn.disabled = false;
    await fetchCloneVoices(true);
    setCloudCloneStatus(
      `已保存到账号：${name}。音色列表已更新；确认后点「设为当前音色」。`
    );
  } catch (err) {
    setCloudCloneStatus(`保存失败：${err.message || err}`);
  } finally {
    if (!preview.saved_voice_id) {
      btn.disabled = !cloudClonePreview;
      btn.textContent = "保存音色";
    }
  }
}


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

async function preview(resample = false) {
  const text = $("preview-text").value.trim();
  if (!text) return toast("先写点要读的内容");
  const voice = $("preview-voice").value || "";
  const speed = Math.max(0.5, Math.min(2.0, Number($("preview-speed").value || 1.0)));
  const pitch = Math.max(-12, Math.min(12, Number($("preview-pitch").value || 0)));

  const btn = $("preview-btn");
  const resampleBtn = $("preview-resample-btn");
  btn.disabled = true;
  btn.textContent = "合成中…";
  if (resampleBtn) resampleBtn.disabled = true;
  try {
    const res = await apiPost("preview", {
      text,
      voice_id: voice,
      speed,
      pitch,
      style_preset: $("preview-style").value || "",
      custom_instruction: $("preview-instruction").value.trim(),
      resample: Boolean(resample),
    });
    if (!res.ok) {
      toast(res.message || "合成失败");
      return;
    }
    const audio = $("preview-audio");
    audio.hidden = false;
    $("download-hint").classList.add("show");
    audio.src = `data:audio/wav;base64,${res.audio_b64}`;
    audio.play().catch(() => {});
  } catch (err) {
    toast(`出错了：${err.message || err}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "合成试听";
    if (resampleBtn) resampleBtn.disabled = false;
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
  audio.src = localCloneSourceUrl;
  audio.play().catch(() => {});
  setLocalCloneStatus("正在播放：原参考音频");
}

/* ------------------------------------------------------------------ 渲染 */

function applyCloudVoiceTab() {
  document.querySelectorAll("[data-cloud-type]").forEach((btn) => {
    btn.classList.toggle("on", btn.dataset.cloudType === state.cloudVoiceType);
  });
}

function updateDownloadHint(st) {
  const box = $("download-hint");
  if (!box) return;
  box.textContent = st.downloads_dir
    ? `试听音频可下载（播放器「⋮」→ 下载），默认存到 ${st.downloads_dir}；浏览器若改过下载位置以浏览器为准`
    : "试听音频可下载（播放器「⋮」→ 下载）";
}

function renderCloudStatus(st) {
  applyCloudVoiceTab();
  updateDownloadHint(st);
  $("cloud-api").textContent = st.api || "—";
  $("cloud-key-state").textContent = st.api_key_configured ? "API Key · 已配置" : "API Key · 未配置";
  const current = (st.config && st.config.voice_id) || "";
  if (st.voice_name) state.cloudVoiceName = st.voice_name;
  $("cloud-current-voice").textContent = st.voice_name || state.cloudVoiceName || current || "未配置";
  $("preview-hint").textContent = st.healthy
    ? "云端合成 · 与插件共用语气、语速、音调、音量"
    : "云端 API 暂不可达，试听可能失败";
  $("preview-style-field").hidden = true;
  $("preview-instruction-label").textContent =
    "自定义语气指令（留空则由插件自动分析）";
  $("cloud-voice-select").disabled = state.busy || !st.healthy;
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
  const presets = st.presets || [];
  if (styleSelect.options.length !== presets.length) {
    styleSelect.innerHTML = "";
    presets.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = p.label;
      styleSelect.appendChild(opt);
    });
  }
  if (!state.previewDefaultsApplied && st.defaults) {
    styleSelect.value = st.defaults.style_preset || "normal";
    if (!$("preview-instruction").value) {
      $("preview-instruction").value = st.defaults.custom_instruction || "";
    }
    state.previewDefaultsApplied = true;
  }

  const missing = [];
  if (!st.api_key_configured) missing.push("设置里还没填 Breeze Blue API Key");
  if (!current) missing.push("设置里还没填云端 voice_id");
  if (missing.length) banner(missing.join(" · "));
  else if (!st.healthy) banner("云端 API 暂不可达，请检查密钥、地址或网络。");
  else banner("");

  if (st.healthy && state.initialized && state.clonePendingEntry) {
    state.clonePendingEntry = false;
    fetchCloneVoices(true);
  }
  state.wasHealthy = Boolean(st.healthy);
}

function renderStatus(st) {
  state.status = st;
  const cloud = st.backend === "cloud";
  const [text, kind] = statusLabel(st);
  $("state-pill").className = `pill ${kind}`;
  $("state-text").textContent = cloud
    ? (st.healthy ? "云端在线" : "云端离线")
    : (st.healthy ? "本地在线" : "本地离线");
  $("backend-pill").textContent = cloud ? "云端 API" : "本地部署";
  $("local-service-card").hidden = cloud;
  $("cloud-service-card").hidden = !cloud;
  $("local-studio-card").hidden = cloud || !st.healthy;
  $("cloud-voices-card").hidden = !cloud;
  $("preview-card").hidden = cloud ? false : !st.healthy;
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
  updateDownloadHint(st);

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

  // 原生界面兜底链接
  const native = $("native-link");
  const url = st.webui || st.api || "";
  native.dataset.url = url;
  native.hidden = !url;

  // 运行中进程的启动参数和当前配置不一致（改过端口/音色目录后没重启服务）
  const warn = $("args-warn");
  const runningDir = st.voices_dir_running || "";
  const expectDir = st.voices_dir || "";
  if (runningDir && expectDir && runningDir !== expectDir) {
    warn.textContent = `服务还在用旧参数跑着（音色目录 ${runningDir}），点「重启」后会切到 ${expectDir} 并自动迁移旧音色。`;
    warn.hidden = false;
  } else {
    warn.hidden = true;
  }

  // 工作台只在服务在线时显示
  $("cloud-service-card").hidden = true;
  $("cloud-voices-card").hidden = true;
  $("local-studio-card").hidden = !st.healthy;

  // 风格预设下拉：选项来自后端，首次加载时套用插件当前设置
  $("preview-style-field").hidden = false;
  $("preview-instruction-label").textContent =
    "自定义语气指令（留空则使用下面的风格预设）";
  const styleSelect = $("preview-style");
  const presets = st.presets || [];
  if (styleSelect.options.length !== presets.length) {
    styleSelect.innerHTML = "";
    presets.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = p.label;
      styleSelect.appendChild(opt);
    });
  }
  if (!state.previewDefaultsApplied && st.defaults) {
    styleSelect.value = st.defaults.style_preset || "normal";
    if (!$("preview-instruction").value) {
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

async function refresh() {
  if (state.busy) return;
  try {
    const st = await apiGet("status");
    $("subtitle").textContent = st.backend === "cloud"
      ? (st.healthy ? `云端 API 已连接 · ${st.api || ""}` : "云端 API 未连接，请检查设置")
      : (st.healthy ? `服务运行中 · ${st.api}` : "服务未运行，点下面的按钮启动");
    renderStatus(st);
  } catch (err) {
    $("subtitle").textContent = `读取状态失败：${err.message || err}`;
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

/* ------------------------------------------------------------------ 事件 */

$("refresh-btn").addEventListener("click", async () => {
  await refresh();
  if (state.status?.backend === "cloud") {
    if (state.cloudVoiceType === "default") await loadOfficialVoices(true);
    else await fetchCloneVoices(true);
  } else {
    await loadVoices(true, state.localPage, true);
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
$("voice-body").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-action]");
  if (!btn) return;
  const row = btn.closest("tr");
  const id = row && row.dataset.id;
  if (!id) return;
  const voice = state.voices.find((v) => v.id === id) || {};
  if (btn.dataset.action === "preview") {
    $("preview-voice").value = id;
    preview();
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
});

$("clone-btn").addEventListener("click", cloneVoice);
$("clone-preview-btn").addEventListener("click", previewLocalFile);
$("clone-generate-btn").addEventListener("click", clonePreview);
$("clone-file").addEventListener("change", () => {
  invalidateLocalClonePreview();
  setLocalCloneStatus("参考音频已更换，请重新生成预览");
});
$("clone-text").addEventListener("input", () => {
  if ($("clone-text").value.trim() === localClonePreviewSnapshot) return;
  if (localClonePreviewReady || localCloneSavedId) {
    invalidateLocalClonePreview();
    setLocalCloneStatus("逐字文本已修改，请重新生成预览");
  }
});
$("cloud-clone-file").addEventListener("change", () => {
  cloudClonePreview = null;
  resetCloudClonePlayer();
  $("cloud-clone-save-btn").disabled = true;
  $("cloud-clone-save-btn").textContent = "保存音色";
  setCloudCloneStatus("参考音频已更换，请重新生成预览");
});
$("cloud-clone-preview-btn").addEventListener("click", generateCloudClonePreview);
$("cloud-clone-source-btn").addEventListener("click", previewCloudCloneSource);
$("cloud-clone-save-btn").addEventListener("click", saveCloudClonePreview);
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
  const pages = Math.max(1, Math.ceil(state.voices.length / state.localPageSize));
  if (state.localPage < pages) {
    state.localPage += 1;
    renderVoices({ voices: state.voices, current: (state.status?.config?.voice_id) || "" });
  }
});

async function setVoice(id) {
  if (!id) return;
  try {
    const res = await apiPost("voice", { voice_id: id });
    if (res.voice_name) state.cloudVoiceName = res.voice_name;
    toast(res.message || (res.ok ? "音色已切换" : "切换失败"));
    if (state.cloudVoiceType === "default") {
      renderOfficialPage(state.officialPage || 1);
    } else {
      await loadVoices(true, undefined, true);
    }
    await refresh();
  } catch (err) {
    toast(`出错了：${err.message || err}`);
    await refresh();
  }
}

$("cloud-voice-select").addEventListener("change", (e) => setVoice(e.target.value));
$("cloud-voice-body").addEventListener("click", (e) => {
  const preview = e.target.closest("[data-cloud-preview]");
  if (preview) {
    playCloudPreview(preview.dataset.cloudPreview, preview);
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
    if (state.cloudVoiceType === "default") loadOfficialVoices(true);
    else loadVoices(true, 1, true);
  }
});
document.querySelectorAll("[data-cloud-type]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const next = btn.dataset.cloudType;
    if (next === state.cloudVoiceType) return;
    state.cloudVoiceType = next;
    state.cloudPage = 1;
    state.cloudPageTokens = {};
    applyCloudVoiceTab();
    if (next === "personal") {
      if (state.cloneVoicesPayload) {
        renderCloudVoices(state.cloneVoicesPayload);
      } else {
        setCloneStatus("暂无克隆音色缓存，请点「刷新音色」");
      }
    } else {
      loadOfficialVoices(false);
    }
  });
});
$("cloud-voice-search-btn").addEventListener("click", () => {
  state.cloudPageTokens = {};
  if (state.cloudVoiceType === "default") loadOfficialVoices(true);
  else loadVoices(true, 1, true);
});
$("cloud-refresh-btn").addEventListener("click", () => {
  if (state.cloudVoiceType === "default") loadOfficialVoices(true);
  else loadVoices(true, state.cloudPage, true);
});
$("cloud-first-btn").addEventListener("click", () => {
  if (state.cloudVoiceType === "default") goOfficialPage(1);
  else loadVoices(true, 1, true);
});
$("cloud-prev-btn").addEventListener("click", () => {
  if (state.cloudPage > 1) {
    if (state.cloudVoiceType === "default") goOfficialPage(state.cloudPage - 1);
    else loadVoices(true, state.cloudPage - 1, true);
  }
});
$("cloud-next-btn").addEventListener("click", () => {
  if (!state.cloudHasMore) return;
  if (state.cloudVoiceType === "default") goOfficialPage(state.cloudPage + 1);
  else loadVoices(true, state.cloudPage + 1, true);
});
$("cloud-test-btn").addEventListener("click", async () => {
  await refresh();
  toast(state.status?.healthy ? "云端 API 连接正常" : "云端 API 连接失败，请检查设置");
});
for (const id of ["cloud-clone-link", "cloud-api-key-link", "cloud-delete-link"]) {
  const link = $(id);
  if (!link) continue;
  link.addEventListener("click", async () => {
    const url = link.dataset.url;
    if (!url) return;
    try {
      const res = await apiPost("open_external", { url });
      if (id === "cloud-clone-link") state.cloneOpenedAt = Date.now();
      toast(id === "cloud-clone-link"
        ? "已打开官方页面；保存后回到本页刷新音色"
        : id === "cloud-delete-link"
          ? "已打开官方音色管理页面，可在那里删除音色"
          : (res.message || "已在浏览器打开 API Key 页面"));
    } catch (err) {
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

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) schedulePageEnter();
});

window.addEventListener("blur", () => {
  state.lastBlurAt = Date.now();
});

window.addEventListener("focus", () => {
  if (state.cloneOpenedAt || !state.lastBlurAt || Date.now() - state.lastBlurAt > 1000) {
    schedulePageEnter();
  }
});

window.addEventListener("pageshow", () => schedulePageEnter());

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
  if (!document.hidden) refresh();
}, 3000);
state.voicesTimer = setInterval(() => {
  if (document.hidden || state.busy) return;
  if (!state.status || !state.status.healthy) return;
  if (state.status.backend === "cloud") return;
  loadVoices(true, state.localPage);
}, 3000);





















