// Мелкие помощники интерфейса: создание элементов, форматирование, окна, уведомления.

/**
 * Создаёт элемент. Текст всегда вставляется как текст (не как HTML),
 * поэтому пользовательские данные не могут подменить разметку.
 *   h("button", { class: "btn", onclick: fn }, "Сохранить")
 */
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value == null || value === false) continue;
    if (key === "class") el.className = value;
    else if (key === "dataset") Object.assign(el.dataset, value);
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (value === true) el.setAttribute(key, "");
    else el.setAttribute(key, value);
  }
  return add(el, children);
}

export function clear(el) {
  el.replaceChildren();
  return el;
}

/**
 * Добавляет детей в элемент, пропуская null и false.
 * (Родной el.append(null) вставил бы на страницу слово «null».)
 */
export function add(el, ...children) {
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    el.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return el;
}

// ---------- форматирование ----------

export function fmtMinutes(minutes) {
  const total = Math.max(0, Math.round(minutes));
  const hours = Math.floor(total / 60);
  const rest = total % 60;
  if (hours && rest) return `${hours} ч ${rest} мин`;
  if (hours) return `${hours} ч`;
  return `${rest} мин`;
}

export function fmtKm(km) {
  return `${km.toFixed(1).replace(".", ",")} км`;
}

export function fmtMeters(km) {
  return km < 1 ? `${Math.round(km * 100) * 10} м` : fmtKm(km);
}

const dateFormat = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long" });
const dateTimeFormat = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });

export function fmtDate(iso) {
  return iso ? dateFormat.format(new Date(iso)) : "";
}

export function fmtDateTime(iso) {
  return iso ? dateTimeFormat.format(new Date(iso)) : "";
}

export function fmtPercent(share) {
  return share == null ? "—" : `${Math.round(share * 100)} %`;
}

/** plural(3, "место", "места", "мест") -> «места» */
export function plural(n, one, few, many) {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return one;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
  return many;
}

export const STATUS_TITLES = { ok: "Всё в порядке", repair: "Ремонт", closed: "Закрыто" };
export const ROLE_TITLES = { user: "Пользователь", moderator: "Модератор", admin: "Администратор" };
export const REASON_TITLES = { must: "обязательно", optional: "по пути", interest: "по интересам" };

export function statusBadge(status) {
  return h("span", { class: `badge badge-${status}` }, STATUS_TITLES[status] || status);
}

// ---------- уведомления ----------

export function toast(message, kind = "info") {
  const box = document.getElementById("toasts");
  const item = h("div", { class: `toast toast-${kind}`, role: kind === "error" ? "alert" : "status" }, message);
  box.append(item);
  setTimeout(() => item.remove(), kind === "error" ? 7000 : 4000);
}

/** Показывает ошибку запроса как уведомление. */
export function showError(error) {
  toast(error && error.message ? error.message : "Что-то пошло не так.", "error");
}

// ---------- окна ----------

/**
 * Открывает модальное окно. Возвращает { dialog, body, close }.
 * Окно удаляется из страницы после закрытия.
 */
export function openDialog({ title, wide = false, onClose } = {}) {
  const heading = h("h1", null, title || "");
  const body = h("div", { class: "dialog-body" });
  const dialog = h("dialog", { class: wide ? "dialog is-wide" : "dialog" },
    h("div", { class: "dialog-head" },
      heading,
      h("button", { class: "dialog-close", type: "button", "aria-label": "Закрыть", onclick: () => dialog.close() }, "×"),
    ),
    body,
  );
  dialog.addEventListener("close", () => {
    dialog.remove();
    if (onClose) onClose();
  });
  // Щелчок по затемнению закрывает окно.
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });
  document.body.append(dialog);
  dialog.showModal();
  return { dialog, body, heading, close: () => dialog.close() };
}

/** Окно с вопросом «да / нет». Возвращает Promise<boolean>. */
export function confirmDialog(title, text, yesLabel = "Да", danger = false) {
  return new Promise((resolve) => {
    let answer = false;
    const { body, close } = openDialog({ title, onClose: () => resolve(answer) });
    body.append(
      h("p", null, text),
      h("div", { class: "row" },
        h("button", {
          class: danger ? "btn btn-danger" : "btn btn-primary", type: "button",
          onclick: () => { answer = true; close(); },
        }, yesLabel),
        h("button", { class: "btn", type: "button", onclick: close }, "Отмена"),
      ),
    );
  });
}

/** Блокирует кнопку на время выполнения действия и показывает ошибку, если оно не удалось. */
export async function withBusy(button, action) {
  if (button.disabled) return undefined;
  button.disabled = true;
  try {
    return await action();
  } catch (error) {
    showError(error);
    return undefined;
  } finally {
    button.disabled = false;
  }
}
