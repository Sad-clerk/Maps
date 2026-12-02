// Раздел «Маршрут»: ввод параметров, варианты маршрута и прогулка по выбранному варианту.

import { api } from "./api.js";
import * as mapView from "./map.js";
import { categoryTitle, emit, on, setRole, store, toggleRole } from "./store.js";
import {
  REASON_TITLES, STATUS_TITLES, add, clear, fmtDate, fmtKm,
  fmtMeters, fmtMinutes, h, plural, showError, statusBadge, toast,
} from "./ui.js";

const TIME_PRESETS = [30, 60, 90, 120, 180, 240];
const KM_PRESETS = [2, 4, 6, 8, 10];
const WALK_KEY = "walks.active";

// Где закончить прогулку.
const FINISHES = [
  { id: "loop", title: "Вернуться в А", hint: "Кольцевой маршрут: прогулка заканчивается там же, где началась." },
  { id: "metro", title: "До метро", hint: "Сервис сам выберет станцию метро, до которой прогулка получается лучше всего." },
  { id: "point", title: "До точки Б", hint: "" },
  { id: "any", title: "Без разницы", hint: "Прогулка закончится у последнего места маршрута — без обратной дороги." },
];

// Параметры запроса (то, что пользователь вводит в форме).
const form = {
  start: null,            // { lat, lon, name }
  end: null,              // точка Б (нужна, только если finish = "point")
  finish: "loop",         // loop | metro | point | any
  mode: "time",           // time | distance
  minutes: 90,
  km: 4,
  approx: false,
  pace: "normal",
  interests: new Set(),
  forced: new Set(),      // места, которые включаем несмотря на статус «ремонт» или «закрыто»
};

let root = null;          // панель, пока раздел открыт
let metroStations = null; // список станций метро (загружается один раз)
let metroOpen = null;     // у какой точки открыт выбор метро: "start" | "end" | null
let result = null;        // последний ответ сервера
let activeKind = null;    // выбранный вариант
let busy = false;
let placeQuery = "";
let walk = loadWalk();    // идущая прогулка (сохраняется между перезагрузками страницы)
let timerId = null;
let watchId = null;       // слежение за геолокацией во время прогулки
let lastPosition = null;  // последнее известное положение пользователя
const ARRIVE_METERS = 60; // ближе этого — считаем, что пользователь дошёл до места
const sections = {};

// ---------- подключение раздела ----------

export function mount(panel) {
  root = panel;
  if (walk) {
    drawWalk(false);
    renderWalk();
  } else {
    renderForm();
  }
}

export function unmount() {
  root = null;
  mapView.stopPicking();
  stopTimer();
  stopTracking();
  mapView.setPlacesVisible(true);   // в других разделах каталог нужен на карте
}

export function initPlanner() {
  on("map:click", (point) => {
    // Первый щелчок по карте ставит точку А — так быстрее всего начать.
    if (root && !walk && !form.start) setPoint("start", { ...point, name: "Точка на карте" });
  });
  on("point:picked", ({ which, lat, lon }) => {
    if (walk) return;
    setPoint(which, { lat, lon, name: "Точка на карте" });
  });
  on("selection", () => { if (root && !walk) updatePlaces(); });
  on("places", () => { if (root && !walk) updatePlaces(); });
  on("point:set", ({ which, point }) => {
    if (walk) {
      toast("Сначала завершите прогулку.");
      return;
    }
    setPoint(which, point);
  });
  if (walk) drawWalk(true);
}

function setPoint(which, point) {
  if (point && !insideCity(point)) {
    toast("Эта точка за пределами Москвы. Первая версия сервиса работает только в Москве.", "error");
    return;
  }
  form[which] = point;
  if (which === "end" && point) form.finish = "point";
  if (which === "end" && !point && form.finish === "point") form.finish = "loop";
  mapView.setPoint(which, which === "end" ? endMarker() : point);
  if (root && !walk) {
    renderPoints();
    renderAction();
  }
}

// Что показать на карте маркером «Б»: точку Б или выбранную станцию метро.
function endMarker() {
  if (form.finish === "point") return form.end;
  if (form.finish === "metro" && result && result.finish && result.finish.type === "metro") return result.finish.point;
  return null;
}

function setFinish(finish) {
  form.finish = finish;
  mapView.setPoint("end", endMarker());
  renderPoints();
  if (finish === "point" && !form.end) toast("Укажите точку Б: найдите адрес или выберите на карте.");
}

function insideCity(point) {
  const b = store.meta.city.bounds;
  return point.lat >= b.south && point.lat <= b.north && point.lon >= b.west && point.lon <= b.east;
}

// ---------- форма ----------

