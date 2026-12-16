const $ = (s) => document.querySelector(s);
const $$ = (s) => document.querySelectorAll(s);

let tab = "overview";
let logLevel = "";
let chartData = [];

const fmtRate = (n) => {
  n = n || 0;
  if (n >= 1e9) return (n / 1e9).toFixed(2) + " ГБ/с";
  if (n >= 1e6) return (n / 1e6).toFixed(1) + " МБ/с";
  if (n >= 1e3) return (n / 1e3).toFixed(0) + " КБ/с";
  return n + " Б/с";
};

const fmtBytes = (n) => {
  n = n || 0;
  if (n >= 1e9) return (n / 1e9).toFixed(2) + " ГБ";
  if (n >= 1e6) return (n / 1e6).toFixed(1) + " МБ";
  if (n >= 1e3) return (n / 1e3).toFixed(0) + " КБ";
  return n + " Б";
};

const fmtTime = (ts) => new Date(ts * 1000).toLocaleTimeString("ru-RU", { hour12: false });

const fmtDur = (sec) => {
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return sec + " с";
  if (sec < 3600) return Math.floor(sec / 60) + " мин";
  return Math.floor(sec / 3600) + " ч " + Math.floor((sec % 3600) / 60) + " мин";
};

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let authAsked = false;

async function getJSON(url, opts, retried = false) {
  const headers = new Headers((opts && opts.headers) || {});
  const pass = localStorage.getItem("proxyhub_pass");
  if (pass) headers.set("X-ProxyHub-Password", pass);
  const r = await fetch(url, { ...(opts || {}), headers });
  if (r.status === 401 && !retried && !authAsked) {
    authAsked = true;
    const p = prompt("Пароль ProxyHub:");
    if (p) {
      localStorage.setItem("proxyhub_pass", p);
      authAsked = false;
      return getJSON(url, opts, true);
    }
  }
  if (!r.ok) {
    let msg = r.status + " " + r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (_) {}
    throw new Error(msg);
  }
  return r.json();
}

function setStatus(state) {
  const el = $("#status");
  if (state.core_running) {
    el.className = "pill on";
    el.textContent = "ядро работает" + (state.demo ? " · демо" : "");
  } else {
    el.className = "pill off";
    el.textContent = state.demo ? "демо-режим" : "ядро остановлено";
  }
  $("#m-port").textContent = state.core_running
    ? `socks :${state.socks_port} · http :${state.http_port}`
    : "—";
  updateTun(state);
  const cb = $("#auto-switch");
  if (cb && document.activeElement !== cb) cb.checked = !!state.auto_switch;
}

function updateTun(state) {
  const t = state.tun || {};
  const el = $("#tun-status");
  if (!el) return;
  if (t.running) {
    el.className = "badge ok";
    el.textContent = "включён: " + (t.mode === "telegram" ? "только Telegram" : "весь трафик");
  } else {
    el.className = "badge " + (t.installed ? "muted" : "bad");
    el.textContent = t.installed ? "выключен" : "не настроен";
  }
  const hint = $("#tun-hint");
  if (hint) hint.classList.toggle("hidden", !!t.installed);
  const needCore = !state.core_running;
  const btnAll = $("#btn-tun-all");
  const btnTg = $("#btn-tun-tg");
  const btnStop = $("#btn-tun-stop");
  if (btnAll) btnAll.disabled = !t.installed || needCore || (t.running && t.mode === "all");
  if (btnTg) btnTg.disabled = !t.installed || needCore || (t.running && t.mode === "telegram");
  if (btnStop) btnStop.disabled = !t.installed || !t.running;
}

