// Fish TTS 控制台 v4.1.1：音色库 + 多音色绑定 + 重新分类的设置中心。
// 页面运行在 AstrBot 沙箱 iframe（allow-scripts allow-forms allow-downloads）：
//   - 无 allow-modals：不用 alert / confirm，提示与二次确认均在页内完成；
//   - 无 allow-same-origin：不用 localStorage，状态由后端接口维护。
const bridge = window.AstrBotPluginView;
const $ = (id) => document.getElementById(id);

const els = {
  chips: $("chips"), banners: $("banners"), fatal: $("fatal"), fatalText: $("fatal-text"), retry: $("btn-retry"),
  tabVoices: $("tab-voices"), tabVoiceCount: $("tab-voice-count"),
  tabBindings: $("tab-bindings"), tabBindCount: $("tab-bind-count"),
  tabSettings: $("tab-settings"), tabDot: $("tab-dot"),
  panelVoices: $("panel-voices"), panelBindings: $("panel-bindings"), panelSettings: $("panel-settings"),
  // 音色库
  testText: $("test-text"), tagChips: $("tag-chips"), testCurrent: $("btn-test-current"),
  makeDefault: $("btn-default"), add: $("btn-add"), list: $("list"), count: $("count"),
  formCard: $("form-card"), formTitle: $("form-title"), name: $("f-name"), id: $("f-id"), note: $("f-note"),
  save: $("btn-save"), testForm: $("btn-test-form"), cancel: $("btn-cancel"),
  // 多音色绑定
  fallbackVoiceName: $("fallback-voice-name"), bindCount: $("bind-count"), addBind: $("btn-add-bind"),
  bindFilters: $("bind-filters"), bindFormCard: $("bind-form-card"), bindFormTitle: $("bind-form-title"),
  bindScopeGroup: $("b-scope-group"), bindCandidates: $("bind-candidates"),
  bindCandidatesLabel: $("bind-candidates-label"), bindCandidatesList: $("bind-candidates-list"),
  bindTargetLabel: $("b-target-label"), bindTarget: $("b-target"), bindTargetHelp: $("b-target-help"),
  bindVoice: $("b-voice"), testBindVoice: $("btn-test-bind-voice"), bindNote: $("b-note"),
  saveBind: $("btn-save-bind"), cancelBind: $("btn-cancel-bind"), bindList: $("bind-list"),
  // 设置
  search: $("search"), searchClear: $("btn-search-clear"), filterDirty: $("btn-filter-dirty"),
  toggleAll: $("btn-toggle-all"), sectionNav: $("section-nav"),
  warnings: $("warnings"), warningsList: $("warnings-list"), warningsClose: $("btn-warnings-close"),
  common: $("common"), commonCount: $("common-count"), groups: $("groups"),
  advanced: $("advanced"), advancedCount: $("advanced-count"), advancedToggle: $("btn-advanced"),
  advancedGroups: $("advanced-groups"), advancedMod: $("advanced-mod"), noMatch: $("no-match"),
  // 底部与通知
  dock: $("dock"), player: $("player"), playerLabel: $("player-label"), audio: $("audio"), playerClose: $("btn-player-close"),
  savebar: $("savebar"), saveCount: $("save-count"), discard: $("btn-discard"), saveSettings: $("btn-save-settings"),
  toast: $("toast"),
};

// ---------- 状态 ----------
let activeTab = "voices";
let voice = {
  voices: [], bindings: [], targets: { personas: [], platforms: [], chats: [] },
  active: "", default_id: "", backend: "fish", has_key: true, max_voices: 50, max_bindings: 200, test_max_chars: 200,
};
let editing = null; // 正在编辑的音色原名称；null = 新增
let confirmingVoice = null;
let voiceConfirmTimer = 0;

let bindScope = "persona";
let bindFilter = "all";
let editingBind = null; // {scope, target}；null = 新增
let confirmingBind = null; // "scope:target"
let bindConfirmTimer = 0;

let toastTimer = 0;
let busy = false;
let testing = false;

// ---------- 设置分类与排序方案（不改动后端配置路径，未登记的新增项自动归入高级兜底组） ----------
const COMMON_LAYOUT = [
  {
    id: "common:trigger",
    icon: "⚙️",
    title: "触发与作用范围",
    desc: "控制总开关、朗读长度上限、触发概率、主动消息与平台跳过",
    paths: [
      "basic.enabled",
      "basic.max_chars",
      "basic.trigger_probability",
      "basic.proactive_messages",
      "basic.only_llm_result",
      "basic.skip_platforms",
    ],
  },
  {
    id: "common:fish",
    icon: "🐟",
    title: "语音服务与音质",
    desc: "合成方式、API Key、S3 Pro 模型、默认音色、语速音量与语言提示",
    withTest: true,
    paths: [
      "fish.backend",
      "fish.api_key",
      "fish.model",
      "fish.reference_id",
      "fish.format",
      "fish_advanced.speed",
      "fish_advanced.volume",
      "fish_advanced.latency",
      "fish_advanced.language",
    ],
  },
  {
    id: "common:emotion",
    icon: "🎭",
    title: "情绪与表现力标签",
    desc: "方括号情绪标签与 S3 Pro 尖括号成对作用域标签的识别、注入和剥离",
    paths: [
      "emotion.enabled",
      "emotion.inject_prompt",
      "emotion.prompt",
      "emotion.strip_in_text",
      "emotion.tag_mode",
    ],
  },
  {
    id: "common:reading",
    icon: "🧹",
    title: "消息规则与防重",
    desc: "保留原文、链接附带策略、遇到代码块或 @ 时的动作，以及同轮重复处理",
    paths: [
      "reading.keep_text",
      "reading.url_action",
      "reading.skip_if_code",
      "reading.skip_if_at",
      "reading.dedupe_same_event",
    ],
  },
  {
    id: "common:memory",
    icon: "🧠",
    title: "语音记忆与引用",
    desc: "记录机器人发过的语音文字，支持引用语音识别与上下文自动补充",
    paths: [
      "memory.enabled",
      "memory.inject_quote",
      "memory.recent_mode",
      "memory.persist",
    ],
  },
];

const ADVANCED_LAYOUT = [
  {
    id: "adv:s3_tuning",
    icon: "🎛️",
    title: "S3 Pro 精调与旧版采样",
    desc: "文本与响度标准化、质量保护、自定义发音词典，以及旧版 S2 采样参数",
    withTest: true,
    paths: [
      "fish_advanced.normalize",
      "fish_advanced.normalize_loudness",
      "fish_advanced.quality_guard",
      "fish_advanced.pronunciation_dictionary",
      "fish_advanced.temperature",
      "fish_advanced.top_p",
    ],
  },
  {
    id: "adv:text_clean",
    icon: "🔍",
    title: "文本清洗与标签细则",
    desc: "长度下限、URL / @ / Emoji / Markdown 清洗细节、正则过滤与白名单扩展标签",
    paths: [
      "basic.min_chars",
      "reading.filter_url",
      "reading.strip_at_text",
      "reading.strip_emoji",
      "reading.cleanup_markdown",
      "reading.custom_filter_patterns",
      "emotion.max_tags",
      "emotion.extra_tags",
    ],
  },
  {
    id: "adv:memory_detail",
    icon: "🧠",
    title: "记忆容量与提示模板",
    desc: "保留条数与时长、唤醒关键词、时间容差以及注入给大模型的说明文案",
    paths: [
      "memory.size",
      "memory.keep_hours",
      "memory.recent_count",
      "memory.recent_minutes",
      "memory.recent_keywords",
      "memory.match_tolerance",
      "memory.quote_note",
      "memory.recent_note",
    ],
  },
  {
    id: "adv:network",
    icon: "🌐",
    title: "网络连接、超时与扩展",
    desc: "自定义接口反代地址、请求超时上限、失败重试次数与额外 JSON 请求体",
    paths: [
      "fish.api_base",
      "basic.tts_timeout",
      "fish_advanced.retries",
      "fish_advanced.extra_body",
    ],
  },
];