function renderForm() {
  clear(root);
  for (const name of ["points", "limit", "interests", "places", "action", "result"]) {
    sections[name] = h("section", { class: "section" });
    add(root, sections[name]);
  }
  renderPoints();
  renderLimit();
  renderInterests();
  renderPlaces();
  renderAction();
  renderResult();
  mapView.setPoint("start", form.start);
  mapView.setPoint("end", endMarker());
  if (result && result.status === "ok") mapView.drawRoutes(result.variants, activeKind, { fit: false });
}

function renderPoints() {
  const current = FINISHES.find((f) => f.id === form.finish);
  add(clear(sections.points), 
    h("h2", null, "Откуда и куда"),
    pointBlock("start"),
    h("div", { class: "field finish-field" },
      h("span", { class: "field-label" }, "Где закончить"),
      h("div", { class: "chips", role: "group", "aria-label": "Где закончить прогулку" },
        FINISHES.map((finish) => h("button", {
          class: "chip", type: "button", "aria-pressed": String(form.finish === finish.id),
          onclick: () => setFinish(finish.id),
        }, finish.title)),
      ),
    ),
    form.finish === "point"
      ? pointBlock("end")
      : h("p", { class: "section-note" }, current.hint),
  );
}

function pointBlock(which) {
  const point = form[which];
  const isStart = which === "start";
  const input = h("input", {
    class: "input", type: "search", value: point ? point.name : "",
    placeholder: isStart ? "Адрес, место или щелчок по карте" : "Адрес, место или точка на карте",
    "aria-label": isStart ? "Точка А: откуда начинаем" : "Точка Б: где заканчиваем",
  });
  const list = h("ul", { class: "suggest", hidden: true });

  async function search() {
    const query = input.value.trim();
    if (query.length < 2) return;
    add(clear(list), h("li", { class: "empty" }, "Ищем…"));
    list.hidden = false;
    try {
      const data = await api.get(`/api/geocode?q=${encodeURIComponent(query)}`);
      clear(list);
      for (const item of data.results) {
        add(list, h("li", null,
          h("button", { type: "button", onclick: () => setPoint(which, { lat: item.lat, lon: item.lon, name: item.name }) },
            item.name, " ",
            h("small", null, item.source === "catalog" ? "место из каталога"
              : item.source === "metro" ? "станция метро" : ""),
          ),
        ));
      }
      if (!data.results.length) {
        add(list, h("li", { class: "empty" },
          data.external_ok
            ? "Ничего не найдено. Уточните адрес или укажите точку на карте."
            : "Поиск адресов сейчас недоступен. Укажите точку на карте."));
      }
    } catch (error) {
      list.hidden = true;
      showError(error);
    }
  }

  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      search();
    }
  });

  const tools = h("div", { class: "point-tools" },
    h("button", { class: "btn-link", type: "button", onclick: search }, "Найти"),
    h("button", { class: "btn-link", type: "button", onclick: () => mapView.startPicking(which) }, "Указать на карте"),
    h("button", {
      class: "btn-link", type: "button", "aria-expanded": String(metroOpen === which),
      onclick: () => { metroOpen = metroOpen === which ? null : which; renderPoints(); },
    }, "Метро"),
    isStart && navigator.geolocation
      ? h("button", { class: "btn-link", type: "button", onclick: locate }, "Где я")
      : null,
    point
      ? h("button", { class: "btn-link", type: "button", onclick: () => setPoint(which, null) }, "Убрать")
      : null,
  );

  return h("div", { class: "point" },
    h("div", { class: point ? "point-badge" : "point-badge is-empty", "aria-hidden": "true" }, isStart ? "А" : "Б"),
    h("div", null, input, tools, list, metroOpen === which ? metroPicker(which) : null),
  );
}

/** Выбор станции метро: поле-фильтр и список станций. */
function metroPicker(which) {
  const filter = h("input", {
    class: "input", type: "search", placeholder: "Название станции",
    "aria-label": "Поиск станции метро",
  });
  const listBox = h("ul", { class: "metro-list" }, h("li", { class: "empty" }, "Загружаем станции…"));

  function fill() {
    // «е» и «ё» не различаем: «савел» находит «Савёловскую».
    const plain = (text) => text.toLowerCase().replaceAll("ё", "е");
    const needle = plain(filter.value.trim()).replace(/^(метро|м\.?)\s+/, "");
    const items = (metroStations || []).filter((s) => plain(s.name).includes(needle));
    clear(listBox);
    if (!items.length) {
      add(listBox, h("li", { class: "empty" }, "Такой станции нет в списке."));
      return;
    }
    for (const station of items) {
      add(listBox, h("li", null, h("button", {
        type: "button",
        onclick: () => {
          metroOpen = null;
          setPoint(which, { lat: station.lat, lon: station.lon, name: station.name });
          mapView.flyTo(station.lat, station.lon, 15);
        },
      }, station.name)));
    }
  }

  filter.addEventListener("input", fill);
  if (metroStations) fill();
  else {
    api.get("/api/metro")
      .then((data) => { metroStations = data; fill(); })
      .catch((error) => { clear(listBox); showError(error); });
  }
  setTimeout(() => filter.focus(), 0);
  return h("div", { class: "metro-picker" }, filter, listBox);
}

