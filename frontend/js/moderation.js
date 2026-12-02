// Раздел «Модерация»: жалобы, отметки, блокировка авторов.

import { api } from "./api.js";
import { emit, loadPlaces, store } from "./store.js";
import {
  add, clear, confirmDialog, fmtDateTime, h,
  plural, showError, statusBadge, toast, withBusy,
} from "./ui.js";

const STATE_BADGES = {
  pending: ["badge badge-repair", "На проверке"],
  published: ["badge badge-ok", "Опубликована"],
  rejected: ["badge badge-neutral", "Отклонена автоматически"],
  removed: ["badge badge-closed", "Снята"],
};

let root = null;

export async function mount(page) {
  root = page;
  add(clear(root), h("div", { class: "page-inner" }, h("p", { class: "empty" }, "Загружаем…")));
  await render();
}

export function unmount() {
  root = null;
}

async function render() {
  let pending;
  let queue;
  let marks;
  let users;
  try {
    [pending, queue, marks, users] = await Promise.all([
      api.get("/api/moderation/pending"),
      api.get("/api/moderation/queue"),
      api.get("/api/moderation/marks?limit=50"),
      api.get("/api/moderation/users"),
    ]);
  } catch (error) {
    if (root) add(clear(root), h("div", { class: "page-inner" }, h("p", { class: "form-error" }, error.message)));
    return;
  }
  if (!root) return;
  emit("moderation:count", pending.length + queue.length);

  add(clear(root), h("div", { class: "page-inner" },
    h("h1", null, "Модерация"),
    h("p", { class: "page-lead" },
      "Отметки, которые меняют статус места («ремонт», «закрыто» или снова «всё в порядке»), "
      + "ждут вашей проверки: до одобрения они не влияют на маршруты. Отметки, подтверждающие текущий статус, "
      + "публикуются сразу; если на них пожалуются — они появятся в разделе «Жалобы»."),
    h("div", { class: "page-block" },
      h("h2", null, pending.length
        ? `На проверке: ${pending.length} ${plural(pending.length, "отметка", "отметки", "отметок")}`
        : "На проверке"),
      pending.length
        ? pending.map(pendingCard)
        : h("p", { class: "empty" }, "Новых отметок нет."),
    ),
    h("div", { class: "page-block" },
      h("h2", null, queue.length
        ? `Жалобы: ${queue.length} ${plural(queue.length, "отметка", "отметки", "отметок")} на проверке`
        : "Жалобы"),
      queue.length
        ? queue.map(queueCard)
        : h("p", { class: "empty" }, "Жалоб нет — проверять нечего."),
    ),
    h("div", { class: "page-block" },
      h("h2", null, "Последние отметки"),
      marks.length ? marksTable(marks) : h("p", { class: "empty" }, "Пользователи ещё не оставляли отметок."),
    ),
    h("div", { class: "page-block" },
      h("h2", null, "Авторы отметок"),
      users.length ? usersTable(users) : h("p", { class: "empty" }, "Авторов пока нет."),
    ),
  ));
}

async function review(markId, action, reason, blockAuthor) {
  await api.post(`/api/moderation/marks/${markId}/review`, { action, reason, block_author: blockAuthor });
  toast(action === "approve" ? "Отметка одобрена, статус места обновлён." : "Отметка отклонена, автор увидит причину.",
    "success");
  await Promise.all([render(), loadPlaces().catch(showError)]);
}

function pendingCard(item) {
  const canBlock = item.author.role === "user" && !item.author.is_blocked;
  const reason = h("input", {
    class: "input", type: "text", maxlength: "300",
    placeholder: "Причина отклонения (необязательно) — её увидит автор",
  });
  return h("div", { class: "card" },
    h("div", { class: "meta-line" },
      h("button", { class: "btn-link", type: "button", onclick: () => emit("place:open", item.place.id) }, item.place.name),
      h("span", null, "сейчас "), statusBadge(item.place.status),
      h("span", null, "→ предлагают "), statusBadge(item.status),
      h("span", null, fmtDateTime(item.created_at)),
    ),
    h("p", { class: "quote" }, item.text),
    item.photo_url
      ? h("a", { href: item.photo_url, target: "_blank", rel: "noopener" },
        h("img", { class: "mark-photo", src: item.photo_url, alt: "Фото к отметке" }))
      : null,
    h("p", null, "Автор — ", authorLine(item.author)),
    reason,
    h("div", { class: "row" },
      h("button", {
        class: "btn btn-primary", type: "button",
        onclick: (event) => withBusy(event.currentTarget, () => review(item.id, "approve", "", false)),
      }, "Одобрить"),
      h("button", {
        class: "btn btn-danger", type: "button",
        onclick: (event) => withBusy(event.currentTarget, () => review(item.id, "reject", reason.value, false)),
      }, "Отклонить"),
      canBlock
        ? h("button", {
          class: "btn btn-danger", type: "button",
          onclick: async (event) => {
            const button = event.currentTarget;
            const yes = await confirmDialog(
              "Заблокировать автора?",
              `${item.author.username} больше не сможет оставлять отметки, подтверждения и жалобы.`,
              "Отклонить и заблокировать", true);
            if (yes) withBusy(button, () => review(item.id, "reject", reason.value, true));
          },
        }, "Отклонить и заблокировать")
        : null,
    ),
  );
}

