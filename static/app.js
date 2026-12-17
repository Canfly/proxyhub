const $ = (s) => document.querySelector(s);
const $$ = (s) => document.querySelectorAll(s);

const TABS = ["overview", "conns", "services", "logs", "subs", "pac"];
let tab = "overview";
let logLevel = "";
let chartData = [];
let lastPacData = null;
let lastState = {};
let authAsked = false;
let chartHover = null;
let svcSelected = null;
let svcData = null;
let nextCatalogRequest = 0;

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
    el.textContent = "включён";
  } else {
    el.className = "badge " + (t.installed ? "muted" : "bad");
    el.textContent = t.installed ? "выключен" : "не настроен";
  }
  const card = $("#m-tun");
  if (card) card.textContent = t.running ? "Весь трафик" : (t.installed ? "выключен" : "не настроен");
  const hint = $("#tun-hint");
  if (hint) hint.classList.toggle("hidden", !!t.installed);
  const needCore = !state.core_running;
  const btnAll = $("#btn-tun-all");
  const btnStop = $("#btn-tun-stop");
  if (btnAll) btnAll.disabled = !t.installed || needCore || !!t.running;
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
  const online = data.nodes.filter((n) => n.ok === true).length;
  const mNodes = $("#m-nodes");
  if (mNodes) mNodes.textContent = `${online} / ${total}`;
  const probeButton = $("#nodes-probe");
  probeButton.disabled = !data.can_probe || !total || data.catalog_pending > 0;
  probeButton.textContent = data.catalog_pending ? `Осталось: ${data.catalog_pending}` : "Проверить все";
  const panelBounds = $("#nodes-panel").getBoundingClientRect();
  if (tab === "overview" && !document.hidden && data.can_probe && total &&
      panelBounds.bottom > 0 && panelBounds.top < window.innerHeight && Date.now() >= nextCatalogRequest) {
    nextCatalogRequest = Date.now() + 10000;
    getJSON("/api/nodes/probe", { method: "POST" }).catch(() => {});
  }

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
    let badge = `<span class="placeholder-badge">${n.measured_at ? "замер устарел" : "нет замера"}</span>`;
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
      <td title="${n.measured_at ? `Замер ${fmtDur(Date.now() / 1000 - n.measured_at)} назад` : ""}">${badge}</td>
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

const svcCut = (s, n = 34) => {
  s = String(s ?? "");
  return s.length > n ? s.slice(0, n - 1) + "…" : s;
};

function svcStatusText(status) {
  return { on: "работает", warn: "ожидает / выключено", off: "недоступно", info: "информация" }[status] || status;
}

const SVC_ICONS = {
  local_apps: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
  lan_clients: '<circle cx="12" cy="12" r="8"/><path d="M4 12h16M12 4c2.5 2.5 2.5 13.5 0 16M12 4c-2.5 2.5-2.5 13.5 0 16"/>',
  tun: '<path d="M4 12h16M8 8l-4 4 4 4M16 8l4 4-4 4"/>',
  xray: '<rect x="7" y="7" width="10" height="10" rx="2"/><path d="M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3"/>',
  node: '<rect x="4" y="4" width="16" height="7" rx="2"/><rect x="4" y="13" width="16" height="7" rx="2"/><path d="M8 7.5h.01M8 16.5h.01"/>',
  internet: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
  subscription: '<path d="M12 3v12m0 0l-4-4m4 4l4-4M4 20h16"/>',
  panel: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
  storage: '<ellipse cx="12" cy="6" rx="7" ry="3"/><path d="M5 6v6c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6"/>',
  desktop: '<rect x="3" y="4" width="18" height="14" rx="2"/><path d="M3 8h18"/>',
};

