const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";

export function initAuth() {
  const auth = document.getElementById("welcome-auth");
  const close = document.getElementById("welcome-close");
  const label = document.getElementById("account-label");
  const signOut = document.getElementById("account-signout");

  if (signOut) {
    signOut.addEventListener("click", async () => {
      signOut.disabled = true;
      try {
        await fetch("/auth/signout", {
          method: "POST",
          headers: { "X-CSRFToken": csrfToken },
        });
      } finally {
        window.location.assign("/");
      }
    });
  }

  fetch("/auth/session")
    .then((response) => response.json())
    .then((payload) => {
      if (payload.email) {
        if (auth) auth.remove();
        if (close) {
          close.classList.remove("hidden");
          close.focus();
        }
        if (label) {
          label.textContent = payload.email;
          label.classList.remove("hidden");
        }
        if (signOut) signOut.classList.remove("hidden");
        return;
      }
      if (auth) auth.classList.remove("hidden");
    })
    .catch(() => {
      if (auth) auth.classList.remove("hidden");
    });
}
