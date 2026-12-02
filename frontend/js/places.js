// Раздел «Места» (каталог) и карточка места с отметками пользователей.

import { api } from "./api.js";
import { openAuth } from "./auth.js";
import * as mapView from "./map.js";
import { placeRow } from "./planner.js";
import { categoryTitle, emit, isModerator, loadPlaces, on, store, toggleRole } from "./store.js";
import {
  STATUS_TITLES, add, clear, fmtDate, fmtDateTime, fmtMinutes,
  h, openDialog, plural, showError, statusBadge, toast, withBusy,
} from "./ui.js";

const filters = { query: "", category: "", status: "" };
let root = null;
let listEl = null;
let countEl = null;

// ---------- каталог ----------

export function mount(panel) {
  root = panel;
  listEl = h("ul", { class: "place-list is-tall" });
  countEl = h("p", { class: "section-note" });

  const category = h("select", {
    class: "select", "aria-label": "Категория",
    onchange: (event) => { filters.category = event.target.value; updateList(); },
  },
    h("option", { value: "" }, "Все категории"),
    store.meta.categories.map((c) => h("option", { value: c.id, selected: filters.category === c.id }, c.title)),
  );
  const status = h("select", {
    class: "select", "aria-label": "Статус",
    onchange: (event) => { filters.status = event.target.value; updateList(); },
  },
    h("option", { value: "" }, "Любой статус"),
    store.meta.statuses.map((s) => h("option", { value: s.id, selected: filters.status === s.id }, s.title)),
  );

  add(clear(root), 
    h("section", { class: "section" },
      h("h2", null, "Каталог мест"),
      h("input", {
        class: "input", type: "search", placeholder: "Название места", value: filters.query,
        "aria-label": "Поиск по названию",
        oninput: (event) => { filters.query = event.target.value; updateList(); },
      }),
      h("div", { class: "row row-nowrap", style: "margin-top: 8px" },
        h("div", { class: "grow" }, category),
        h("div", { class: "grow" }, status)),
      countEl,
    ),
    h("section", { class: "section" }, listEl),
  );
  updateList();
}

export function unmount() {
  root = null;
}

function updateList() {
  if (!root) return;
  const needle = filters.query.trim().toLowerCase();
  const found = store.places.filter((place) =>
    (!needle || place.name.toLowerCase().includes(needle))
    && (!filters.category || place.category === filters.category)
    && (!filters.status || place.status === filters.status));
  clear(listEl);
  for (const place of found) add(listEl, placeRow(place));
  if (!found.length) add(listEl, h("li", { class: "empty" }, "Под эти условия не подходит ни одно место."));
  countEl.textContent = `${found.length} ${plural(found.length, "место", "места", "мест")} из ${store.places.length}. `
    + "Нажмите на название, чтобы открыть карточку и отметки.";
}

export function initPlaces() {
  on("places", updateList);
  on("selection", updateList);
  on("place:open", openPlace);
}

// ---------- карточка места ----------

async function openPlace(placeId) {
  const brief = store.placesById.get(placeId);
  const { body, heading, dialog } = openDialog({ title: brief ? brief.name : "Место", wide: true });
  if (brief) mapView.flyTo(brief.lat, brief.lon, 15);

  async function load() {
    let place;
    try {
      place = await api.get(`/api/places/${placeId}`);
    } catch (error) {
      add(clear(body), h("p", { class: "form-error" }, error.message));
      return;
    }
    heading.textContent = place.name;
    render(place);
  }

  async function reload() {
    await Promise.all([load(), loadPlaces().catch(showError)]);
  }

  function render(place) {
    const role = store.selection.get(place.id);
    const details = place.status_details;
    add(clear(body), 
      h("div", { class: "meta-line" },
        h("span", { class: "row", style: "gap: 6px" },
          h("span", { class: "dot", dataset: { cat: place.category } }), categoryTitle(place.category)),
        statusBadge(place.status),
        h("span", null, `Осмотр: ${fmtMinutes(place.visit_minutes)}`),
        place.address ? h("span", null, place.address) : null,
      ),
      place.description ? h("p", null, place.description) : null,
      place.partner_note ? h("p", { class: "notice notice-info" }, place.partner_note) : null,
      details && place.status !== "ok" ? statusNotice(place, details) : null,
      h("div", { class: "row" },
        h("button", {
          class: "btn", type: "button", "aria-pressed": String(role === "must"),
          onclick: () => { toggleRole(place.id, "must"); render(place); },
        }, "Обязательно в маршруте"),
        h("button", {
          class: "btn", type: "button", "aria-pressed": String(role === "optional"),
          onclick: () => { toggleRole(place.id, "optional"); render(place); },
        }, "По пути"),
        h("button", {
          class: "btn", type: "button",
          onclick: () => { setAsPoint("start", place); dialog.close(); },
        }, "Начать отсюда"),
        h("button", {
          class: "btn", type: "button",
          onclick: () => { setAsPoint("end", place); dialog.close(); },
        }, "Закончить здесь"),
      ),
      isModerator() ? moderatorBox(place, reload) : null,
      h("h2", null, "Отметки посетителей"),
      marksList(place, reload),
      markForm(place, reload),
    );
  }

  add(body, h("p", { class: "empty" }, "Загружаем…"));
  await load();
}