function svcModel(d) {
  const p = d.panel || {};
  const c = d.core || {};
  const t = d.tun || {};
  const sel = d.selected || {};
  const coreOn = !!c.running;
  const tunOn = !!t.running;
  const tunState = !t.installed ? "off" : (tunOn ? "on" : "warn");
  const nodeStatus = coreOn ? (sel.tag ? (sel.ok || sel.delay_ms != null ? "on" : "warn") : "warn") : "warn";
  const delay = sel.delay_ms != null ? `${sel.delay_ms} мс` : "нет данных";
  const nodes = [
    {
      id: "local_apps", title: "Приложения ОС", status: tunOn ? "on" : "warn",
      kv: [["поток", "весь трафик ОС"], ["исключения", "LAN · Xray"]],
    },
    {
      id: "lan_clients", title: "Клиенты LAN", status: coreOn ? "on" : "warn",
      chips: [`SOCKS5 :${c.socks_port ?? 2080}`, `HTTP :${c.http_port ?? 2081}`, "PAC", "WPAD", "mDNS"],
    },
    {
      id: "tun", title: "TUN (sing-box)", status: tunState,
      kv: [["интерфейс", t.iface || "proxyhub0"], ["сервис", t.service || "proxyhub-tun"], ["выход", `SOCKS :${c.socks_port ?? 2080}`], ["режим", "весь трафик"]],
    },
    {
      id: "xray", title: "Ядро Xray", status: coreOn ? "on" : "off",
      chips: [`SOCKS5 :${c.socks_port ?? 2080}`, `HTTP :${c.http_port ?? 2081}`, `API :${c.api_port ?? 10085}`, `пробы :${c.probe_base ?? 21000}+`],
      kv: [["узел", svcCut(sel.tag || "не выбран", 24)], ["конфиг", "data/xray.json"], ["логи", "xray.log · access.log"]],
    },
    {
      id: "node", title: "VPN-узел", status: nodeStatus,
      hero: svcCut(sel.tag || "не выбран", 27),
      heroSub: sel.tag ? `${sel.protocol || "proxy"} · ${svcCut(sel.server, 24)}:${sel.port ?? ""}` : "выберите узел",
      kv: [["задержка", delay], ["ответ", sel.tag ? (sel.ok ? "да" : "нет") : "—"]],
    },
    {
      id: "internet", title: "Интернет", status: coreOn ? "info" : "off",
      note: "Сайты и сервисы. Трафик приложений и LAN-клиентов выходит только через VPN-узел.",
    },
    {
      id: "subscription", title: "Подписки", status: (d.subs || 0) > 0 ? "on" : "warn",
      kv: [["подписок", String(d.subs || 0)], ["узлов", String(d.nodes || 0)], ["HWID", "data/hwid"]],
      note: "URL / vless:// · Happ",
    },
    {
      id: "panel", title: "Панель ProxyHub", status: "on",
      chips: [`UI :${p.web_port ?? 8090}`, "PAC / WPAD", "mDNS / Avahi", "SQLite", "watchdog"],
      kv: [["автопереключение", p.auto_switch ? "включено" : "выключено"], ["пароль", p.auth ? "включён" : "выключен"], ["uptime", fmtDur(p.uptime || 0)]],
      note: "Управляет Xray и TUN, следит за watchdog и перезапускает ядро при сбоях.",
    },
    {
      id: "storage", title: "Файлы и сервисы", status: "info",
      chips: ["proxyhub.db", "xray.json", "tun.json", "xray.log", "access.log", "tun.log"],
      kv: [["юниты", "proxyhub · proxyhub-tun"], ["скрипты", "desktop.sh · stop.sh"]],
      note: "Логи Xray и sing-box транслируются во вкладку «Логи».",
    },
  ];
  const edges = [
    { from: "local_apps", to: "tun", toSide: "left", toF: 0.42, kind: "data", live: tunOn },
    { from: "lan_clients", to: "xray", fromSide: "right", fromF: 0.35, toSide: "bottom", toF: 0.28, kind: "data", live: coreOn, label: "SOCKS5 / HTTP" },
    { from: "tun", to: "xray", fromF: 0.32, kind: "data", live: tunOn && coreOn },
    { from: "xray", to: "node", fromF: 0.3, kind: "data", live: coreOn && !!sel.tag },
    { from: "node", to: "internet", kind: "data", live: coreOn },
    { from: "panel", fromSide: "top", fromF: 0.42, to: "tun", toSide: "bottom", toF: 0.56, kind: "control", live: !!t.installed, label: "tun.json · systemctl" },
    { from: "tun", fromSide: "bottom", fromF: 0.84, to: "panel", toSide: "top", toF: 0.72, kind: "log", live: tunOn, label: "tun.log →" },
    { from: "panel", fromSide: "top", fromF: 0.62, to: "xray", toSide: "bottom", toF: 0.72, kind: "control", live: coreOn || !!c.wanted, label: "xray.json · API · логи" },
    { from: "subscription", to: "panel", toSide: "left", toF: 0.28, kind: "control", live: (d.subs || 0) > 0 },
    { from: "panel", to: "storage", kind: "info", live: true },
    { from: "panel", fromSide: "left", fromF: 0.03, to: "lan_clients", toSide: "bottom", toF: 0.62, kind: "info", live: true },
  ];
  return { nodes, edges };
}