function locate() {
  navigator.geolocation.getCurrentPosition(
    (position) => setPoint("start", {
      lat: position.coords.latitude, lon: position.coords.longitude, name: "Моё местоположение",
    }),
    () => toast("Не удалось определить местоположение. Укажите точку на карте.", "error"),
    { enableHighAccuracy: true, timeout: 8000 },
  );
}

function renderLimit() {
  const isTime = form.mode === "time";
  const value = isTime ? form.minutes : form.km;
  const readable = h("output", null, isTime ? fmtMinutes(form.minutes) : "");

  const input = h("input", {
    class: "input", type: "number", inputmode: "decimal", value: String(value),
    min: isTime ? "15" : "0.5", max: isTime ? "480" : "30", step: isTime ? "5" : "0.5",
    "aria-label": isTime ? "Время прогулки в минутах" : "Длина прогулки в километрах",
    oninput: (event) => {
      const number = Number(event.target.value.replace(",", "."));
      if (!Number.isFinite(number) || number <= 0) return;
      if (isTime) {
        form.minutes = number;
        readable.textContent = fmtMinutes(number);
      } else {
        form.km = number;
      }
      for (const chip of presets.children) chip.setAttribute("aria-pressed", String(Number(chip.dataset.value) === number));
    },
  });

  const presets = h("div", { class: "chips" },
    (isTime ? TIME_PRESETS : KM_PRESETS).map((preset) => h("button", {
      class: "chip", type: "button", "aria-pressed": String(preset === value), dataset: { value: preset },
      onclick: () => {
        if (isTime) form.minutes = preset; else form.km = preset;
        renderLimit();
      },
    }, isTime ? fmtMinutes(preset) : `${preset} км`)),
  );

  const paces = store.meta.paces.map((pace) => h("button", {
    type: "button", "aria-pressed": String(form.pace === pace.id),
    onclick: () => { form.pace = pace.id; renderLimit(); },
  }, pace.title, h("small", null, `${pace.kmh} км/ч`)));

  add(clear(sections.limit), 
    h("h2", null, "Сколько гулять"),
    h("div", { class: "segmented", role: "group", "aria-label": "Чем ограничить прогулку" },
      h("button", { type: "button", "aria-pressed": String(isTime), onclick: () => { form.mode = "time"; renderLimit(); } }, "По времени"),
      h("button", { type: "button", "aria-pressed": String(!isTime), onclick: () => { form.mode = "distance"; renderLimit(); } }, "По расстоянию"),
    ),
    h("div", { class: "limit-value" }, input, h("span", null, isTime ? "мин" : "км"), readable),
    presets,
    h("label", { class: "check section-note" },
      h("input", { type: "checkbox", checked: form.approx, onchange: (event) => { form.approx = event.target.checked; } }),
      "Примерно: можно на 15 % больше",
    ),
    h("div", { class: "field" },
      h("span", { class: "field-label" }, "Темп ходьбы"),
      h("div", { class: "segmented", role: "group", "aria-label": "Темп ходьбы" }, paces),
    ),
  );
}

function renderInterests() {
  add(clear(sections.interests), 
    h("h2", null, "Что интересно"),
    h("div", { class: "chips" },
      store.meta.categories.map((category) => h("button", {
        class: "chip", type: "button", "aria-pressed": String(form.interests.has(category.id)),
        onclick: (event) => {
          if (form.interests.has(category.id)) form.interests.delete(category.id);
          else form.interests.add(category.id);
          event.currentTarget.setAttribute("aria-pressed", String(form.interests.has(category.id)));
        },
      }, h("span", { class: "dot", dataset: { cat: category.id } }), category.title)),
    ),
    h("p", { class: "section-note" },
      "Если ничего не выбрать, маршрут пройдёт через парки, архитектуру и набережные."),
  );
}

function renderPlaces() {
  sections.selected = h("div", { class: "chips" });
  sections.list = h("ul", { class: "place-list" });
  add(clear(sections.places), 
    h("h2", null, "Места"),
    sections.selected,
    h("input", {
      class: "input", type: "search", placeholder: "Найти место в каталоге", value: placeQuery,
      "aria-label": "Поиск места в каталоге", style: "margin-top: 8px",
      oninput: (event) => { placeQuery = event.target.value; updatePlaceList(); },
    }),
    sections.list,
    h("p", { class: "section-note" },
      "«Обязательно» — место точно войдёт в маршрут. «По пути» — войдёт, если поместится в лимит."),
  );
  updatePlaces();
}