function setAsPoint(which, place) {
  emit("point:set", { which, point: { lat: place.lat, lon: place.lon, name: place.name } });
  location.hash = "#/route";
}

function statusNotice(place, details) {
  const source = details.source === "mark"
    ? `по отметке пользователя ${details.author || ""}`.trim()
    : "установлено модератором";
  const parts = [`${STATUS_TITLES[place.status]} с ${fmtDate(details.since)}, ${source}.`];
  if (details.confirmations) {
    parts.push(`${details.confirmations} ${plural(details.confirmations, "человек подтвердил", "человека подтвердили", "человек подтвердили")}, что всё ещё так.`);
  }
  return h("div", { class: `notice notice-${place.status}` },
    h("p", null, parts.join(" ")),
    h("p", null, h("small", null, "Сервис не включит это место в маршрут без предупреждения.")),
  );
}

function marksList(place, reload) {
  if (!place.marks.length) {
    return h("p", { class: "empty" }, "Отметок пока нет. Были здесь недавно? Расскажите, что сейчас с этим местом.");
  }
  const list = h("div", null);
  for (const mark of place.marks) add(list, markItem(mark, reload));
  return list;
}

function markItem(mark, reload) {
  const needLogin = (text) => {
    if (store.user) return false;
    openAuth(text);
    return true;
  };

  const confirmButton = h("button", {
    class: "btn btn-small", type: "button",
    disabled: mark.is_mine || mark.confirmed_by_me,
    title: mark.is_mine ? "Свою отметку подтвердить нельзя" : "",
    onclick: (event) => {
      if (needLogin("Войдите, чтобы подтвердить отметку.")) return;
      withBusy(event.currentTarget, async () => {
        await api.post(`/api/marks/${mark.id}/confirm`);
        toast("Спасибо, подтверждение учтено.", "success");
        await reload();
      });
    },
  }, mark.confirmed_by_me ? "Вы подтвердили" : "Всё ещё так", mark.confirmations ? ` (${mark.confirmations})` : "");

  const complaintBox = h("div", { class: "box", hidden: true });
  const reason = h("input", { class: "input", maxlength: "500", placeholder: "Что не так с этой отметкой?" });
  add(complaintBox, 
    h("label", { class: "field" }, h("span", null, "Причина жалобы"), reason),
    h("div", { class: "row" },
      h("button", {
        class: "btn btn-small btn-danger", type: "button",
        onclick: (event) => withBusy(event.currentTarget, async () => {
          await api.post(`/api/marks/${mark.id}/complaints`, { reason: reason.value.trim() });
          toast("Жалоба отправлена модератору.", "success");
          await reload();
        }),
      }, "Отправить жалобу"),
      h("button", { class: "btn btn-small", type: "button", onclick: () => { complaintBox.hidden = true; } }, "Отмена"),
    ),
  );

  return h("div", { class: "mark" },
    h("div", { class: "mark-head" },
      statusBadge(mark.status),
      h("span", null, mark.author),
      h("span", null, fmtDateTime(mark.created_at)),
      mark.is_current ? h("span", { class: "badge badge-neutral" }, "определяет статус места") : null,
      mark.under_review ? h("span", { class: "badge badge-repair" }, "на проверке у модератора") : null,
    ),
    h("p", { class: "mark-text" }, mark.text),
    mark.photo_url
      ? h("a", { href: mark.photo_url, target: "_blank", rel: "noopener" },
        h("img", { class: "mark-photo", src: mark.photo_url, alt: "Фото к отметке", loading: "lazy" }))
      : null,
    h("div", { class: "mark-tools" },
      confirmButton,
      mark.is_mine
        ? null
        : h("button", {
          class: "btn-link", type: "button", disabled: mark.reported_by_me,
          onclick: () => {
            if (needLogin("Войдите, чтобы пожаловаться на отметку.")) return;
            complaintBox.hidden = false;
            reason.focus();
          },
        }, mark.reported_by_me ? "Жалоба отправлена" : "Пожаловаться"),
    ),
    complaintBox,
  );
}