function drawChart(data) {
  const c = $("#chart");
  const dpr = window.devicePixelRatio || 1;
  const w = c.clientWidth || 600;
  const h = c.clientHeight || 200;
  c.width = w * dpr;
  c.height = h * dpr;
  const ctx = c.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const pad = 10;
  ctx.strokeStyle = "#232834";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = pad + ((h - 2 * pad) * i) / 4;
    ctx.beginPath();
    ctx.moveTo(pad, y);
    ctx.lineTo(w - pad, y);
    ctx.stroke();
  }

  if (data.length < 2) {
    ctx.fillStyle = "#8b93a3";
    ctx.font = "13px sans-serif";
    ctx.fillText("нет данных", pad + 8, h / 2);
    return;
  }

  const max = Math.max(10_000, ...data.map((d) => Math.max(d.down, d.up)));
  const n = data.length;
  const x = (i) => pad + ((w - 2 * pad) * i) / (n - 1);
  const y = (v) => h - pad - (h - 2 * pad) * (v / max);

  const series = (key, color) => {
    ctx.beginPath();
    data.forEach((d, i) => (i ? ctx.lineTo(x(i), y(d[key])) : ctx.moveTo(x(i), y(d[key]))));
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.lineTo(x(n - 1), h - pad);
    ctx.lineTo(x(0), h - pad);
    ctx.closePath();
    ctx.fillStyle = color + "22";
    ctx.fill();
  };

  series("down", "#4f8cff");
  series("up", "#35c48a");

  ctx.fillStyle = "#8b93a3";
  ctx.font = "11px sans-serif";
  ctx.fillText(fmtRate(max), pad + 4, pad + 10);
}

async function renderOverview() {
  const data = await getJSON("/api/overview?minutes=30");
  chartData = data.traffic;
  const last = chartData[chartData.length - 1] || { up: 0, down: 0 };
  $("#m-down").textContent = fmtRate(last.down);
  $("#m-up").textContent = fmtRate(last.up);
  $("#m-node").textContent = data.selected || "—";
  drawChart(chartData);

  const tbody = $("#nodes");
  tbody.innerHTML = "";
  const filter = ($("#nodes-filter").value || "").trim().toLowerCase();
  const visible = data.nodes.filter((n) =>
    !filter ||
    String(n.tag || "").toLowerCase().includes(filter) ||
    String(n.server || "").toLowerCase().includes(filter) ||
    String(n.protocol || "").toLowerCase().includes(filter)
  );
  const sort = ($("#nodes-sort") || {}).value || "default";
  if (sort === "delay") {
    visible.sort((a, b) => (a.delay_ms ?? 1e9) - (b.delay_ms ?? 1e9));
  } else if (sort === "name") {
    visible.sort((a, b) => String(a.tag).localeCompare(String(b.tag)));
  }
  const count = $("#nodes-count");
  if (count) count.textContent = filter ? `${visible.length} из ${data.nodes.length}` : `${data.nodes.length}`;
  $("#nodes-empty").classList.toggle("hidden", data.nodes.length > 0);

  if (data.nodes.length > 0 && visible.length === 0) {
    tbody.innerHTML = '<tr><td colspan="5" class="hint">ничего не найдено по фильтру</td></tr>';
  }

  for (const n of visible) {
    const tr = document.createElement("tr");
    const delay = n.delay_ms;
    let badge = '<span class="badge muted">—</span>';
    if (delay != null) {
      const cls = delay < 150 ? "ok" : delay < 400 ? "mid" : "bad";
      badge = `<span class="badge ${cls}">${delay} мс</span>`;
    } else if (n.ok === false) {
      badge = '<span class="badge bad">нет ответа</span>';
    }
    const active = data.selected === n.tag;
    tr.innerHTML = `
      <td>${esc(n.tag)}${active ? ' <span class="badge ok">активен</span>' : ""}</td>
      <td>${esc(n.protocol)}</td>
      <td class="mono">${esc(n.server)}:${esc(n.port)}</td>
      <td>${badge}</td>
      <td><button class="small ghost" data-select="${esc(n.tag)}">Выбрать</button></td>`;
    tbody.appendChild(tr);
  }

  tbody.querySelectorAll("[data-select]").forEach((btn) => {
    btn.onclick = async () => {
      try {
        const r = await getJSON("/api/core/select", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ tag: btn.dataset.select }),
        });
        if (!r.ok) alert("Не удалось переключить узел");
        renderOverview();
      } catch (e) { alert(e.message); }
    };
  });
}