function updatePlaces() {
  if (!sections.selected) return;
  clear(sections.selected);
  for (const [id, role] of store.selection) {
    const place = store.placesById.get(id);
    if (!place) continue;
    add(sections.selected, h("span", { class: "chip chip-static" },
      h("span", { class: "dot", dataset: { cat: place.category } }),
      `${place.name}, ${REASON_TITLES[role]}`,
      h("button", { class: "x", type: "button", "aria-label": `Убрать «${place.name}»`, onclick: () => setRole(id, null) }, "×"),
    ));
  }
  sections.selected.hidden = store.selection.size === 0;
  updatePlaceList();
}

function updatePlaceList() {
  const needle = placeQuery.trim().toLowerCase();
  const found = store.places.filter((place) => !needle || place.name.toLowerCase().includes(needle));
  clear(sections.list);
  for (const place of found.slice(0, 60)) add(sections.list, placeRow(place));
  if (!found.length) add(sections.list, h("li", { class: "empty" }, "Таких мест в каталоге нет."));
  else if (found.length > 60) {
    add(sections.list, h("li", { class: "empty" }, `Показаны первые 60 из ${found.length}. Уточните поиск.`));
  }
}

/** Строка места с кнопками «Обязательно» / «По пути». Используется и в разделе «Места». */
export function placeRow(place) {
  const role = store.selection.get(place.id);
  return h("li", { class: "place-row" },
    h("button", { class: "place-open", type: "button", onclick: () => emit("place:open", place.id) },
      h("span", { class: "dot", dataset: { cat: place.category } }),
      h("span", { class: "place-name" }, place.name),
      h("span", { class: "place-sub" },
        `${categoryTitle(place.category)}, ${fmtMinutes(place.visit_minutes)} `,
        place.status !== "ok" ? statusBadge(place.status) : null),
    ),
    h("div", { class: "place-roles" },
      h("button", {
        class: "btn btn-small", type: "button", "aria-pressed": String(role === "must"),
        onclick: () => toggleRole(place.id, "must"),
      }, "Обязательно"),
      h("button", {
        class: "btn btn-small", type: "button", "aria-pressed": String(role === "optional"),
        onclick: () => toggleRole(place.id, "optional"),
      }, "По пути"),
    ),
  );
}

function renderAction() {
  add(clear(sections.action), 
    h("button", { class: "btn btn-primary btn-large", type: "button", disabled: busy, onclick: build },
      busy ? "Строим маршрут…" : (result ? "Построить заново" : "Построить маршрут")),
    form.start ? null : h("p", { class: "section-note" }, "Сначала укажите точку А: найдите адрес или щёлкните по карте."),
  );
}

// ---------- построение ----------

