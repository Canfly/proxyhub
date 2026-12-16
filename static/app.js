const $ = (s) => document.querySelector(s);
const $$ = (s) => document.querySelectorAll(s);

const TABS = ["overview", "conns", "logs", "subs", "pac"];
let tab = "overview";
let logLevel = "";
let chartData = [];
let lastPacData = null;
let lastState = {};
let authAsked = false;
let chartHover = null;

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
const fmtClock = (d) => d.toLocaleTimeString("ru-RU", { hour12: false });

const fmtDur = (sec) => {
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return sec + " с";
  if (sec < 3600) return Math.floor(sec / 60) + " мин";
  return Math.floor(sec / 3600) + " ч " + Math.floor((sec % 3600) / 60) + " мин";
};

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function toast(message, type = "info") {
  const box = $("#toasts");
  if (!box) return;
  const el = document.createElement("div");
  el.className = "toast " + type;
  el.textContent = message;
  el.onclick = () => el.remove();
  box.appendChild(el);
  setTimeout(() => { el.style.opacity = "0"; el.style.transform = "translateY(4px)"; }, 3800);
  setTimeout(() => el.remove(), 4200);
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (_) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    } catch (_) { return false; }
  }
}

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
  const up = $("#footer-uptime");
  if (up) up.textContent = fmtDur(state.uptime || 0);
  const fa = $("#footer-auth");
  if (fa) fa.textContent = state.auth_required ? "🔒 пароль включён" : "";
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
  const card = $("#m-tun");
  if (card) card.textContent = t.running ? (t.mode === "telegram" ? "Telegram" : "Весь трафик") : (t.installed ? "выключен" : "не настроен");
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

function chartGeometry(c) {
  const w = c.clientWidth || 640;
  const h = c.clientHeight || 230;
  const padL = 54, padR = 14, padT = 14, padB = 26;
  const n = chartData.length;
  const max = n ? Math.max(10_000, ...chartData.map((d) => Math.max(d.down || 0, d.up || 0))) : 10_000;
  const x = (i) => padL + ((w - padL - padR) * (n <= 1 ? 0 : i / (n - 1)));
  const y = (v) => padT + (h - padT - padB) * (1 - Math.min(1, (v || 0) / max));
  return { w, h, padL, padR, padT, padB, n, max, x, y };
}

function drawChart(data, hoverIdx = null) {
  const c = $("#chart");
  if (!c) return;
  const dpr = window.devicePixelRatio || 1;
  const g = chartGeometry(c);
  c.width = g.w * dpr;
  c.height = g.h * dpr;
  const ctx = c.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, g.w, g.h);

  ctx.font = "10px " + getComputedStyle(document.body).fontFamily;
  ctx.textBaseline = "middle";
  ctx.textAlign = "right";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = g.y(g.max * i / 4);
    ctx.strokeStyle = i === 0 ? "#2a3547" : "#1a2231";
    ctx.beginPath();
    ctx.moveTo(g.padL, y);
    ctx.lineTo(g.w - g.padR, y);
    ctx.stroke();
    ctx.fillStyle = "#6f7b91";
    ctx.fillText(fmtRate(g.max * i / 4).replace("/с", ""), g.padL - 8, y);
  }

  if (data.length < 2) {
    ctx.fillStyle = "#8d99af";
    ctx.font = "13px " + getComputedStyle(document.body).fontFamily;
    ctx.textAlign = "center";
    ctx.fillText("Недостаточно данных — подождите пару секунд", g.w / 2, g.h / 2);
    return;
  }

  const x = (i) => g.padL + ((g.w - g.padL - g.padR) * i) / (data.length - 1);
  const y = (v) => g.padT + (g.h - g.padT - g.padB) * (1 - Math.min(1, (v || 0) / g.max));

  // подписи времени
  ctx.fillStyle = "#6f7b91";
  ctx.font = "10px " + getComputedStyle(document.body).fontFamily;
  ctx.textBaseline = "top";
  const ticks = [0, Math.floor((data.length - 1) / 2), data.length - 1];
  ticks.forEach((i, k) => {
    ctx.textAlign = k === 0 ? "left" : k === ticks.length - 1 ? "right" : "center";
    ctx.fillText(fmtTime(data[i].ts), x(i), g.h - 14);
  });

  const series = (key, color, topColor) => {
    const pts = data.map((d, i) => [x(i), y(d[key])]);
    ctx.beginPath();
    pts.forEach(([px, py], i) => (i ? ctx.lineTo(px, py) : ctx.moveTo(px, py)));
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.stroke();
    ctx.lineTo(x(data.length - 1), g.h - g.padB);
    ctx.lineTo(x(0), g.h - g.padB);
    ctx.closePath();
    const grad = ctx.createLinearGradient(0, g.padT, 0, g.h - g.padB);
    grad.addColorStop(0, topColor);
    grad.addColorStop(1, topColor.replace(/[\d.]+\)$/, "0)"));
    ctx.fillStyle = grad;
    ctx.fill();
  };

  series("down", "#4f8cff", "rgba(79, 140, 255, .22)");
  series("up", "#2dd4a7", "rgba(45, 212, 167, .18)");

  if (hoverIdx != null && data[hoverIdx]) {
    const px = x(hoverIdx);
    const d = data[hoverIdx];
    ctx.setLineDash([3, 4]);
    ctx.strokeStyle = "rgba(232, 237, 247, .3)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(px, g.padT);
    ctx.lineTo(px, g.h - g.padB);
    ctx.stroke();
    ctx.setLineDash([]);
    [["down", "#4f8cff"], ["up", "#2dd4a7"]].forEach(([key, color]) => {
      ctx.beginPath();
      ctx.fillStyle = color;
      ctx.strokeStyle = "#0a0e15";
      ctx.lineWidth = 2;
      ctx.arc(px, y(d[key]), 3.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    });
  }
}

