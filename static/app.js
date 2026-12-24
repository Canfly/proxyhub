import { getJSON, postJSON, readPreference, savePreference, setPassword } from "./api.js";
import { ask } from "./dialogs.js";
import { mountRoute } from "./connection-route.js";
import { mountTrafficChart } from "./traffic-chart.js";
import { mountServices } from "./services-page.js";

const $ = (s) => document.querySelector(s);
const $$ = (s) => document.querySelectorAll(s);

const TITLES = { overview: "Подключение", nodes: "Узлы", conns: "Соединения", services: "Сервисы", logs: "Логи", subs: "Подписки", pac: "Другие устройства", settings: "Настройки" };
const TABS = Object.keys(TITLES);
let tab = "overview";
let logLevel = "";
let chartData = [];
let lastState = {};
let nextCatalogRequest = 0;
let nodeData = null;
let nodesSignature = "";
let quickSignature = "";
let activeSelection = false;
let settingBusy = false;
let trafficPeriod = readPreference("traffic_period", 30);
let trafficRequest = null;
let trafficLoaded = false;
let trafficLoadedAt = 0;
const storedFavorites = readPreference("favorites", []);
const favorites = new Set(Array.isArray(storedFavorites) ? storedFavorites : []);
const route = mountRoute({ onRefresh: () => tick(true) });
try { localStorage.removeItem("proxyhub_pass"); } catch { /* storage is optional */ }

const fmtRate = (n) => {
  n = n || 0;
  if (n >= 1e9) return (n / 1e9).toFixed(2) + " ГБ/с";
  if (n >= 1e6) return (n / 1e6).toFixed(1) + " МБ/с";
  if (n >= 1e3) return (n / 1e3).toFixed(0) + " КБ/с";
  return n + " Б/с";
};

const fmtTime = (ts) => new Date(ts * 1000).toLocaleTimeString("ru-RU", { hour12: false });
const fmtClock = (d) => d.toLocaleTimeString("ru-RU", { hour12: false });
const chart = mountTrafficChart($("#chart"), $("#chart-tip"), fmtRate, fmtTime);

const fmtDur = (sec) => {
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return sec + " с";
  if (sec < 3600) return Math.floor(sec / 60) + " мин";
  return Math.floor(sec / 3600) + " ч " + Math.floor((sec % 3600) / 60) + " мин";
};

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const services = mountServices({ esc, fmtDur });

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

function setStatus(state) {
  const el = $("#status");
  el.className = "pill on";
  el.textContent = state.demo ? "Демо · без реального трафика" : "Панель на связи";
  $("#retry-auth").classList.add("hidden");
  route.accept(state);
  for (const checkbox of [$("#auto-switch"), $("#settings-auto")]) {
    if (!settingBusy) checkbox.checked = Boolean(state.auto_switch);
    checkbox.disabled = settingBusy;
  }
  $("#settings-tun").textContent = state.demo ? "TUN имитируется в демо." : state.tun.running ? "TUN работает." : state.tun.installed ? "TUN настроен, но выключен." : "TUN не настроен.";
  $("#settings-auth").textContent = `${state.auth_required ? "Панель защищена паролем." : "Пароль панели не задан."} Доступ к SOCKS5 и HTTP через локальную сеть не защищён этим паролем.`;
  $("#node-impact").textContent = state.core_running ? "Смена узла кратковременно прерывает текущие соединения." : "Выбранный узел сохранится для следующего подключения.";
  $("#m-down").textContent = state.core_running ? fmtRate(state.traffic.down) : "—";
  $("#m-up").textContent = state.core_running ? fmtRate(state.traffic.up) : "—";
  const up = $("#footer-uptime");
  if (up) up.textContent = fmtDur(state.uptime || 0);
  const fa = $("#footer-auth");
  if (fa) fa.textContent = state.auth_required ? "🔒 пароль включён" : "";
}

async function loadTraffic() {
  trafficRequest?.abort();
  const request = new AbortController();
  trafficRequest = request;
  try {
    const points = await getJSON(`/api/traffic?minutes=${trafficPeriod}`, { signal: request.signal });
    if (trafficRequest !== request || tab !== "overview") return;
    chartData = points;
    trafficLoaded = true;
    trafficLoadedAt = Date.now();
    chart.update(chartData, trafficPeriod);
  } finally {
    if (trafficRequest === request) trafficRequest = null;
  }
}

function updateTraffic(point) {
  if (!trafficLoaded || !point || point.ts <= (chartData.at(-1)?.ts ?? 0)) return;
  const cutoff = Date.now() / 1000 - trafficPeriod * 60;
  if (point.ts < cutoff) return;
  const step = Math.max(2, trafficPeriod * 60 / 600);
  if (point.ts - (chartData.at(-1)?.ts ?? 0) < step) return;
  chartData = [...chartData.filter((sample) => sample.ts >= cutoff), point].slice(-620);
  chart.update(chartData, trafficPeriod);
}

