/* Dashboard: balances, charts, group cards and recent expenses. */

const byId = (id) => document.getElementById(id);
const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const charts = [];
let chartData = null;

function setMoney(id, value) {
  byId(id).textContent = money(value);
}

function renderBalances(data) {
  setMoney("net-balance", data.net_balance);
  byId("net-balance").className = `figure ${data.net_balance > 0 ? "positive" : data.net_balance < 0 ? "negative" : ""}`;
  byId("net-note").textContent = data.net_balance > 0 ? "Overall, your groups owe you."
    : data.net_balance < 0 ? "Overall, you owe your groups." : "You are all square.";
  setMoney("you-owe", data.you_owe);
  setMoney("owed-to-you", data.owed_to_you);

  const [owe, owed] = byId("scale-bar").children;
  if (data.you_owe || data.owed_to_you) {
    byId("scale-bar").classList.add("ready");
    owe.style.flexGrow = data.you_owe;
    owed.style.flexGrow = data.owed_to_you;
  }

  setMoney("month-spend", data.month_spend);
  const [last, current] = data.monthly_trend.slice(-2);
  const change = current.total - last.total;
  byId("month-note").textContent = Math.abs(change) < 0.01 ? `Same as ${last.label}`
    : `${money(Math.abs(change))} ${change > 0 ? "more" : "less"} than ${last.label}`;
}

// ---------- Charts ----------
function renderLegend(breakdown) {
  const entries = Object.entries(breakdown);
  const total = entries.reduce((sum, [, value]) => sum + value, 0);
  byId("category-total").textContent = total ? money(total) : "";
  byId("category-total").parentElement.hidden = !total;
  byId("category-legend").innerHTML = entries.map(([category, value]) => `
    <li>${swatch(category)}<span>${esc(category)}</span><span>${money(value)}</span>
      <small>${Math.round((value / total) * 100)}%</small></li>`).join("");
}

function renderTrendTable(trend) {
  byId("trend-table").innerHTML = trend.map((m) => `<tr><td>${esc(m.label)}</td><td>${money(m.total)}</td></tr>`).join("");
}

function chartNote(boxId, text) {
  byId(boxId).innerHTML = `<p class="chart-note">${esc(text)}</p>`;
}

function drawCharts() {
  if (!chartData) return;
  charts.splice(0).forEach((chart) => chart.destroy());

  const { category_breakdown: breakdown, monthly_trend: trend } = chartData;
  if (!trend.some((month) => month.total > 0)) {
    chartNote("donut-box", "No spending in the last six months.");
    chartNote("bar-box", "Add an expense to see your months compared.");
    return;
  }
  if (typeof Chart === "undefined") { // Chart.js comes from a CDN, so it needs internet
    chartNote("bar-box", `Connect to the internet to load the charts. ${trend.map((m) => `${m.label}: ${money(m.total)}`).join(", ")}.`);
    byId("category-chart").hidden = true;
    return;
  }

  const text = cssVar("--text");
  const muted = cssVar("--muted");
  Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
  Chart.defaults.font.size = 13;
  Chart.defaults.color = muted;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) Chart.defaults.animation = false;
  const tooltip = {
    backgroundColor: cssVar("--surface"), titleColor: text, bodyColor: text,
    borderColor: cssVar("--border-strong"), borderWidth: 1, padding: 10, boxPadding: 5,
    callbacks: { label: (item) => ` ${money(item.raw)}` },
  };

  const categories = Object.keys(breakdown);
  charts.push(new Chart(byId("category-chart"), {
    type: "doughnut",
    data: {
      labels: categories,
      datasets: [{
        data: Object.values(breakdown),
        backgroundColor: categories.map((c) => cssVar(`--cat-${c.toLowerCase()}`)),
        borderColor: cssVar("--surface"), borderWidth: 2, hoverOffset: 4,
      }],
    },
    options: { maintainAspectRatio: false, cutout: "70%", layout: { padding: 4 }, plugins: { legend: { display: false }, tooltip } },
  }));

  charts.push(new Chart(byId("trend-chart"), {
    type: "bar",
    data: {
      labels: trend.map((month) => month.label),
      datasets: [{
        label: "Spent", data: trend.map((month) => month.total),
        backgroundColor: cssVar("--accent"), hoverBackgroundColor: cssVar("--accent-hover"),
        maxBarThickness: 24, borderRadius: { topLeft: 4, topRight: 4 },
      }],
    },
    options: {
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { display: false }, tooltip: { ...tooltip, displayColors: false } },
      scales: {
        x: { grid: { display: false }, border: { color: cssVar("--border-strong") } },
        y: {
          beginAtZero: true, border: { display: false }, grid: { color: cssVar("--border") },
          ticks: { maxTicksLimit: 5, callback: (value) => value.toLocaleString("en-US", { notation: value >= 10000 ? "compact" : "standard" }) },
        },
      },
    },
  }));
}