const SCOPE_META = {
  persona: {
    badge: "🎭 人设",
    short: "人设",
    label: "AstrBot 人设名称",
    placeholder: "例如：default 或你的自定义人设名",
    help: "当会话使用该 AstrBot 人设且未命中专属群聊/私聊绑定时，自动切换为对应音色。",
    candTitle: "检测到的人设（点选填入）：",
  },
  group: {
    badge: "👥 群聊",
    short: "群聊",
    label: "群号（可选带平台前缀）",
    placeholder: "例如：123456789 或 qq:123456789",
    help: "最高优先级。直接填群号可匹配任意平台同号群；多平台重号时填 平台:群号，也可直接粘贴会话标识。",
    candTitle: "最近活跃的群聊（点选填入）：",
  },
  private: {
    badge: "💬 私聊",
    short: "私聊",
    label: "私聊用户 ID（可选带平台前缀）",
    placeholder: "例如：987654321 或 qq:987654321",
    help: "最高优先级。直接填对方用户 ID 即可匹配；也可填 平台:用户ID 或直接粘贴会话标识。",
    candTitle: "最近活跃的私聊（点选填入）：",
  },
  platform: {
    badge: "📱 平台",
    short: "平台",
    label: "消息平台标识",
    placeholder: "例如：qq、aiocqhttp、telegram、lark",
    help: "可填平台实例 ID 或适配器类型名（不区分大小写），在未命中群聊/私聊与人设绑定时生效。",
    candTitle: "已接入的平台（点选填入）：",
  },
};

const commonPaths = new Set(COMMON_LAYOUT.flatMap((section) => section.paths));
let advancedOpen = false;
let onlyDirty = false;
const itemIndex = new Map();
const controls = new Map();
const rows = new Map();
const groupEls = new Map();
const navPills = new Map();
let form = {};
let secrets = {};
let errors = {};
const openGroups = new Set(["common:trigger", "common:fish"]);
let query = "";

// ---------- DOM 小工具 ----------
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "text") node.textContent = value;
    else if (key === "class") node.className = value;
    else if (key === "hidden") node.hidden = true;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const clone = (value) => (Array.isArray(value) ? [...value] : value);
const errorText = (error) => error?.message || String(error);

function toast(message, isError = false) {
  els.toast.textContent = message;
  els.toast.className = isError ? "show error" : "show";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { els.toast.className = ""; }, isError ? 5200 : 3200);
}

async function copyText(text, label = "内容") {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      toast(`已复制${label}`);
      return;
    }
  } catch { /* 沙箱 iframe 未授权 clipboard-write 时走降级复制 */ }
  const area = el("textarea", { style: "position:fixed;left:-9999px;top:0;opacity:0" });
  area.value = text;
  document.body.append(area);
  area.select();
  const ok = document.execCommand?.("copy");
  area.remove();
  toast(ok ? `已复制${label}` : "浏览器限制了自动复制，请长按或双击手动复制", !ok);
}

async function run(task) {
  if (busy) return undefined;
  busy = true;
  document.body.classList.add("busy");
  try {
    return await task();
  } catch (error) {
    toast(errorText(error), true);
    return undefined;
  } finally {
    busy = false;
    document.body.classList.remove("busy");
  }
}

function syncDock() {
  els.dock.hidden = els.player.hidden && els.savebar.hidden;
  document.documentElement.style.setProperty("--dock-h", els.dock.hidden ? "0px" : `${els.dock.offsetHeight}px`);
}
new ResizeObserver(syncDock).observe(els.dock);

// ---------- 标签页切换 ----------
function setTab(name) {
  activeTab = name;
  const map = {
    voices: [els.tabVoices, els.panelVoices],
    bindings: [els.tabBindings, els.panelBindings],
    settings: [els.tabSettings, els.panelSettings],
  };
  for (const [key, [tab, panel]] of Object.entries(map)) {
    const selected = key === name;
    tab.setAttribute("aria-selected", String(selected));
    panel.hidden = !selected;
  }
  window.scrollTo({ top: 0 });
}

function revealSettings(paths) {
  setTab("settings");
  onlyDirty = false;
  for (const path of paths) {
    const row = rows.get(path);
    if (!row) continue;
    openGroups.add(row.groupId);
    if (!commonPaths.has(path)) advancedOpen = true;
  }
  query = els.search.value = "";
  els.searchClear.hidden = true;
  applyVisibility();
  const first = paths[0];
  const targetRow = rows.get(first)?.root;
  if (targetRow) {
    targetRow.scrollIntoView({ behavior: "smooth", block: "center" });
    targetRow.classList.remove("flash");
    void targetRow.offsetWidth;
    targetRow.classList.add("flash");
  }
  controls.get(first)?.focus();
}

function jumpToGroup(groupId) {
  setTab("settings");
  openGroups.add(groupId);
  const parts = groupEls.get(groupId);
  if (parts?.advanced) advancedOpen = true;
  applyVisibility();
  parts?.root.scrollIntoView({ behavior: "smooth", block: "start" });
}

// ---------- 顶部状态与横幅 ----------
const savedValue = (path, fallback) => (itemIndex.has(path) ? itemIndex.get(path).value : fallback);
const fallbackVoiceLabel = () => voice.active || (voice.default_id ? "设置里的默认 ID" : "Fish 官方默认");

function chip(kind, label, value, onclick = null) {
  if (onclick) {
    return el("button", { type: "button", class: `chip ${kind}`.trim(), onclick }, `${label} `, el("b", { text: value }));
  }
  return el("span", { class: `chip ${kind}`.trim() }, `${label} `, el("b", { text: value }));
}

