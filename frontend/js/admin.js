// Раздел «Управление» (администратор): показатели сервиса, каталог мест, роли.

import { api } from "./api.js";
import { categoryTitle, loadPlaces, store } from "./store.js";
import {
  ROLE_TITLES, add, clear, confirmDialog, fmtDate, fmtPercent,
  h, openDialog, showError, statusBadge, toast, withBusy,
} from "./ui.js";

let root = null;
let catalogQuery = "";

export async function mount(page) {
  root = page;
  add(clear(root), h("div", { class: "page-inner" }, h("p", { class: "empty" }, "Загружаем…")));
  await render();
}

export function unmount() {
  root = null;
}

async function render() {
  let stats;
  let places;
  let users;
  try {
    [stats, places, users] = await Promise.all([
      api.get("/api/admin/stats"), api.get("/api/admin/places"), api.get("/api/admin/users"),
    ]);
  } catch (error) {
    if (root) add(clear(root), h("div", { class: "page-inner" }, h("p", { class: "form-error" }, error.message)));
    return;
  }
  if (!root) return;

  const tableBox = h("div", null);
  const drawTable = () => add(clear(tableBox), placesTable(places));

  add(clear(root), h("div", { class: "page-inner" },
    h("h1", null, "Управление сервисом"),
    h("p", { class: "page-lead" }, "Показатели первой версии, каталог мест и роли пользователей."),
    h("div", { class: "page-block" },
      h("h2", null, "Показатели и цели"),
      metrics(stats),
      facts(stats),
    ),
    h("div", { class: "page-block" },
      h("h2", null, `Каталог мест: ${stats.catalog.places}`),
      h("div", { class: "row", style: "margin-bottom: 10px" },
        h("input", {
          class: "input grow", type: "search", placeholder: "Найти место", value: catalogQuery,
          "aria-label": "Поиск места в каталоге",
          oninput: (event) => { catalogQuery = event.target.value; drawTable(); },
        }),
        h("button", { class: "btn btn-primary", type: "button", onclick: () => placeDialog(null) }, "Добавить место"),
      ),
      tableBox,
    ),
    h("div", { class: "page-block" },
      h("h2", null, "Пользователи и роли"),
      usersTable(users),
    ),
  ));
  drawTable();
}

// ---------- показатели ----------

/** Плитка показателя: значение, цель и полоса выполнения. lowerIsBetter — для «не более». */
function metric(title, value, text, target, targetText, lowerIsBetter = false) {
  const known = value != null;
  const met = known && (lowerIsBetter ? value <= target : value >= target);
  const progress = known ? Math.min(1, lowerIsBetter ? (value ? target / value : 1) : value / target) : 0;
  return h("div", { class: "metric" },
    h("div", { class: "metric-title" }, title),
    h("div", { class: "metric-value" }, known ? text : "—"),
    h("div", { class: `metric-target ${known ? (met ? "is-met" : "is-missed") : "is-empty"}` },
      known ? `${met ? "Цель достигнута" : "Цель не достигнута"}: ${targetText}` : `Данных пока нет. Цель: ${targetText}`),
    h("div", { class: met || !known ? "meter" : "meter is-missed", "aria-hidden": "true" },
      h("i", { style: `width: ${Math.round(progress * 100)}%` })),
  );
}

function metrics(stats) {
  const t = stats.targets;
  const r = stats.requests;
  const w = stats.walks;
  const seconds = (ms) => `${(ms / 1000).toFixed(1).replace(".", ",")} с`;
  return h("div", { class: "metrics" },
    metric("Мест в каталоге", stats.catalog.places, String(stats.catalog.places), t.places, `не менее ${t.places}`),
    metric("Среднее время построения маршрута", r.avg_build_ms == null ? null : r.avg_build_ms / 1000,
      r.avg_build_ms == null ? "" : seconds(r.avg_build_ms), t.build_seconds, `не более ${t.build_seconds} с`, true),
    metric("Запросы, на которые выдано три варианта", r.three_variants_share, fmtPercent(r.three_variants_share), 1, "каждый запрос"),
    metric("Запросы, после которых выбран вариант", r.chosen_share, fmtPercent(r.chosen_share), t.chosen_share,
      `не менее ${fmtPercent(t.chosen_share)}`),
    metric("Маршруты с оценкой «подошёл»", w.fit_share, fmtPercent(w.fit_share), t.fit_share, `не менее ${fmtPercent(t.fit_share)}`),
    metric("Отклонение расчётного времени от фактического", w.time_deviation, fmtPercent(w.time_deviation), t.time_deviation,
      `не более ${fmtPercent(t.time_deviation)}`, true),
    metric("Участники тестирования", stats.users.testers, String(stats.users.testers), t.testers, `не менее ${t.testers}`),
    metric("Отметки о местах", stats.marks.published, String(stats.marks.published), t.marks, `не менее ${t.marks}`),
  );
}