function renderQuick(state) {
  const alternatives = state.alternatives ?? [];
  const signature = JSON.stringify(alternatives.map(({tag, delay_ms}) => [tag, delay_ms]));
  if (quickSignature === signature) return;
  quickSignature = signature;
  const wrapper = $("#quick-nodes");
  const focused = wrapper.contains(document.activeElement) ? document.activeElement.dataset.select : null;
  wrapper.innerHTML = alternatives.map((node) => `<div class="quick-row"><strong>${esc(node.tag)}</strong><span class="chip">${esc(node.protocol)}</span><span class="mono">${esc(node.delay_ms)} мс</span><button class="small ghost" data-select="${esc(node.tag)}">Выбрать</button></div>`).join("") || '<p class="panel-sub">Пока нет свежих замеров. Откройте список узлов, чтобы проверить доступность.</p>';
  if (focused) focusControl(wrapper, "select", focused);
}

function renderNodes() {
  const data = nodeData;
  if (!data) return;
  const total = data.nodes.length;
  const probeButton = $("#nodes-probe");
  probeButton.disabled = !data.can_probe || !total || data.catalog_pending > 0;
  probeButton.textContent = data.catalog_pending ? `Осталось: ${data.catalog_pending}` : "Проверить все";
  const tbody = $("#nodes");
  const filter = ($("#nodes-filter").value || "").trim().toLowerCase();
  const favoriteOnly = $("#only-favorites").checked;
  const visible = data.nodes.filter((n) =>
    (!favoriteOnly || favorites.has(n.tag)) && (!filter ||
    String(n.tag || "").toLowerCase().includes(filter) ||
    String(n.server || "").toLowerCase().includes(filter) ||
    String(n.protocol || "").toLowerCase().includes(filter))
  );
  const sort = ($("#nodes-sort") || {}).value || "default";
  if (sort === "delay") {
    visible.sort((a, b) => (a.delay_ms ?? 1e9) - (b.delay_ms ?? 1e9));
  } else if (sort === "name") {
    visible.sort((a, b) => String(a.tag).localeCompare(String(b.tag)));
  }
  const count = $("#nodes-count");
  if (count) count.textContent = filter || favoriteOnly ? `${visible.length} из ${total}` : `${total}`;
  $("#nodes-empty").classList.toggle("hidden", total > 0);
  const signature = JSON.stringify([data.selected, lastState.core_running, visible.map((node) => [node.tag, node.protocol, node.server, node.port, node.delay_ms, node.ok, Boolean(node.measured_at), favorites.has(node.tag)])]);
  if (signature === nodesSignature) return;
  nodesSignature = signature;
  const focused = tbody.contains(document.activeElement) ? { ...document.activeElement.dataset } : {};
  const scroll = tbody.closest(".table-wrap");
  const scrollTop = scroll.scrollTop;
  tbody.innerHTML = visible.map((n) => {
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
    const selectedLabel = lastState.core_running ? "Текущий" : "Выбран";
    const favorite = favorites.has(n.tag);
    return `<tr class="${active ? "active-row" : offline ? "offline" : ""}">
      <td><div class="tag-cell"><span class="name">${esc(n.tag)}${active ? ` <span class="badge muted">${selectedLabel}</span>` : ""}</span></div></td>
      <td><span class="chip">${esc(n.protocol)}</span></td>
      <td class="mono node-server">${esc(n.server)}:${esc(n.port)}</td>
      <td>${badge}</td>
      <td class="right"><div class="cell-actions"><button class="icon-action ghost" data-favorite="${esc(n.tag)}" aria-label="Избранное: ${esc(n.tag)}" aria-pressed="${favorite}">${favorite ? "★" : "☆"}</button><button class="small ghost" data-history="${esc(n.tag)}">История</button><button class="small ghost" data-select="${esc(n.tag)}" ${active ? "disabled" : ""}>${active ? selectedLabel : "Выбрать"}</button></div></td></tr>`;
  }).join("") || (total ? '<tr><td colspan="5" class="empty-cell">По выбранным фильтрам ничего не найдено</td></tr>' : '');
  scroll.scrollTop = scrollTop;
  for (const [key, value] of Object.entries(focused)) focusControl(tbody, key, value);
}

function focusControl(container, key, value) {
  const replacement = Array.from(container.querySelectorAll("button")).find((button) => button.dataset[key] === value);
  if (replacement?.disabled) $("#nodes-filter").focus({ preventScroll: true });
  else replacement?.focus({ preventScroll: true });
}

async function updateCatalog(signal) {
  const data = await getJSON("/api/nodes", { signal });
  if (tab !== "nodes") return;
  nodeData = data;
  renderNodes();
  const bounds = $("#nodes-panel").getBoundingClientRect();
  if (!document.hidden && bounds.top < window.innerHeight && bounds.bottom > 0 && data.can_probe && data.nodes.length && Date.now() >= nextCatalogRequest) {
    nextCatalogRequest = Date.now() + 10000;
    getJSON("/api/nodes/probe", { method: "POST" }).catch(() => {});
  }
}