function renderStatus() {
  const enabled = savedValue("basic.enabled", true);
  const viaFish = voice.backend === "fish";
  const bindTotal = (voice.bindings || []).length;

  const chips = [
    chip(enabled ? "ok" : "warn", "插件", enabled ? "已开启" : "已关闭", () => revealSettings(["basic.enabled"])),
    chip(viaFish ? "ok" : "", "合成", viaFish ? "Fish 直连" : "AstrBot 内置", () => revealSettings(["fish.backend"])),
  ];
  if (viaFish) {
    chips.push(chip(voice.has_key ? "ok" : "warn", "API Key", voice.has_key ? "已设置" : "未设置", () => revealSettings(["fish.api_key"])));
    chips.push(chip("", "默认音色", fallbackVoiceLabel(), () => setTab("voices")));
    chips.push(chip(bindTotal ? "accent" : "", "多音色绑定", bindTotal ? `${bindTotal} 条规则` : "未设置", () => setTab("bindings")));
  }
  els.chips.replaceChildren(...chips);

  els.tabVoiceCount.hidden = !voice.voices.length;
  els.tabVoiceCount.textContent = String(voice.voices.length);
  els.tabBindCount.hidden = !bindTotal;
  els.tabBindCount.textContent = String(bindTotal);
  els.fallbackVoiceName.textContent = fallbackVoiceLabel();

  const warn = [];
  if (!enabled) warn.push(["插件总开关已关闭，现在不会转语音，也不会处理情绪标签。", "basic.enabled", "去开启"]);
  if (!viaFish) warn.push(["当前使用 AstrBot 内置合成。切换到 Fish 直连并保存后，音色库、多音色绑定和试听才会生效。", "fish.backend", "去切换"]);
  if (viaFish && !voice.has_key) warn.push(["还没有填写 Fish API Key，无法试听，也无法合成语音。", "fish.api_key", "去填写"]);
  els.banners.replaceChildren(
    ...warn.map(([text, path, label]) => el("div", { class: "banner" }, el("span", { text }), el("button", { type: "button", text: label, onclick: () => revealSettings([path]) }))),
  );
}

// ---------- 1. 音色库 ----------
function insertTestTag(prefix, wrapTag) {
  const area = els.testText;
  const start = area.selectionStart ?? area.value.length;
  const end = area.selectionEnd ?? area.value.length;
  if (wrapTag) {
    const selected = area.value.slice(start, end);
    const sample = selected || (area.value.trim() ? "重点内容" : "晚安，明天见！");
    const open = `<${wrapTag}>`;
    const close = `</${wrapTag}>`;
    const next = area.value.slice(0, start) + open + sample + close + area.value.slice(end);
    if (next.length <= area.maxLength) {
      area.value = next;
      area.focus();
      area.setSelectionRange(start + open.length, start + open.length + sample.length);
    }
    return;
  }
  const next = area.value.slice(0, start) + prefix + area.value.slice(end);
  if (next.length <= area.maxLength) {
    area.value = next;
    area.focus();
    const caret = start + prefix.length;
    area.setSelectionRange(caret, caret);
  }
}

function renderVoices() {
  const { voices, max_voices: max } = voice;
  els.count.textContent = `${voices.length} / ${max}`;
  els.makeDefault.hidden = !voice.active;
  els.testCurrent.textContent = voice.active ? `试听全局默认「${voice.active}」` : "试听全局默认音色";
  els.list.replaceChildren(...voices.map(renderVoice));
  updateTests();
  if (!voices.length) {
    els.list.replaceChildren(
      el("div", { class: "empty-card", style: "grid-column: 1 / -1;" },
        el("p", { class: "muted", text: "音色库还是空的。添加常用 Fish 音色后，可以随时切换全局音色，或为不同人设与群聊绑定专属声音。" }),
        el("button", { type: "button", class: "primary", text: "＋ 添加第一个音色", onclick: () => triggerAddVoice() }),
      ),
    );
  }
}

function renderVoice(item) {
  const confirmNow = confirmingVoice === item.name;
  const head = el("div", { class: "voice-head" }, el("strong", { text: item.name }));
  if (item.active) head.append(el("span", { class: "badge", text: "全局默认" }));
  if (item.bindings_count > 0) {
    head.append(el("button", {
      type: "button",
      class: "badge subtle",
      text: `已绑定 ${item.bindings_count} 处`,
      title: "查看多音色绑定规则",
      onclick: () => { bindFilter = "all"; setTab("bindings"); renderBindings(); },
    }));
  }

  const idRow = el("div", { class: "vid-row" },
    el("code", { class: "vid", text: item.id, title: item.id }),
    el("button", { type: "button", class: "copy-btn", text: "复制 ID", onclick: () => copyText(item.id, `「${item.name}」的音色 ID`) }),
  );

  const buttons = el("div", { class: "row" },
    el("button", { type: "button", "data-test": "", text: "试听", onclick: () => testVoice({ name: item.name }) }),
  );
  if (!item.active) {
    buttons.append(el("button", { type: "button", class: "primary", text: "设为默认", onclick: () => useVoice(item.name) }));
  }
  buttons.append(
    el("button", { type: "button", class: "soft", text: "绑定…", onclick: () => startBindForVoice(item.name) }),
    el("button", { type: "button", text: "编辑", onclick: () => startEdit(item) }),
    el("button", { type: "button", class: confirmNow ? "danger" : "", text: confirmNow ? "确认删除" : "删除", onclick: () => removeVoice(item.name) }),
  );

  const top = el("div", {}, head);
  if (item.note) top.append(el("p", { class: "note", text: item.note }));
  top.append(idRow);

  return el("article", { class: item.active ? "voice active" : "voice" }, top, buttons);
}

function openForm(open) {
  els.formCard.hidden = !open;
  els.add.setAttribute("aria-expanded", String(open));
  els.add.textContent = open ? "收起表单" : "＋ 添加音色";
}

function resetForm() {
  editing = null;
  els.name.value = els.id.value = els.note.value = "";
  els.formTitle.textContent = "添加音色";
  els.save.textContent = "保存";
  openForm(false);
}

function triggerAddVoice() {
  setTab("voices");
  resetForm();
  openForm(true);
  els.formCard.scrollIntoView({ behavior: "smooth", block: "start" });
  els.name.focus({ preventScroll: true });
}

function startEdit(item) {
  editing = item.name;
  els.name.value = item.name;
  els.id.value = item.id;
  els.note.value = item.note;
  els.formTitle.textContent = `编辑「${item.name}」`;
  els.save.textContent = "保存修改";
  openForm(true);
  els.formCard.scrollIntoView({ behavior: "smooth", block: "start" });
  els.name.focus({ preventScroll: true });
}

function applyVoiceState(next) {
  voice = {
    ...voice,
    ...next,
    bindings: next.bindings || [],
    targets: next.targets || { personas: [], platforms: [], chats: [] },
  };
  els.testText.maxLength = voice.test_max_chars;
  renderVoices();
  renderBindings();
  renderStatus();
}

async function mutate(endpoint, body = {}) {
  const result = await bridge.apiPost(endpoint, body);
  applyVoiceState(result);
  toast(result.message);
}

const saveVoice = () => run(async () => {
  const payload = { name: els.name.value, id: els.id.value, note: els.note.value };
  if (editing) payload.old_name = editing;
  await mutate("voices/save", payload);
  resetForm();
});

const useVoice = (name) => run(() => mutate("voices/use", { name }));

