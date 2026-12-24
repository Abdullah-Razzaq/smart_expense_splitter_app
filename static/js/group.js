/* Group page: ledger, balances, settle up, and the add expense modal. */

const byId = (id) => document.getElementById(id);
const page = byId("group-page");
const groupId = Number(page.dataset.groupId);
let state = null; // the latest answer from GET /api/groups/<id>

const personName = (id, name, you = "You") => (id === CURRENT_USER_ID ? you : name);

// ---------- Loading and rendering ----------
async function loadGroup() {
  state = await api.get(`/api/groups/${groupId}`);
  renderMeta();
  renderPlan();
  renderBalances();
  renderSettlements();
  renderExpenses();
  page.removeAttribute("aria-busy");
}

/* Refresh after a change: this page and the balance dots in the sidebar. */
const refresh = () => Promise.all([loadGroup(), loadSidebarGroups(), loadReminders()]);

function renderMeta() {
  const parts = [state.group.description, `${plural(state.members.length, "member")}, created by ${personName(state.group.created_by, state.group.created_by_name, "you")}`];
  byId("group-meta").textContent = parts.filter(Boolean).join(". ");
  byId("ledger-note").textContent = state.expenses.length
    ? `${money(state.total_spent)} spent across ${plural(state.expenses.length, "expense")}` : "";
}

function renderPlan() {
  const plan = state.settlement_plan;
  byId("plan-note").textContent = plan.length
    ? `${plural(plan.length, "payment")} will clear every debt in this group.` : "Nobody owes anything right now.";
  byId("plan").innerHTML = plan.length ? plan.map((payment, i) => {
    const mine = payment.from_id === CURRENT_USER_ID || payment.to_id === CURRENT_USER_ID;
    const from = personName(payment.from_id, payment.from_name);
    const to = personName(payment.to_id, payment.to_name, "you");
    const owedToMe = payment.to_id === CURRENT_USER_ID;
    const reminded = !payment.reminded_at ? "" : owedToMe
      ? `You sent a reminder on ${formatDate(payment.reminded_at)}`
      : `${payment.to_name} reminded you on ${formatDate(payment.reminded_at)}`;
    return `
      <li class="${mine ? "mine" : ""}">
        <div class="transfer">${avatar(payment.from_name)}<span class="transfer-line"></span>${avatar(payment.to_name)}
          <p>${esc(from)} ${from === "You" ? "pay" : "pays"} ${esc(to)}<strong>${money(payment.amount)}</strong></p></div>
        ${reminded ? `<p class="muted">${esc(reminded)}</p>` : ""}
        <div class="plan-foot">
          ${payment.can_remind ? `<button class="btn" type="button" data-remind="${i}"><svg class="icon"><use href="#i-bell"/></svg>Remind</button>` : ""}
          <button class="btn" type="button" data-settle="${i}"><svg class="icon"><use href="#i-check"/></svg>Mark as settled</button></div>
      </li>`;
  }).join("") : '<li class="all-square"><svg class="icon"><use href="#i-check"/></svg>All settled up</li>';
}

function renderBalances() {
  const largest = Math.max(...state.members.map((m) => Math.abs(m.balance)), 1);
  byId("balances").innerHTML = state.members.map((member) => {
    const { balance } = member;
    const [text, tone, side] = balance > 0 ? [`is owed ${money(balance)}`, "positive", "up"]
      : balance < 0 ? [`owes ${money(-balance)}`, "negative", "down"] : ["settled", "muted", ""];
    const label = member.id === CURRENT_USER_ID ? `${member.name} (you)` : member.name;
    return `
      <li title="Paid ${money(member.paid)}, share ${money(member.owed)}">
        <div class="balance-top"><span>${esc(label)}</span><span class="${tone}">${text}</span></div>
        <div class="beam" aria-hidden="true">${side ? `<i class="${side}" style="--w: ${(Math.abs(balance) / largest) * 50}%"></i>` : ""}</div>
      </li>`;
  }).join("");
}

