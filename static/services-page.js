import { getJSON } from "./api.js";

export function mountServices({ esc, fmtDur }) {
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => document.querySelectorAll(selector);
  let svcSelected = null;
  let svcData = null;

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

  async function renderServices(signal) {
    const d = await getJSON("/api/services", { signal });
    const snapshotKey = (data) => JSON.stringify(data && { ...data, panel: { ...data.panel, uptime: 0 } });
    if (snapshotKey(d) === snapshotKey(svcData)) return;
    const focused = $("#tab-services").contains(document.activeElement) ? document.activeElement.dataset.svc : null;
    const wasInList = $("#svc-list").contains(document.activeElement);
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
    if (focused) Array.from((wasInList ? list : diagram).querySelectorAll("[data-svc]")).find((item) => item.dataset.svc === focused)?.focus({ preventScroll: true });
  }

  $("#tab-services").addEventListener("click", (ev) => {
    const el = ev.target.closest ? ev.target.closest("[data-svc]") : null;
    if (!el || !el.closest("#tab-services")) return;
    svcSelected = el.dataset.svc;
    if (svcData) {
      $$(".svc-card[data-svc]").forEach((x) => x.classList.toggle("selected", x.dataset.svc === svcSelected));
      const detail = $("#svc-detail");
      if (detail) detail.innerHTML = svcDetailHtml(svcData, svcSelected);
      $$(".svc-list-item[data-svc]").forEach((x) => x.classList.toggle("selected", x.dataset.svc === svcSelected));
    }
  });
  $("#tab-services").addEventListener("keydown", (ev) => {
    if (ev.key !== "Enter" && ev.key !== " ") return;
    const el = ev.target.closest ? ev.target.closest("#svc-diagram [data-svc]") : null;
    if (!el) return;
    ev.preventDefault();
    el.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
  return {
    refresh: renderServices,
    resize() { if (svcData) drawSvcLinks(svcData); },
  };
}
