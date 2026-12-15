import { streamChat } from "./api.js";

const CHATS_KEY = "openchatgis.chats";
const ACTIVE_KEY = "openchatgis.activeId";

function fieldProblem(field, raw) {
  const value = String(raw || "").trim();
  const label = String(field.label || field.name || "This value");
  if (!value) return `Enter ${label.charAt(0).toLowerCase()}${label.slice(1)}.`;
  if (field.type === "date") {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return `${label} uses a calendar date.`;
    return "";
  }
  const number = Number(value);
  if (!Number.isFinite(number)) return `${label} needs a number.`;
  if (field.min != null && number < Number(field.min)) return `${label} is at least ${field.min}.`;
  if (field.max != null && number > Number(field.max)) return `${label} is at most ${field.max}.`;
  if (Number(field.step) === 1 && !Number.isInteger(number)) return `${label} is a whole number.`;
  return "";
}

function draftFromAnswer(fields, answered) {
  const draft = {};
  const text = String(answered || "");
  for (const field of fields) {
    const label = String(field.label || field.name || "");
    if (!label) continue;
    const match = text.match(new RegExp(`${escapeRegExp(label)}:\\s*([^\\n]+)`));
    if (!match) continue;
    let value = match[1].trim();
    const unit = field.unit ? String(field.unit) : "";
    if (unit && value.endsWith(` ${unit}`)) value = value.slice(0, -(unit.length + 1)).trim();
    draft[field.name] = value;
  }
  return draft;
}

