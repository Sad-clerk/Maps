// Карта (Leaflet + OpenStreetMap): места каталога, точки А и Б, линии маршрутов.

import { emit, on, store } from "./store.js";
import { STATUS_TITLES } from "./ui.js";

const CATEGORY_COLORS = {
  park: "#3a8f4d",
  architecture: "#a2572a",
  embankment: "#2478b5",
  museum: "#7650b3",
  food: "#cf8a1a",
};
const STATUS_RING = { ok: "#ffffff", repair: "#b96a0b", closed: "#b0362b" };
const ROUTE_COLOR = "#1b4fd8";

let map;
let placeLayer;
let routeLayer;
let pointLayer;
let picking = null;       // "start" | "end" | null — ждём щелчка по карте
const pointMarkers = {};

export function initMap() {
  const { center, bounds } = store.meta.city;
  map = L.map("map", { zoomControl: true }).setView(center, 13);
  map.setMaxBounds([[bounds.south - 0.1, bounds.west - 0.2], [bounds.north + 0.1, bounds.east + 0.2]]);
  map.setMinZoom(10);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '© участники <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
  }).addTo(map);

  placeLayer = L.layerGroup().addTo(map);
  routeLayer = L.layerGroup().addTo(map);
  pointLayer = L.layerGroup().addTo(map);

  map.on("click", (event) => {
    const point = { lat: event.latlng.lat, lon: event.latlng.lng };
    if (picking) {
      const which = picking;
      stopPicking();
      emit("point:picked", { which, ...point });
    } else {
      emit("map:click", point);
    }
  });

  on("places", drawPlaces);
  on("selection", drawPlaces);
  drawPlaces();
}

/** Подпись для карты. Leaflet вставляет строки как HTML, поэтому отдаём ему готовый текстовый элемент. */
function label(text) {
  const el = document.createElement("span");
  el.textContent = text;
  return el;
}

/**
 * Показывать ли на карте места каталога. Во время прогулки они скрыты,
 * чтобы на карте был только свой маршрут.
 */
export function setPlacesVisible(visible) {
  if (!map) return;
  if (visible && !map.hasLayer(placeLayer)) placeLayer.addTo(map);
  if (!visible && map.hasLayer(placeLayer)) map.removeLayer(placeLayer);
}

export function refreshMapSize() {
  if (map) setTimeout(() => map.invalidateSize(), 0);
}

// ---------- места каталога ----------

function drawPlaces() {
  placeLayer.clearLayers();
  for (const place of store.places) {
    const selected = store.selection.has(place.id);
    const marker = L.circleMarker([place.lat, place.lon], {
      radius: selected ? 8 : 5.5,
      weight: place.status === "ok" ? (selected ? 3 : 1.5) : 3,
      color: place.status === "ok" ? (selected ? "#1c2630" : "#ffffff") : STATUS_RING[place.status],
      fillColor: CATEGORY_COLORS[place.category] || "#5d6974",
      fillOpacity: 1,
    });
    const status = place.status === "ok" ? "" : ` — ${STATUS_TITLES[place.status].toLowerCase()}`;
    marker.bindTooltip(label(place.name + status), { direction: "top", offset: [0, -6] });
    marker.on("click", (event) => {
      if (picking) return;             // при выборе точки щелчок по месту — это выбор точки
      L.DomEvent.stopPropagation(event);
      emit("place:open", place.id);
    });
    placeLayer.addLayer(marker);
  }
}

export function flyTo(lat, lon, zoom = 16) {
  if (map.getSize().x === 0) return;   // карта скрыта (открыт раздел без карты)
  map.flyTo([lat, lon], Math.max(map.getZoom(), zoom), { duration: 0.6 });
}

// ---------- точки А и Б ----------

function pin(className, text) {
  return L.divIcon({ className: "", html: `<div class="pin ${className}">${text}</div>`, iconSize: [28, 28], iconAnchor: [14, 14] });
}

export function setPoint(which, point) {
  if (pointMarkers[which]) {
    pointLayer.removeLayer(pointMarkers[which]);
    delete pointMarkers[which];
  }
  if (!point) return;
  const marker = L.marker([point.lat, point.lon], {
    icon: pin("pin-end", which === "start" ? "А" : "Б"),
    draggable: true,
    zIndexOffset: 1000,
    title: which === "start" ? "Точка А — можно перетащить" : "Точка Б — можно перетащить",
  });
  marker.on("dragend", () => {
    const position = marker.getLatLng();
    emit("point:picked", { which, lat: position.lat, lon: position.lng });
  });
  pointMarkers[which] = marker.addTo(pointLayer);
}

export function startPicking(which) {
  picking = which;
  document.getElementById("workspace").classList.add("map-picking");
  showHint(which === "start" ? "Щёлкните по карте, чтобы поставить точку А" : "Щёлкните по карте, чтобы поставить точку Б");
}

export function stopPicking() {
  picking = null;
  document.getElementById("workspace").classList.remove("map-picking");
  showHint("");
}

export function showHint(text) {
  const hint = document.getElementById("map-hint");
  hint.textContent = text;
  hint.hidden = !text;
}

// ---------- маршруты ----------

/**
 * Рисует варианты: выбранный — яркой линией с номерами остановок, остальные — серым.
 * doneIds — остановки, уже пройденные на прогулке.
 */
export function drawRoutes(variants, activeKind, { fit = true, doneIds = new Set() } = {}) {
  routeLayer.clearLayers();
  if (!variants || !variants.length) return;
  const active = variants.find((v) => v.kind === activeKind) || variants[0];

  for (const variant of variants) {
    if (variant === active || variant.geometry.length < 2) continue;
    L.polyline(variant.geometry, { color: "#6b7680", weight: 3, opacity: 0.55, dashArray: "2 7", interactive: false })
      .addTo(routeLayer);
  }
  if (active.geometry.length >= 2) {
    const dash = active.geometry_source === "offline" ? "10 8" : null;   // примерная линия — пунктиром
    L.polyline(active.geometry, { color: "#ffffff", weight: 9, opacity: 0.9, interactive: false }).addTo(routeLayer);
    L.polyline(active.geometry, { color: ROUTE_COLOR, weight: 5, opacity: 0.95, dashArray: dash, interactive: false })
      .addTo(routeLayer);
  }
  for (const stop of active.stops) {
    const done = doneIds.has(stop.place.id);
    const marker = L.marker([stop.place.lat, stop.place.lon], {
      icon: pin(done ? "pin-stop is-done" : "pin-stop", stop.order),
      zIndexOffset: 500,
    });
    marker.bindTooltip(label(stop.place.name), { direction: "top", offset: [0, -12] });
    marker.on("click", () => emit("place:open", stop.place.id));
    marker.addTo(routeLayer);
  }
  if (fit && active.geometry.length >= 2) {
    map.fitBounds(L.latLngBounds(active.geometry), { padding: [40, 40], maxZoom: 16 });
  }
}

export function clearRoutes() {
  routeLayer.clearLayers();
}

// ---------- местоположение пользователя во время прогулки ----------

let userMarker = null;

/** Показывает (или убирает, если point = null) положение пользователя на карте. */
export function setUserPosition(point) {
  if (userMarker) {
    userMarker.remove();
    userMarker = null;
  }
  if (!point) return;
  userMarker = L.circleMarker([point.lat, point.lon], {
    radius: 8, color: "#ffffff", weight: 3, fillColor: "#1b4fd8", fillOpacity: 1, interactive: false,
  }).addTo(map);
}