function renderSettlements() {
  byId("settlements-card").hidden = !state.settlements.length;
  byId("settlements").innerHTML = state.settlements.map((s) => `
    <li><span class="row-main"><span>${esc(personName(s.payer_id, s.payer_name))} paid ${esc(personName(s.receiver_id, s.receiver_name, "you"))}</span>
      <span class="row-sub">${formatDate(s.settled_at)}</span></span><strong>${money(s.amount)}</strong></li>`).join("");
}

function myPosition(expense) {
  const share = expense.splits.find((s) => s.user_id === CURRENT_USER_ID)?.owed_amount || 0;
  if (expense.paid_by === CURRENT_USER_ID) {
    const lent = expense.amount - share;
    return lent > 0.005 ? `<span class="positive">you lent ${money(lent)}</span>` : '<span class="muted">only yours</span>';
  }
  return share ? `<span class="negative">your share ${money(share)}</span>` : '<span class="muted">not involved</span>';
}

function renderExpenses() {
  const open = new Set([...document.querySelectorAll(".expense[open]")].map((el) => el.dataset.id));
  if (!state.expenses.length) {
    byId("expenses").innerHTML = `<p class="empty-note">${state.members.length > 1
      ? "No expenses yet. Add the first one and everyone's balance will appear here."
      : "Add the people you share costs with, then add your first expense."}</p>`;
    return;
  }
  const splitNames = { equal: "Split equally", exact: "Split by exact amounts", percent: "Split by percentage" };
  let month = "";
  byId("expenses").innerHTML = state.expenses.map((expense) => {
    const date = parseDate(expense.expense_date);
    const title = date.toLocaleDateString("en-GB", { month: "long", year: "numeric" });
    const heading = title === month ? "" : `<h3 class="month">${title}</h3>`;
    month = title;
    return `${heading}
      <details class="expense" data-id="${expense.id}" ${open.has(String(expense.id)) ? "open" : ""}>
        <summary>
          <span class="day">${date.getDate()}</span>
          <span class="row-main"><span class="row-title">${esc(expense.title)}</span>
            <span class="row-sub">${swatch(expense.category)}${esc(expense.category)}, paid by ${esc(personName(expense.paid_by, expense.paid_by_name, "you"))}</span></span>
          <span class="row-end"><strong>${money(expense.amount)}</strong>${myPosition(expense)}</span>
          <svg class="icon chevron"><use href="#i-chevron"/></svg>
        </summary>
        <div class="expense-body">
          <ul>${expense.splits.map((s) => `<li><span>${esc(personName(s.user_id, s.name))}</span><span>${money(s.owed_amount)}</span></li>`).join("")}</ul>
          <div class="expense-foot"><span class="muted">${splitNames[expense.split_type]}</span>
            <div>${expense.has_receipt ? `<a href="/expenses/${expense.id}/receipt" target="_blank" rel="noopener">View receipt</a>` : ""}
              <button class="link-btn negative" type="button" data-delete-expense="${expense.id}">Delete expense</button></div></div>
        </div>
      </details>`;
  }).join("");
}

// ---------- Settle up, delete, add member ----------
byId("plan").addEventListener("click", (event) => {
  const button = event.target.closest("[data-settle]");
  if (!button) return;
  const payment = state.settlement_plan[button.dataset.settle];
  withBusy(button, async () => {
    try {
      await api.post(`/api/groups/${groupId}/settle`,
        { payer_id: payment.from_id, receiver_id: payment.to_id, amount: payment.amount });
      toast(`${money(payment.amount)} from ${payment.from_name} to ${payment.to_name} settled`);
    } finally {
      await refresh(); // also after a refusal, because someone else may have settled it
    }
  });
});

// ---------- Payment reminders ----------
const reminderModal = byId("reminder-modal");
const reminderForm = byId("reminder-form");
let remindPayment = null;

byId("plan").addEventListener("click", (event) => {
  const button = event.target.closest("[data-remind]");
  if (!button) return;
  remindPayment = state.settlement_plan[button.dataset.remind];
  const { from_name: name, amount } = remindPayment;
  byId("reminder-text").textContent = `${name} will see this on their dashboard, with the ${money(amount)} they owe you.`;
  reminderForm.elements.message.value =
    `Hi ${name.split(" ")[0]}, please pay me back when you can. Thanks!`;
  reminderModal.showModal();
  reminderForm.elements.message.focus();
});