let connectionItems = [];
let connectionSignature = "";

async function renderConnections(signal) {
  connectionItems = await getJSON("/api/connections?limit=100", { signal });
  paintConnections();
}

function paintConnections() {
  const filter = $("#conns-filter").value.trim().toLowerCase();
  const items = connectionItems.filter((item) => `${item.dest} ${item.outbound}`.toLowerCase().includes(filter));
  const signature = JSON.stringify(items);
  if (connectionSignature === signature) return;
  connectionSignature = signature;
  const tbody = $("#conns");
  const scroll = tbody.closest(".table-wrap");
  const scrollTop = scroll.scrollTop;
  tbody.innerHTML = "";
  const cnt = $("#conns-count");
  if (cnt) cnt.textContent = String(items.length);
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
    tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">${filter ? "По запросу ничего не найдено" : "Соединений пока нет"}</td></tr>`;
  }
  scroll.scrollTop = scrollTop;
}

let logItems = [];

async function renderLogs(signal) {
  const q = logLevel ? `?level=${logLevel}&limit=300` : "?limit=300";
  const items = await getJSON("/api/logs" + q, { signal });
  if (q !== (logLevel ? `?level=${logLevel}&limit=300` : "?limit=300")) return;
  logItems = items;
  paintLogs();
}

function paintLogs() {
  const filter = $("#logs-filter").value.trim().toLowerCase();
  const items = logItems.filter((event) => event.msg.toLowerCase().includes(filter));
  const box = $("#logs");
  const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
  const cnt = $("#logs-count");
  if (cnt) cnt.textContent = String(items.length);
  const markup = items
    .slice()
    .reverse()
    .map((e) => `<div class="log-line ${esc(e.level)}"><span class="log-time">${fmtTime(e.ts)}</span><span class="log-level">${esc(e.level)}</span><span class="log-msg">${esc(e.msg)}</span></div>`)
    .join("") || '<p class="empty-cell">Нет событий для отображения</p>';
  if (box.innerHTML !== markup && box.dataset.rendered !== markup) {
    box.dataset.rendered = markup;
    box.innerHTML = markup;
    if (atBottom) box.scrollTop = box.scrollHeight;
  }
}

async function renderSubs(signal) {
  const items = await getJSON("/api/subs", { signal });
  const tbody = $("#subs");
  tbody.innerHTML = "";
  for (const s of items) {
    const tr = document.createElement("tr");
    tr.className = s.enabled ? "" : "disabled-row";
    tr.innerHTML = `
      <td>${esc(s.name)}</td>
      <td class="mono">${esc(s.url_masked)}</td>
      <td class="num">${esc(s.node_count)}</td>
      <td>${s.updated_at ? fmtTime(s.updated_at) : "—"}</td>
      <td><span class="badge ${s.enabled ? "ok" : "muted"}">${s.enabled ? "включена" : "отключена"}</span></td>
      <td class="right"><div class="cell-actions">
        <button class="small ghost" data-refresh="${s.id}">Обновить</button>
        <button class="small ghost" data-toggle="${s.id}" data-enabled="${s.enabled ? "1" : "0"}">${s.enabled ? "Отключить" : "Включить"}</button>
        <button class="small danger" data-del="${s.id}">Удалить</button>
      </div></td>`;
    tbody.appendChild(tr);
  }
  if (!items.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Подписок нет</td></tr>';
  }

  tbody.querySelectorAll("[data-toggle]").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      const enabled = b.dataset.enabled !== "1";
      try {
        const r = await postJSON(`/api/subs/${b.dataset.toggle}/enabled`, { enabled });
        toast(r.warning || (enabled ? "Подписка включена" : "Подписка отключена"), r.warning ? "warn" : "success");
        await renderSubs();
        tick(true);
      } catch (e) {
        toast(e.message, "error");
        b.disabled = false;
      }
    };
  });

  tbody.querySelectorAll("[data-refresh]").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      b.textContent = "Обновление…";
      try {
        const r = await getJSON(`/api/subs/${b.dataset.refresh}/refresh`, { method: "POST" });
        toast(r.warning || "Подписка обновлена: узлов — " + r.nodes, r.warning ? "warn" : "success");
        await renderSubs();
        tick(true);
      } catch (e) {
        toast(e.message, "error");
      }
      b.disabled = false;
      b.textContent = "Обновить";
    };
  });

  tbody.querySelectorAll("[data-del]").forEach((b) => {
    b.onclick = async () => {
      if (!await ask({ title: "Удалить подписку?", message: "Её узлы тоже удалятся. Если это последняя подписка, подключение остановится.", action: "Удалить" })) return;
      try {
        const result = await getJSON(`/api/subs/${b.dataset.del}`, { method: "DELETE" });
        toast(result.warning || "Подписка удалена", result.warning ? "warn" : "success");
        await renderSubs();
        tick(true);
      } catch (e) {
        toast(e.message, "error");
      }
    };
  });
}

