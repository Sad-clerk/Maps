// Вход, регистрация и профиль пользователя.

import { api, hasToken, setToken, setUnauthorizedHandler } from "./api.js";
import { emit, store } from "./store.js";
import { ROLE_TITLES, add, clear, fmtDateTime, h, openDialog, showError, statusBadge, toast } from "./ui.js";

const STATE_TITLES = {
  pending: "На проверке у модератора", published: "Опубликована", rejected: "Отклонена", removed: "Снята модератором",
};

export async function initAuth() {
  setUnauthorizedHandler(() => {
    store.user = null;
    renderAccount();
    emit("auth");
    toast("Сессия закончилась. Войдите снова.", "error");
  });
  if (hasToken()) {
    try {
      store.user = await api.get("/api/auth/me");
    } catch {
      store.user = null;
    }
  }
  renderAccount();
}

function renderAccount() {
  const box = clear(document.getElementById("account"));
  if (!store.user) {
    add(box, h("button", { class: "btn", type: "button", onclick: () => openAuth() }, "Войти"));
    return;
  }
  add(box, 
    h("button", { class: "btn-link account-name", type: "button", onclick: openProfile }, store.user.username),
    store.user.role !== "user" ? h("span", { class: "account-role" }, ROLE_TITLES[store.user.role]) : null,
    h("button", { class: "btn btn-small", type: "button", onclick: logout }, "Выйти"),
  );
}

async function logout() {
  try {
    await api.post("/api/auth/logout");
  } catch { /* сессия могла уже истечь — всё равно выходим */ }
  setToken(null);
  store.user = null;
  renderAccount();
  emit("auth");
}

/** Окно входа и регистрации. reason — пояснение, зачем нужен вход. */
export function openAuth(reason = "") {
  let mode = "login";
  const { body, heading, close } = openDialog({ title: "Вход" });

  function render() {
    heading.textContent = mode === "login" ? "Вход" : "Регистрация";
    const error = h("p", { class: "form-error", role: "alert", hidden: true });
    const username = h("input", { class: "input", name: "username", autocomplete: "username", required: true, maxlength: "30" });
    const password = h("input", {
      class: "input", name: "password", type: "password", required: true, maxlength: "128",
      autocomplete: mode === "login" ? "current-password" : "new-password",
    });
    const submit = h("button", { class: "btn btn-primary", type: "submit" }, mode === "login" ? "Войти" : "Зарегистрироваться");

    const formEl = h("form", {
      onsubmit: async (event) => {
        event.preventDefault();
        submit.disabled = true;
        error.hidden = true;
        try {
          const data = await api.post(`/api/auth/${mode}`, { username: username.value.trim(), password: password.value });
          setToken(data.token);
          store.user = data.user;
          renderAccount();
          emit("auth");
          close();
          toast(mode === "login" ? `Вы вошли как ${data.user.username}.` : "Аккаунт создан.", "success");
        } catch (err) {
          error.textContent = err.message;
          error.hidden = false;
          submit.disabled = false;
        }
      },
    },
      h("label", { class: "field" }, h("span", null, "Логин"), username),
      h("label", { class: "field" }, h("span", null, "Пароль"), password),
      mode === "register"
        ? h("p", { class: "section-note" }, "Логин — от 3 символов: буквы, цифры, точка, дефис. Пароль — от 6 символов.")
        : null,
      error,
      h("div", { class: "row", style: "margin-top: 14px" }, submit),
    );

    add(clear(body), 
      h("div", { class: "tabs", role: "tablist" },
        h("button", { type: "button", role: "tab", "aria-selected": String(mode === "login"), onclick: () => { mode = "login"; render(); } }, "Вход"),
        h("button", { type: "button", role: "tab", "aria-selected": String(mode === "register"), onclick: () => { mode = "register"; render(); } }, "Регистрация"),
      ),
      reason ? h("p", null, reason) : null,
      formEl,
    );
    username.focus();
  }
  render();
}

async function openProfile() {
  const { body } = openDialog({ title: store.user.username, wide: true });
  add(body, h("p", { class: "empty" }, "Загружаем…"));
  try {
    const [profile, marks] = await Promise.all([api.get("/api/auth/me"), api.get("/api/marks/mine")]);
    add(clear(body), 
      h("div", { class: "meta-line" },
        h("span", null, ROLE_TITLES[profile.role]),
        h("span", null, `Прогулок: ${profile.walks_total}`),
        h("span", null, `Отметок опубликовано: ${profile.marks_published}`),
        profile.is_blocked ? h("span", { class: "badge badge-closed" }, "Аккаунт заблокирован") : null,
      ),
      h("h2", null, "Мои отметки"),
    );
    if (!marks.length) {
      add(body, h("p", { class: "empty" }, "Отметок пока нет. Откройте любое место на карте и расскажите, что там сейчас."));
      return;
    }
    const list = h("div", null);
    for (const mark of marks) {
      add(list, h("div", { class: "mark" },
        h("div", { class: "mark-head" },
          h("strong", null, mark.place_name),
          statusBadge(mark.status),
          h("span", null, fmtDateTime(mark.created_at)),
          h("span", { class: mark.state === "published" ? "badge badge-ok" : "badge badge-closed" }, STATE_TITLES[mark.state]),
        ),
        h("p", { class: "mark-text" }, mark.text),
        mark.reject_reason ? h("p", { class: "form-error" }, `Причина: ${mark.reject_reason}`) : null,
      ));
    }
    add(body, list);
  } catch (error) {
    clear(body);
    showError(error);
  }
}