function removeVoice(name) {
  if (confirmingVoice !== name) {
    confirmingVoice = name;
    clearTimeout(voiceConfirmTimer);
    voiceConfirmTimer = setTimeout(() => { confirmingVoice = null; renderVoices(); }, 4000);
    renderVoices();
    return;
  }
  clearTimeout(voiceConfirmTimer);
  confirmingVoice = null;
  run(async () => {
    await mutate("voices/remove", { name });
    if (editing === name) resetForm();
  });
}

// ---------- 2. 多音色绑定 ----------
function setBindScope(scope) {
  bindScope = SCOPE_META[scope] ? scope : "persona";
  for (const btn of els.bindScopeGroup.querySelectorAll("[data-scope]")) {
    const active = btn.dataset.scope === bindScope;
    btn.setAttribute("aria-checked", String(active));
  }
  const meta = SCOPE_META[bindScope];
  els.bindTargetLabel.textContent = meta.label;
  els.bindTarget.placeholder = meta.placeholder;
  els.bindTargetHelp.textContent = meta.help;
  els.bindTarget.classList.toggle("mono", bindScope !== "persona");
  renderBindCandidates();
}

function existingBindingVoice(scope, target) {
  const low = String(target || "").trim().toLowerCase();
  const hit = (voice.bindings || []).find((b) => b.scope === scope && b.target.toLowerCase() === low);
  return hit ? hit.voice : "";
}

function renderBindCandidates() {
  const targets = voice.targets || {};
  const current = els.bindTarget.value.trim().toLowerCase();
  const chips = [];

  if (bindScope === "persona") {
    const list = [...new Set(["default", ...(targets.personas || [])])];
    for (const pid of list) {
      const bound = existingBindingVoice("persona", pid);
      const selected = current === pid.toLowerCase();
      chips.push(el("button", {
        type: "button",
        class: `cand-chip${selected ? " selected" : ""}`,
        onclick: () => { els.bindTarget.value = pid; renderBindCandidates(); },
      }, el("span", { text: pid }), bound ? el("span", { class: "cand-meta", text: `→ ${bound}` }) : null));
    }
  } else if (bindScope === "group" || bindScope === "private") {
    const chats = (targets.chats || []).filter((c) => c.scope === bindScope);
    // 判断是否存在跨平台同 ID，若有则默认填入 platform:id
    const idCounts = {};
    for (const c of chats) idCounts[c.id] = (idCounts[c.id] || 0) + 1;
    for (const c of chats) {
      const val = idCounts[c.id] > 1 && c.platform ? `${c.platform}:${c.id}` : c.id;
      const bound = existingBindingVoice(bindScope, val) || (c.platform ? existingBindingVoice(bindScope, `${c.platform}:${c.id}`) : "");
      const selected = current === val.toLowerCase() || (c.platform && current === `${c.platform}:${c.id}`.toLowerCase());
      const metaParts = [c.name, c.platform, bound ? `→ ${bound}` : ""].filter(Boolean);
      chips.push(el("button", {
        type: "button",
        class: `cand-chip${selected ? " selected" : ""}`,
        onclick: () => {
          els.bindTarget.value = val;
          if (c.name && !els.bindNote.value.trim()) els.bindNote.value = c.name.slice(0, 60);
          renderBindCandidates();
        },
      }, el("span", { class: "mono", text: c.id }), metaParts.length ? el("span", { class: "cand-meta", text: `(${metaParts.join(" · ")})` }) : null));
    }
  } else if (bindScope === "platform") {
    for (const p of targets.platforms || []) {
      const bound = existingBindingVoice("platform", p.id);
      const selected = current === p.id.toLowerCase();
      const extra = [p.type && p.type !== p.id ? p.type : "", bound ? `→ ${bound}` : ""].filter(Boolean);
      chips.push(el("button", {
        type: "button",
        class: `cand-chip${selected ? " selected" : ""}`,
        onclick: () => { els.bindTarget.value = p.id; renderBindCandidates(); },
      }, el("span", { class: "mono", text: p.id }), extra.length ? el("span", { class: "cand-meta", text: `(${extra.join(" · ")})` }) : null));
    }
  }

  els.bindCandidates.hidden = chips.length === 0;
  if (chips.length) {
    els.bindCandidatesLabel.textContent = SCOPE_META[bindScope].candTitle;
    els.bindCandidatesList.replaceChildren(...chips);
  }
}

function populateBindVoiceSelect(preferred = "") {
  const options = voice.voices.map((v) => el("option", {
    value: v.name,
    text: v.note ? `${v.name}（${v.note}）` : v.name,
  }));
  els.bindVoice.replaceChildren(...options);
  const pick = preferred && voice.voices.some((v) => v.name === preferred)
    ? preferred
    : (voice.active || voice.voices[0]?.name || "");
  if (pick) els.bindVoice.value = pick;
}

function openBindForm(open) {
  if (open && !voice.voices.length) {
    toast("请先在「音色库」添加至少一个音色，再创建绑定", true);
    triggerAddVoice();
    return;
  }
  els.bindFormCard.hidden = !open;
  els.addBind.setAttribute("aria-expanded", String(open));
  els.addBind.textContent = open ? "收起表单" : "＋ 新增绑定";
  if (open) {
    populateBindVoiceSelect(els.bindVoice.value);
    setBindScope(bindScope);
  }
  updateTests();
}

function resetBindForm() {
  editingBind = null;
  els.bindTarget.value = "";
  els.bindNote.value = "";
  els.bindFormTitle.textContent = "新增音色绑定";
  els.saveBind.textContent = "保存绑定";
  openBindForm(false);
}

function startBindForVoice(voiceName) {
  setTab("bindings");
  editingBind = null;
  els.bindTarget.value = "";
  els.bindNote.value = "";
  els.bindFormTitle.textContent = `为「${voiceName}」新增绑定`;
  els.saveBind.textContent = "保存绑定";
  openBindForm(true);
  populateBindVoiceSelect(voiceName);
  els.bindFormCard.scrollIntoView({ behavior: "smooth", block: "start" });
  els.bindTarget.focus({ preventScroll: true });
}

function startEditBind(item) {
  editingBind = { scope: item.scope, target: item.target };
  bindScope = item.scope;
  openBindForm(true);
  populateBindVoiceSelect(item.voice);
  els.bindTarget.value = item.target;
  els.bindNote.value = item.note || "";
  setBindScope(item.scope);
  els.bindFormTitle.textContent = `编辑${SCOPE_META[item.scope]?.short || ""}绑定`;
  els.saveBind.textContent = "保存修改";
  els.bindFormCard.scrollIntoView({ behavior: "smooth", block: "start" });
  els.bindTarget.focus({ preventScroll: true });
}

const saveBinding = () => run(async () => {
  const payload = {
    scope: bindScope,
    target: els.bindTarget.value,
    voice: els.bindVoice.value,
    note: els.bindNote.value,
  };
  if (editingBind) {
    payload.old_scope = editingBind.scope;
    payload.old_target = editingBind.target;
  }
  await mutate("voices/bind", payload);
  resetBindForm();
});