let pacRequest;

async function renderPac() {
  pacRequest?.abort();
  const request = new AbortController();
  pacRequest = request;
  const mode = $("#pac-mode").value;
  const host = ($("#pac-host").value || "").trim();
  let data;
  try {
    data = await getJSON(`/api/pac?mode=${encodeURIComponent(mode)}&host=${encodeURIComponent(host)}`, { signal: request.signal });
  } catch (error) {
    if (error.name === "AbortError") return;
    throw error;
  }
  if (pacRequest !== request || tab !== "pac") return;
  $("#pac-text").textContent = data.text;
  $("#pac-hint").textContent = !data.lan_proxy
    ? "Прокси для других устройств сейчас недоступен."
    : !data.lan_panel ? "Прокси доступен напрямую. Для получения PAC/WPAD нужно открыть доступ к панели."
    : `${data.host} · HTTP :${data.http_port} · SOCKS5 :${data.socks_port}`;
  $("#http-address").textContent = `${data.host}:${data.http_port}`;
  $("#socks-address").textContent = `${data.host}:${data.socks_port}`;
  $("#lan-note").textContent = "Прокси в локальной сети работают без пароля. Не открывайте эти порты в интернет.";
  $("#pac-url").textContent = data.lan_url;
  $("#pac-mdns").textContent = data.mdns_url;
  $("#wpad-url").textContent = data.wpad_urls[data.mdns?.active ? 0 : 1];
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

let tickRequest;
let pageNeedsLoad = true;

async function tick(force = false) {
  if (document.hidden || (tickRequest && !force)) return;
  tickRequest?.abort();
  const request = new AbortController();
  const { signal } = request;
  tickRequest = request;
  let reachedPanel = false;
  try {
    const st = await getJSON("/api/dashboard", { signal });
    if (signal.aborted) return;
    reachedPanel = true;
    lastState = st;
    setStatus(st);
    if (!initialSettingsLoaded) {
      initialSettingsLoaded = true;
      if (tab !== "settings") refreshSettings();
      checkUpdatesWhenActive();
    }
    if (tab === "overview") {
      renderQuick(st);
      if (!trafficRequest && (!trafficLoaded || Date.now() - trafficLoadedAt > 120000)) await loadTraffic();
      updateTraffic(st.traffic_point);
    } else if (tab === "nodes") await updateCatalog(signal);
    else if (tab === "conns" && (pageNeedsLoad || !$("#conns-pause").checked)) await renderConnections(signal);
    else if (tab === "services") await services.refresh(signal);
    else if (tab === "logs" && (pageNeedsLoad || !$("#logs-pause").checked)) await renderLogs(signal);
    else if (tab === "subs" && pageNeedsLoad) await renderSubs(signal);
    else if (tab === "pac" && pageNeedsLoad) await renderPac();
    if (signal.aborted) return;
    pageNeedsLoad = false;
    const lu = $("#last-update");
    if (lu) lu.textContent = "обновлено " + fmtClock(new Date());
  } catch (e) {
    if (signal.aborted || e.name === "AbortError") return;
    if (reachedPanel && e.status !== 401) {
      if (pageNeedsLoad) toast(e.message, "error");
      pageNeedsLoad = false;
      return;
    }
    route.disconnect();
    $("#settings-auto").disabled = true;
    const el = $("#status");
    el.className = "pill off";
    el.textContent = e.status === 401 ? "Требуется пароль" : "Нет связи с панелью";
    $("#retry-auth").classList.toggle("hidden", e.status !== 401);
    const lu = $("#last-update");
    if (lu) lu.textContent = "Данные не обновляются";
  } finally {
    if (tickRequest === request) tickRequest = null;
  }
}

function setTab(name, updateHash = true) {
  if (!TABS.includes(name)) name = "overview";
  const changed = tab !== name;
  if (changed) {
    window.scrollTo(0, 0);
    trafficRequest?.abort();
    pacRequest?.abort();
  }
  tab = name;
  pageNeedsLoad = true;
  $("#page-title").textContent = TITLES[name];
  $$("nav [data-tab]").forEach((item) => {
    const selected = item.dataset.tab === name;
    item.classList.toggle("active", selected);
    if (selected) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  });
  $("#more").classList.toggle("active", !["overview", "nodes", "subs"].includes(name));
  TABS.forEach((t) => {
    const sec = $("#tab-" + t);
    if (sec) sec.classList.toggle("hidden", t !== name);
  });
  if (updateHash && location.hash !== "#" + name) {
    history.pushState(null, "", "#" + name);
  }
  setMore(false);
  if (changed) $("#page-title").focus({ preventScroll: true });
  if (name === "overview" && trafficLoaded) chart.resize();
  if (name === "services") services.resize();
  if (name === "settings") { refreshAbout(); refreshSettings(); }
  tick(true);
}

function setMore(open) {
  $("#more").setAttribute("aria-expanded", String(open));
  $("#more-nav").classList.toggle("hidden", !open);
  if (open) $("#more-nav button").focus();
}

$("#more").onclick = () => setMore($("#more-nav").classList.contains("hidden"));
$("#more-nav").onkeydown = (event) => {
  if (event.key === "Escape") { setMore(false); $("#more").focus(); }
};
$$("nav [data-tab]").forEach((b) => {
  b.onclick = () => setTab(b.dataset.tab);
});

window.addEventListener("hashchange", () => {
  const h = (location.hash || "").slice(1);
  const next = TABS.includes(h) ? h : "overview";
  if (next !== tab) setTab(next, false);
});

$$(".seg[data-level]").forEach((b) => {
  b.onclick = () => {
    logLevel = b.dataset.level;
    $$(".seg[data-level]").forEach((x) => x.classList.toggle("active", x === b));
    renderLogs().catch((e) => toast(e.message, "error"));
  };
});

$("#retry-auth").onclick = async () => {
  const password = await ask({ title: "Пароль панели", message: "Пароль хранится только до перезагрузки этой страницы.", action: "Войти", needsPassword: true });
  if (!password) return;
  setPassword(password);
  await tick(true);
  if (tab === "settings") { refreshAbout(); refreshSettings(); }
};

for (const selector of ["#nodes-filter", "#nodes-sort", "#only-favorites"]) {
  $(selector).addEventListener(selector === "#nodes-filter" ? "input" : "change", renderNodes);
}

if (![5, 30, 60, 1440].includes(trafficPeriod)) trafficPeriod = 30;
$("#traffic-period").value = trafficPeriod;
$("#traffic-period").onchange = () => {
  trafficPeriod = Number($("#traffic-period").value);
  savePreference("traffic_period", trafficPeriod);
  trafficLoaded = false;
  chartData = [];
  chart.update(chartData, trafficPeriod);
  loadTraffic().catch((error) => { if (error.name !== "AbortError") toast(error.message, "error"); });
};

async function handleNodeClick(event) {
  const button = event.target.closest("button");
  if (!button) return;
  const { select, favorite, history } = button.dataset;
  if (favorite !== undefined) {
    if (favorites.has(favorite)) favorites.delete(favorite);
    else favorites.add(favorite);
    savePreference("favorites", [...favorites]);
    renderNodes();
  } else if (history !== undefined) {
    try {
      const entries = await getJSON(`/api/nodes/${encodeURIComponent(history)}/history`);
      const message = entries.slice(-8).reverse().map((item) => `${fmtTime(item.ts)} · ${item.ok ? `${item.delay_ms} мс` : "нет ответа"}`).join("\n");
      await ask({ title: history, message: message || "За последний час замеров нет.", action: "Закрыть" });
    } catch (error) { toast(error.message, "error"); }
  } else if (select !== undefined && !activeSelection) {
    activeSelection = true;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    try {
      const success = await route.select(select);
      if (success) toast(`Выбран узел: ${select}`, "success");
      else toast($("#route-error").textContent || "Не удалось сменить узел", "error");
    } finally {
      activeSelection = false;
      button.disabled = lastState.selected === select;
      button.removeAttribute("aria-busy");
    }
  }
}

$("#nodes").addEventListener("click", handleNodeClick);
$("#quick-nodes").addEventListener("click", handleNodeClick);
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
async function changeAutoSwitch(event) {
  if (settingBusy) return;
  settingBusy = true;
  const enabled = event.target.checked;
  $("#auto-switch").disabled = $("#settings-auto").disabled = true;
  try {
    await postJSON("/api/settings", { auto_switch: enabled });
    toast(enabled ? "Авторезерв включён" : "Авторезерв выключен", "success");
  } catch (err) {
    event.target.checked = !enabled;
    toast(err.message, "error");
  } finally {
    settingBusy = false;
    await tick(true);
  }
}
$("#auto-switch").onchange = $("#settings-auto").onchange = changeAutoSwitch;
$("#conns-filter").addEventListener("input", paintConnections);
$("#logs-filter").addEventListener("input", paintLogs);
for (const selector of ["#conns-pause", "#logs-pause"]) {
  $(selector).onchange = () => { if (!$(selector).checked) tick(true); };
}
$("#btn-copy-logs").onclick = async () => {
  const text = $("#logs").innerText;
  toast(await copyText(text) ? "События скопированы" : "Не удалось скопировать события");
};
$$("[data-copy]").forEach((button) => {
  button.onclick = async () => {
    const text = document.getElementById(button.dataset.copy).textContent;
    if (text) toast(await copyText(text) ? "Адрес скопирован" : "Не удалось скопировать адрес");
  };
});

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
  if (!await ask({ title: "Очистить логи?", message: "Сохранённые события панели будут удалены.", action: "Очистить" })) return;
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
    toast(r.warning || "Загружено узлов: " + r.nodes, r.warning ? "warn" : "success");
    await renderSubs();
    tick(true);
  } catch (e) {
    toast(e.message, "error");
  }
  btn.disabled = false;
  btn.textContent = "Добавить";
};