async function build() {
  if (busy) return;
  if (!form.start) {
    toast("Укажите точку А: найдите адрес или щёлкните по карте.", "error");
    return;
  }
  if (form.finish === "point" && !form.end) {
    toast("Укажите точку Б или выберите другой вариант в «Где закончить».", "error");
    return;
  }
  const must = [];
  const optional = [];
  for (const [id, role] of store.selection) (role === "must" ? must : optional).push(id);

  busy = true;
  renderAction();
  try {
    result = await api.post("/api/routes/build", {
      start: form.start,
      end: form.finish === "point" ? form.end : null,
      finish: form.finish,
      limit: { mode: form.mode, value: form.mode === "time" ? form.minutes : form.km, approx: form.approx },
      pace: form.pace,
      must_place_ids: must,
      optional_place_ids: optional,
      interests: [...form.interests],
      force_place_ids: [...form.forced],
    });
    const kinds = result.variants.map((v) => v.kind);
    activeKind = kinds.includes("optimal") ? "optimal" : kinds[0] || null;
  } catch (error) {
    showError(error);
  } finally {
    busy = false;
  }
  if (!root || walk) return;
  renderAction();
  renderResult();
  mapView.setPoint("end", endMarker());
  if (result && result.status === "ok") mapView.drawRoutes(result.variants, activeKind);
  else mapView.clearRoutes();
  sections.result.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function rebuildAfter(change) {
  change();
  build();
}

// ---------- результат ----------

function renderResult() {
  const box = clear(sections.result);
  box.hidden = !result;
  if (!result) return;

  for (const warning of result.warnings) add(box, warningNotice(warning));

  if (result.status !== "ok") {
    add(box, h("div", { class: "notice notice-repair", role: "alert" },
      h("p", null, h("strong", null, result.status === "limit_exceeded" ? "Места не помещаются в лимит" : "Маршрут не получился")),
      h("p", null, result.message),
      h("div", { class: "row" }, result.suggestions.map(suggestionButton)),
    ));
    return;
  }

  const active = result.variants.find((v) => v.kind === activeKind) || result.variants[0];
  add(box, 
    h("h2", null, result.variants.length > 1 ? "Варианты маршрута" : "Маршрут"),
    h("div", { class: "variants", role: "group", "aria-label": "Варианты маршрута" },
      result.variants.map((variant) => h("button", {
        class: "variant-tab", type: "button", "aria-pressed": String(variant === active),
        onclick: () => {
          activeKind = variant.kind;
          renderResult();
          mapView.drawRoutes(result.variants, activeKind);
        },
      },
        h("strong", null, variant.title),
        h("span", null, fmtKm(variant.distance_km)),
        h("span", null, fmtMinutes(variant.total_minutes)),
      )),
    ),
    statsRow(active),
  );
  if (active.geometry_source === "offline") {
    add(box, h("div", { class: "notice notice-info" },
      "Картографический сервис не ответил: расстояния примерные, а линия на карте проведена по прямой."));
  }
  add(box, lineDiagram(active, { start: form.start, finish: result.finish }));
  for (const note of active.notes) add(box, h("p", { class: "section-note" }, note));
  add(box, 
    h("button", { class: "btn btn-primary btn-large", type: "button", style: "margin-top: 14px", onclick: startWalk },
      "Иду по этому маршруту"),
    h("p", { class: "section-note" },
      `Построено за ${(result.build_ms / 1000).toFixed(1).replace(".", ",")} с. `
      + `${active.stops.length} ${plural(active.stops.length, "остановка", "остановки", "остановок")}, `
      + `на осмотр ${fmtMinutes(active.visit_minutes)}.`),
  );
}

function statsRow(variant) {
  return h("div", { class: "stats" },
    h("div", { class: "stat" }, h("b", null, fmtKm(variant.distance_km)), h("span", null, "расстояние")),
    h("div", { class: "stat" }, h("b", null, fmtMinutes(variant.walk_minutes)), h("span", null, "в пути")),
    h("div", { class: "stat" }, h("b", null, fmtMinutes(variant.total_minutes)), h("span", null, "с осмотром")),
  );
}

function warningNotice(warning) {
  const place = warning.place;
  const details = [];
  if (warning.since) details.push(`отметка от ${fmtDate(warning.since)}`);
  if (warning.confirmations) {
    details.push(`${warning.confirmations} ${plural(warning.confirmations, "подтверждение", "подтверждения", "подтверждений")}`);
  }
  return h("div", { class: `notice notice-${place.status}`, role: "alert" },
    h("p", null,
      h("strong", null, `«${place.name}»: ${STATUS_TITLES[place.status].toLowerCase()}`),
      details.length ? ` (${details.join(", ")})` : ""),
    warning.text ? h("p", null, h("small", null, `«${warning.text}»`)) : null,
    h("p", null, "Место не включено в маршрут."),
    h("div", { class: "row" },
      warning.replacement
        ? h("button", {
          class: "btn btn-small btn-primary", type: "button",
          onclick: () => rebuildAfter(() => {
            setRole(place.id, null);
            setRole(warning.replacement.id, warning.role);
          }),
        }, `Заменить на «${warning.replacement.name}» (${fmtMeters(warning.replacement_km)})`)
        : h("small", null, "Похожих мест поблизости нет."),
      h("button", {
        class: "btn btn-small", type: "button",
        onclick: () => rebuildAfter(() => form.forced.add(place.id)),
      }, "Всё равно включить"),
      h("button", {
        class: "btn btn-small", type: "button",
        onclick: () => rebuildAfter(() => setRole(place.id, null)),
      }, "Убрать из выбранных"),
    ),
  );
}

function suggestionButton(suggestion) {
  if (suggestion.type === "increase_limit") {
    return h("button", {
      class: "btn btn-small btn-primary", type: "button",
      onclick: () => rebuildAfter(() => {
        if (form.mode === "time") form.minutes = suggestion.value;
        else form.km = suggestion.value;
        renderLimit();
      }),
    }, suggestion.label);
  }
  return h("button", {
    class: "btn btn-small", type: "button",
    title: suggestion.fits_after ? "" : "Одного этого места мало — придётся убрать ещё что-то",
    onclick: () => rebuildAfter(() => setRole(suggestion.place_id, null)),
  }, suggestion.label);
}

/**
 * Маршрут в виде схемы линии: точка А, остановки и перегоны между ними, точка Б.
 * options.done — множество пройденных остановок, options.onToggle — отметить остановку.
 */
function lineDiagram(variant, { start, finish, done = null, onToggle = null }) {
  const list = h("ol", { class: "line" });
  const leg = (minutes, km) => h("li", { class: "leg" }, h("span", null, `${fmtMinutes(minutes)} пешком, ${fmtMeters(km)}`));

  add(list, h("li", { class: "station" },
    h("span", { class: "marker is-end", "aria-hidden": "true" }, "А"),
    h("div", null, h("span", { class: "station-name" }, start.name || "Точка А")),
  ));

  for (const stop of variant.stops) {
    const isDone = Boolean(done && done.has(stop.place.id));
    add(list, leg(stop.leg_minutes, stop.leg_km));
    const marker = onToggle
      ? h("button", {
        class: isDone ? "marker is-done" : "marker", type: "button",
        "aria-pressed": String(isDone),
        "aria-label": `${stop.place.name}: ${isDone ? "пройдено" : "отметить как пройденное"}`,
        onclick: () => onToggle(stop.place.id),
      }, isDone ? "✓" : stop.order)
      : h("span", { class: "marker", "aria-hidden": "true" }, stop.order);
    add(list, h("li", { class: "station" },
      marker,
      h("div", null,
        h("button", { class: "station-name", type: "button", onclick: () => emit("place:open", stop.place.id) }, stop.place.name),
        h("div", { class: "station-sub" },
          `${categoryTitle(stop.place.category)}, осмотр ${fmtMinutes(stop.place.visit_minutes)}, ${REASON_TITLES[stop.reason]} `,
          stop.place.status !== "ok" ? statusBadge(stop.place.status) : null),
        onToggle
          ? h("div", { class: "station-tools" },
            h("button", { class: "btn-link", type: "button", onclick: () => emit("place:open", stop.place.id) }, "Оставить отметку о месте"))
          : null,
      ),
    ));
  }

  const type = finish ? finish.type : "loop";
  if (type === "any" && variant.stops.length) {
    // Свободный финиш: прогулка заканчивается у последнего места.
    add(list, h("li", { class: "station" },
      h("span", { class: "marker is-end", "aria-hidden": "true" }, "✓"),
      h("div", null, h("span", { class: "station-name" }, "Финиш у последнего места")),
    ));
    return list;
  }
  const point = finish && finish.point;
  add(list, leg(variant.final_leg_minutes, variant.final_leg_km));
  add(list, h("li", { class: "station" },
    h("span", { class: "marker is-end", "aria-hidden": "true" }, point ? "Б" : "А"),
    h("div", null, h("span", { class: "station-name" }, point ? point.name : "Возвращение в точку А")),
  ));
  return list;
}

// ---------- прогулка ----------

function loadWalk() {
  try {
    const saved = JSON.parse(localStorage.getItem(WALK_KEY));
    return saved && saved.id && saved.variant ? saved : null;
  } catch {
    return null;
  }
}

function saveWalk() {
  try {
    if (walk) localStorage.setItem(WALK_KEY, JSON.stringify(walk));
    else localStorage.removeItem(WALK_KEY);
  } catch { /* без хранилища прогулка живёт до перезагрузки страницы */ }
}

async function startWalk() {
  const active = result.variants.find((v) => v.kind === activeKind) || result.variants[0];
  try {
    const data = await api.post(`/api/routes/${result.request_id}/start`, { kind: active.kind });
    walk = {
      id: data.walk_id, startedAt: data.started_at, variant: active,
      start: form.start, finish: result.finish, done: [],
    };
    saveWalk();
    drawWalk(true);
    renderWalk();
    if (root) root.scrollTop = 0;
  } catch (error) {
    showError(error);
  }
}

function drawWalk(fit) {
  // Во время прогулки на карте только свой маршрут: без каталога и других вариантов.
  mapView.setPlacesVisible(false);
  mapView.setPoint("start", walk.start);
  mapView.setPoint("end", walk.finish ? walk.finish.point : walk.end || null);
  mapView.drawRoutes([walk.variant], walk.variant.kind, { fit, doneIds: new Set(walk.done) });
}

function elapsedMinutes() {
  return Math.max(1, Math.round((Date.now() - new Date(walk.startedAt).getTime()) / 60000));
}

function stopTimer() {
  if (timerId) clearInterval(timerId);
  timerId = null;
}

function finishInfo() {
  return walk.finish || (walk.end ? { type: "point", point: walk.end } : { type: "loop", point: null });
}

/** Следующая непройденная остановка (по порядку маршрута) или null, если все пройдены. */
function nextStop() {
  const done = new Set(walk.done);
  return walk.variant.stops.find((stop) => !done.has(stop.place.id)) || null;
}

/** Куда идти после последней остановки: { name, lat, lon } или null, если финиш у последнего места. */
function finishTarget() {
  const finish = finishInfo();
  if (finish.type === "any" && walk.variant.stops.length) return null;
  if (finish.point) return { name: finish.point.name || "Точка Б", lat: finish.point.lat, lon: finish.point.lon };
  return { name: "Точка А (начало прогулки)", lat: walk.start.lat, lon: walk.start.lon };
}

function distanceMeters(a, b) {
  const rad = Math.PI / 180;
  const dLat = (b.lat - a.lat) * rad;
  const dLon = (b.lon - a.lon) * rad;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dLon / 2) ** 2;
  return 2 * 6371000 * Math.asin(Math.sqrt(h));
}

