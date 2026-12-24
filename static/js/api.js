/* Loaded on every page: the fetch wrapper, toasts, formatting helpers and the
   parts of the layout that are always present (menu, theme, new group). */

// ---------- Fetch wrapper ----------
const api = {
  async request(method, path, body) {
    const options = { method, headers: { Accept: "application/json" } };
    if (body instanceof FormData) {
      options.body = body; // the browser sets the multipart header itself
    } else if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }

    let response;
    try {
      response = await fetch(path, options);
    } catch {
      throw new Error("Cannot reach the server. Check that the app is still running.");
    }
    const data = await response.json().catch(() => null);
    if (response.ok && data) return data;

    if (response.status === 401 && location.pathname !== "/login") {
      toastAfterLoad("Your session ended. Sign in again.", "error");
      location.href = "/login";
    }
    throw new Error(data?.error || `The server answered with an error (${response.status}).`);
  },
  get: (path) => api.request("GET", path),
  post: (path, body) => api.request("POST", path, body),
  delete: (path) => api.request("DELETE", path),
};

// ---------- Toasts ----------
function toast(message, type = "success") {
  const box = document.getElementById("toasts");
  const item = document.createElement("div");
  item.className = `toast ${type}`;
  item.innerHTML = `<svg class="icon"><use href="#${type === "success" ? "i-check" : type === "error" ? "i-close" : "i-receipt"}"/></svg><span></span>`;
  item.lastElementChild.textContent = message;

  // Reopening the popover lifts the toasts above any open modal.
  if (box.showPopover) {
    if (box.matches(":popover-open")) box.hidePopover();
    box.showPopover();
  }
  box.append(item);
  setTimeout(() => {
    item.remove();
    if (!box.children.length && box.hidePopover && box.matches(":popover-open")) box.hidePopover();
  }, type === "success" ? 4000 : 7000);
}

/* Show a toast on the next page, for actions that end in a redirect. */
function toastAfterLoad(message, type = "success") {
  sessionStorage.setItem("toast", JSON.stringify({ message, type }));
}
const waitingToast = sessionStorage.getItem("toast");
if (waitingToast) {
  sessionStorage.removeItem("toast");
  const { message, type } = JSON.parse(waitingToast);
  toast(message, type);
}

// ---------- Helpers ----------
/* Escape text before placing it in innerHTML, so names and titles cannot inject code. */
function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => `&#${ch.charCodeAt(0)};`);
}

function money(value) {
  const amount = Math.abs(Number(value)) < 0.005 ? 0 : Number(value);
  const digits = Number.isInteger(Math.round(amount * 100) / 100) ? 0 : 2;
  const text = Math.abs(amount).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return `${amount < 0 ? "\u2212" : ""}Rs\u00a0${text}`;
}

/* "2026-12-05" or "2026-12-05 18:00:00" as a local date. */
function parseDate(text) {
  const [year, month, day] = text.slice(0, 10).split("-").map(Number);
  return new Date(year, month - 1, day);
}
function formatDate(text) {
  return parseDate(text).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

function initials(name) {
  const words = name.trim().split(/\s+/);
  return ((words[0]?.[0] || "") + (words.length > 1 ? words.at(-1)[0] : "")).toUpperCase();
}
const avatar = (name) => `<span class="avatar" title="${esc(name)}" aria-hidden="true">${esc(initials(name))}</span>`;
const swatch = (category) => `<i class="swatch" style="--c: var(--cat-${esc(category.toLowerCase())})"></i>`;
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

/* Disable a button while its request runs, and show any error as a toast. */
async function withBusy(button, task) {
  if (button.disabled) return;
  button.disabled = true;
  try {
    await task();
  } catch (error) {
    toast(error.message, "error");
  } finally {
    button.disabled = false;
  }
}

/* Validate a form with the browser's own rules, but report through a toast. */
function checkForm(form) {
  let firstInvalid = null;
  for (const input of form.elements) {
    if (!input.willValidate) continue;
    if (input.type !== "password" && typeof input.value === "string" && input.required && !input.value.trim()) input.value = "";
    const valid = input.checkValidity();
    input.toggleAttribute("aria-invalid", false);
    if (!valid) {
      input.setAttribute("aria-invalid", "true");
      firstInvalid ??= input;
    }
  }
  if (!firstInvalid) return true;
  const label = firstInvalid.closest(".field")?.querySelector("span")?.textContent.trim();
  toast(label ? `${label}: ${firstInvalid.validationMessage}` : firstInvalid.validationMessage, "error");
  firstInvalid.focus();
  return false;
}
document.addEventListener("input", (event) => event.target.removeAttribute?.("aria-invalid"));

// ---------- Modals ----------
document.addEventListener("click", (event) => {
  if (event.target.closest("[data-close-modal]")) event.target.closest("dialog").close();
});

/* Ask before a destructive action. Resolves to true only if confirmed. */
function confirmAction(title, text, action) {
  const modal = document.getElementById("confirm-modal");
  document.getElementById("confirm-title").textContent = title;
  document.getElementById("confirm-text").textContent = text;
  document.getElementById("confirm-action").textContent = action;
  modal.returnValue = "";
  modal.showModal();
  return new Promise((resolve) => {
    modal.addEventListener("close", () => resolve(modal.returnValue === "confirm"), { once: true });
  });
}

// ---------- Theme ----------
function updateThemeLabel() {
  const dark = document.documentElement.dataset.theme === "dark";
  document.querySelectorAll("[data-theme-label]").forEach((el) => { el.textContent = dark ? "Light mode" : "Dark mode"; });
}
document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
  button.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("theme", next);
    updateThemeLabel();
    document.dispatchEvent(new Event("themechange")); // charts redraw in the new colours
  });
});
updateThemeLabel();