function fillReply(prompt, fields, draft) {
  let text = String(prompt.reply || "");
  if (!text) {
    return fields
      .map((field) => `${field.label || field.name}: ${String(draft[field.name] || "").trim()}`)
      .join("\n");
  }
  for (const field of fields) {
    text = text.replaceAll(`{${field.name}}`, String(draft[field.name] || "").trim());
  }
  return text;
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

const TOOL_LABELS = {
  resolve_boundary: { start: "looking up boundary", done: "boundary lookup finished" },
  compute_index: { start: "computing index", done: "index ready" },
  compute_composite: { start: "building composite", done: "composite ready" },
  map_flood: { start: "mapping flood", done: "flood map ready" },
  map_standing_crop: { start: "mapping standing crop", done: "standing crop ready" },
  ask_user: { start: "asking", done: "asked" },
};

export function initChat({ settings, map }) {
  const transcript = document.getElementById("transcript");
  const promptPane = document.getElementById("prompt-pane");
  const promptSlot = document.getElementById("prompt-slot");
  const list = document.getElementById("chat-list");
  const form = document.getElementById("composer");
  const input = document.getElementById("input");
  const send = document.getElementById("send");
  const newChatBtn = document.getElementById("new-chat");

  let chats = loadChats();
  let activeId = localStorage.getItem(ACTIVE_KEY);
  const initialConfig = settings.read();
  if (!chats.some((chat) => chat.id === activeId)) {
    activeId = chats[0]?.id || createChat().id;
  }
  let running = false;
  let workNode = null;
  settings.onChange(() => {
    const chat = active();
    if (!chat) return;
    const config = settings.read();
    chat.provider = config.provider;
    chat.model = config.model;
    save();
    renderList();
  });
  ensureSession(active());

  renderList();
  renderTranscript({ smooth: false });

  newChatBtn.addEventListener("click", startFreshSession);

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submit();
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submit();
    }
  });

  async function submit(text) {
    const typed = typeof text === "string";
    const message = (typed ? text : input.value).trim();
    if (!message || running) return;
    const config = settings.read();
    if (!config.apiKey && !config.guest) {
      appendLocal({ role: "error", content: "Set an API key first." });
      return;
    }
    const chat = active();
    closePrompts(chat);
    chat.messages.push({ role: "user", content: message });
    if (chat.messages.filter((item) => item.role === "user").length === 1) {
      chat.title = message.slice(0, 48);
    }
    if (!typed) input.value = "";
    setBusy(true);
    map.clearOverlays();
    renderList();
    renderTranscript({ smooth: true });
    const pending = showPending("working");
    try {
      await streamChat(
        {
          provider: config.provider,
          model: config.model,
          base_url: config.baseUrl,
          api_key: config.apiKey,
          gee_refresh_token: config.geeRefreshToken,
          gee_service_account: config.geeServiceAccount,
          gee_project: config.geeProject,
          messages: chat.messages
            .filter((item) => item.role === "user" || item.role === "assistant")
            .map((item) => ({ role: item.role, content: item.content })),
        },
        (event, data) => handleEvent(chat, pending, event, data),
      );
    } catch (err) {
      pending.remove();
      chat.messages.push({ role: "error", content: err.message || "request failed" });
    }
    setBusy(false);
    save();
    renderList();
    renderTranscript({ smooth: true });
    input.focus();
  }

  function handleEvent(chat, pending, event, data) {
    if (event === "token" && data.text) {
      pending.remove();
      const last = chat.messages[chat.messages.length - 1];
      if (last && last.role === "assistant" && last.open) {
        last.content += data.text;
      } else {
        chat.messages.push({ role: "assistant", content: data.text, open: true });
      }
      renderTranscript({ smooth: true });
    } else if (event === "tool") {
      pending.remove();
      const labels = TOOL_LABELS[data.name] || { start: data.name, done: data.name };
      const text = data.state === "start"
        ? (data.label || labels.start)
        : data.state === "wait"
          ? "waiting for you"
          : (data.state === "error" ? (data.detail || labels.done) : labels.done);
      if (data.state === "start") {
        chat.messages.push({ role: "tool", content: text, pending: true, tool: data.name });
      } else {
        const open = [...chat.messages].reverse().find((item) => (
          item.role === "tool" && item.pending && (item.tool === data.name || item.content === labels.start)
        ));
        if (open) {
          open.content = text;
          open.pending = false;
          if (data.state === "error") open.role = "error";
          else if (data.state === "done") markToolSuccess(open);
          else open.ok = false;
        } else {
          const message = { role: data.state === "error" ? "error" : "tool", content: text };
          if (data.state === "done") markToolSuccess(message);
          chat.messages.push(message);
        }
      }
      renderTranscript({
        smooth: true,
        attention: data.state === "wait",
      });
    } else if (event === "prompt" && data) {
      pending.remove();
      chat.messages.push({ role: "prompt", prompt: data, answered: null });
      renderTranscript({ smooth: true, attention: true });
    } else if (event === "map" && Array.isArray(data.layers)) {
      for (const layer of data.layers) map.apply(layer);
      map.invalidate();
    } else if (event === "error") {
      pending.remove();
      chat.messages.push({ role: "error", content: data.message || "Chat failed." });
      renderTranscript({ smooth: true });
    } else if (event === "done") {
      pending.remove();
      for (const item of chat.messages) delete item.open;
      save();
      const chatHasPrompt = chat.messages.some(
        (message) => message.role === "prompt" && message.answered == null,
      );
      if (chatHasPrompt) attentionToInputs();
    }
  }

  function showPending(text) {
    clearWorkNode();
    workNode = renderLiveStatus(text);
    transcript.appendChild(workNode);
    scrollTranscript(true);
    return {
      remove() {
        clearWorkNode();
      },
    };
  }

  function clearWorkNode() {
    if (!workNode) return;
    stopLiveNode(workNode);
    workNode.remove();
    workNode = null;
  }

  function appendLocal(message) {
    active().messages.push(message);
    save();
    renderTranscript({ smooth: true });
  }

  function scrollTranscript(smooth) {
    const top = transcript.scrollHeight;
    if (smooth && typeof transcript.scrollTo === "function") {
      transcript.scrollTo({ top, behavior: "smooth" });
      return;
    }
    transcript.scrollTop = top;
  }

  function active() {
    return chats.find((chat) => chat.id === activeId);
  }

  function createChat() {
    const config = settings.read();
    const provider = config.provider;
    const model = config.model || settings.defaultFor(provider);
    const chat = { id: String(Date.now()), title: "New session", messages: [], provider, model };
    chats.unshift(chat);
    activeId = chat.id;
    settings.apply({ provider, model });
    save();
    return chat;
  }

  function ensureSession(chat) {
    if (!chat) return;
    if (!chat.provider || !chat.model) {
      chat.provider = initialConfig.provider;
      chat.model = initialConfig.model || settings.defaultFor(initialConfig.provider);
      save();
    }
    settings.apply({ provider: chat.provider, model: chat.model });
  }

  function renderList() {
    list.innerHTML = "";
    for (const chat of chats) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = chat.id === activeId
        ? "block w-full text-left border-b border-line border-l-2 border-l-brass bg-raised px-2 py-2 truncate cursor-pointer text-paper"
        : "block w-full text-left border-b border-line border-l-2 border-l-transparent bg-transparent px-2 py-2 truncate cursor-pointer text-paper";
      button.textContent = chat.title || "New session";
      if (chat.model) button.title = chat.model;
      button.addEventListener("click", () => {
        if (running || chat.id === activeId) return;
        activeId = chat.id;
        ensureSession(chat);
        map.clearOverlays();
        save();
        renderList();
        renderTranscript({ smooth: false });
      });
      list.appendChild(button);
    }
  }

  function renderPromptSidebar(chat, options = {}) {
    if (!promptSlot || !promptPane) return;
    promptSlot.replaceChildren();
    const open = (chat?.messages || []).filter(
      (message) => message.role === "prompt" && message.answered == null,
    );
    const hasOpen = open.length > 0;
    promptPane.classList.toggle("is-empty", !hasOpen);
    promptPane.classList.toggle("has-prompt", hasOpen);
    for (const message of open) promptSlot.appendChild(renderPrompt(message));
    if (hasOpen && options.attention) attentionToInputs();
    else if (!hasOpen) clearInputAttention();
  }

  function attentionToInputs() {
    if (!promptPane) return;
    promptPane.classList.remove("is-attention");
    // Restart the cue if another prompt arrives in the same session.
    void promptPane.offsetWidth;
    promptPane.classList.add("is-attention");
    const heading = promptPane.querySelector("[data-prompt-heading]");
    if (heading) heading.textContent = "Inputs needed";
    const focusable = promptSlot.querySelector(
      "input:not([disabled]), button:not([disabled])",
    );
    if (focusable && typeof focusable.focus === "function") {
      try {
        focusable.focus({ preventScroll: true });
      } catch (_err) {
        focusable.focus();
      }
    }
    if (typeof promptPane.scrollIntoView === "function") {
      promptPane.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "nearest" });
    }
  }

  function clearInputAttention() {
    if (!promptPane) return;
    promptPane.classList.remove("is-attention");
    const heading = promptPane.querySelector("[data-prompt-heading]");
    if (heading) heading.textContent = "Inputs";
  }

  function renderTranscript(options = {}) {
    const smooth = Boolean(options.smooth);
    const chat = active();
    renderPromptSidebar(chat, options);

    // Keep in-progress status nodes alive across re-renders so typewriter and
    // pulse animations are not restarted (or wiped) on every SSE event.
    const preserved = new Map();
    for (const node of transcript.querySelectorAll(".tool-line.is-live")) {
      if (node === workNode) continue;
      const key = node.getAttribute("aria-label") || "";
      if (!key || preserved.has(key)) continue;
      preserved.set(key, node);
      node.remove();
    }
    if (workNode && workNode.parentNode) workNode.remove();

    const keepStops = new Set();
    for (const node of preserved.values()) {
      if (typeof node._stopLive === "function") keepStops.add(node._stopLive);
    }
    if (workNode && typeof workNode._stopLive === "function") {
      keepStops.add(workNode._stopLive);
    }
    stopLiveStatusesExcept(keepStops);

    transcript.innerHTML = "";
    if (!chat || chat.messages.length === 0) {
      const hint = document.createElement("div");
      hint.className = "text-muted text-sm";
      hint.textContent = "Ask for a boundary, an index, or a composite. Example: NDVI of Barangay San Antonio, Makati.";
      transcript.appendChild(hint);
      if (workNode && running) transcript.appendChild(workNode);
      scrollTranscript(smooth);
      return;
    }
    for (const message of chat.messages) {
      if (message.role === "prompt") continue;
      if (message.role === "tool" && message.pending) {
        const key = message.content || "";
        const kept = preserved.get(key);
        if (kept) {
          transcript.appendChild(kept);
          preserved.delete(key);
        } else {
          transcript.appendChild(renderLiveStatus(key));
        }
        continue;
      }
      transcript.appendChild(renderText(message));
    }
    for (const node of preserved.values()) stopLiveNode(node);
    if (workNode && running) transcript.appendChild(workNode);
    scrollTranscript(smooth);
  }

  function choose(message, value) {
    if (running || message.answered != null) return;
    const config = settings.read();
    if (!config.apiKey && !config.guest) {
      appendLocal({ role: "error", content: "Set an API key first." });
      return;
    }
    message.answered = value;
    submit(value);
  }

  function renderText(message) {
    if (message.role === "tool") {
      return message.pending ? renderLiveStatus(message.content || "") : renderSettledStatus(message);
    }
    if (message.role === "assistant") {
      const row = document.createElement("div");
      row.className = "ai-reply";
      const logo = document.createElement("img");
      logo.className = "ai-reply-logo";
      logo.src = "/static/image/aichatlogo.png";
      logo.alt = "";
      logo.width = 28;
      logo.height = 28;
      const body = document.createElement("div");
      body.className = "ai-reply-body";
      body.textContent = message.content || "";
      row.append(logo, body);
      return row;
    }
    const node = document.createElement("div");
    node.className = message.role === "user"
      ? "bg-raised border border-line rounded px-2 py-2 mb-2 ml-auto max-w-[85%] whitespace-pre-wrap text-paper"
      : "text-clay text-sm mb-2";
    node.textContent = message.content || "";
    return node;
  }

  function renderForm(message, prompt, closed) {
    const fields = (Array.isArray(prompt.fields) ? prompt.fields : [])
      .filter((field) => field && field.name);
    if (!message.draft || typeof message.draft !== "object" || Array.isArray(message.draft)) {
      const parsed = typeof message.answered === "string" ? draftFromAnswer(fields, message.answered) : {};
      message.draft = {};
      for (const field of fields) {
        const saved = parsed[field.name];
        message.draft[field.name] = saved != null && saved !== ""
          ? saved
          : (field.value == null ? "" : String(field.value));
      }
    }
    const form = document.createElement("form");
    form.className = "flex flex-col gap-1.5";
    if (prompt.intro) {
      const intro = document.createElement("p");
      intro.className = "text-muted mb-2";
      intro.textContent = String(prompt.intro);
      form.appendChild(intro);
    }
    const inputs = [];
    for (const field of fields) {
      const wrap = document.createElement("label");
      wrap.className = "block mb-3";
      const title = document.createElement("div");
      title.textContent = String(field.label || field.name);
      wrap.appendChild(title);
      if (field.help) {
        const help = document.createElement("p");
        help.className = "text-muted mb-2";
        help.textContent = String(field.help);
        wrap.appendChild(help);
      }
      const row = document.createElement("div");
      row.className = "flex flex-wrap items-center gap-1.5";
      const input = document.createElement("input");
      const numeric = field.type !== "date";
      input.type = numeric ? "number" : "date";
      input.className = "border border-line rounded px-2 py-1 bg-ink text-paper";
      input.disabled = closed;
      input.value = message.draft[field.name] || "";
      if (numeric) {
        input.step = field.step != null ? String(field.step) : "any";
        if (field.min != null) input.min = String(field.min);
        if (field.max != null) input.max = String(field.max);
      }
      input.addEventListener("input", () => {
        message.draft[field.name] = input.value;
      });
      row.appendChild(input);
      if (field.unit) {
        const unit = document.createElement("span");
        unit.className = "text-muted";
        unit.textContent = String(field.unit);
        row.appendChild(unit);
      }
      wrap.appendChild(row);
      form.appendChild(wrap);
      inputs.push({ field, input });
    }
    const error = document.createElement("p");
    error.className = "hidden text-clay mb-2";
    form.appendChild(error);
    const use = document.createElement("button");
    use.type = "submit";
    use.className = "px-2 py-1 bg-brass text-ink border border-brass rounded cursor-pointer disabled:opacity-50";
    use.textContent = String(prompt.submit || "Use these values");
    use.disabled = closed;
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (closed) return;
      const problems = [];
      for (const item of inputs) {
        message.draft[item.field.name] = item.input.value;
        const problem = fieldProblem(item.field, item.input.value);
        if (problem) problems.push(problem);
      }
      if (problems.length) {
        error.textContent = problems[0];
        error.classList.remove("hidden");
        return;
      }
      error.textContent = "";
      error.classList.add("hidden");
      choose(message, fillReply(prompt, fields, message.draft));
    });
    form.appendChild(use);
    return form;
  }

  function renderScenes(message, prompt, closed) {
    const items = (Array.isArray(prompt.options) ? prompt.options : [])
      .filter((item) => item && item.value);
    if (closed && typeof message.answered === "string") {
      const match = message.answered.match(/Selected scene:\s*([^\n]+)/);
      if (match) message.draft = match[1].trim();
    }
    const picked = typeof message.draft === "string" ? message.draft : "";
    const wrap = document.createElement("div");
    if (prompt.intro) {
      const intro = document.createElement("p");
      intro.className = "text-muted mb-2 text-xs";
      intro.textContent = String(prompt.intro);
      wrap.appendChild(intro);
    }
    const list = document.createElement("div");
    list.className = "scene-list";
    list.setAttribute("role", "radiogroup");
    const group = `scene-${Math.random().toString(36).slice(2)}`;
    const use = document.createElement("button");
    const rows = [];
    for (const item of items) {
      const value = String(item.value);
      const row = document.createElement("label");
      row.className = "scene-row";
      if (closed) row.classList.add("is-disabled");
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = group;
      radio.value = value;
      radio.checked = value === picked;
      radio.disabled = closed;
      const text = document.createElement("div");
      text.className = "scene-text";
      const name = document.createElement("div");
      name.className = "scene-name";
      name.textContent = String(item.name || value);
      name.title = String(item.name || value);
      const meta = document.createElement("div");
      meta.className = "scene-meta";
      const cloud = item.cloud == null || item.cloud === ""
        ? "cloud n/a"
        : `${item.cloud}% cloud`;
      meta.textContent = [item.date, item.sensor, cloud].filter(Boolean).join(" · ");
      text.append(name, meta);
      row.append(radio, text);
      row.classList.toggle("is-selected", radio.checked);
      radio.addEventListener("change", () => {
        message.draft = value;
        for (const other of rows) other.row.classList.toggle("is-selected", other.radio.checked);
        use.disabled = closed || !radio.checked;
      });
      rows.push({ row, radio });
      list.appendChild(row);
    }
    wrap.appendChild(list);
    use.type = "button";
    use.className = "scene-use px-2 py-1 bg-brass text-ink border border-brass rounded cursor-pointer disabled:opacity-50";
    use.textContent = String(prompt.submit || "Use this image");
    use.disabled = closed || !items.some((item) => String(item.value) === picked);
    use.addEventListener("click", () => {
      const chosen = rows.find((item) => item.radio.checked);
      if (!chosen) return;
      const reply = String(prompt.reply || "Selected scene: {scene}");
      choose(message, reply.replaceAll("{scene}", chosen.radio.value));
    });
    wrap.appendChild(use);
    return wrap;
  }

  function renderPrompt(message) {
    const prompt = message.prompt || {};
    const kind = ["date", "number", "confirm", "form", "scenes"].includes(prompt.type)
      ? prompt.type
      : "choice";
    const closed = message.answered != null;
    const node = document.createElement("div");
    node.className = "prompt-card";
    const label = document.createElement("div");
    label.className = "mb-2 text-sm font-medium";
    label.textContent = String(prompt.label || "Choose").slice(0, 180);
    node.appendChild(label);
    if (kind === "form") {
      node.appendChild(renderForm(message, prompt, closed));
      return node;
    }
    if (kind === "scenes") {
      node.appendChild(renderScenes(message, prompt, closed));
      return node;
    }

    if (kind === "date" || kind === "number") {
      const row = document.createElement("div");
      row.className = "flex flex-wrap items-center gap-1.5";
      const field = document.createElement("input");
      field.type = kind === "date" ? "date" : "number";
      if (kind === "number") {
        field.step = "any";
        if (prompt.min != null) field.min = String(prompt.min);
        if (prompt.max != null) field.max = String(prompt.max);
      }
      field.className = "border border-line rounded px-2 py-1 bg-ink text-paper";
      field.disabled = closed;
      if (!closed && typeof message.draft === "string") field.value = message.draft;
      field.addEventListener("input", () => {
        message.draft = field.value;
      });
      if (closed && typeof message.answered === "string") {
        if (kind === "date") field.value = message.answered.slice(0, 10);
        else if (prompt.unit && message.answered.endsWith(` ${prompt.unit}`)) {
          field.value = message.answered.slice(0, -(prompt.unit.length + 1));
        } else field.value = message.answered;
      }
      const use = document.createElement("button");
      use.type = "button";
      use.className = "px-2 py-1 bg-brass text-ink border border-brass rounded cursor-pointer disabled:opacity-50";
      use.textContent = kind === "date" ? "Use this date" : "Use this value";
      use.disabled = closed;
      use.addEventListener("click", () => {
        const value = field.value.trim();
        message.draft = field.value;
        if (!value) return;
        if (kind === "number" && prompt.unit) choose(message, `${value} ${prompt.unit}`);
        else choose(message, value);
      });
      row.append(field, use);
      if (kind === "number" && prompt.unit) {
        const unit = document.createElement("span");
        unit.textContent = String(prompt.unit);
        row.appendChild(unit);
      }
      node.appendChild(row);
      return node;
    }

    const options = document.createElement("div");
    options.className = "flex flex-col gap-1.5";
    const items = Array.isArray(prompt.options) ? prompt.options : [];
    for (const item of items.slice(0, 8)) {
      const labelText = String(item?.label || item?.value || "").trim();
      const value = String(item?.value || labelText).trim();
      if (!labelText || !value) continue;
      const button = document.createElement("button");
      button.type = "button";
      button.className = message.answered === value
        ? "text-left px-2 py-1 bg-brass text-ink border border-brass rounded cursor-pointer disabled:opacity-50"
        : "text-left px-2 py-1 bg-ink text-paper border border-line rounded cursor-pointer disabled:opacity-50";
      button.textContent = labelText;
      button.disabled = closed;
      button.addEventListener("click", () => choose(message, value));
      options.appendChild(button);
    }
    node.appendChild(options);
    return node;
  }

  function startFreshSession() {
    if (running) return;
    input.value = "";
    const current = active();
    if (!current || current.messages.length > 0) createChat();
    map.reset();
    renderList();
    renderTranscript({ smooth: false });
    input.focus();
  }

  function setBusy(value) {
    running = value;
    send.disabled = value;
    newChatBtn.disabled = value;
  }

  function save() {
    localStorage.setItem(CHATS_KEY, JSON.stringify(chats));
    localStorage.setItem(ACTIVE_KEY, activeId);
  }
}