function svcCardHtml(n) {
  const parts = [];
  if (n.hero) parts.push(`<div class="svc-hero"><b>${esc(n.hero)}</b>${n.heroSub ? `<span>${esc(n.heroSub)}</span>` : ""}</div>`);
  if (n.chips && n.chips.length) parts.push(`<div class="svc-chips">${n.chips.map((x) => `<span class="svc-chip">${esc(x)}</span>`).join("")}</div>`);
  if (n.kv && n.kv.length) parts.push(`<div class="svc-facts">${n.kv.map(([k, v]) => `<div><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("")}</div>`);
  if (n.note) parts.push(`<div class="svc-note">${esc(n.note)}</div>`);
  const icon = SVC_ICONS[n.id] || "";
  return `<div class="svc-card ${n.status}${svcSelected === n.id ? " selected" : ""}" data-svc="${esc(n.id)}" tabindex="0" role="button" aria-label="${esc(n.title)}">
    <div class="svc-card-head">
      <span class="svc-icon"><svg viewBox="0 0 24 24" aria-hidden="true">${icon}</svg></span>
      <span class="svc-card-title">${esc(n.title)}</span>
      <span class="svc-state-dot ${n.status}" title="${esc(svcStatusText(n.status))}"></span>
    </div>
    <div class="svc-card-body">${parts.join("")}</div>
  </div>`;
}

function svcMapHtml(d) {
  const { nodes } = svcModel(d);
  const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
  const dataIds = ["local_apps", "tun", "xray", "node", "internet", "lan_clients"];
  const controlIds = ["subscription", "panel", "storage"];
  return `<svg class="svc-links" aria-hidden="true"></svg>
    <div class="svc-label-layer" aria-hidden="true"></div>
    <div class="svc-plane">
      <div class="svc-plane-title"><span>Плоскость данных</span></div>
      <div class="svc-grid svc-grid-data">
        ${dataIds.map((id) => svcCardHtml(byId[id])).join("")}
        <div class="svc-bypass">
          <b>Прямой обход TUN</b>
          <span>локальная сеть · private-адреса · сам процесс Xray → direct, без выхода через VPN-узел</span>
        </div>
      </div>
    </div>
    <div class="svc-plane">
      <div class="svc-plane-title"><span>Управление и состояние</span></div>
      <div class="svc-grid svc-grid-control">
        ${controlIds.map((id) => svcCardHtml(byId[id])).join("")}
      </div>
    </div>`;
}

function svcAnchor(el, side, f, origin) {
  const r = el.getBoundingClientRect();
  const x = r.left - origin.left;
  const y = r.top - origin.top;
  if (side === "right") return { x: x + r.width, y: y + r.height * f };
  if (side === "left") return { x, y: y + r.height * f };
  if (side === "top") return { x: x + r.width * f, y };
  return { x: x + r.width * f, y: y + r.height };
}

function drawSvcLinks(d) {
  const map = $("#svc-diagram");
  if (!map || !d) return;
  const svg = map.querySelector(".svc-links");
  if (!svg) return;
  const origin = map.getBoundingClientRect();
  const w = map.offsetWidth;
  const h = map.offsetHeight;
  svg.setAttribute("width", w);
  svg.setAttribute("height", h);
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  const card = (id) => map.querySelector(`.svc-card[data-svc="${id}"]`);
  const { edges } = svcModel(d);
  const markers = `
    <defs>
      <marker id="svc-arr-data" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#5b97ff"/></marker>
      <marker id="svc-arr-control" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#9b84ff"/></marker>
      <marker id="svc-arr-log" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#2dd4a7"/></marker>
      <marker id="svc-arr-info" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#8194b3"/></marker>
    </defs>`;
  const parts = [markers];
  const labels = [];
  const labelLayer = map.querySelector(".svc-label-layer");
  for (const e of edges) {
    const a = card(e.from), b = card(e.to);
    if (!a || !b) continue;
    const fromSide = e.fromSide || "right";
    const toSide = e.toSide || "left";
    const p1 = svcAnchor(a, fromSide, e.fromF ?? 0.5, origin);
    const p2 = svcAnchor(b, toSide, e.toF ?? 0.5, origin);
    const dx = p2.x - p1.x, dy = p2.y - p1.y;
    const bend = (side, p) => {
      if (side === "right") return { x: p.x + Math.max(28, Math.abs(dx) * 0.45), y: p.y };
      if (side === "left") return { x: p.x - Math.max(28, Math.abs(dx) * 0.45), y: p.y };
      if (side === "top") return { x: p.x, y: p.y - Math.max(24, Math.abs(dy) * 0.45) };
      return { x: p.x, y: p.y + Math.max(24, Math.abs(dy) * 0.45) };
    };
    const c1 = bend(fromSide, p1);
    const c2 = bend(toSide, p2);
    const path = `M ${p1.x.toFixed(1)} ${p1.y.toFixed(1)} C ${c1.x.toFixed(1)} ${c1.y.toFixed(1)}, ${c2.x.toFixed(1)} ${c2.y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
    const mid = (t) => {
      const mt = 1 - t;
      return {
        x: mt*mt*mt*p1.x + 3*mt*mt*t*c1.x + 3*mt*t*t*c2.x + t*t*t*p2.x,
        y: mt*mt*mt*p1.y + 3*mt*mt*t*c1.y + 3*mt*t*t*c2.y + t*t*t*p2.y,
      };
    };
    const m = mid(e.labelT ?? 0.5);
    if (e.label) {
      labels.push(`<span class="svc-edge-pill ${esc(e.kind || "data")}${e.live ? "" : " dim"}" style="left:${m.x.toFixed(1)}px;top:${m.y.toFixed(1)}px">${esc(e.label)}</span>`);
    }
    parts.push(`<g class="svc-link ${esc(e.kind || "data")}${e.live ? "" : " dim"}">
      <path d="${path}" marker-end="url(#svc-arr-${esc(e.kind || "data")})"/>
    </g>`);
  }
  svg.innerHTML = parts.join("");
  if (labelLayer) labelLayer.innerHTML = labels.join("");
}