function removeBinding(item) {
  const key = `${item.scope}:${item.target.toLowerCase()}`;
  if (confirmingBind !== key) {
    confirmingBind = key;
    clearTimeout(bindConfirmTimer);
    bindConfirmTimer = setTimeout(() => { confirmingBind = null; renderBindings(); }, 4000);
    renderBindings();
    return;
  }
  clearTimeout(bindConfirmTimer);
  confirmingBind = null;
  run(async () => {
    await mutate("voices/unbind", { scope: item.scope, target: item.target });
    if (editingBind && editingBind.scope === item.scope && editingBind.target === item.target) {
      resetBindForm();
    }
  });
}

function renderBindings() {
  const bindings = voice.bindings || [];
  const max = voice.max_bindings || 200;
  els.bindCount.textContent = `${bindings.length} / ${max}`;

  // 统计各类型数量并更新筛选器
  const counts = { all: bindings.length, group: 0, private: 0, persona: 0, platform: 0 };
  for (const b of bindings) counts[b.scope] = (counts[b.scope] || 0) + 1;
  els.bindFilters.hidden = bindings.length === 0;
  if (bindFilter !== "all" && !counts[bindFilter]) bindFilter = "all";
  for (const btn of els.bindFilters.querySelectorAll("[data-bind-filter]")) {
    const key = btn.dataset.bindFilter;
    const label = key === "all" ? "全部" : SCOPE_META[key].short;
    const n = counts[key] || 0;
    btn.textContent = n ? `${label} (${n})` : label;
    btn.hidden = key !== "all" && n === 0;
    btn.setAttribute("aria-pressed", String(key === bindFilter));
  }

  if (!els.bindFormCard.hidden) {
    const currentVoice = els.bindVoice.value;
    if (!voice.voices.length) resetBindForm();
    else {
      populateBindVoiceSelect(currentVoice);
      renderBindCandidates();
    }
  }

  if (!voice.voices.length) {
    els.bindList.replaceChildren(
      el("div", { class: "empty-card", style: "grid-column: 1 / -1;" },
        el("p", { class: "muted", text: "还没有可用的音色。先在「音色库」保存几个音色，再来给不同人设、群聊或平台分配专属声音吧。" }),
        el("button", { type: "button", class: "primary", text: "去音色库添加音色", onclick: () => triggerAddVoice() }),
      ),
    );
    updateTests();
    return;
  }

  const order = { group: 0, private: 1, persona: 2, platform: 3 };
  const visible = bindings
    .filter((b) => bindFilter === "all" || b.scope === bindFilter)
    .sort((a, b) => (order[a.scope] ?? 9) - (order[b.scope] ?? 9));

  if (!visible.length) {
    els.bindList.replaceChildren(
      el("div", { class: "empty-card", style: "grid-column: 1 / -1;" },
        el("p", { class: "muted", text: "还没有添加多音色绑定规则。目前所有聊天均使用全局默认音色。" }),
        el("button", { type: "button", class: "soft", text: "＋ 创建第一条绑定规则", onclick: () => openBindForm(true) }),
      ),
    );
    updateTests();
    return;
  }

  els.bindList.replaceChildren(...visible.map((item) => {
    const meta = SCOPE_META[item.scope] || SCOPE_META.group;
    const key = `${item.scope}:${item.target.toLowerCase()}`;
    const confirmNow = confirmingBind === key;
    const top = el("div", {},
      el("div", { class: "bind-top" },
        el("span", { class: `scope-tag scope-${item.scope}`, text: meta.badge }),
        el("span", { class: `bind-target${item.scope === "persona" ? " is-persona" : ""}`, text: item.target }),
      ),
      el("div", { class: "bind-route", style: "margin-top: 8px;" },
        el("span", { class: "muted", text: "使用音色 →" }),
        el("span", { class: "bind-voice-pill", text: `🔊 ${item.voice}` }),
      ),
      item.note ? el("p", { class: "note", text: item.note }) : null,
    );
    const actions = el("div", { class: "row" },
      el("button", { type: "button", "data-test": "", text: "试听", onclick: () => testVoice({ name: item.voice }) }),
      el("button", { type: "button", text: "编辑", onclick: () => startEditBind(item) }),
      el("button", {
        type: "button",
        class: confirmNow ? "danger" : "",
        text: confirmNow ? "确认解除" : "解除绑定",
        onclick: () => removeBinding(item),
      }),
    );
    return el("article", { class: "bind-card" }, top, actions);
  }));
  updateTests();
}

// ---------- 试听播放 ----------
function updateTests() {
  const savedFishReady = !testing && voice.backend === "fish" && voice.has_key;
  for (const button of els.panelVoices.querySelectorAll("[data-test]")) {
    button.disabled = !savedFishReady;
  }
  for (const button of els.panelBindings.querySelectorAll("[data-test]")) {
    button.disabled = !savedFishReady;
  }
  // 设置页「保存并试听」：只要表单里选的是 Fish 直连且（已有已存 Key 或刚填了新 Key），就能一键保存并试听
  const key = secrets["fish.api_key"];
  const formFishReady = !testing
    && form["fish.backend"] === "fish"
    && !key?.clear
    && Boolean(voice.has_key || key?.value.trim());
  for (const button of els.panelSettings.querySelectorAll("[data-test]")) {
    button.disabled = !formFishReady;
  }
}

function closePlayer() {
  els.audio.pause();
  els.audio.removeAttribute("src");
  els.audio.load();
  els.player.hidden = true;
  syncDock();
}

async function testVoice(target) {
  if (testing || voice.backend !== "fish" || !voice.has_key) return;
  testing = true;
  updateTests();
  els.playerLabel.textContent = "正在请求 Fish Audio 合成…";
  els.audio.hidden = true;
  els.player.hidden = false;
  syncDock();
  try {
    const result = await bridge.apiPost("voices/test", { ...target, text: els.testText.value });
    if (els.player.hidden) return;
    els.playerLabel.textContent = `试听：${result.voice} · 用时 ${result.seconds} 秒`;
    els.audio.src = `data:${result.mime};base64,${result.audio}`;
    els.audio.hidden = false;
    syncDock();
    try {
      await els.audio.play();
    } catch {
      els.playerLabel.textContent += "（浏览器拦截了自动播放，点播放键收听）";
    }
  } catch (error) {
    closePlayer();
    toast(errorText(error), true);
  } finally {
    testing = false;
    updateTests();
  }
}

async function testWithSettings() {
  if (dirtyCount() && !(await saveSettings())) return;
  await testVoice({});
}

// ---------- 3. 设置：状态与校验联动 ----------
const normalize = (item, value) => {
  if (item.type === "list") return (value || []).map((line) => line.trim()).filter(Boolean);
  if (item.type === "string" || item.type === "text") return String(value ?? "").trim();
  return value;
};

function isDirty(item) {
  if (item.secret) {
    const secret = secrets[item.path];
    return Boolean(secret && (secret.clear || secret.value.trim()));
  }
  return !same(normalize(item, form[item.path]), normalize(item, item.value));
}

const canReset = (item) => !item.secret && !same(normalize(item, form[item.path]), normalize(item, item.default));
const dirtyItems = () => [...itemIndex.values()].filter(isDirty);
const dirtyCount = () => dirtyItems().length;