// ---------- Lists ----------
function renderGroups(groups) {
  byId("group-grid").innerHTML = groups.length ? groups.map((group) => {
    const balance = group.your_balance;
    const [label, tone] = balance > 0 ? ["You are owed", "positive"] : balance < 0 ? ["You owe", "negative"] : ["Your balance", ""];
    const names = group.member_names;
    return `
      <a class="card group-card" href="/groups/${group.id}">
        <div><h3>${esc(group.name)}</h3><p class="muted">${esc(group.description)}</p></div>
        <div class="group-foot">
          <div><div class="avatars">${names.slice(0, 5).map(avatar).join("")}</div>
            <p class="muted">${plural(group.member_count, "member")}</p></div>
          <div><span class="muted">${label}</span><strong class="${tone}">${balance ? money(Math.abs(balance)) : "Settled"}</strong></div>
        </div>
      </a>`;
  }).join("") : `
    <div class="card empty"><p class="muted">Create a group for your flat, trip or class, then add the people you share costs with.</p>
      <button class="btn btn-primary" type="button" data-open-group-modal>Create your first group</button></div>`;
}

function renderRecent(expenses) {
  byId("recent-list").innerHTML = expenses.length ? expenses.map((expense) => {
    const payer = expense.paid_by === CURRENT_USER_ID ? "You" : expense.paid_by_name.split(" ")[0];
    return `
      <li><a href="/groups/${expense.group_id}">
        ${swatch(expense.category)}
        <span class="row-main"><span class="row-title">${esc(expense.title)}</span>
          <span class="row-sub">${esc(expense.group_name)}, ${formatDate(expense.expense_date)}</span></span>
        <span class="row-end"><strong>${money(expense.amount)}</strong><span class="muted">${esc(payer)} paid</span></span>
      </a></li>`;
  }).join("") : '<li class="empty-note">Expenses from all your groups will show up here.</li>';
}

// ---------- Payment reminders ----------
function renderReminders(reminders) {
  byId("reminders").hidden = !reminders.length;
  byId("reminders").innerHTML = reminders.map((reminder) => `
    <article class="reminder">
      <svg class="icon"><use href="#i-bell"/></svg>
      <div class="row-main">
        <p><strong>${esc(reminder.sender_name)} asked you to pay back ${money(reminder.amount)}</strong></p>
        ${reminder.message ? `<p>${esc(reminder.message)}</p>` : ""}
        <p class="muted">${esc(reminder.group_name)}, ${formatDate(reminder.created_at)}</p>
      </div>
      <div class="reminder-actions">
        <button class="btn" type="button" data-dismiss="${reminder.id}">Dismiss</button>
        <a class="btn btn-primary" href="/groups/${reminder.group_id}">Open group</a>
      </div>
    </article>`).join("");
}

byId("reminders").addEventListener("click", (event) => {
  const button = event.target.closest("[data-dismiss]");
  if (!button) return;
  withBusy(button, async () => {
    await api.post(`/api/reminders/${button.dataset.dismiss}/dismiss`);
    toast("Reminder dismissed");
    renderReminders(await loadReminders());
  });
});

loadReminders().then(renderReminders).catch((error) => toast(error.message, "error"));

async function loadDashboard() {
  try {
    const [data, { groups }] = await Promise.all([api.get("/api/dashboard"), api.get("/api/groups")]);
    renderBalances(data);
    renderLegend(data.category_breakdown);
    renderTrendTable(data.monthly_trend);
    renderGroups(groups);
    renderRecent(data.recent_expenses);
    chartData = data;
    drawCharts();
  } catch (error) {
    byId("net-note").textContent = "Your balances could not be loaded. Reload the page to try again.";
    toast(error.message, "error");
  } finally {
    byId("dashboard").removeAttribute("aria-busy");
  }
}

document.addEventListener("themechange", drawCharts);
loadDashboard();