function setupChartHover() {
  const c = $("#chart");
  const tip = $("#chart-tip");
  if (!c || !tip) return;
  c.addEventListener("mousemove", (ev) => {
    if (chartData.length < 2) return;
    const g = chartGeometry(c);
    const rect = c.getBoundingClientRect();
    const px = ev.clientX - rect.left;
    const t = (px - g.padL) / Math.max(1, g.w - g.padL - g.padR);
    const idx = Math.max(0, Math.min(chartData.length - 1, Math.round(t * (chartData.length - 1))));
    chartHover = idx;
    const d = chartData[idx];
    tip.innerHTML = `
      <div class="t-time">${fmtTime(d.ts)}</div>
      <div class="t-row"><i class="dot-key down"></i> скачивание <b>${fmtRate(d.down)}</b></div>
      <div class="t-row"><i class="dot-key up"></i> отдача <b>${fmtRate(d.up)}</b></div>`;
    tip.classList.remove("hidden");
    const wrap = c.parentElement;
    const tipW = tip.offsetWidth || 160;
    const left = Math.min(Math.max(8, g.padL + (g.w - g.padL - g.padR) * (idx / (chartData.length - 1)) + 12), wrap.clientWidth - tipW - 8);
    tip.style.left = left + "px";
    tip.style.top = "10px";
    drawChart(chartData, idx);
  });
  c.addEventListener("mouseleave", () => {
    if (tip) tip.classList.add("hidden");
    chartHover = null;
    drawChart(chartData);
  });
}

async function renderOverview() {
  const data = await getJSON("/api/overview?minutes=30");
  chartData = data.traffic || [];
  const last = chartData[chartData.length - 1] || { up: 0, down: 0 };
  $("#m-down").textContent = fmtRate(last.down);
  $("#m-up").textContent = fmtRate(last.up);
  $("#m-node").textContent = data.selected || "—";
  drawChart(chartData, chartHover);

  const total = data.nodes.length;
  const online = data.nodes.filter((n) => n.ok || n.delay_ms != null).length;
  const mNodes = $("#m-nodes");
  if (mNodes) mNodes.textContent = `${online} / ${total}`;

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
  if (count) count.textContent = filter ? `${visible.length} из ${total}` : `${total}`;
  $("#nodes-empty").classList.toggle("hidden", total > 0);

  if (total > 0 && visible.length === 0) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Ничего не найдено по фильтру</td></tr>';
  }

  for (const n of visible) {
    const tr = document.createElement("tr");
    const delay = n.delay_ms;
    let badge = '<span class="placeholder-badge">—</span>';
    if (delay != null) {
      const cls = delay < 150 ? "ok" : delay < 400 ? "mid" : "bad";
      badge = `<span class="badge ${cls}">${delay} мс</span>`;
    } else if (n.ok === false) {
      badge = '<span class="badge bad">нет ответа</span>';
    }
    const active = data.selected === n.tag;
    const offline = !active && delay == null && n.ok === false;
    if (active) tr.className = "active-row";
    else if (offline) tr.className = "offline";
    tr.innerHTML = `
      <td><div class="tag-cell"><span class="name">${esc(n.tag)}${active ? ' <span class="badge ok">активен</span>' : ""}</span></div></td>
      <td><span class="chip">${esc(n.protocol)}</span></td>
      <td class="mono" style="color:#9fb0c9">${esc(n.server)}:${esc(n.port)}</td>
      <td>${badge}</td>
      <td class="right"><div class="cell-actions"><button class="small ghost" data-select="${esc(n.tag)}" ${active ? "disabled" : ""}>${active ? "Активен" : "Выбрать"}</button></div></td>`;
    tbody.appendChild(tr);
  }

  tbody.querySelectorAll("[data-select]").forEach((btn) => {
    btn.onclick = async () => {
      const tag = btn.dataset.select;
      btn.disabled = true;
      btn.textContent = "…";
      try {
        const r = await getJSON("/api/core/select", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ tag }),
        });
        toast("Активный узел: " + r.selected, "success");
        await renderOverview();
      } catch (e) {
        toast(e.message, "error");
        btn.disabled = false;
        btn.textContent = "Выбрать";
      }
    };
  });
}