setInterval(() => tick(), 2500);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) tick(true);
  else { tickRequest?.abort(); trafficRequest?.abort(); pacRequest?.abort(); }
});
window.addEventListener("resize", () => {
  if (tab === "overview") chart.resize();
  if (tab === "services") services.resize();
});

// --- подготовка приложения (ядра, TUN, ярлык) и локальная сеть ---
const setupState = { busy: false, timer: null, lastKey: "" };

function renderSetup(st) {
  const banner = $("#setup-banner");
  if (!banner) return;
  const settings = lastSettings || {};
  const needsCores = !st.demo && !st.cores_ready;
  const needsTun = !st.demo && st.cores_ready && !st.tun_installed;
  const show = st.error || st.busy || needsCores || needsTun;
  banner.classList.toggle("hidden", !show);
  banner.classList.toggle("error", Boolean(st.error));
  $("#setup-cores").classList.toggle("hidden", st.busy || !needsCores);
  $("#setup-retry").classList.toggle("hidden", !st.error || st.busy);
  $("#setup-tun-btn").classList.toggle("hidden", !needsTun || st.busy);
  $("#setup-shortcut-btn").classList.toggle("hidden", Boolean(st.demo) || !st.desktop_supported);
  $("#setup-progress").classList.toggle("hidden", !st.busy || !st.progress);
  if (st.busy && st.progress && st.progress.total) {
    $("#setup-bar").style.width = Math.min(100, Math.round(st.progress.done * 100 / st.progress.total)) + "%";
  }
  let text = st.message || (needsCores ? "Скачайте ядра Xray и sing-box — после этого можно подключить подписку и включить прокси." : "Всё готово.");
  if (needsTun && !st.busy) text += " При желании настройте TUN, чтобы пускать через прокси весь трафик компьютера.";
  if (st.error) text += " " + st.error;
  $("#setup-status").textContent = text;
  if (settings.web_host === "0.0.0.0") $("#setup-hint").textContent = "• доступ из локальной сети включён";
}

