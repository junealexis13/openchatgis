const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
const configured = document.body.dataset.configured !== "0";

const form = document.getElementById("auth-form");
const email = document.getElementById("auth-email");
const password = document.getElementById("auth-password");
const message = document.getElementById("auth-message");
const submit = document.getElementById("auth-submit");

function showMessage(text) {
  message.hidden = !text;
  message.textContent = text || "";
  message.className = "message clay";
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  submit.disabled = true;
  showMessage("");
  try {
    const response = await fetch("/auth/signin", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": csrfToken,
      },
      body: JSON.stringify({
        email: email.value.trim(),
        password: password.value,
      }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Could not sign in.");
    window.location.assign("/");
  } catch (err) {
    showMessage(err.message || "Could not reach the server.");
  } finally {
    submit.disabled = false;
  }
});

if (!configured) {
  showMessage("Supabase Auth is not configured on this server.");
  submit.disabled = true;
} else {
  email.focus();
}
