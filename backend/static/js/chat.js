import { streamChat } from "./api.js";

const CHATS_KEY = "openchatgis.chats";
const ACTIVE_KEY = "openchatgis.activeId";

const TOOL_LABELS = {
  resolve_boundary: { start: "looking up boundary", done: "boundary lookup finished" },
  compute_index: { start: "computing index", done: "index ready" },
  compute_composite: { start: "building composite", done: "composite ready" },
  ask_user: { start: "asking", done: "asked" },
};

export function initChat({ settings, map }) {
  const transcript = document.getElementById("transcript");
  const list = document.getElementById("chat-list");
  const form = document.getElementById("composer");
  const input = document.getElementById("input");
  const send = document.getElementById("send");
  const newChatBtn = document.getElementById("new-chat");

  let chats = loadChats();
  let activeId = localStorage.getItem(ACTIVE_KEY);
  if (!chats.some((chat) => chat.id === activeId)) {
    activeId = chats[0]?.id || createChat().id;
  }
  let running = false;

  renderList();
  renderTranscript();

  newChatBtn.addEventListener("click", () => {
    if (running) return;
    const current = active();
    if (current && current.messages.length === 0) {
      input.focus();
      return;
    }
    createChat();
    map.clearOverlays();
    renderList();
    renderTranscript();
    input.focus();
  });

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
    if (!config.apiKey) {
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
    running = true;
    send.disabled = true;
    map.clearOverlays();
    renderList();
    renderTranscript();
    const pending = showPending("working");
    try {
      await streamChat(
        {
          provider: config.provider,
          model: config.model,
          base_url: config.baseUrl,
          api_key: config.apiKey,
          gee_refresh_token: config.geeRefreshToken,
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
    running = false;
    send.disabled = false;
    save();
    renderList();
    renderTranscript();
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
      renderTranscript();
    } else if (event === "tool") {
      pending.remove();
      const labels = TOOL_LABELS[data.name] || { start: data.name, done: data.name };
      const text = data.state === "start"
        ? labels.start
        : data.state === "wait"
          ? "waiting for you"
          : (data.state === "error" ? (data.detail || labels.done) : labels.done);
      if (data.state === "start") {
        chat.messages.push({ role: "tool", content: text, pending: true });
      } else {
        const open = [...chat.messages].reverse().find((item) => item.role === "tool" && item.pending && item.content === labels.start);
        if (open) {
          open.content = text;
          open.pending = false;
          if (data.state === "error") open.role = "error";
        } else {
          chat.messages.push({ role: data.state === "error" ? "error" : "tool", content: text });
        }
      }
      renderTranscript();
    } else if (event === "prompt" && data) {
      chat.messages.push({ role: "prompt", prompt: data, answered: null });
      renderTranscript();
    } else if (event === "map" && Array.isArray(data.layers)) {
      for (const layer of data.layers) map.apply(layer);
      map.invalidate();
    } else if (event === "error") {
      pending.remove();
      chat.messages.push({ role: "error", content: data.message || "Chat failed." });
      renderTranscript();
    } else if (event === "done") {
      pending.remove();
      for (const item of chat.messages) delete item.open;
      save();
    }
  }

  function showPending(text) {
    const node = document.createElement("div");
    node.className = "tool";
    node.textContent = text;
    transcript.appendChild(node);
    return {
      remove() {
        node.remove();
      },
    };
  }

  function appendLocal(message) {
    active().messages.push(message);
    save();
    renderTranscript();
  }

  function active() {
    return chats.find((chat) => chat.id === activeId);
  }

  function createChat() {
    const chat = { id: String(Date.now()), title: "New chat", messages: [] };
    chats.unshift(chat);
    activeId = chat.id;
    save();
    return chat;
  }

  function renderList() {
    list.innerHTML = "";
    for (const chat of chats) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = chat.title || "New chat";
      if (chat.id === activeId) button.classList.add("active");
      button.addEventListener("click", () => {
        if (running || chat.id === activeId) return;
        activeId = chat.id;
        map.clearOverlays();
        save();
        renderList();
        renderTranscript();
      });
      list.appendChild(button);
    }
  }

  function renderTranscript() {
    transcript.innerHTML = "";
    const chat = active();
    if (!chat || chat.messages.length === 0) {
      const hint = document.createElement("div");
      hint.className = "hint";
      hint.textContent = "Ask for a boundary, an index, or a composite. Example: NDVI of Barangay San Antonio, Makati.";
      transcript.appendChild(hint);
      return;
    }
    for (const message of chat.messages) {
      transcript.appendChild(message.role === "prompt" ? renderPrompt(message) : renderText(message));
    }
    transcript.scrollTop = transcript.scrollHeight;
  }

  function choose(message, value) {
    if (running || message.answered != null) return;
    const config = settings.read();
    if (!config.apiKey) {
      appendLocal({ role: "error", content: "Set an API key first." });
      return;
    }
    message.answered = value;
    submit(value);
  }

  function renderText(message) {
    const node = document.createElement("div");
    node.className = message.role === "user"
      ? "user"
      : message.role === "assistant"
        ? "assistant"
        : message.role === "error"
          ? "error"
          : "tool";
    node.textContent = message.content || "";
    return node;
  }

  function renderPrompt(message) {
    const prompt = message.prompt || {};
    const kind = prompt.type === "date" || prompt.type === "number" || prompt.type === "confirm"
      ? prompt.type
      : "choice";
    const closed = message.answered != null;
    const node = document.createElement("div");
    node.className = "prompt";
    const label = document.createElement("div");
    label.className = "label";
    label.textContent = String(prompt.label || "Choose").slice(0, 180);
    node.appendChild(label);

    if (kind === "date" || kind === "number") {
      const row = document.createElement("div");
      row.className = "row";
      const field = document.createElement("input");
      field.type = kind === "date" ? "date" : "number";
      if (kind === "number") {
        field.step = "any";
        if (prompt.min != null) field.min = String(prompt.min);
        if (prompt.max != null) field.max = String(prompt.max);
      }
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
      use.className = "primary";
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
    options.className = "options";
    const items = Array.isArray(prompt.options) ? prompt.options : [];
    for (const item of items.slice(0, 8)) {
      const labelText = String(item?.label || item?.value || "").trim();
      const value = String(item?.value || labelText).trim();
      if (!labelText || !value) continue;
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = labelText;
      button.disabled = closed;
      if (message.answered === value) button.classList.add("selected");
      button.addEventListener("click", () => choose(message, value));
      options.appendChild(button);
    }
    node.appendChild(options);
    return node;
  }

  function save() {
    localStorage.setItem(CHATS_KEY, JSON.stringify(chats));
    localStorage.setItem(ACTIVE_KEY, activeId);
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