const liveStops = new Set();

function renderLiveStatus(text) {
  const node = document.createElement("div");
  node.className = "tool-line is-live";
  node.setAttribute("role", "status");
  node.setAttribute("aria-label", text);

  const mark = document.createElement("span");
  mark.className = "tool-mark";
  mark.setAttribute("aria-hidden", "true");

  const copy = document.createElement("span");
  copy.className = "tool-copy";

  const phrase = document.createElement("span");
  phrase.className = "tool-phrase";
  phrase.setAttribute("aria-hidden", "true");

  const caret = document.createElement("span");
  caret.className = "tool-caret";
  caret.setAttribute("aria-hidden", "true");

  const ellipsis = document.createElement("span");
  ellipsis.className = "tool-ellipsis";
  ellipsis.setAttribute("aria-hidden", "true");
  for (let i = 0; i < 3; i += 1) {
    const dot = document.createElement("span");
    dot.textContent = ".";
    ellipsis.appendChild(dot);
  }

  copy.append(phrase, caret, ellipsis);
  node.append(mark, copy);

  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduce || !text) {
    phrase.textContent = text;
    node.classList.add("is-typed");
    return node;
  }

  let index = 0;
  let timer = 0;
  const stop = () => window.clearInterval(timer);
  timer = window.setInterval(() => {
    index += 1;
    phrase.textContent = text.slice(0, index);
    if (index >= text.length) {
      stop();
      liveStops.delete(stop);
      node.classList.add("is-typed");
    }
  }, 34);
  liveStops.add(stop);
  node._stopLive = stop;
  return node;
}