reminderForm.addEventListener("submit", (event) => {
  event.preventDefault();
  withBusy(reminderForm.querySelector("[type=submit]"), async () => {
    try {
      await api.post(`/api/groups/${groupId}/remind`,
        { debtor_id: remindPayment.from_id, message: reminderForm.elements.message.value });
      toast(`Reminder sent to ${remindPayment.from_name}`);
    } finally {
      reminderModal.close();
      await refresh();
    }
  });
});

byId("expenses").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-delete-expense]");
  if (!button) return;
  const expense = state.expenses.find((e) => e.id === Number(button.dataset.deleteExpense));
  if (!(await confirmAction("Delete this expense?",
    `"${expense.title}" (${money(expense.amount)}) will be removed and everyone's balance recalculated. This cannot be undone.`, "Delete expense"))) return;
  withBusy(button, async () => {
    await api.delete(`/api/expenses/${expense.id}`);
    toast("Expense deleted");
    await refresh();
  });
});

byId("delete-group")?.addEventListener("click", async (event) => {
  const button = event.currentTarget;
  if (!(await confirmAction("Delete this group?",
    `${byId("group-name").textContent} and all of its expenses and settlements will be deleted for every member. This cannot be undone.`, "Delete group"))) return;
  withBusy(button, async () => {
    await api.delete(`/api/groups/${groupId}`);
    toastAfterLoad("Group deleted");
    location.href = "/dashboard";
  });
});

byId("member-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  if (!checkForm(form)) return;
  withBusy(form.querySelector("button"), async () => {
    const { member } = await api.post(`/api/groups/${groupId}/members`, { email: form.elements.email.value });
    form.reset();
    toast(`${member.name} added to the group`);
    await refresh();
  });
});

// ---------- Add expense modal ----------
const modal = byId("expense-modal");
const form = byId("expense-form");
let shares = new Map(); // user id -> { included, exact, percent }, kept when switching split type
let receiptPath = null;
let scanNumber = 0; // lets a slow scan be ignored once the modal was closed or reset

const splitType = () => form.elements.split_type.value;
const cents = (value) => Math.round((Number(value) || 0) * 100);
const amountCents = () => Math.max(0, cents(form.elements.amount.value));

byId("open-expense").addEventListener("click", () => {
  if (!state) return;
  form.reset();
  resetScan();
  form.querySelectorAll("[aria-invalid]").forEach((el) => el.removeAttribute("aria-invalid"));
  shares = new Map(state.members.map((m) => [m.id, { included: true, exact: "", percent: "" }]));
  byId("paid-by").innerHTML = state.members.map((m) =>
    `<option value="${m.id}" ${m.id === CURRENT_USER_ID ? "selected" : ""}>${esc(personName(m.id, m.name))}</option>`).join("");
  renderSplitRows();
  modal.showModal();
  form.elements.title.focus();
});
modal.addEventListener("close", () => { scanNumber += 1; });

function renderSplitRows() {
  const type = splitType();
  byId("split-rows").innerHTML = state.members.map((member) => {
    const share = shares.get(member.id);
    const name = `<span class="name">${esc(personName(member.id, member.name))}</span>`;
    if (type === "equal") {
      return `<li><label><input type="checkbox" data-user="${member.id}" ${share.included ? "checked" : ""}>${name}
        <span class="share" data-share="${member.id}"></span></label></li>`;
    }
    const percent = type === "percent";
    return `<li><label>${name}<span class="share" data-share="${member.id}"></span>
      ${percent ? "" : '<span class="unit">Rs</span>'}
      <input type="number" data-user="${member.id}" min="0" ${percent ? 'max="100"' : ""} step="0.01" inputmode="decimal" placeholder="0" value="${esc(share[type])}">
      ${percent ? '<span class="unit">%</span>' : ""}</label></li>`;
  }).join("");
  updateRemaining();
}

/* Total assigned and target, both in hundredths of a rupee or of a percent. */
function assigned() {
  const type = splitType();
  const values = [...shares.values()].map((share) => cents(share[type]));
  return { sum: values.reduce((a, b) => a + b, 0), target: type === "percent" ? 10000 : amountCents() };
}