function isActive(item) {
  return (item.depends || []).every((rule) => rule.in.some((allowed) => same(allowed, form[rule.path])));
}

function payloadValue(item) {
  if (item.secret) {
    const secret = secrets[item.path];
    return secret.clear ? "" : secret.value.trim();
  }
  return item.type === "list" ? normalize(item, form[item.path]) : form[item.path];
}

function collectValues() {
  const values = {};
  for (const item of dirtyItems()) {
    const [group, key] = item.path.split(".");
    (values[group] ??= {})[key] = payloadValue(item);
  }
  return values;
}

function onEdit(path, value) {
  form[path] = value;
  delete errors[path];
  refresh();
  if (onlyDirty) applyVisibility();
}

function refresh() {
  const modified = {};
  let advancedModified = 0;
  for (const item of itemIndex.values()) {
    const row = rows.get(item.path);
    if (!row) continue;
    const dirty = isDirty(item);
    const inactive = !isActive(item);
    const message = errors[item.path];
    if (dirty) {
      modified[row.groupId] = (modified[row.groupId] || 0) + 1;
      if (!commonPaths.has(item.path)) advancedModified++;
    }
    row.root.classList.toggle("dirty", dirty);
    row.root.classList.toggle("inactive", inactive);
    row.root.classList.toggle("has-error", Boolean(message));
    row.reset.hidden = !canReset(item);
    row.needs.hidden = !(inactive && item.needs);
    row.error.hidden = !message;
    row.error.textContent = message || "";
  }
  const total = Object.values(modified).reduce((sum, n) => sum + n, 0);
  for (const [key, parts] of groupEls) {
    const count = modified[key] || 0;
    parts.mod.hidden = !count;
    parts.mod.textContent = `${count} 处修改`;
    if (parts.test) parts.test.textContent = total ? "保存并试听" : "试听当前设置";
    const pill = navPills.get(key);
    if (pill) {
      pill.classList.toggle("has-mod", count > 0);
      pill.textContent = count > 0 ? `${parts.shortTitle} · ${count}` : parts.shortTitle;
    }
  }
  els.advancedMod.hidden = advancedModified === 0;
  els.advancedMod.textContent = `${advancedModified} 处修改`;

  els.filterDirty.hidden = total === 0 && !onlyDirty;
  els.filterDirty.classList.toggle("active", onlyDirty);
  els.filterDirty.textContent = onlyDirty ? "显示全部" : `只看已改 (${total})`;
  if (total === 0 && onlyDirty) {
    onlyDirty = false;
    applyVisibility();
  }

  updateTests();
  els.savebar.hidden = total === 0;
  els.saveCount.textContent = `${total} 项设置待保存`;
  els.tabDot.hidden = total === 0;
  syncDock();
}

// ---------- 设置：搜索、筛选与折叠 ----------
function matchesFilter(item) {
  if (onlyDirty && !isDirty(item)) return false;
  if (!query) return true;
  const optText = (item.options || []).map((o) => `${o.value} ${o.label}`).join(" ");
  return `${item.title} ${item.hint} ${item.path} ${optText}`.toLowerCase().includes(query);
}

function applyVisibility() {
  const filtering = Boolean(query || onlyDirty);
  let common = 0;
  let advanced = 0;
  for (const [id, parts] of groupEls) {
    let hits = 0;
    for (const path of parts.paths) {
      const match = matchesFilter(itemIndex.get(path));
      rows.get(path).root.hidden = !match;
      if (match) hits++;
    }
    const open = filtering ? hits > 0 : openGroups.has(id);
    parts.root.hidden = hits === 0;
    parts.body.hidden = !open;
    parts.head.setAttribute("aria-expanded", String(open));
    parts.head.disabled = filtering;
    parts.count.textContent = `${hits} 项`;
    const pill = navPills.get(id);
    if (pill) pill.hidden = hits === 0;
    if (parts.advanced) advanced += hits;
    else common += hits;
  }
  els.common.hidden = !common;
  els.commonCount.textContent = `${common} 项`;
  els.advanced.hidden = !advanced;
  els.advancedCount.textContent = `${advanced} 项`;
  els.advancedGroups.hidden = !(filtering || advancedOpen);
  els.advancedToggle.setAttribute("aria-expanded", String(!els.advancedGroups.hidden));
  els.advancedToggle.disabled = filtering;
  els.noMatch.hidden = common + advanced > 0;
  els.sectionNav.hidden = common + advanced === 0;
  els.toggleAll.hidden = filtering;
  els.toggleAll.textContent = allOpen() ? "全部收起" : "全部展开";
}

const allOpen = () => (advancedOpen || els.advanced.hidden) && [...groupEls.keys()].every((id) => openGroups.has(id));

function toggleGroup(key) {
  if (openGroups.has(key)) openGroups.delete(key);
  else openGroups.add(key);
  applyVisibility();
}

// ---------- 设置：控件渲染 ----------
const rangeText = (item) => `范围 ${item.min} ~ ${item.max}`;

function numberControl(item, id) {
  const noMinus = item.min >= 0;
  const input = el("input", {
    type: "number", id, min: item.min, max: item.max, step: "any", autocomplete: "off",
    inputmode: noMinus ? (item.type === "int" ? "numeric" : "decimal") : null,
  });
  const read = () => (input.value.trim() === "" || Number.isNaN(input.valueAsNumber) ? null : input.valueAsNumber);
  if (!item.slider) {
    input.addEventListener("input", () => onEdit(item.path, read()));
    return { node: input, set: (value) => { input.value = value ?? ""; }, focus: () => input.focus() };
  }
  const slider = el("input", { type: "range", min: item.min, max: item.max, step: item.step, "aria-label": `${item.title}（滑块）` });
  slider.addEventListener("input", () => {
    input.value = slider.value;
    onEdit(item.path, Number(slider.value));
  });
  input.addEventListener("input", () => {
    const value = read();
    if (value !== null) slider.value = String(value);
    onEdit(item.path, value);
  });
  return {
    node: el("div", { class: "slider-row" }, slider, input),
    set: (value) => { input.value = value ?? ""; slider.value = String(value ?? item.min); },
    focus: () => input.focus(),
  };
}

function secretControl(item, id) {
  const state = (secrets[item.path] ??= { value: "", clear: false });
  const status = el("p", { class: "secret-status" });
  const input = el("input", { type: "password", id, autocomplete: "new-password", autocapitalize: "off", spellcheck: "false", placeholder: item.placeholder });
  const toggle = el("button", { type: "button", text: "显示", onclick: () => {
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    toggle.textContent = show ? "隐藏" : "显示";
  } });
  const clear = el("button", { type: "button", class: "ghost", text: "清除已保存的 Key", onclick: () => {
    state.clear = !state.clear;
    state.value = "";
    input.value = "";
    refreshSecret();
    refresh();
  } });
  const refreshSecret = () => {
    const stored = itemIndex.get(item.path) ?? item;
    if (state.clear) status.textContent = "保存后会清除已设置的 Key";
    else if (stored.is_set) status.textContent = `已设置（${stored.preview}）。留空表示不修改，输入新的 Key 会替换它`;
    else status.textContent = "还没有设置";
    status.classList.toggle("set", stored.is_set && !state.clear);
    clear.hidden = !stored.is_set;
    clear.textContent = state.clear ? "撤销清除" : "清除已保存的 Key";
    input.disabled = state.clear;
  };
  input.addEventListener("input", () => {
    state.value = input.value;
    delete errors[item.path];
    refresh();
  });
  refreshSecret();
  return {
    node: el("div", {}, status, el("div", { class: "pass-row" }, input, toggle), el("div", { class: "secret-actions" }, clear)),
    set: () => { state.value = ""; state.clear = false; input.value = ""; refreshSecret(); },
    focus: () => input.focus(),
    refreshSecret,
  };
}