const CHECK_MS = 560;

function markToolSuccess(message) {
  message.ok = true;
  if (!message.checkedAt) message.checkedAt = Date.now();
}

function renderSettledStatus(message) {
  const text = message.content || "";
  const success = message.ok ?? text !== "waiting for you";
  const node = document.createElement("div");
  node.className = "tool-line is-done";
  const phrase = document.createElement("span");
  phrase.className = "tool-phrase";
  phrase.textContent = text;
  if (!success) {
    const mark = document.createElement("span");
    mark.className = "tool-mark";
    mark.setAttribute("aria-hidden", "true");
    node.append(mark, phrase);
    return node;
  }
  const elapsed = message.checkedAt ? Date.now() - message.checkedAt : CHECK_MS;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!reduce && elapsed < CHECK_MS) {
    node.classList.add("is-check");
    node.style.setProperty("--check-delay", `-${Math.max(0, elapsed)}ms`);
  }
  node.append(checkMark(), phrase);
  return node;
}

function checkMark() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add("tool-check");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", "M3.2 8.4 6.3 11.4 12.8 4.6");
  svg.appendChild(path);
  return svg;
}

function stopLiveNode(node) {
  if (typeof node?._stopLive === "function") {
    node._stopLive();
    liveStops.delete(node._stopLive);
  }
}

function stopLiveStatuses() {
  stopLiveStatusesExcept(new Set());
}

function stopLiveStatusesExcept(keep) {
  for (const stop of [...liveStops]) {
    if (keep && keep.has(stop)) continue;
    stop();
    liveStops.delete(stop);
  }
}

function closePrompts(chat) {
  for (const message of chat.messages) {
    if (message.role === "prompt" && message.answered == null) message.answered = false;
  }
}

function loadChats() {
  try {
    const parsed = JSON.parse(localStorage.getItem(CHATS_KEY) || "[]");
    return Array.isArray(parsed) ? parsed : [];
  } catch (_err) {
    return [];
  }
}