function markForm(place, reload) {
  if (!store.user) {
    return h("div", { class: "box" },
      h("p", null, "Чтобы оставить отметку, войдите в систему."),
      h("button", { class: "btn btn-primary", type: "button", onclick: () => openAuth("Войдите, чтобы оставить отметку о месте.") }, "Войти"),
    );
  }
  if (store.user.is_blocked) {
    return h("div", { class: "box" }, h("p", { class: "form-error" }, "Аккаунт заблокирован модератором: отметки недоступны."));
  }

  const statusName = `mark-status-${place.id}`;
  const text = h("textarea", { class: "textarea", required: true, minlength: "5", maxlength: "1000", placeholder: "Что вы увидели? Например: «Набережная перекрыта забором до моста, обход по верхней аллее»." });
  const photo = h("input", { type: "file", accept: "image/jpeg,image/png,image/webp" });
  const error = h("p", { class: "form-error", role: "alert", hidden: true });
  const submit = h("button", { class: "btn btn-primary", type: "submit" }, "Опубликовать отметку");

  return h("form", {
    class: "box",
    onsubmit: async (event) => {
      event.preventDefault();
      error.hidden = true;
      const data = new FormData();
      data.append("status", event.currentTarget.elements[statusName].value);
      data.append("text", text.value);
      if (photo.files[0]) data.append("photo", photo.files[0]);
      submit.disabled = true;
      try {
        const response = await api.post(`/api/places/${place.id}/marks`, data);
        if (response.mark.state === "rejected") {
          // Отметка не прошла автоматическую проверку — сообщаем автору причину.
          error.textContent = `Отметка отклонена: ${response.mark.reject_reason}`;
          error.hidden = false;
        } else if (response.mark.state === "pending") {
          // Новый статус места вступит в силу после проверки модератором.
          toast("Спасибо! Отметка отправлена модератору — статус места изменится после проверки.", "success");
          await reload();
        } else {
          toast("Отметка опубликована, статус места обновлён.", "success");
          await reload();
        }
      } catch (err) {
        error.textContent = err.message;
        error.hidden = false;
      } finally {
        submit.disabled = false;
      }
    },
  },
    h("h3", null, "Оставить отметку"),
    h("div", { class: "status-pick", role: "radiogroup", "aria-label": "Что сейчас с местом" },
      Object.entries(STATUS_TITLES).map(([id, title], index) => h("label", null,
        h("input", { type: "radio", name: statusName, value: id, checked: index === 0 }),
        h("span", null, title))),
    ),
    h("label", { class: "field" }, h("span", null, "Комментарий"), text),
    h("label", { class: "field" }, h("span", null, "Фото, если есть (JPEG, PNG или WebP, до 5 МБ)"), photo),
    error,
    submit,
  );
}

function moderatorBox(place, reload) {
  const select = h("select", { class: "select" },
    Object.entries(STATUS_TITLES).map(([id, title]) => h("option", { value: id, selected: id === place.status }, title)));
  const comment = h("input", { class: "input", maxlength: "500", placeholder: "Комментарий (необязательно)" });
  return h("div", { class: "box" },
    h("h3", null, "Модератору: изменить статус вручную"),
    h("div", { class: "row row-nowrap" },
      h("div", { style: "width: 170px; flex: none" }, select),
      h("div", { class: "grow" }, comment)),
    h("button", {
      class: "btn", type: "button",
      onclick: (event) => withBusy(event.currentTarget, async () => {
        await api.put(`/api/moderation/places/${place.id}/status`, { status: select.value, comment: comment.value.trim() });
        toast("Статус места изменён.", "success");
        await reload();
      }),
    }, "Сохранить статус"),
  );
}
