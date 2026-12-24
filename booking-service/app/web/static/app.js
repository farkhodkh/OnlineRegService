// Общие помощники для всех страниц.
const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
const app = document.getElementById("app");

async function api(path, { method = "GET", body } = {}) {
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(errorMessage(data));
    error.status = response.status;
    throw error;
  }
  return data;
}

function errorMessage(data) {
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data.detail)) {
    return data.detail.map((d) => d.msg.replace(/^Value error, /, "")).join("; ");
  }
  return "Что-то пошло не так. Попробуйте ещё раз.";
}

// Экранирование пользовательских данных перед вставкой в HTML.
function esc(value) {
  const map = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  return String(value ?? "").replace(/[&<>"']/g, (c) => map[c]);
}

function formatDateTime(iso, timeZone) {
  return new Intl.DateTimeFormat("ru-RU", {
    timeZone, weekday: "short", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit",
  }).format(new Date(iso));
}

function showError(form, error) {
  const p = form.querySelector(".error");
  p.textContent = error.message;
  p.hidden = false;
}

async function currentUser() {
  try {
    return await api("/api/auth/me");
  } catch (error) {
    if (error.status === 401) return null;
    throw error;
  }
}

/**
 * Вход по телефону в два шага: номер (и имя, если askName) → код 0000.
 * onDone получает пользователя после успешной проверки кода.
 */
function renderLogin(container, { title = "Вход", askName = false, submitText = "Войти", onDone }) {
  container.innerHTML = `
    <form class="card stack" id="login-phone">
      <h2>${esc(title)}</h2>
      ${askName ? `
        <label>Имя <input name="first_name" required maxlength="100" autocomplete="given-name"></label>
        <label>Фамилия <input name="last_name" required maxlength="100" autocomplete="family-name"></label>` : ""}
      <label>Телефон <input name="phone" type="tel" required placeholder="+7 999 000-00-00" autocomplete="tel"></label>
      <button type="submit">Получить код</button>
      <p class="error" hidden></p>
    </form>`;
  const phoneForm = container.querySelector("#login-phone");
  phoneForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const fields = Object.fromEntries(new FormData(phoneForm));
    try {
      await api("/api/auth/code", { method: "POST", body: { phone: fields.phone } });
    } catch (error) {
      return showError(phoneForm, error);
    }
    container.innerHTML = `
      <form class="card stack" id="login-code">
        <h2>Код подтверждения</h2>
        <p class="muted">Код отправлен на ${esc(fields.phone)}. Тестовый код — <b>0000</b>.</p>
        <label>Код <input name="code" inputmode="numeric" pattern="\\d{4}" maxlength="4" required autocomplete="one-time-code"></label>
        <button type="submit">${esc(submitText)}</button>
        <p class="error" hidden></p>
      </form>`;
    const codeForm = container.querySelector("#login-code");
    codeForm.querySelector("input").focus();
    codeForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const { code } = Object.fromEntries(new FormData(codeForm));
      try {
        const result = await api("/api/auth/verify", { method: "POST", body: { ...fields, code } });
        await onDone(result.user);
      } catch (error) {
        showError(codeForm, error);
      }
    });
  });
}

document.getElementById("logout").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" });
  location.reload();
});