function makeControl(item, id) {
  if (item.secret) return secretControl(item, id);
  if (item.type === "bool") {
    const input = el("input", { type: "checkbox", id, role: "switch" });
    input.addEventListener("change", () => onEdit(item.path, input.checked));
    return { node: el("label", { class: "switch" }, input, el("span", { class: "track" })), set: (value) => { input.checked = Boolean(value); }, focus: () => input.focus() };
  }
  if (item.type === "int" || item.type === "float") return numberControl(item, id);
  if (item.options) {
    const select = el("select", { id }, ...item.options.map((o) => el("option", { value: o.value, text: o.label })));
    select.addEventListener("change", () => onEdit(item.path, select.value));
    return { node: select, set: (value) => { select.value = value; }, focus: () => select.focus() };
  }
  if (item.type === "string") {
    const url = item.path === "fish.api_base";
    const input = el("input", {
      type: url ? "url" : "text", id, class: item.mono ? "mono" : "", autocomplete: "off", autocapitalize: "off", autocorrect: "off",
      spellcheck: "false", placeholder: item.placeholder, inputmode: url ? "url" : null,
    });
    input.addEventListener("input", () => onEdit(item.path, input.value));
    return { node: input, set: (value) => { input.value = value ?? ""; }, focus: () => input.focus() };
  }
  const isList = item.type === "list";
  const length = isList ? 0 : String(item.default || "").length;
  const area = el("textarea", {
    id, rows: isList ? 4 : Math.min(10, Math.max(3, Math.ceil(length / 36))), class: item.mono ? "mono" : "",
    autocapitalize: "off", autocorrect: "off", spellcheck: "false", placeholder: item.placeholder,
  });
  area.addEventListener("input", () => onEdit(item.path, isList ? area.value.split(/\r?\n/) : area.value));
  return { node: area, set: (value) => { area.value = isList ? (value || []).join("\n") : value ?? ""; }, focus: () => area.focus() };
}

function resetItem(path) {
  const item = itemIndex.get(path);
  form[path] = clone(item.default);
  controls.get(path).set(form[path]);
  delete errors[path];
  refresh();
  if (onlyDirty) applyVisibility();
}

function buildItem(item, groupId) {
  const id = `f-${item.path.replace(".", "-")}`;
  const control = makeControl(item, id);
  controls.set(item.path, control);
  control.set(form[item.path]);

  const wide = item.type === "text" || item.type === "list" || (item.type === "string" && !item.options);
  const depPaths = (item.depends || []).map((d) => d.path).filter(Boolean);
  const needs = depPaths.length
    ? el("button", {
        type: "button",
        class: "item-needs",
        text: item.needs ? `未生效：${item.needs} ↗` : "",
        title: "点击定位到前置开关",
        hidden: true,
        onclick: () => revealSettings(depPaths),
      })
    : el("p", { class: "item-needs", text: item.needs ? `未生效：${item.needs}` : "", hidden: true });
  const reset = el("button", { type: "button", class: "link", text: "恢复默认", hidden: true, onclick: () => resetItem(item.path) });
  const error = el("p", { class: "item-error", role: "alert", hidden: true });
  const meta = el("div", { class: "item-meta" }, el("span", { class: "range", text: item.type === "int" || item.type === "float" ? rangeText(item) : "" }), reset);
  const text = el("div", { class: "item-text" }, el("label", { class: "item-title", for: id, text: item.title }), el("p", { class: "item-hint", text: item.hint }), needs);
  const root = el("div", { class: `item type-${item.type}${wide ? " wide" : ""}`, "data-path": item.path }, el("div", { class: "item-main" }, text, el("div", { class: "item-control" }, control.node)), meta, error);
  rows.set(item.path, { root, reset, needs, error, groupId });
  return root;
}

function buildSection(section, items, advanced) {
  const { id, icon, title, desc, withTest } = section;
  const count = el("span", { class: "group-meta" });
  const mod = el("span", { class: "group-mod", hidden: true });
  const head = el("button", { type: "button", class: "group-head", "aria-expanded": "false", onclick: () => toggleGroup(id) },
    icon ? el("span", { class: "group-icon", "aria-hidden": "true", text: icon }) : null,
    el("span", { class: "group-head-text" },
      el("span", { class: "group-title", text: title }),
      desc ? el("span", { class: "group-desc", text: desc }) : null,
    ),
    mod, count,
    el("span", { class: "chev", "aria-hidden": "true" }),
  );
  const body = el("div", { class: "group-body", hidden: true }, ...items.map((item) => buildItem(item, id)));
  const shortTitle = `${icon ? `${icon} ` : ""}${title}`;
  const parts = {
    root: el("section", { class: "group", id: `sec-${id.replace(":", "-")}` }, head, body),
    head, body, mod, count, advanced, shortTitle,
    paths: items.map((item) => item.path),
    test: null,
  };
  if (withTest) {
    parts.test = el("button", { type: "button", class: "soft", "data-test": "", text: "试听当前设置", onclick: testWithSettings });
    body.append(el("div", { class: "group-foot" }, parts.test));
  }
  groupEls.set(id, parts);
  return parts.root;
}

// ---------- 设置：载入与保存 ----------
function indexGroups(next) {
  itemIndex.clear();
  for (const group of next) for (const item of group.items) itemIndex.set(item.path, item);
}

function loadGroups(next) {
  indexGroups(next);
  controls.clear(); rows.clear(); groupEls.clear(); navPills.clear();
  form = {}; secrets = {}; errors = {};
  for (const item of itemIndex.values()) form[item.path] = clone(item.value);

  const placed = new Set();
  els.groups.replaceChildren();
  els.advancedGroups.replaceChildren();
  els.sectionNav.replaceChildren();

  for (const section of COMMON_LAYOUT) {
    const items = section.paths.map((p) => itemIndex.get(p)).filter(Boolean);
    if (!items.length) continue;
    for (const item of items) placed.add(item.path);
    els.groups.append(buildSection(section, items, false));
  }

  for (const section of ADVANCED_LAYOUT) {
    const items = section.paths.map((p) => itemIndex.get(p)).filter(Boolean);
    if (!items.length) continue;
    for (const item of items) placed.add(item.path);
    els.advancedGroups.append(buildSection(section, items, true));
  }

  // 自动兜底：若未来 _conf_schema.json 新增了尚未编排的字段，自动放入高级扩展组，无需改前端代码
  const unplaced = [...itemIndex.values()].filter((item) => !placed.has(item.path));
  if (unplaced.length) {
    els.advancedGroups.append(buildSection({
      id: "adv:extra",
      icon: "🧩",
      title: "其他高级选项",
      desc: "扩展配置项",
    }, unplaced, true));
  }

  // 生成顶部分类快捷跳转胶囊
  for (const [id, parts] of groupEls) {
    const pill = el("button", {
      type: "button",
      class: `nav-pill${parts.advanced ? " is-adv" : ""}`,
      text: parts.shortTitle,
      onclick: () => jumpToGroup(id),
    });
    navPills.set(id, pill);
    els.sectionNav.append(pill);
  }

  applyVisibility();
  refresh();
}

