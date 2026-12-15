const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";

export async function getLookup() {
  const response = await fetch("/api/account/lookup");
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || "Could not load lookup defaults.");
  }
  return payload;
}

export async function saveLookup(lookup) {
  const response = await fetch("/api/account/lookup", {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
      "X-CSRFToken": csrfToken,
    },
    body: JSON.stringify(lookup),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || "Could not save lookup defaults.");
  }
  return payload.lookup;
}

export async function getSession() {
  try {
    const response = await fetch("/auth/session");
    if (!response.ok) return {};
    return await response.json();
  } catch (_err) {
    return {};
  }
}

export async function getProviders() {
  const response = await fetch("/api/providers");
  if (!response.ok) {
    throw new Error("Could not load providers.");
  }
  const payload = await response.json();
  return payload.providers || [];
}

export async function streamChat(body, onEvent) {
  const response = await fetch("/api/chat", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRFToken": csrfToken,
    },
    body: JSON.stringify(body),
  });
  const type = response.headers.get("content-type") || "";
  if (!response.ok || !type.includes("text/event-stream")) {
    let message = response.statusText || "request failed";
    try {
      const payload = await response.json();
      if (payload.error) message = payload.error;
    } catch (_err) {
      /* body was not JSON */
    }
    throw new Error(message);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    buffer = drain(buffer, onEvent);
  }
  if (buffer.trim()) drain(buffer + "\n\n", onEvent);
}

function drain(buffer, onEvent) {
  const parts = buffer.split("\n\n");
  const rest = parts.pop() || "";
  for (const part of parts) {
    const trimmed = part.trim();
    if (!trimmed || trimmed.startsWith(":")) continue;
    let event = "message";
    const dataLines = [];
    for (const line of part.split("\n")) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
    }
    if (!dataLines.length) continue;
    try {
      onEvent(event, JSON.parse(dataLines.join("\n")));
    } catch (_err) {
      /* ignore a broken event */
    }
  }
  return rest;
}