async function renderConnections() {
  const items = await getJSON("/api/connections?limit=100");
  const tbody = $("#conns");
  tbody.innerHTML = "";
  const now = Date.now() / 1000;
  for (const c of items) {
    const end = c.closed ? c.closed_at : now;
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="mono">${fmtTime(c.started)}</td>
      <td class="mono">${esc(c.dest)}</td>
      <td>${esc(c.network)}</td>
      <td>${esc(c.outbound)}</td>
      <td>${esc(c.rule)}</td>
      <td>${c.closed ? '<span class="badge muted">закрыто</span>' : '<span class="badge ok">активно</span>'}</td>`;
    tbody.appendChild(tr);
  }
  if (!items.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="hint">соединений пока нет</td></tr>';
  }
}

async function renderLogs() {
  const q = logLevel ? `?level=${logLevel}&limit=300` : "?limit=300";
  const items = await getJSON("/api/logs" + q);
  const box = $("#logs");
  const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
  box.innerHTML = items
    .slice()
    .reverse()
    .map((e) => `<div class="${esc(e.level)}"><span class="lvl">${fmtTime(e.ts)}</span>  ${esc(e.msg)}</div>`)
    .join("");
  if (atBottom) box.scrollTop = box.scrollHeight;
}

async function renderSubs() {
  const items = await getJSON("/api/subs");
  const tbody = $("#subs");
  tbody.innerHTML = "";
  for (const s of items) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${esc(s.name)}</td>
      <td class="mono" style="max-width:420px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.url_masked || s.url)}</td>
      <td class="num">${s.node_count}</td>
      <td>${s.updated_at ? fmtTime(s.updated_at) : "—"}</td>
      <td>
        <button class="small ghost" data-refresh="${s.id}">Обновить</button>
        <button class="small danger" data-del="${s.id}">Удалить</button>
      </td>`;
    tbody.appendChild(tr);
  }
  if (!items.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="hint">подписок нет</td></tr>';
  }

  tbody.querySelectorAll("[data-refresh]").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      try {
        const r = await getJSON(`/api/subs/${b.dataset.refresh}/refresh`, { method: "POST" });
        b.textContent = "OK " + r.nodes;
      } catch (e) { alert(e.message); }
      b.disabled = false;
      renderSubs();
    };
  });

  tbody.querySelectorAll("[data-del]").forEach((b) => {
    b.onclick = async () => {
      if (!confirm("Удалить подписку и её узлы?")) return;
      await getJSON(`/api/subs/${b.dataset.del}`, { method: "DELETE" });
      renderSubs();
    };
  });
}

async function renderPac() {
  const mode = $("#pac-mode").value;
  const host = ($("#pac-host").value || "").trim();
  const data = await getJSON(`/api/pac?mode=${encodeURIComponent(mode)}&host=${encodeURIComponent(host)}`);
  $("#pac-text").textContent = data.text;
  $("#pac-hint").textContent = `Клиенты должны ходить на ${data.host} — HTTP-прокси :${data.http_port}, SOCKS5 :${data.socks_port}`;
  $("#pac-url").textContent = data.lan_url;
  $("#pac-mdns").textContent = data.mdns_url;
  $("#wpad-url").textContent = data.wpad_urls[0];
  const mdns = $("#mdns-hint");
  if (data.mdns && data.mdns.active) {
    mdns.textContent = `Avahi/mDNS: объявлены ${data.mdns.host} и сервис ${data.mdns.service} (${data.mdns.type}, порт ${data.web_port})`;
  } else {
    mdns.textContent = "Avahi/mDNS не активен: объявление ещё не запущено (проверьте avahi-daemon)";
  }
  $("#pac-link").href = data.lan_url;
}