function facts(stats) {
  const r = stats.requests;
  const sources = Object.entries(r.routing_sources).map(([name, n]) => `${name} — ${n}`).join(", ") || "нет данных";
  const fact = (label, value) => h("span", null, `${label}: `, h("b", null, value));
  return h("div", { class: "facts" },
    fact("Запросов на маршрут", r.total),
    fact("не поместились в лимит", r.limit_exceeded),
    fact("Самое долгое построение", r.max_build_ms == null ? "—" : `${(r.max_build_ms / 1000).toFixed(1).replace(".", ",")} с`),
    fact("Прогулок начато", stats.walks.total),
    fact("завершено", stats.walks.finished),
    fact("Источник путей", sources),
    fact("Мест на ремонте", stats.catalog.by_status.repair || 0),
    fact("закрыто", stats.catalog.by_status.closed || 0),
    fact("Отметок на проверке у модератора", stats.marks.pending || 0),
    fact("Отметок отклонено автоматически", stats.marks.rejected),
    fact("отклонено модератором", stats.marks.rejected_by_moderator || 0),
    fact("снято модератором", stats.marks.removed),
    fact("Подтверждений «всё ещё так»", stats.marks.confirmations),
    fact("Открытых жалоб", stats.marks.complaints_open),
    fact("Пользователей", stats.users.total),
    fact("заблокировано", stats.users.blocked),
  );
}

// ---------- каталог ----------

function placesTable(places) {
  const needle = catalogQuery.trim().toLowerCase();
  const found = places.filter((p) => !needle || p.name.toLowerCase().includes(needle));
  if (!found.length) return h("p", { class: "empty" }, "Таких мест нет.");
  return h("div", { class: "table-wrap" },
    h("table", null,
      h("thead", null, h("tr", null,
        h("th", null, "Название"), h("th", null, "Категория"), h("th", { class: "num" }, "Осмотр, мин"),
        h("th", null, "Статус"), h("th", null, "Координаты"), h("th", null, ""))),
      h("tbody", null, found.map((place) => h("tr", { class: place.is_active ? "" : "is-hidden" },
        h("td", null, place.name, place.is_active ? null : [" ", h("span", { class: "badge badge-neutral" }, "скрыто")]),
        h("td", null, categoryTitle(place.category)),
        h("td", { class: "num" }, place.visit_minutes),
        h("td", null, statusBadge(place.status)),
        h("td", null, `${place.lat.toFixed(4)}, ${place.lon.toFixed(4)}`),
        h("td", { class: "actions" },
          h("button", { class: "btn btn-small", type: "button", onclick: () => placeDialog(place) }, "Изменить"),
          place.is_active
            ? h("button", { class: "btn btn-small btn-danger", type: "button", onclick: () => hidePlace(place) }, "Убрать")
            : h("button", {
              class: "btn btn-small", type: "button",
              onclick: (event) => withBusy(event.currentTarget, async () => {
                await api.post(`/api/admin/places/${place.id}/restore`);
                toast("Место возвращено в каталог.", "success");
                await refresh();
              }),
            }, "Вернуть")),
      ))),
    ),
  );
}

async function refresh() {
  await Promise.all([render(), loadPlaces().catch(showError)]);
}

async function hidePlace(place) {
  const yes = await confirmDialog(
    `Убрать «${place.name}» из каталога?`,
    "Место перестанет попадать в маршруты. Его отметки сохранятся, и место можно будет вернуть.",
    "Убрать из каталога", true);
  if (!yes) return;
  try {
    await api.del(`/api/admin/places/${place.id}`);
    toast("Место убрано из каталога.", "success");
    await refresh();
  } catch (error) {
    showError(error);
  }
}