// ---------- Menu on small screens ----------
const sidebar = document.getElementById("sidebar");
const menuToggle = document.getElementById("menu-toggle");
const scrim = document.getElementById("scrim");

function setMenu(open) {
  sidebar.classList.toggle("open", open);
  scrim.hidden = !open;
  menuToggle.setAttribute("aria-expanded", open);
  if (open) sidebar.querySelector(".nav-link")?.focus();
}
menuToggle?.addEventListener("click", () => setMenu(true));
scrim?.addEventListener("click", () => setMenu(false));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && sidebar?.classList.contains("open")) {
    setMenu(false);
    menuToggle.focus();
  }
});

// ---------- Signed-in layout ----------
async function loadSidebarGroups() {
  const box = document.getElementById("sidebar-groups");
  if (!box) return;
  try {
    const { groups } = await api.get("/api/groups");
    box.innerHTML = groups.map((group) => {
      const state = group.your_balance > 0 ? "up" : group.your_balance < 0 ? "down" : "";
      const path = `/groups/${group.id}`;
      return `<a class="nav-link" href="${path}" ${location.pathname === path ? 'aria-current="page"' : ""}>
        <i class="dot ${state}"></i><span class="name">${esc(group.name)}</span></a>`;
    }).join("");
  } catch (error) {
    toast(error.message, "error");
  }
}

/* Number of open payment reminders, shown beside Dashboard on every page. */
function showReminderCount(count) {
  const badge = document.getElementById("reminder-badge");
  badge.hidden = !count;
  badge.textContent = count;
  badge.setAttribute("aria-label", plural(count, "payment reminder"));
}
async function loadReminders() {
  const { reminders } = await api.get("/api/reminders");
  showReminderCount(reminders.length);
  return reminders;
}

if (window.CURRENT_USER_ID) {
  loadSidebarGroups();
  if (location.pathname !== "/dashboard") loadReminders().catch(() => {}); // the dashboard loads them itself

  document.getElementById("logout").addEventListener("click", (event) => withBusy(event.currentTarget, async () => {
    await api.post("/api/auth/logout");
    toastAfterLoad("Signed out");
    location.href = "/login";
  }));

  const groupModal = document.getElementById("group-modal");
  const groupForm = document.getElementById("group-form");
  document.addEventListener("click", (event) => {
    if (!event.target.closest("[data-open-group-modal]")) return;
    setMenu(false);
    groupForm.reset();
    groupModal.showModal();
    groupForm.elements.name.focus();
  });
  groupForm.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!checkForm(groupForm)) return;
    withBusy(groupForm.querySelector("[type=submit]"), async () => {
      const { group } = await api.post("/api/groups", Object.fromEntries(new FormData(groupForm)));
      toastAfterLoad(`${group.name} created. Add members to start splitting.`);
      location.href = `/groups/${group.id}`;
    });
  });
}