function updateRemaining() {
  const type = splitType();
  const total = amountCents();
  const box = byId("remaining");
  const setShare = (id, text) => { document.querySelector(`[data-share="${id}"]`).textContent = text; };
  const show = (text, status, filled) => {
    byId("remaining-text").textContent = text;
    box.className = `remaining ${status}`;
    byId("remaining-meter").style.width = `${Math.min(100, Math.max(0, filled * 100))}%`;
  };
  byId("fill-rest").hidden = type === "equal";

  if (type === "equal") {
    const people = [...shares].filter(([, share]) => share.included).map(([id]) => id);
    const base = Math.floor(total / people.length);
    const extra = total % people.length; // spare cents go to the first people, as on the server
    for (const [id] of shares) {
      const i = people.indexOf(id);
      setShare(id, i < 0 ? "not included" : money((base + (i < extra ? 1 : 0)) / 100));
    }
    if (!people.length) show("Choose at least one person", "over", 0);
    else if (!total) show("Enter an amount to see each share", "", 0);
    else show(`${plural(people.length, "person").replace("persons", "people")}, ${money(base / 100)} each${extra ? " plus rounding" : ""}`, "ok", 1);
    return;
  }

  if (type === "percent") {
    for (const [id, share] of shares) setShare(id, total && share.percent ? money((total * Number(share.percent)) / 10000) : "");
  }
  const { sum, target } = assigned();
  const left = target - sum;
  const format = (value) => (type === "percent" ? `${(value / 100).toLocaleString("en-US", { maximumFractionDigits: 2 })}%` : money(value / 100));
  if (type === "exact" && !total) show("Enter an amount first", "", 0);
  else if (Math.abs(left) <= 1) show(`All ${format(target)} assigned`, "ok", 1);
  else if (left > 0) show(`${format(left)} left to assign`, "", sum / target);
  else show(`${format(-left)} too much`, "over", 1);
}

form.addEventListener("change", (event) => {
  if (event.target.name === "split_type") renderSplitRows();
});
byId("split-rows").addEventListener("input", (event) => {
  const share = shares.get(Number(event.target.dataset.user));
  if (!share) return;
  if (event.target.type === "checkbox") share.included = event.target.checked;
  else share[splitType()] = event.target.value;
  updateRemaining();
});
form.elements.amount.addEventListener("input", updateRemaining);

/* Divide what is left between the empty fields, or start over if none are empty. */
byId("fill-rest").addEventListener("click", () => {
  const type = splitType();
  if (type === "exact" && !amountCents()) {
    toast("Enter the amount first", "info");
    form.elements.amount.focus();
    return;
  }
  let empty = [...shares.values()].filter((share) => !cents(share[type]));
  if (!empty.length) {
    empty = [...shares.values()];
    empty.forEach((share) => { share[type] = ""; });
  }
  const { sum, target } = assigned();
  const left = Math.max(0, target - sum);
  empty.forEach((share, i) => {
    share[type] = String((Math.floor(left / empty.length) + (i < left % empty.length ? 1 : 0)) / 100);
  });
  renderSplitRows();
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (!checkForm(form)) return;
  const type = splitType();
  if (type === "equal") {
    if (![...shares.values()].some((share) => share.included)) return toast("Choose at least one person to split with", "error");
  } else {
    const { sum, target } = assigned();
    if (Math.abs(target - sum) > 1) return toast(`Shares do not add up: ${byId("remaining-text").textContent}`, "error");
  }
  if (byId("dropzone").classList.contains("busy")) return toast("Wait for the receipt scan to finish", "info");

  const splits = [...shares]
    .filter(([, share]) => (type === "equal" ? share.included : cents(share[type]) > 0))
    .map(([id, share]) => ({ user_id: id, value: type === "equal" ? null : Number(share[type]) }));
  withBusy(form.querySelector("[type=submit]"), async () => {
    const { expense } = await api.post(`/api/groups/${groupId}/expenses`, {
      title: form.elements.title.value,
      amount: form.elements.amount.value,
      category: form.elements.category.value,
      expense_date: form.elements.expense_date.value,
      paid_by: Number(form.elements.paid_by.value),
      split_type: type,
      splits,
      receipt_path: receiptPath,
    });
    modal.close();
    toast(`${expense.title} added`);
    await refresh();
  });
});