function adoptSaved(next) {
  indexGroups(next);
  errors = {};
  for (const item of itemIndex.values()) {
    form[item.path] = clone(item.value);
    controls.get(item.path)?.set(item.value);
  }
  refresh();
}

function showErrors(map) {
  errors = { ...map };
  refresh();
  revealSettings(Object.keys(errors).filter((path) => rows.has(path)));
}

function showWarnings(list) {
  els.warnings.hidden = list.length === 0;
  els.warningsList.replaceChildren(...list.map((text) => el("p", { text: `⚠ ${text}` })));
}

async function saveSettings() {
  const values = collectValues();
  if (!Object.keys(values).length) return true;
  const ok = await run(async () => {
    let result;
    els.panelSettings.inert = true;
    try {
      result = await bridge.apiPost("settings/save", { values });
    } finally {
      els.panelSettings.inert = false;
    }
    if (!result.saved) {
      showErrors(result.errors || {});
      toast(result.message || "有设置不合法，没有保存", true);
      return false;
    }
    adoptSaved(result.groups);
    applyVoiceState(result.voice);
    showWarnings(result.warnings || []);
    toast(result.message);
    return true;
  });
  return ok === true;
}

function discardSettings() {
  if (busy) return;
  for (const item of itemIndex.values()) {
    form[item.path] = clone(item.value);
    controls.get(item.path)?.set(item.value);
  }
  errors = {};
  onlyDirty = false;
  refresh();
  applyVisibility();
}

// ---------- 事件绑定 ----------
els.tabVoices.addEventListener("click", () => setTab("voices"));
els.tabBindings.addEventListener("click", () => setTab("bindings"));
els.tabSettings.addEventListener("click", () => setTab("settings"));

els.tagChips.addEventListener("click", (event) => {
  const btn = event.target.closest("button");
  if (!btn) return;
  if (btn.dataset.insertTag) insertTestTag(btn.dataset.insertTag, null);
  else if (btn.dataset.insertWrap) insertTestTag(null, btn.dataset.insertWrap);
});

els.add.addEventListener("click", () => {
  if (!els.formCard.hidden) { resetForm(); return; }
  openForm(true);
  els.formCard.scrollIntoView({ behavior: "smooth", block: "start" });
  els.name.focus({ preventScroll: true });
});
els.formCard.addEventListener("submit", (event) => { event.preventDefault(); saveVoice(); });
els.cancel.addEventListener("click", resetForm);
els.testCurrent.addEventListener("click", () => testVoice({}));
els.makeDefault.addEventListener("click", () => run(() => mutate("voices/default")));
els.testForm.addEventListener("click", () => {
  if (!els.id.value.trim()) toast("先填写音色 ID", true);
  else testVoice({ id: els.id.value });
});

// 多音色绑定事件
els.addBind.addEventListener("click", () => {
  if (!els.bindFormCard.hidden) { resetBindForm(); return; }
  openBindForm(true);
  if (!els.bindFormCard.hidden) {
    els.bindFormCard.scrollIntoView({ behavior: "smooth", block: "start" });
    els.bindTarget.focus({ preventScroll: true });
  }
});
els.bindScopeGroup.addEventListener("click", (event) => {
  const btn = event.target.closest("[data-scope]");
  if (btn) setBindScope(btn.dataset.scope);
});
els.bindTarget.addEventListener("input", () => renderBindCandidates());
els.testBindVoice.addEventListener("click", () => {
  if (els.bindVoice.value) testVoice({ name: els.bindVoice.value });
});
els.bindFormCard.addEventListener("submit", (event) => { event.preventDefault(); saveBinding(); });
els.cancelBind.addEventListener("click", resetBindForm);
els.bindFilters.addEventListener("click", (event) => {
  const btn = event.target.closest("[data-bind-filter]");
  if (!btn) return;
  bindFilter = btn.dataset.bindFilter;
  renderBindings();
});

// 设置与全局快捷键
els.playerClose.addEventListener("click", closePlayer);
els.search.addEventListener("input", () => {
  query = els.search.value.trim().toLowerCase();
  els.searchClear.hidden = !els.search.value;
  applyVisibility();
});
els.searchClear.addEventListener("click", () => {
  els.search.value = "";
  query = "";
  els.searchClear.hidden = true;
  applyVisibility();
  els.search.focus();
});
els.filterDirty.addEventListener("click", () => {
  onlyDirty = !onlyDirty;
  refresh();
  applyVisibility();
});
els.advancedToggle.addEventListener("click", () => {
  advancedOpen = !advancedOpen;
  applyVisibility();
});
els.toggleAll.addEventListener("click", () => {
  const shouldOpen = !allOpen();
  advancedOpen = shouldOpen;
  openGroups.clear();
  if (shouldOpen) for (const id of groupEls.keys()) openGroups.add(id);
  applyVisibility();
});
els.warningsClose.addEventListener("click", () => showWarnings([]));
els.saveSettings.addEventListener("click", saveSettings);
els.discard.addEventListener("click", discardSettings);
els.retry.addEventListener("click", () => boot());

window.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
    if (activeTab === "settings" || dirtyCount() > 0) {
      event.preventDefault();
      if (dirtyCount() > 0) saveSettings();
      else toast("当前没有未保存的设置修改");
    }
  }
});

// ---------- 启动 ----------
function showFatal(message) {
  els.fatalText.textContent = message;
  els.fatal.hidden = false;
  els.panelVoices.hidden = els.panelBindings.hidden = els.panelSettings.hidden = true;
}

async function boot() {
  els.fatal.hidden = true;
  if (!bridge) {
    showFatal("没有检测到 AstrBot 的页面桥接。请在 AstrBot 控制台的插件详情页里打开本页面，不要直接用浏览器打开文件。");
    return;
  }
  try {
    await Promise.race([bridge.ready(), new Promise((_, reject) => setTimeout(() => reject(new Error("等待 AstrBot 控制台响应超时")), 10000))]);
    const [voiceState, settingState] = await Promise.all([bridge.apiGet("voices"), bridge.apiGet("settings")]);
    loadGroups(settingState.groups);
    applyVoiceState(voiceState);
  } catch (error) {
    showFatal(`加载失败：${errorText(error)}。确认插件已启用后点「重新加载」。`);
    return;
  }
  setTab(activeTab);
}

await boot();