async function refreshSetup() {
  let st;
  try { st = await getJSON("/api/install/status"); }
  catch { return; }
  renderSetup(st);
  const key = [st.cores_ready, st.tun_installed, st.busy, st.error].join("|");
  if (setupState.lastKey && setupState.lastKey !== key && !st.busy && !st.error && st.cores_ready) {
    toast(st.tun_installed ? "TUN настроен" : "Ядра установлены", "success");
  }
  setupState.lastKey = key;
  if (st.busy) {
    if (!setupState.timer) setupState.timer = setInterval(refreshSetup, 700);
  } else if (setupState.timer) {
    clearInterval(setupState.timer);
    setupState.timer = null;
    tick(true);
  }
}

async function startCores(directory = null) {
  try {
    await postJSON("/api/install/cores/install" + (directory ? "?directory=" + encodeURIComponent(directory) : ""), {});
    refreshSetup();
  } catch (e) {
    toast(e.message, "error");
  }
}

$("#setup-cores").onclick = () => startCores();
$("#setup-retry").onclick = () => startCores();
$("#setup-copy").onclick = async () => {
  const dir = ($("#setup-dir").value || "").trim();
  if (!dir) { toast("Укажите каталог с файлами ядер", "warn"); return; }
  try {
    const r = await postJSON("/api/install/cores/copy", { directory: dir });
    toast(r.message || "Готово", "success");
    refreshSetup();
  } catch (e) { toast(e.message, "error"); }
};

async function installTun() {
  const btn = $("#settings-tun-install");
  btn.disabled = true;
  toast("Запрашиваем права администратора…", "info");
  try {
    const r = await postJSON("/api/install/tun", {});
    toast(r.message || "TUN настроен", "success");
  } catch (e) {
    toast(e.message, "error");
  }
  btn.disabled = false;
  refreshSetup();
  tick(true);
}
$("#setup-tun-btn").onclick = installTun;
$("#settings-tun-install").onclick = installTun;

async function createShortcut() {
  try {
    const r = await postJSON("/api/install/shortcuts", {});
    toast("Ярлык создан: " + (r.paths || []).join(", "), "success");
  } catch (e) { toast(e.message, "error"); }
}
$("#settings-shortcut").onclick = createShortcut;
$("#setup-shortcut-btn").onclick = createShortcut;