async function renderConnections() {
  const items = await getJSON("/api/connections?limit=100");
  const tbody = $("#conns");
  tbody.innerHTML = "";
  const cnt = $("#conns-count");
  if (cnt) cnt.textContent = String(items.length);
  const now = Date.now() / 1000;
  for (const c of items) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="mono" style="color:#9fb0c9">${c.started ? fmtTime(c.started) : "—"}</td>
      <td class="mono">${esc(c.dest)}</td>
      <td><span class="chip">${esc(c.network || "—")}</span></td>
      <td>${esc(c.outbound)}</td>
      <td><span class="chip">${esc(c.rule)}</span></td>
      <td>${c.closed ? '<span class="badge muted">закрыто</span>' : '<span class="badge ok">активно</span>'}</td>`;
    tbody.appendChild(tr);
  }
  if (!items.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Соединений пока нет</td></tr>';
  }
}

async function renderLogs() {
  const q = logLevel ? `?level=${logLevel}&limit=300` : "?limit=300";
  const items = await getJSON("/api/logs" + q);
  const box = $("#logs");
  const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
  const cnt = $("#logs-count");
  if (cnt) cnt.textContent = String(items.length);
  box.innerHTML = items
    .slice()
    .reverse()
    .map((e) => `<div class="log-line ${esc(e.level)}"><span class="log-time">${fmtTime(e.ts)}</span><span class="log-level">${esc(e.level)}</span><span class="log-msg">${esc(e.msg)}</span></div>`)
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
      <td class="mono" style="color:#9fb0c9">${esc(s.url_masked || s.url)}</td>
      <td class="num">${esc(s.node_count)}</td>
      <td>${s.updated_at ? fmtTime(s.updated_at) : "—"}</td>
      <td class="right"><div class="cell-actions">
        <button class="small ghost" data-refresh="${s.id}">Обновить</button>
        <button class="small danger" data-del="${s.id}">Удалить</button>
      </div></td>`;
    tbody.appendChild(tr);
  }
  if (!items.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Подписок нет</td></tr>';
  }

  tbody.querySelectorAll("[data-refresh]").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      b.textContent = "Обновление…";
      try {
        const r = await getJSON(`/api/subs/${b.dataset.refresh}/refresh`, { method: "POST" });
        toast("Подписка обновлена: узлов — " + r.nodes, "success");
        renderSubs();
        tick();
      } catch (e) {
        toast(e.message, "error");
      }
      b.disabled = false;
      b.textContent = "Обновить";
    };
  });

  tbody.querySelectorAll("[data-del]").forEach((b) => {
    b.onclick = async () => {
      if (!confirm("Удалить подписку и её узлы?")) return;
      try {
        await getJSON(`/api/subs/${b.dataset.del}`, { method: "DELETE" });
        toast("Подписка удалена", "success");
        renderSubs();
        tick();
      } catch (e) {
        toast(e.message, "error");
      }
    };
  });
}

async function renderPac() {
  const mode = $("#pac-mode").value;
  const host = ($("#pac-host").value || "").trim();
  const data = await getJSON(`/api/pac?mode=${encodeURIComponent(mode)}&host=${encodeURIComponent(host)}`);
  lastPacData = data;
  $("#pac-text").textContent = data.text;
  $("#pac-hint").textContent = `${data.host} · HTTP :${data.http_port} · SOCKS5 :${data.socks_port}`;
  $("#pac-url").textContent = data.lan_url;
  $("#pac-mdns").textContent = data.mdns_url;
  $("#wpad-url").textContent = data.wpad_urls[0];
  const badge = $("#mdns-badge");
  const mdns = $("#mdns-hint");
  if (data.mdns && data.mdns.active) {
    if (badge) { badge.className = "badge ok"; badge.textContent = "mDNS активен"; }
    mdns.textContent = `${data.mdns.host} · ${data.mdns.service} (${data.mdns.type}, порт ${data.web_port})`;
  } else {
    if (badge) { badge.className = "badge muted"; badge.textContent = "mDNS не активен"; }
    mdns.textContent = "объявление ещё не запущено (проверьте avahi-daemon)";
  }
  $("#pac-link").href = data.lan_url;
}