let ticking = false;

async function tick() {
  if (ticking || document.hidden) return;
  ticking = true;
  try {
    const st = await getJSON("/api/state");
    setStatus(st);
    if (tab === "overview") await renderOverview();
    else if (tab === "conns") await renderConnections();
    else if (tab === "logs") await renderLogs();
    else if (tab === "subs") await renderSubs();
  } catch (e) {
    const el = $("#status");
    el.className = "pill off";
    el.textContent = "нет связи с панелью";
  } finally {
    ticking = false;
  }
}

$$(".tab[data-tab]").forEach((b) => {
  b.onclick = () => {
    tab = b.dataset.tab;
    $$(".tab[data-tab]").forEach((x) => x.classList.toggle("active", x === b));
    ["overview", "conns", "logs", "subs", "pac"].forEach((t) => {
      $("#tab-" + t).classList.toggle("hidden", t !== tab);
    });
    if (tab === "pac") renderPac().catch((e) => alert(e.message));
    tick();
  };
});

$$(".tab[data-level]").forEach((b) => {
  b.onclick = () => {
    logLevel = b.dataset.level;
    $$(".tab[data-level]").forEach((x) => x.classList.toggle("active", x === b));
    renderLogs();
  };
});

$("#btn-start").onclick = async () => {
  try { await getJSON("/api/core/start", { method: "POST" }); tick(); }
  catch (e) { alert(e.message); }
};

$("#btn-stop").onclick = async () => {
  try { await getJSON("/api/core/stop", { method: "POST" }); tick(); }
  catch (e) { alert(e.message); }
};

async function tunAction(path, body) {
  try {
    await getJSON(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    tick();
  } catch (e) { alert(e.message); }
}

$("#btn-tun-all").onclick = () => tunAction("/api/tun/start", { mode: "all" });
$("#btn-tun-tg").onclick = () => tunAction("/api/tun/start", { mode: "telegram" });
$("#btn-tun-stop").onclick = () => tunAction("/api/tun/stop");

$("#nodes-filter").addEventListener("input", () => renderOverview().catch(() => {}));
$("#nodes-sort").onchange = () => renderOverview().catch(() => {});
$("#auto-switch").onchange = async (e) => {
  try {
    await getJSON("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ auto_switch: e.target.checked }),
    });
    tick();
  } catch (err) {
    e.target.checked = !e.target.checked;
    alert(err.message);
  }
};

$("#btn-pac-build").onclick = () => renderPac().catch((e) => alert(e.message));
$("#pac-mode").onchange = () => renderPac().catch((e) => alert(e.message));
$("#pac-host").addEventListener("change", () => renderPac().catch((e) => alert(e.message)));
$("#btn-pac-copy").onclick = async () => {
  const text = $("#pac-url").textContent;
  try { await navigator.clipboard.writeText(text); $("#btn-pac-copy").textContent = "Скопировано"; setTimeout(() => ($("#btn-pac-copy").textContent = "Копировать URL"), 1200); }
  catch (_) { alert(text); }
};

$("#btn-clear-logs").onclick = async () => {
  await fetch("/api/logs", { method: "DELETE" });
  renderLogs();
};

$("#btn-add-sub").onclick = async () => {
  const url = $("#sub-url").value.trim();
  const name = $("#sub-name").value.trim();
  if (!url) return;
  const btn = $("#btn-add-sub");
  btn.disabled = true;
  btn.textContent = "Загрузка…";
  try {
    const r = await getJSON("/api/subs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, name }),
    });
    $("#sub-url").value = "";
    $("#sub-name").value = "";
    alert("Загружено узлов: " + r.nodes);
    renderSubs();
  } catch (e) {
    alert(e.message);
  }
  btn.disabled = false;
  btn.textContent = "Добавить";
};

tick();
setInterval(tick, 2500);