let initialSettingsLoaded = false;
let updateRequest = false;
let nextUpdatePoll = 0;
function renderUpdates(info) {
  const toggle = $("#updates-auto");
  toggle.checked = info.enabled;
  toggle.disabled = false;
  const time = info.checked_at ? " Последняя проверка " + new Date(info.checked_at * 1000).toLocaleString("ru-RU") : "";
  const summary = {
    demo: "В демо обновления не проверяются.",
    error: "Не удалось проверить обновления.",
    no_release: "Опубликованного выпуска пока нет.",
    current: "Новой версии ProxyHub нет.",
    available: "Доступен ProxyHub " + info.version + ".",
  }[info.status] || "Обновления ещё не проверялись.";
  const components = Object.entries(info.components || {}).map(([name, version]) => name + " " + version).join(", ");
  $("#updates-status").textContent = summary + time + (components ? " В выпуске: " + components + "." : "");
  $("#updates-notes").textContent = info.notes || "";
  const link = $("#updates-release");
  link.classList.toggle("hidden", !info.url);
  if (info.url) link.href = info.url;
}
async function checkUpdates(manual) {
  if (updateRequest) return;
  updateRequest = true;
  const button = $("#updates-check");
  button.disabled = true;
  if (manual) $("#updates-status").textContent = "Проверяем обновления…";
  try {
    const info = await postJSON("/api/updates/check", { manual });
    renderUpdates(info);
    if (info.status === "available" && readPreference("notified_update", "") !== info.version) {
      savePreference("notified_update", info.version);
      toast("Доступен ProxyHub " + info.version);
    }
  } catch (error) {
    if (manual) $("#updates-status").textContent = error.message;
  } finally {
    button.disabled = false;
    updateRequest = false;
  }
}
function checkUpdatesWhenActive() {
  if (document.hidden || Date.now() < nextUpdatePoll) return;
  nextUpdatePoll = Date.now() + 60_000;
  checkUpdates(false);
}
setInterval(() => { if (initialSettingsLoaded) checkUpdatesWhenActive(); }, 60_000);
$("#updates-check").onclick = () => checkUpdates(true);
$("#updates-auto").onchange = async (event) => {
  const toggle = event.currentTarget;
  toggle.disabled = true;
  try {
    await postJSON("/api/settings", { updates_enabled: toggle.checked });
    if (toggle.checked) checkUpdates(false);
  } catch (error) {
    toggle.checked = !toggle.checked;
    toast(error.message, "error");
  } finally {
    toggle.disabled = false;
  }
};

async function refreshAbout() {
  const status = $("#about-status");
  status.textContent = "Получаем сведения об установке…";
  try {
    const info = await getJSON("/api/about");
    const component = (name) => {
      const row = info.components[name];
      return row.version || ({ missing: "Не установлен", demo: "Демо", unknown: "Версия неизвестна" }[row.status]);
    };
    const rows = [
      ["ProxyHub", info.version],
      ["Система", [info.system, info.architecture].filter(Boolean).join(" ")],
      ["Тип запуска", info.demo ? "Демо" : info.frozen ? "Готовая сборка" : "Из исходников"],
      ["Xray", component("xray")],
      ["sing-box", component("sing-box")],
      ["Состояние Xray", info.core_running ? "Запущен" : "Остановлен"],
      ["TUN", info.demo ? "Демо" : info.tun_running ? "Работает" : info.tun_installed ? "Настроен" : "Не настроен"],
    ];
    $("#about-details").replaceChildren(...rows.flatMap(([label, value]) => {
      const term = document.createElement("dt");
      const description = document.createElement("dd");
      term.textContent = label;
      description.textContent = value;
      return [term, description];
    }));
    const button = $("#about-copy");
    button.disabled = false;
    button.onclick = async () => {
      const copied = await copyText(rows.map(([label, value]) => label + " — " + value).join("\n"));
      toast(copied ? "Сведения скопированы" : "Не удалось скопировать сведения");
    };
    status.textContent = "";
  } catch (error) {
    status.textContent = error.message;
  }
}

$("#diagnose-connection").onclick = async () => {
  const button = $("#diagnose-connection");
  const result = $("#diagnose-result");
  button.disabled = true;
  result.textContent = "Проверяем подключение…";
  try {
    const data = await postJSON("/api/diagnostics/connection", {});
    const lines = [
      data.core_running ? "Xray работает" : "Xray остановлен",
      data.node_selected ? "Узел выбран" : "Выберите узел",
      data.mode === "proxy" ? "TUN не требуется в режиме прокси"
        : data.tun_running ? "TUN работает" : "TUN не работает. Проверьте системный режим.",
      {
        ok: "Ответ через текущий прокси: " + data.route.primary + " мс",
        partial: "Дополнительный адрес ответил за " + data.route.secondary + " мс. Основной адрес недоступен.",
        failed: "Оба адреса недоступны. Проверьте резервный узел.",
        changed: "Подключение изменилось. Повторите проверку.",
        skipped: data.demo ? "Сетевая проверка пропущена в демо." : "Запустите прокси для проверки адресов.",
      }[data.route.status],
    ];
    result.textContent = lines.join("\n");
  } catch (error) {
    result.textContent = error.message;
  } finally {
    button.disabled = false;
  }
};