// ---------- Receipt scanning ----------
const dropzone = byId("dropzone");
const receiptInput = byId("receipt-input");

function setScan({ title, text, busy = false, done = false, paste = false }) {
  byId("scan-title").textContent = title;
  byId("scan-text").textContent = text;
  byId("scan-icon").toggleAttribute("hidden", busy);
  byId("scan-spinner").hidden = !busy;
  dropzone.classList.toggle("busy", busy);
  dropzone.classList.toggle("done", done);
  receiptInput.disabled = busy;
  byId("paste-box").hidden = !paste;
  byId("remove-receipt").hidden = !receiptPath;
}

function resetScan() {
  scanNumber += 1;
  receiptPath = null;
  receiptInput.value = "";
  byId("paste-text").value = "";
  setScan({ title: "Scan a receipt to fill this in", text: "Drop an image here or choose one. PNG, JPG or WEBP, up to 5 MB." });
}

/* Copy what was recognised into the form. Returns the names of the fields filled. */
function fillFromReceipt(result) {
  const fields = { title: "title", amount: "amount", category: "category", date: "expense_date" };
  const filled = [];
  for (const [key, name] of Object.entries(fields)) {
    if (result[key] === null || result[key] === undefined) continue;
    form.elements[name].value = key === "amount" ? result[key].toFixed(2) : result[key];
    form.elements[name].removeAttribute("aria-invalid");
    filled.push(key);
  }
  updateRemaining();
  return filled;
}

async function scanReceipt(file) {
  if (!file || dropzone.classList.contains("busy")) return;
  if (!/\.(png|jpe?g|webp)$/i.test(file.name)) return toast("Use a PNG, JPG or WEBP image", "error");
  if (file.size > 5 * 1024 * 1024) return toast("The file is larger than 5 MB", "error");

  scanNumber += 1;
  const thisScan = scanNumber;
  receiptPath = null;
  setScan({ title: "Reading your receipt", text: file.name, busy: true });
  const body = new FormData();
  body.append("receipt", file);
  try {
    const result = await api.post("/api/ocr/scan", body);
    if (thisScan !== scanNumber) return;
    receiptPath = result.receipt_path;
    if (result.success) {
      const filled = fillFromReceipt(result);
      setScan({ title: "Receipt attached", text: `Filled in: ${filled.join(", ")}. Check the details before saving.`, done: true });
      toast("Receipt scanned");
    } else {
      setScan({ title: "Receipt attached, but not read", text: result.message, done: true, paste: true });
      toast("Receipt attached. Fill in the details yourself.", "info");
    }
  } catch (error) {
    if (thisScan !== scanNumber) return;
    resetScan();
    toast(error.message, "error");
  } finally {
    receiptInput.value = ""; // so the same file can be chosen again
  }
}

receiptInput.addEventListener("change", () => scanReceipt(receiptInput.files[0]));
["dragenter", "dragover"].forEach((type) => dropzone.addEventListener(type, (event) => {
  event.preventDefault();
  dropzone.classList.add("over");
}));
["dragleave", "drop"].forEach((type) => dropzone.addEventListener(type, (event) => {
  event.preventDefault();
  dropzone.classList.remove("over");
}));
dropzone.addEventListener("drop", (event) => scanReceipt(event.dataTransfer.files[0]));
byId("remove-receipt").addEventListener("click", resetScan);

byId("paste-read").addEventListener("click", (event) => {
  const text = byId("paste-text").value.trim();
  if (!text) return toast("Paste the receipt text first", "info");
  withBusy(event.currentTarget, async () => {
    const body = new FormData();
    body.append("raw_text", text);
    const filled = fillFromReceipt(await api.post("/api/ocr/scan", body));
    toast(`Filled in: ${filled.join(", ")}`);
  });
});

loadGroup().catch((error) => {
  byId("plan-note").textContent = "This group could not be loaded. Reload the page to try again.";
  toast(error.message, "error");
});