let tickingLock = false;

async function tick() {
  if (tickingLock || document.hidden) return;
  tickingLock = true;
  try {
    const st = await getJSON("/api/state");
    lastState = st;
    setStatus(st);
    if (tab === "overview") await renderOverview();
    else if (tab === "conns") await renderConnections();
    else if (tab === "logs") await renderLogs();
    else if (tab === "subs") await renderSubs();
    const lu = $("#last-update");
    if (lu) lu.textContent = "обновлено " + fmtClock(new Date());
  } catch (e) {
    const el = $("#status");
    el.className = "pill off";
    el.textContent = "нет связи с панелью";
    const lu = $("#last-update");
    if (lu) lu.textContent = "ошибка связи с панелью";
  } finally {
    tickingLock = false;
  }
}

function setTab(name, updateHash = true) {
  if (!TABS.includes(name)) name = "overview";
  tab = name;
  $$(".tab[data-tab]").forEach((x) => x.classList.toggle("active", x.dataset.tab === name));
  TABS.forEach((t) => {
    const sec = $("#tab-" + t);
    if (sec) sec.classList.toggle("hidden", t !== name);
  });
  if (updateHash && location.hash !== "#" + name) {
    history.replaceState(null, "", "#" + name);
  }
  if (name === "pac") renderPac().catch((e) => toast(e.message, "error"));
  tick();
}

$$(".tab[data-tab]").forEach((b) => {
  b.onclick = () => setTab(b.dataset.tab);
});

window.addEventListener("hashchange", () => {
  const h = (location.hash || "").slice(1);
  if (TABS.includes(h) && h !== tab) setTab(h, false);
});

$$(".seg[data-level]").forEach((b) => {
  b.onclick = () => {
    logLevel = b.dataset.level;
    $$(".seg[data-level]").forEach((x) => x.classList.toggle("active", x === b));
    renderLogs().catch((e) => toast(e.message, "error"));
  };
});

$("#btn-start").onclick = async () => {
  const btn = $("#btn-start");
  btn.disabled = true;
  try {
    await getJSON("/api/core/start", { method: "POST" });
    toast("Ядро запущено", "success");
    await tick();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    btn.disabled = false;
  }
};

$("#btn-stop").onclick = async () => {
  if (!confirm("Остановить ядро Xray и TUN? Прокси перестанет работать.")) return;
  try {
    await getJSON("/api/core/stop", { method: "POST" });
    toast("Ядро и TUN остановлены", "warn");
    await tick();
  } catch (e) {
    toast(e.message, "error");
  }
};

async function tunAction(path, body) {
  try {
    await getJSON(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    toast(body ? "TUN включён" : "TUN выключен", "success");
    await tick();
  } catch (e) {
    toast(e.message, "error");
  }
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
    toast(e.target.checked ? "Автопереключение включено" : "Автопереключение выключено", "success");
    tick();
  } catch (err) {
    e.target.checked = !e.target.checked;
    toast(err.message, "error");
  }
};

$("#btn-pac-build").onclick = () => renderPac().catch((e) => toast(e.message, "error"));
$("#pac-mode").onchange = () => renderPac().catch((e) => toast(e.message, "error"));
$("#pac-host").addEventListener("change", () => renderPac().catch((e) => toast(e.message, "error")));

$("#btn-pac-copy").onclick = async () => {
  const text = $("#pac-url").textContent;
  const ok = await copyText(text);
  toast(ok ? "URL PAC скопирован" : "Не удалось скопировать: " + text, ok ? "success" : "error");
};

$("#btn-pac-copy-text").onclick = async () => {
  const text = $("#pac-text").textContent;
  const ok = await copyText(text);
  toast(ok ? "Текст PAC скопирован" : "Не удалось скопировать текст PAC", ok ? "success" : "error");
};

$("#btn-clear-logs").onclick = async () => {
  try {
    await getJSON("/api/logs", { method: "DELETE" });
    await renderLogs();
    toast("Логи очищены", "success");
  } catch (e) {
    toast(e.message, "error");
  }
};

$("#btn-add-sub").onclick = async () => {
  const url = $("#sub-url").value.trim();
  const name = $("#sub-name").value.trim();
  if (!url) {
    toast("Введите URL подписки", "warn");
    return;
  }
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
    toast("Загружено узлов: " + r.nodes, "success");
    renderSubs();
    tick();
  } catch (e) {
    toast(e.message, "error");
  }
  btn.disabled = false;
  btn.textContent = "Добавить";
};

setupChartHover();
setTab((location.hash || "").slice(1) || "overview", false);
setInterval(tick, 2500);
document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
window.addEventListener("resize", () => { if (tab === "overview") drawChart(chartData, chartHover); });