let proxyLanSaving = false;
let proxyLanPromptShown = false;
function renderProxyLan(settings) {
  const local = $("#proxy-lan-local");
  const share = $("#proxy-lan-share");
  const status = $("#proxy-lan-status");
  local.disabled = proxyLanSaving || (!settings.proxy_lan_prompt && !settings.proxy_lan);
  share.disabled = proxyLanSaving || settings.proxy_lan;
  const actual = settings.proxy_lan_running === true ? "Другие устройства могут использовать прокси."
    : settings.proxy_lan_running === false ? "Работающий прокси доступен только на этом компьютере."
    : "Сетевой доступ работающего прокси не подтверждён.";
  const next = settings.proxy_lan_prompt ? "Выберите доступ после обновления."
    : settings.proxy_lan ? "Сохранён доступ для других устройств." : "Сохранён доступ только с этого компьютера.";
  status.textContent = actual + " " + next + (settings.proxy_lan_restart_required
    ? " Чтобы применить настройку, отключите и снова подключите прокси." : "");
}
async function setProxyLan(enabled) {
  if (proxyLanSaving) return;
  proxyLanSaving = true;
  if (lastSettings) renderProxyLan(lastSettings);
  try {
    ++settingsRequest;
    lastSettings = await postJSON("/api/settings/proxy-lan", { enabled });
  } catch (error) {
    toast(error.message, "error");
  } finally {
    proxyLanSaving = false;
    if (lastSettings) renderProxyLan(lastSettings);
    refreshSettings();
  }
}
$("#proxy-lan-local").onclick = () => setProxyLan(false);
$("#proxy-lan-share").onclick = () => setProxyLan(true);

let lastSettings = null;
let lanDirty = false;
let lanSaving = false;
let settingsRequest = 0;
function markLanDirty(dirty) {
  lanDirty = dirty;
  $("#settings-lan-cancel").classList.toggle("hidden", !dirty);
}
async function refreshSettings() {
  const request = ++settingsRequest;
  let st;
  try { st = await getJSON("/api/settings"); } catch { return; }
  if (request !== settingsRequest || lanSaving) return;
  lastSettings = st;
  renderProxyLan(st);
  if (st.proxy_lan_prompt && !proxyLanPromptShown) {
    const dialog = $("#proxy-lan-dialog");
    if (!$("#action-dialog").open) {
      proxyLanPromptShown = true;
      dialog.returnValue = "";
      dialog.showModal();
      dialog.addEventListener("close", () => {
        if (dialog.returnValue === "local" || dialog.returnValue === "share") {
          setProxyLan(dialog.returnValue === "share");
        }
      }, { once: true });
    }
  }
  if (request !== settingsRequest || lanDirty) return;
  $("#settings-lan-hint").textContent = st.web_restart_required
    ? (st.web_lan_running ? "Панель пока доступна из сети." : "Панель пока доступна только на этом компьютере.") +
      " Перезапустите панель, чтобы применить настройку."
    : "Для доступа к панели из локальной сети нужен пароль.";
  const lan = $("#settings-lan");
  if (lan) {
    lan.checked = Boolean(st.lan_access);
    $("#settings-lan-password").classList.toggle("hidden", !lan.checked && !st.password_required);
  }
}
$("#settings-lan").addEventListener("change", () => {
  markLanDirty(true);
  $("#settings-lan-password").classList.toggle("hidden", !$("#settings-lan").checked && !lastSettings?.password_required);
});
$("#settings-lan-password").addEventListener("input", () => markLanDirty(true));
$("#settings-lan-cancel").onclick = () => {
  $("#settings-lan-password").value = "";
  markLanDirty(false);
  refreshSettings();
};
async function saveLan(enabled, password) {
  if (lanSaving) return;
  ++settingsRequest;
  lanSaving = true;
  const controls = ["#settings-lan", "#settings-lan-password", "#settings-lan-save", "#settings-lan-cancel"];
  for (const selector of controls) $(selector).disabled = true;
  try {
    const r = await postJSON("/api/settings/lan", { enabled, password: password || null });
    $("#settings-lan-password").value = "";
    toast(enabled ? "Доступ из сети включён. Перезапустите ProxyHub, чтобы применить." : "Доступ из сети выключен. Перезапустите ProxyHub, чтобы применить.", "success");
    lastSettings = r;
    markLanDirty(false);
    if (r.password_required && password) { setPassword(password); tick(true); }
  } catch (e) { toast(e.message, "error"); }
  finally {
    lanSaving = false;
    for (const selector of controls) $(selector).disabled = false;
    refreshSettings();
  }
}
$("#settings-lan-save").onclick = () => {
  const enabled = $("#settings-lan").checked;
  const password = ($("#settings-lan-password").value || "").trim();
  if (enabled && !password && !lastSettings?.password_required) {
    toast("Задайте пароль панели для доступа из сети", "warn");
    return;
  }
  saveLan(enabled, password);
};

setInterval(() => { if (tab === "settings") { refreshSettings(); refreshSetup(); } }, 4000);
setInterval(refreshSetup, 15000);
refreshSetup();
refreshSettings();

setTab((location.hash || "").slice(1) || "overview", false);