function svcDetailHtml(d, id) {
  const p = d.panel || {};
  const c = d.core || {};
  const t = d.tun || {};
  const sel = d.selected || {};
  const disc = d.discovery || {};
  const rows = [];
  let title = "Карта сервисов";
  let desc = "Нажмите на любой блок на схеме, чтобы увидеть его состояние, пути и связи.";
  let status = "info";
  const add = (k, v) => rows.push([k, v]);
  const yes = (v) => (v ? "да" : "нет");
  if (id === "local_apps") {
    title = "Приложения ОС";
    status = t.running ? "on" : "warn";
    desc = "Системный трафик перехватывается TUN-интерфейсом proxyhub0 (sing-box) и передаётся в Xray через SOCKS 127.0.0.1:2080.";
    add("TUN", t.running ? "включён" : (t.installed ? "выключен" : "не настроен"));
    add("Интерфейс", t.iface || "proxyhub0");
    add("Исключения", "локальная сеть, процесс Xray → direct");
  } else if (id === "lan_clients") {
    title = "Клиенты в локальной сети";
    status = c.running ? "on" : "warn";
    desc = "Другие устройства узнают адрес прокси через PAC/WPAD/mDNS и подключаются к SOCKS5 или HTTP-порту Xray напрямую.";
    add("SOCKS5", `0.0.0.0:${c.socks_port ?? 2080}`);
    add("HTTP", `0.0.0.0:${c.http_port ?? 2081}`);
    add("PAC URL", `http://${d.lan_ip}:${p.web_port ?? 8090}/pac?mode=all`);
    add("WPAD", `http://${d.lan_ip}:${p.web_port ?? 8090}/wpad.dat`);
    add("mDNS", `${disc.host || "proxyhub.local"} · ${disc.service || "ProxyHub"} (${disc.type || "_http._tcp"})`);
    add("mDNS активен", yes(disc.active));
  } else if (id === "tun") {
    title = "TUN-вход (sing-box)";
    status = !t.installed ? "off" : (t.running ? "on" : "warn");
    desc = "sing-box создаёт системный TUN-интерфейс и отправляет весь трафик (кроме LAN и самого Xray) в SOCKS5 Xray.";
    add("Установлен", yes(t.installed));
    add("Запущен", yes(t.running));
    add("Бинарник", t.available ? "bin/sing-box найден" : "не найден");
    add("Сервис", `${t.service || "proxyhub-tun"} (systemd, root)`);
    add("Конфиг", t.config || "data/tun.json");
    add("Лог", t.log || "data/tun.log");
    add("Лимит лога", `${t.log_max_mb ?? 5} МБ`);
    add("Автозапуск", yes(t.wanted));
  } else if (id === "xray") {
    title = "Ядро Xray";
    status = c.running ? "on" : "off";
    desc = "Один процесс Xray принимает SOCKS5/HTTP и пробные подключения, а весь пользовательский трафик отправляет через выбранный VPN-узел.";
    add("Запущен", yes(c.running));
    add("PID", c.pid ?? "—");
    add("Бинарник", c.binary || "bin/xray");
    add("Конфиг", c.config || "data/xray.json");
    add("SOCKS5", `0.0.0.0:${c.socks_port ?? 2080}`);
    add("HTTP", `0.0.0.0:${c.http_port ?? 2081}`);
    add("API", `127.0.0.1:${c.api_port ?? 10085}`);
    add("Пробы", `порты ${c.probe_base ?? 21000}+ · ${c.probe_count ?? 0} узлов`);
    add("Логи", `${c.log || "data/xray.log"} · data/access.log`);
    add("Должен быть запущен", yes(c.wanted));
  } else if (id === "node") {
    title = "Активный VPN-узел";
    status = sel.tag ? (sel.ok || sel.delay_ms != null ? "on" : "warn") : "warn";
    desc = "Этот outbound стоит первым в конфиге Xray; через него идёт пользовательский трафик.";
    add("Узел", sel.tag || "не выбран");
    add("Протокол", sel.protocol || "—");
    add("Сервер", sel.server ? `${sel.server}:${sel.port}` : "—");
    add("Задержка", sel.delay_ms != null ? `${sel.delay_ms} мс` : "нет данных");
    add("Ответил", sel.tag ? yes(sel.ok) : "—");
  } else if (id === "internet") {
    title = "Интернет";
    status = c.running ? "info" : "off";
    desc = "Конечная точка назначения. Трафик приложений ОС и LAN-клиентов выходит сюда только через выбранный VPN-узел.";
  } else if (id === "panel") {
    title = "Панель ProxyHub (FastAPI)";
    status = "on";
    desc = "Центр управления: раздаёт UI, API, PAC/WPAD и mDNS, хранит подписки в SQLite, генерирует конфиги и следит за ядром и TUN.";
    add("Веб-панель / API", `0.0.0.0:${p.web_port ?? 8090}`);
    add("Время работы", fmtDur(p.uptime || 0));
    add("Пароль", yes(p.auth));
    add("Автопереключение", yes(p.auto_switch));
    add("SQLite", p.db || "data/proxyhub.db");
    add("Каталог данных", p.data_dir || "data");
    add("mDNS", disc.active ? "активен" : "не активен");
  } else if (id === "storage") {
    title = "Файлы и сервисы";
    status = "info";
    desc = "Всё состояние ProxyHub хранится локально в data/; TUN запускается отдельным systemd-сервисом с правами root.";
    add("БД", "data/proxyhub.db");
    add("Конфиги", "data/xray.json · data/tun.json");
    add("Логи", "data/xray.log · data/access.log · data/tun.log");
    add("PID", "data/xray.pid · data/server.pid");
    add("Секреты", "data/hwid (HWID для подписок)");
    add("Systemd", "proxyhub.service (user) · proxyhub-tun.service (system)");
  } else if (id === "subscription") {
    title = "Источники подписок";
    status = (d.subs || 0) > 0 ? "on" : "warn";
    desc = "Панель загружает подписки с заголовками Happ и HWID, разбирает узлы и пересобирает конфиг Xray.";
    add("Подписок", String(d.subs || 0));
    add("Узлов", String(d.nodes || 0));
    add("Форматы", "URL подписки, vless://, vmess://, trojan://, ss://, JSON Xray");
    add("HWID", "data/hwid");
  } else if (id === "desktop") {
    title = "Desktop-окно";
    status = "info";
    desc = "Ярлык открывает панель отдельным окном Chromium. При закрытии окна скрипт останавливает панель, Xray и TUN.";
    add("URL", `http://127.0.0.1:${p.web_port ?? 8090}/`);
    add("Запуск", "scripts/desktop.sh");
    add("Остановка", "scripts/stop.sh");
  }
  const body = rows.map(([k, v]) => `<div class="svc-kv"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("");
  return `
    <div class="svc-detail-head">
      <div>
        <div class="svc-detail-title">${esc(title)}</div>
        <div class="panel-sub">${esc(desc)}</div>
      </div>
      <span class="badge ${status === "on" ? "ok" : status === "off" ? "bad" : status === "warn" ? "mid" : "muted"}">${esc(svcStatusText(status))}</span>
    </div>
    ${rows.length ? `<div class="svc-kv-list">${body}</div>` : ""}`;
}

function svcFlowsHtml(d) {
  const c = d.core || {};
  const t = d.tun || {};
  const p = d.panel || {};
  const sel = d.selected || {};
  const flows = [
    ["TUN-трафик", `Приложения ОС → proxyhub0 (sing-box) → SOCKS5 127.0.0.1:${c.socks_port ?? 2080} → Xray → ${sel.tag || "выбранный узел"} → Интернет.`,
      t.running ? "on" : "warn", t.running ? "активен" : "TUN выключен"],
    ["SOCKS5 / HTTP", `Клиенты (в том числе из LAN) → Xray :${c.socks_port ?? 2080} и :${c.http_port ?? 2081} → выбранный outbound → VPN-узел.`,
      c.running ? "on" : "off", c.running ? "ядро работает" : "ядро остановлено"],
    ["PAC / WPAD / mDNS", `Устройства LAN → http://${d.lan_ip}:${p.web_port ?? 8090}/pac или /wpad.dat; Avahi публикует ${(d.discovery || {}).host || "proxyhub.local"}.`,
      (d.discovery || {}).active ? "on" : "warn", (d.discovery || {}).active ? "объявлен" : "не активен"],
    ["Управление Xray", `Панель → data/xray.json → запуск/остановка процесса Xray; выбор узла и обновление подписки перезапускают ядро.`,
      c.running ? "on" : "warn", c.running ? "xray запущен" : "ожидает запуска"],
    ["Управление TUN", `Панель → data/tun.json → sudo -n systemctl restart ${t.service || "proxyhub-tun"}; при падении Xray watchdog выключает TUN.`,
      t.running ? "on" : "warn", t.running ? "TUN запущен" : (t.installed ? "выключен" : "не установлен")],
    ["Мониторинг и логи", `Xray API :${c.api_port ?? 10085} (StatsService), data/xray.log, data/access.log и data/tun.log → панель → вкладки «Обзор», «Соединения», «Логи».`,
      "info", "поток запущен"],
    ["Подписки", `Сервер подписки (заголовки Happ, x-hwid) → панель → SQLite (data/proxyhub.db) → узлы → новый data/xray.json.`,
      (d.subs || 0) > 0 ? "on" : "warn", `${d.subs || 0} подписок · ${d.nodes || 0} узлов`],
    ["Desktop-окно", `Ярлык → scripts/desktop.sh → Chromium --app :${p.web_port ?? 8090}; закрытие окна → scripts/stop.sh останавливает панель, Xray и TUN.`,
      "info", "UI"],
  ];
  return flows.map(([title, text, status, badge]) => `
    <div class="svc-flow ${esc(status)}">
      <div class="svc-flow-head">
        <span class="svc-dot ${esc(status)}"></span>
        <b>${esc(title)}</b>
        <span class="badge ${status === "on" ? "ok" : status === "off" ? "bad" : status === "warn" ? "mid" : "muted"}">${esc(badge)}</span>
      </div>
      <div class="svc-flow-text">${esc(text)}</div>
    </div>`).join("");
}

