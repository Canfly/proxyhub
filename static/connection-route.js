import { postJSON } from "./api.js";

export function describeRoute(snapshot, pending, offline, mode) {
  if (offline) return ["offline", "Нет связи с панелью", "Последние данные могут быть устаревшими. Состояние подключения неизвестно."];
  if (pending) return ["pending", pending, "Ждём подтверждения от панели."];
  if (!snapshot) return ["loading", "Получаем состояние…", "Панель подключается к локальному сервису."];
  if (!snapshot.core_running) {
    if (snapshot.core_wanted) return ["warning", "Xray недоступен", "Панель пытается восстановить подключение. Подключиться можно и вручную."];
    if (!snapshot.nodes) return ["idle", "Нет узлов", "Добавьте подписку, чтобы подключиться."];
    return ["idle", "Отключено", "Выберите режим и нажмите «Подключить»."];
  }
  if (mode === "tun" && !snapshot.tun.running) return ["warning", "TUN не работает", "Xray запущен, но трафик всего компьютера через него не направлен."];
  if (!snapshot.health) return ["checking", "Проверяем узел", "Xray запущен, ждём свежий замер выбранного узла."];
  if (!snapshot.health.ok) return ["warning", "Узел не отвечает", "Смените узел или дождитесь авторезерва, если он включён."];
  return ["connected", "Подключено", snapshot.tun.running ? "Через узел идёт трафик системы, кроме локальной сети." : "Через узел идут только приложения с настроенным прокси."];
}

export function mountRoute({ onRefresh }) {
  const route = document.querySelector("#connection-route");
  const control = route.querySelector("#route-mode");
  const power = route.querySelector("#route-power");
  const errorBox = route.querySelector("#route-error");
  let snapshot = null;
  let offline = false;
  let pending = "";
  let chosenMode = "proxy";

  function text(selector, value) {
    const target = route.querySelector(selector);
    if (target.textContent !== value) target.textContent = value;
  }

  function draw() {
    const mode = snapshot?.core_running && !pending ? ((snapshot.tun.running || snapshot.tun_wanted) ? "tun" : "proxy") : chosenMode;
    control.value = mode;
    const [state, title, message] = describeRoute(snapshot, pending, offline, mode);
    route.dataset.state = state;
    route.dataset.core = String(Boolean(snapshot?.core_running));
    text("#route-status", title);
    text("#route-message", message);
    text("#route-action", snapshot?.core_running ? "Отключить" : "Подключить");
    text("#route-node", snapshot?.selected || "Не выбран");
    text("#node-caption", snapshot?.core_running ? "Текущий узел" : "Выбранный узел");
    text("#route-delay", snapshot?.health?.ok ? `${snapshot.health.delay_ms} мс` : "—");
    text("#mode-caption", snapshot && !snapshot.tun.installed ? "TUN не настроен" : mode === "tun" ? "Системный режим · TUN" : "SOCKS5 / HTTP");
    const failover = snapshot?.failover;
    const recentFailover = !offline && failover && Date.now() / 1000 - failover.ts < 60;
    text("#route-note", recentFailover ? `Авторезерв: ${failover.from} не ответил. Выбран ${failover.to}.` : "");
    route.querySelector("#route-note").classList.toggle("hidden", !recentFailover);
    route.querySelector("#route-delay").title = snapshot?.health ? `Замер в ${new Date(snapshot.health.ts * 1000).toLocaleTimeString("ru-RU")}` : "Нет свежего замера";
    route.querySelector("#route-node-link").href = snapshot?.nodes === 0 ? "#subs" : "#nodes";
    text("#route-node-link", snapshot?.nodes === 0 ? "Добавить подписку →" : "Сменить узел →");
    power.disabled = !snapshot || offline || Boolean(pending) || (!snapshot.nodes && !snapshot.core_running);
    control.disabled = !snapshot || offline || Boolean(pending);
    control.options[1].disabled = Boolean(snapshot && !snapshot.tun.installed);
    route.querySelector("#auto-switch").disabled = !snapshot || offline;
  }

  async function command(label, run) {
    if (pending || offline) return false;
    pending = label;
    errorBox.classList.add("hidden");
    draw();
    let success = false;
    try {
      await run();
      success = true;
    } catch (error) {
      errorBox.textContent = error.message;
      errorBox.classList.remove("hidden");
    } finally {
      await onRefresh();
      pending = "";
      draw();
    }
    return success;
  }

  power.onclick = () => snapshot?.core_running
    ? command("Отключаем…", () => postJSON("/api/connection/stop"))
    : command("Подключаем…", () => postJSON("/api/connection/start", { mode: chosenMode }));
  control.onchange = () => {
    chosenMode = control.value;
    if (snapshot?.core_running) {
      command("Меняем режим…", () => postJSON("/api/connection/mode", { mode: chosenMode }));
    } else {
      errorBox.classList.add("hidden");
      draw();
    }
  };

  return {
    accept(next) {
      snapshot = next;
      offline = false;
      if (next.core_running) chosenMode = (next.tun.running || next.tun_wanted) ? "tun" : "proxy";
      draw();
    },
    disconnect() { offline = true; draw(); },
    select(tag) { return command("Меняем узел…", () => postJSON("/api/core/select", { tag })); },
  };
}
