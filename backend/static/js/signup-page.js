const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
const configured = document.body.dataset.configured !== "0";

const form = document.getElementById("signup-form");
const name = document.getElementById("signup-name");
const organization = document.getElementById("signup-organization");
const role = document.getElementById("signup-role");
const purpose = document.getElementById("signup-purpose");
const email = document.getElementById("signup-email");
const password = document.getElementById("signup-password");
const terms = document.getElementById("signup-terms");
const message = document.getElementById("signup-message");
const submit = document.getElementById("signup-submit");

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
    const response = await fetch("/auth/signup", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": csrfToken,
      },
      body: JSON.stringify({
        name: name.value.trim(),
        organization: organization.value.trim(),
        role: role.value,
        purpose: purpose.value.trim(),
        email: email.value.trim(),
        password: password.value,
        agreed: terms.checked,
      }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Could not create the account.");
    window.location.assign("/");
  } catch (err) {
    showMessage(err.message || "Could not reach the server.");
  } finally {
    submit.disabled = false;
  }
});

if (!configured) {
  showMessage("Account creation is not configured on this server.");
  submit.disabled = true;
} else {
  name.focus();
}
