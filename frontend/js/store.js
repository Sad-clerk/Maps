// Общее состояние приложения и шина событий между модулями.

import { api } from "./api.js";

export const store = {
  user: null,            // { id, username, role, is_blocked } или null для гостя
  meta: null,            // справочники: категории, статусы, темпы, границы города
  places: [],            // каталог мест
  placesById: new Map(),
  selection: new Map(),  // выбранные места: id -> "must" | "optional"
};

const bus = new EventTarget();

export function on(name, handler) {
  bus.addEventListener(name, (event) => handler(event.detail));
}

export function emit(name, detail) {
  bus.dispatchEvent(new CustomEvent(name, { detail }));
}

export function isModerator() {
  return Boolean(store.user) && (store.user.role === "moderator" || store.user.role === "admin");
}

export function isAdmin() {
  return Boolean(store.user) && store.user.role === "admin";
}

export function categoryTitle(id) {
  const found = store.meta && store.meta.categories.find((c) => c.id === id);
  return found ? found.title : id;
}

export async function loadPlaces() {
  store.places = await api.get("/api/places");
  store.placesById = new Map(store.places.map((p) => [p.id, p]));
  // Места, которых больше нет в каталоге, убираем из выбранных.
  for (const id of [...store.selection.keys()]) {
    if (!store.placesById.has(id)) store.selection.delete(id);
  }
  emit("places");
}

/** role: "must" | "optional" | null (снять выбор). Повторный выбор той же роли снимает её. */
export function toggleRole(placeId, role) {
  if (!role || store.selection.get(placeId) === role) store.selection.delete(placeId);
  else store.selection.set(placeId, role);
  emit("selection");
}

export function setRole(placeId, role) {
  if (role) store.selection.set(placeId, role);
  else store.selection.delete(placeId);
  emit("selection");
}