function markArrived(placeId) {
  if (walk.done.includes(placeId)) return;
  walk.done = [...walk.done, placeId];
  saveWalk();
  drawWalk(false);
  const next = nextStop();
  if (next) mapView.flyTo(next.place.lat, next.place.lon, 16);
  renderWalk();
}

function reachFinish() {
  walk.atFinish = true;
  saveWalk();
  renderWalk();
}

// ---------- слежение по геолокации ----------

function startTracking(render = true) {
  if (!navigator.geolocation) {
    toast("Браузер не умеет определять местоположение. Отмечайте точки кнопкой «Я на месте».", "error");
    return;
  }
  walk.tracking = true;
  saveWalk();
  watchId = navigator.geolocation.watchPosition(onPosition, (error) => {
    stopTracking();
    walk.tracking = false;
    saveWalk();
    toast(error.code === 1
      ? "Доступ к геолокации запрещён. Разрешите его в настройках браузера или отмечайте точки кнопкой."
      : "Не удалось определить местоположение. Отмечайте точки кнопкой «Я на месте».", "error");
    renderWalk();
  }, { enableHighAccuracy: true, maximumAge: 5000, timeout: 20000 });
  if (render) renderWalk();
}

function stopTracking() {
  if (watchId !== null && navigator.geolocation) navigator.geolocation.clearWatch(watchId);
  watchId = null;
  lastPosition = null;
  mapView.setUserPosition(null);
}

