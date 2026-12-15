/* al dashboard login page: sends the password to POST /api/login with fetch (so the browser sends
 * Origin, which the server checks), shows the server's error, goes to the dashboard on success. Text
 * only: nothing from the server is parsed as HTML. */
(function () {
  "use strict";
  const form = document.getElementById("login-form");
  const input = document.getElementById("login-password");
  const button = document.getElementById("login-submit");
  const error = document.getElementById("login-error");

  function show(text) {
    error.textContent = text;
    error.hidden = false;
    input.value = "";
    input.focus();
    button.disabled = false;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    button.disabled = true;
    error.hidden = true;
    let response;
    try {
      response = await fetch("/api/login", { method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json", "X-AL-Dashboard": "1" },
        body: JSON.stringify({ password: input.value }) });
    } catch (_err) {
      return show("the dashboard does not answer");
    }
    if (response.status === 200) return location.replace("/");
    let data = null;
    try { data = await response.json(); } catch (_err) { data = null; }
    show((data && typeof data.error === "string" && data.error) || `could not log in (${response.status})`);
  });
})();