async function renderServices() {
  const d = await getJSON("/api/services");
  svcData = d;
  const diagram = $("#svc-diagram");
  if (diagram) {
    diagram.innerHTML = svcMapHtml(d);
    drawSvcLinks(d);
  }
  const summary = $("#svc-summary");
  if (summary) {
    const coreOn = !!(d.core && d.core.running);
    const tunOn = !!(d.tun && d.tun.running);
    summary.textContent = `${coreOn ? "Xray ✓" : "Xray выкл"} · ${tunOn ? "TUN ✓" : "TUN выкл"} · ${d.subs || 0} подписок`;
  }
  const detail = $("#svc-detail");
  if (detail) detail.innerHTML = svcDetailHtml(d, svcSelected);
  const list = $("#svc-list");
  if (list) {
    const { nodes } = svcModel(d);
    list.innerHTML = nodes.map((n) => `<button class="svc-list-item ${n.status}${svcSelected === n.id ? " selected" : ""}" data-svc="${esc(n.id)}">
      <span class="svc-dot ${n.status}"></span>
      <span class="svc-list-title">${esc(n.title)}</span>
      <span class="svc-list-state">${esc(svcStatusText(n.status))}</span>
    </button>`).join("");
  }
  const flows = $("#svc-flows");
  if (flows) flows.innerHTML = svcFlowsHtml(d);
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
    else if (tab === "services") await renderServices();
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

$("#btn-tun-all").onclick = () => tunAction("/api/tun/start");
$("#btn-tun-stop").onclick = () => tunAction("/api/tun/stop");

$("#nodes-filter").addEventListener("input", () => renderOverview().catch(() => {}));
$("#nodes-sort").onchange = () => renderOverview().catch(() => {});
$("#nodes-probe").onclick = async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const { pending } = await getJSON("/api/nodes/probe?full=true", { method: "POST" });
    button.textContent = pending ? `Осталось: ${pending}` : "Проверить все";
    if (!pending) button.disabled = false;
  } catch (error) {
    button.disabled = false;
    toast(error.message, "error");
  }
};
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
    toast("Введите URL подписки или vless://…", "warn");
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
window.addEventListener("resize", () => {
  if (tab === "overview") drawChart(chartData, chartHover);
  if (tab === "services" && svcData) drawSvcLinks(svcData);
});
document.addEventListener("click", (ev) => {
  const el = ev.target.closest ? ev.target.closest("[data-svc]") : null;
  if (!el || !el.closest("#tab-services")) return;
  svcSelected = el.dataset.svc;
  if (tab === "services" && svcData) {
    $$(".svc-card[data-svc]").forEach((x) => x.classList.toggle("selected", x.dataset.svc === svcSelected));
    const detail = $("#svc-detail");
    if (detail) detail.innerHTML = svcDetailHtml(svcData, svcSelected);
    $$(".svc-list-item[data-svc]").forEach((x) => x.classList.toggle("selected", x.dataset.svc === svcSelected));
  }
});
document.addEventListener("keydown", (ev) => {
  if (ev.key !== "Enter" && ev.key !== " ") return;
  const el = ev.target.closest ? ev.target.closest("#svc-diagram [data-svc]") : null;
  if (!el) return;
  ev.preventDefault();
  el.dispatchEvent(new MouseEvent("click", { bubbles: true }));
});