async function resolve(markId, action, blockAuthor) {
  await api.post(`/api/moderation/marks/${markId}/resolve`, { action, block_author: blockAuthor });
  toast(action === "remove" ? "Отметка снята, статус места пересчитан." : "Отметка оставлена, жалобы закрыты.", "success");
  await Promise.all([render(), loadPlaces().catch(showError)]);
}

function authorLine(author) {
  return h("span", null,
    h("strong", null, author.username),
    `: опубликовано ${author.published_marks}, снято модератором ${author.removed_marks}`,
    author.is_blocked ? [" ", h("span", { class: "badge badge-closed" }, "заблокирован")] : null,
  );
}

function queueCard(item) {
  const canBlock = item.author.role === "user" && !item.author.is_blocked;
  return h("div", { class: "card" },
    h("div", { class: "meta-line" },
      h("button", { class: "btn-link", type: "button", onclick: () => emit("place:open", item.place.id) }, item.place.name),
      statusBadge(item.status),
      h("span", null, fmtDateTime(item.created_at)),
      item.confirmations
        ? h("span", null, `${item.confirmations} ${plural(item.confirmations, "подтверждение", "подтверждения", "подтверждений")}`)
        : null,
    ),
    h("p", { class: "quote" }, item.text),
    item.photo_url
      ? h("a", { href: item.photo_url, target: "_blank", rel: "noopener" },
        h("img", { class: "mark-photo", src: item.photo_url, alt: "Фото к отметке" }))
      : null,
    h("p", null, "Автор — ", authorLine(item.author)),
    h("div", null,
      h("h3", null, "Жалобы"),
      h("ul", { class: "complaints" },
        item.complaints.map((c) => h("li", null, `${c.user}: ${c.reason} `, h("small", null, fmtDateTime(c.created_at))))),
    ),
    h("div", { class: "row" },
      h("button", {
        class: "btn btn-danger", type: "button",
        onclick: (event) => withBusy(event.currentTarget, () => resolve(item.id, "remove", false)),
      }, "Снять отметку"),
      canBlock
        ? h("button", {
          class: "btn btn-danger", type: "button",
          onclick: async (event) => {
            const button = event.currentTarget;
            const yes = await confirmDialog(
              "Заблокировать автора?",
              `${item.author.username} больше не сможет оставлять отметки, подтверждения и жалобы.`,
              "Снять отметку и заблокировать", true);
            if (yes) withBusy(button, () => resolve(item.id, "remove", true));
          },
        }, "Снять и заблокировать автора")
        : null,
      h("button", {
        class: "btn", type: "button",
        onclick: (event) => withBusy(event.currentTarget, () => resolve(item.id, "keep", false)),
      }, "Оставить отметку"),
    ),
  );
}

function marksTable(marks) {
  return h("div", { class: "table-wrap" },
    h("table", null,
      h("thead", null, h("tr", null,
        h("th", null, "Место"), h("th", null, "Статус"), h("th", null, "Текст"),
        h("th", null, "Автор"), h("th", null, "Когда"), h("th", null, "Состояние"), h("th", null, ""))),
      h("tbody", null, marks.map((mark) => {
        const [badgeClass, badgeText] = STATE_BADGES[mark.state];
        return h("tr", null,
          h("td", null, h("button", { class: "btn-link", type: "button", onclick: () => emit("place:open", mark.place.id) }, mark.place.name)),
          h("td", null, statusBadge(mark.status)),
          h("td", null, mark.text, mark.reject_reason ? h("div", { class: "section-note" }, mark.reject_reason) : null),
          h("td", null, mark.author.username),
          h("td", null, fmtDateTime(mark.created_at)),
          h("td", null, h("span", { class: badgeClass }, badgeText)),
          h("td", { class: "actions" },
            mark.state === "published"
              ? h("button", {
                class: "btn btn-small btn-danger", type: "button",
                onclick: (event) => withBusy(event.currentTarget, () => resolve(mark.id, "remove", false)),
              }, "Снять")
              : null),
        );
      })),
    ),
  );
}

function usersTable(users) {
  return h("div", { class: "table-wrap" },
    h("table", null,
      h("thead", null, h("tr", null,
        h("th", null, "Автор"), h("th", { class: "num" }, "Опубликовано"),
        h("th", { class: "num" }, "Снято модератором"), h("th", null, "Состояние"), h("th", null, ""))),
      h("tbody", null, users.map((user) => h("tr", null,
        h("td", null, user.username),
        h("td", { class: "num" }, user.published_marks),
        h("td", { class: "num" }, user.removed_marks),
        h("td", null, user.is_blocked
          ? h("span", { class: "badge badge-closed" }, "Заблокирован")
          : h("span", { class: "badge badge-ok" }, "Активен")),
        h("td", { class: "actions" },
          user.role === "user" && user.id !== store.user.id
            ? h("button", {
              class: user.is_blocked ? "btn btn-small" : "btn btn-small btn-danger", type: "button",
              onclick: (event) => withBusy(event.currentTarget, async () => {
                await api.post(`/api/moderation/users/${user.id}/block`, { blocked: !user.is_blocked });
                toast(user.is_blocked ? "Автор разблокирован." : "Автор заблокирован.", "success");
                await render();
              }),
            }, user.is_blocked ? "Разблокировать" : "Заблокировать")
            : null),
      ))),
    ),
  );
}
