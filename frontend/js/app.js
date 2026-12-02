// Точка входа клиентской части: загрузка справочников, навигация между разделами.

import { api } from "./api.js";
import * as adminView from "./admin.js";
import { initAuth } from "./auth.js";
import { initMap, refreshMapSize } from "./map.js";
import * as moderationView from "./moderation.js";
import * as placesView from "./places.js";
import * as plannerView from "./planner.js";
import { isAdmin, isModerator, loadPlaces, on, store } from "./store.js";
import { add, clear, h, showError } from "./ui.js";

const ROUTES = {
  route: { title: "Маршрут", view: plannerView, withMap: true, allowed: () => true },
  places: { title: "Места", view: placesView, withMap: true, allowed: () => true },
  moderation: { title: "Модерация", view: moderationView, withMap: false, allowed: isModerator },
  admin: { title: "Управление", view: adminView, withMap: false, allowed: isAdmin },
};

let current = null;
let queueCount = 0;

function routeName() {
  const name = location.hash.replace(/^#\/?/, "");
  return ROUTES[name] && ROUTES[name].allowed() ? name : "route";
}

function renderNav() {
  const nav = clear(document.getElementById("nav"));
  for (const [name, route] of Object.entries(ROUTES)) {
    if (!route.allowed()) continue;
    add(nav, h("a", { href: `#/${name}`, "aria-current": name === current ? "page" : null },
      route.title,
      name === "moderation" && queueCount ? h("span", { class: "count", title: "Отметки на проверке и с жалобами" }, queueCount) : null,
    ));
  }
}

function navigate() {
  const name = routeName();
  const route = ROUTES[name];
  if (current && ROUTES[current].view.unmount) ROUTES[current].view.unmount();
  current = name;

  const workspace = document.getElementById("workspace");
  const page = document.getElementById("page");
  workspace.hidden = !route.withMap;
  page.hidden = route.withMap;
  if (route.withMap) {
    route.view.mount(document.getElementById("panel"));
    refreshMapSize();
  } else {
    route.view.mount(page);
  }
  renderNav();
}

async function refreshQueueCount() {
  if (!isModerator()) {
    queueCount = 0;
    return;
  }
  try {
    const [pending, queue] = await Promise.all([
      api.get("/api/moderation/pending"), api.get("/api/moderation/queue"),
    ]);
    queueCount = pending.length + queue.length;
  } catch {
    queueCount = 0;
  }
}

async function start() {
  try {
    store.meta = await api.get("/api/meta");
    await Promise.all([initAuth(), loadPlaces()]);
  } catch (error) {
    document.getElementById("panel").append(
      h("p", { class: "form-error", style: "margin-top: 16px" }, `Не удалось загрузить данные: ${error.message}`));
    return;
  }
  initMap();
  plannerView.initPlanner();
  placesView.initPlaces();

  on("auth", async () => {
    await refreshQueueCount();
    loadPlaces().catch(showError);
    navigate();   // раздел мог стать недоступным после выхода — вернёмся к маршруту
  });
  on("moderation:count", (count) => {
    queueCount = count;
    renderNav();
  });

  window.addEventListener("hashchange", navigate);
  await refreshQueueCount();
  navigate();
}

start();