function placeDialog(place) {
  const { body, close } = openDialog({ title: place ? "Изменить место" : "Новое место", wide: true });
  const value = (key, fallback = "") => (place ? String(place[key] ?? fallback) : String(fallback));
  const fields = {
    name: h("input", { class: "input", required: true, maxlength: "120", value: value("name") }),
    category: h("select", { class: "select" },
      store.meta.categories.map((c) => h("option", { value: c.id, selected: place && place.category === c.id }, c.title))),
    lat: h("input", { class: "input", required: true, inputmode: "decimal", placeholder: "55.7539", value: value("lat") }),
    lon: h("input", { class: "input", required: true, inputmode: "decimal", placeholder: "37.6208", value: value("lon") }),
    visit_minutes: h("input", { class: "input", type: "number", min: "0", max: "240", required: true, value: value("visit_minutes", 10) }),
    popularity: h("select", { class: "select" },
      [[1, "Малоизвестное"], [2, "Известное"], [3, "Знаковое"]].map(([id, title]) =>
        h("option", { value: id, selected: (place ? place.popularity : 2) === id }, title))),
    address: h("input", { class: "input", maxlength: "200", value: value("address") }),
    description: h("textarea", { class: "textarea", maxlength: "600" }, value("description")),
    partner_note: h("input", { class: "input", maxlength: "200", value: value("partner_note"), placeholder: "Например: скидка 10 % гостям сервиса" }),
  };
  const error = h("p", { class: "form-error", role: "alert", hidden: true });
  const submit = h("button", { class: "btn btn-primary", type: "submit" }, place ? "Сохранить изменения" : "Добавить место");
  const field = (label, control, wide = false) => h("label", { class: wide ? "field span-2" : "field" }, h("span", null, label), control);

  add(body, h("form", {
    onsubmit: async (event) => {
      event.preventDefault();
      const number = (text) => Number(String(text).replace(",", "."));
      const payload = {
        name: fields.name.value.trim(),
        category: fields.category.value,
        lat: number(fields.lat.value),
        lon: number(fields.lon.value),
        visit_minutes: Math.round(number(fields.visit_minutes.value)),
        popularity: Number(fields.popularity.value),
        address: fields.address.value.trim(),
        description: fields.description.value.trim(),
        partner_note: fields.partner_note.value.trim(),
      };
      if (!Number.isFinite(payload.lat) || !Number.isFinite(payload.lon)) {
        error.textContent = "Координаты должны быть числами, например 55.7539 и 37.6208.";
        error.hidden = false;
        return;
      }
      submit.disabled = true;
      error.hidden = true;
      try {
        if (place) await api.put(`/api/admin/places/${place.id}`, payload);
        else await api.post("/api/admin/places", payload);
        close();
        toast(place ? "Место сохранено." : "Место добавлено в каталог.", "success");
        await refresh();
      } catch (err) {
        error.textContent = err.message;
        error.hidden = false;
        submit.disabled = false;
      }
    },
  },
    h("div", { class: "form-grid" },
      field("Название", fields.name, true),
      field("Категория", fields.category),
      field("Известность", fields.popularity),
      field("Широта", fields.lat),
      field("Долгота", fields.lon),
      field("Время осмотра, мин", fields.visit_minutes),
      field("Адрес", fields.address),
      field("Описание", fields.description, true),
      field("Примечание партнёра", fields.partner_note, true),
    ),
    h("p", { class: "section-note" }, "Координаты можно взять на openstreetmap.org: правый щелчок по карте → «Показать адрес»."),
    error,
    h("div", { class: "row", style: "margin-top: 14px" }, submit),
  ));
}

// ---------- пользователи ----------

function usersTable(users) {
  return h("div", { class: "table-wrap" },
    h("table", null,
      h("thead", null, h("tr", null,
        h("th", null, "Логин"), h("th", null, "Зарегистрирован"), h("th", null, "Состояние"), h("th", null, "Роль"))),
      h("tbody", null, users.map((user) => {
        const select = h("select", {
          class: "select", style: "width: 190px", "aria-label": `Роль пользователя ${user.username}`,
          disabled: user.id === store.user.id,
          onchange: async (event) => {
            try {
              await api.put(`/api/admin/users/${user.id}/role`, { role: event.target.value });
              toast(`${user.username}: ${ROLE_TITLES[event.target.value].toLowerCase()}.`, "success");
            } catch (error) {
              showError(error);
              event.target.value = user.role;
            }
          },
        }, Object.entries(ROLE_TITLES).map(([id, title]) => h("option", { value: id, selected: user.role === id }, title)));
        return h("tr", null,
          h("td", null, user.username),
          h("td", null, fmtDate(user.created_at)),
          h("td", null, user.is_blocked
            ? h("span", { class: "badge badge-closed" }, "Заблокирован")
            : h("span", { class: "badge badge-ok" }, "Активен")),
          h("td", null, select),
        );
      })),
    ),
  );
}