function onPosition(position) {
  if (!walk) return;
  lastPosition = { lat: position.coords.latitude, lon: position.coords.longitude };
  mapView.setUserPosition(lastPosition);
  const next = nextStop();
  if (next) {
    if (distanceMeters(lastPosition, next.place) <= ARRIVE_METERS) {
      toast(`Вы на месте: ${next.place.name}`, "success");
      markArrived(next.place.id);
      return;
    }
  } else if (!walk.atFinish) {
    const target = finishTarget();
    if (target && distanceMeters(lastPosition, target) <= ARRIVE_METERS) {
      toast("Вы дошли до финиша!", "success");
      reachFinish();
      return;
    }
  }
  updateDistance();
}

let distanceEl = null;

function updateDistance() {
  if (!distanceEl) return;
  const next = nextStop();
  const target = next ? next.place : finishTarget();
  if (!lastPosition || !target) {
    distanceEl.textContent = walk.tracking ? "Определяем местоположение…" : "";
    return;
  }
  distanceEl.textContent = `До точки ${fmtMeters(distanceMeters(lastPosition, target) / 1000)}`;
}

// ---------- экран прогулки ----------

function renderWalk() {
  if (!root) return;
  stopTimer();
  clear(root);
  if (walk.tracking && watchId === null) startTracking(false);   // прогулка восстановлена после перезагрузки
  const variant = walk.variant;
  const done = new Set(walk.done);
  const timer = h("span", { class: "walk-timer", "aria-label": "Время в пути" }, fmtMinutes(elapsedMinutes()));
  timerId = setInterval(() => { timer.textContent = fmtMinutes(elapsedMinutes()); }, 20000);

  const finishBox = h("div", { class: "box", hidden: !walk.atFinish });
  const minutesInput = h("input", {
    class: "input", type: "number", min: "1", max: "1440", step: "1", value: String(elapsedMinutes()),
    style: "width: 110px",
  });
  add(finishBox, 
    h("h3", null, "Как прошла прогулка?"),
    h("label", { class: "field" },
      h("span", null, `Сколько минут она заняла (по расчёту — ${fmtMinutes(variant.total_minutes)})`),
      minutesInput),
    h("p", { class: "field-label" }, "Маршрут подошёл?"),
    h("div", { class: "row" },
      h("button", { class: "btn btn-primary", type: "button", onclick: () => finishWalk("fit", minutesInput.value) }, "Подошёл"),
      h("button", { class: "btn", type: "button", onclick: () => finishWalk("unfit", minutesInput.value) }, "Не подошёл"),
    ),
  );

  // Карточка «куда идти сейчас».
  const next = nextStop();
  const target = finishTarget();
  distanceEl = h("p", { class: "next-distance" });
  let current;
  if (walk.atFinish) {
    current = h("div", { class: "next-card is-finish" },
      h("p", { class: "next-label" }, "Прогулка пройдена"),
      h("p", { class: "next-name" }, "Оцените маршрут ниже — это поможет сделать подбор точнее."),
    );
  } else if (next) {
    const number = variant.stops.indexOf(next) + 1;
    current = h("div", { class: "next-card" },
      h("p", { class: "next-label" }, `Следующая точка — ${number} из ${variant.stops.length}`),
      h("button", { class: "next-name", type: "button", onclick: () => emit("place:open", next.place.id) }, next.place.name),
      h("p", { class: "next-sub" },
        `${fmtMinutes(next.leg_minutes)} пешком, ${fmtMeters(next.leg_km)} · осмотр ${fmtMinutes(next.place.visit_minutes)}`),
      distanceEl,
      h("div", { class: "row" },
        h("button", { class: "btn btn-primary", type: "button", onclick: () => markArrived(next.place.id) }, "Я на месте"),
        h("button", { class: "btn", type: "button", onclick: () => { mapView.flyTo(next.place.lat, next.place.lon, 17); } }, "Показать на карте"),
        h("button", { class: "btn-link", type: "button", onclick: () => markArrived(next.place.id) }, "Пропустить"),
      ),
    );
  } else if (target) {
    current = h("div", { class: "next-card" },
      h("p", { class: "next-label" }, "Все места пройдены — идём к финишу"),
      h("p", { class: "next-name" }, target.name),
      variant.final_leg_km
        ? h("p", { class: "next-sub" }, `${fmtMinutes(variant.final_leg_minutes)} пешком, ${fmtMeters(variant.final_leg_km)}`)
        : null,
      distanceEl,
      h("div", { class: "row" },
        h("button", { class: "btn btn-primary", type: "button", onclick: reachFinish }, "Я дошёл до финиша"),
        h("button", { class: "btn", type: "button", onclick: () => mapView.flyTo(target.lat, target.lon, 17) }, "Показать на карте"),
      ),
    );
  } else {
    // Финиш «без разницы»: прогулка заканчивается у последнего места.
    walk.atFinish = true;
    saveWalk();
    finishBox.hidden = false;
    current = h("div", { class: "next-card is-finish" },
      h("p", { class: "next-label" }, "Все места пройдены — прогулка закончена"),
      h("p", { class: "next-name" }, "Оцените маршрут ниже."),
    );
  }

  const tracking = h("label", { class: "check section-note" },
    h("input", {
      type: "checkbox", checked: Boolean(walk.tracking),
      onchange: (event) => {
        if (event.target.checked) startTracking();
        else {
          walk.tracking = false;
          saveWalk();
          stopTracking();
          renderWalk();
        }
      },
    }),
    `Следить по геолокации: точка засчитается сама, когда вы подойдёте ближе ${ARRIVE_METERS} м`,
  );

  add(root, 
    h("section", { class: "section" },
      h("div", { class: "walk-head" },
        h("h2", null, `Прогулка: ${variant.title.toLowerCase()} маршрут`),
        timer),
      statsRow(variant),
      current,
      walk.atFinish ? null : tracking,
      finishBox,
    ),
    h("section", { class: "section" },
      h("h2", null, `Маршрут · пройдено ${done.size} из ${variant.stops.length}`),
      h("p", { class: "section-note" }, "Номер остановки можно нажать, чтобы отметить её вручную или снять отметку."),
      lineDiagram(variant, {
        start: walk.start, finish: finishInfo(), done,
        onToggle: (placeId) => {
          walk.done = done.has(placeId) ? walk.done.filter((id) => id !== placeId) : [...walk.done, placeId];
          if (done.has(placeId)) walk.atFinish = false;
          saveWalk();
          drawWalk(false);
          renderWalk();
        },
      }),
    ),
    h("section", { class: "section" },
      walk.atFinish
        ? null
        : h("button", {
          class: "btn", type: "button",
          onclick: (event) => {
            minutesInput.value = String(elapsedMinutes());
            finishBox.hidden = false;
            event.currentTarget.hidden = true;
            finishBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
          },
        }, "Закончить раньше"),
      h("p", { class: "section-note" },
        h("button", { class: "btn-link", type: "button", onclick: cancelWalk }, "Отменить прогулку без оценки")),
    ),
  );
  updateDistance();
}

async function finishWalk(rating, minutesText) {
  const minutes = Math.round(Number(minutesText));
  try {
    await api.post(`/api/walks/${walk.id}/finish`, {
      rating,
      actual_minutes: Number.isFinite(minutes) && minutes >= 1 ? minutes : null,
    });
    toast("Спасибо! Оценка поможет улучшить маршруты.", "success");
  } catch (error) {
    // Прогулка уже завершена или не найдена — в любом случае закрываем её на этой странице.
    if (error.status !== 404 && error.status !== 409) {
      showError(error);
      return;
    }
  }
  closeWalk();
}

function cancelWalk() {
  closeWalk();
  toast("Прогулка отменена.");
}

function closeWalk() {
  stopTracking();
  walk = null;
  result = null;
  activeKind = null;
  saveWalk();
  stopTimer();
  mapView.clearRoutes();
  mapView.setPlacesVisible(true);
  if (root) renderForm();
}
