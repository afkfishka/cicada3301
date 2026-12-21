import { cicadaArt, cicadaCompact } from "/ascii.js";
import { createLedPreview } from "/led-preview.js";

const view = document.querySelector("#view");
const notices = document.querySelector("#notices");
const connection = document.querySelector("#connection");
const connectionSymbol = document.querySelector("#connection-symbol");
const logout = document.querySelector("#logout");
const displayMode = location.pathname === "/display";
const kioskMode = location.pathname === "/kiosk";
const teamApi = kioskMode ? "/kiosk/api" : "/api";
const ledPreview = createLedPreview(document.querySelector("main"));

const eventLabels = {
  accepted: "Ответ принят",
  wrong: "Ответ не совпал",
  hint: "Подсказка открыта",
  hint_ready: "Доступна подсказка",
};

let pendingAnswer;
let editing = false;
const expandedTeams = new Set();

function node(tag, attributes = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  element.append(...children);
  return element;
}

function button(text, className = "button", type = "button") {
  return node("button", {type, class: className}, text);
}

function glyph(symbol, className = "glyph") {
  return node("span", {class: className, "aria-hidden": "true"}, symbol);
}

function summaryToggle(label) {
  return node("summary", {}, glyph("[+]", "glyph when-closed"), glyph("[-]", "glyph when-open"), label);
}

function showNotice(message = "", tone = "") {
  const current = notices.firstElementChild;
  if ((!current && !message) || (current?.textContent === message && current.dataset.tone === tone)) return;
  notices.replaceChildren();
  if (message) notices.append(node("p", {class: "notice", "data-tone": tone}, message));
}

function setConnection(online) {
  if (!online) ledPreview.disconnect();
  const next = online ? "Локальный узел доступен" : "Связь потеряна";
  if (connection.textContent !== next) connection.textContent = next;
  connection.parentElement.dataset.online = online;
  connectionSymbol.textContent = online ? "[+]" : "[-]";
}

async function request(path, data) {
  let res;
  try {
    res = await fetch(path, {
      ...(data && {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(data),
      }),
      cache: "no-store",
      signal: AbortSignal.timeout(10000),
    });
  } catch {
    setConnection(false);
    throw new Error("Не удалось связаться с локальным узлом. Проверьте подключение к сети стенда.");
  }
  setConnection(true);
  const body = await res.json().catch(() => null);
  if (!res.ok || !body) {
    const error = new Error(body?.error || "Сервер не подтвердил запрос. Повторите попытку.");
    error.status = res.status;
    throw error;
  }
  if (Object.hasOwn(body, "led")) ledPreview.update(body.led);
  return body;
}

function heading(label, title, description) {
  return node("div", {class: "heading"},
    node("p", {class: "eyebrow"}, glyph("//"), label),
    node("h1", {tabindex: "-1"}, title),
    node("p", {class: "description"}, description));
}

function artwork() {
  function draw(text, className) {
    const parts = text.split(/([#%@*]+)/);
    return node("pre", {class: className}, ...parts.map((part, index) =>
      index % 2 === 0 ? part : node("span", {class: "artwork-bright"}, part)));
  }
  return node("div", {class: "artwork", "aria-hidden": "true"},
    draw(cicadaArt, "artwork-full"), draw(cicadaCompact, "artwork-compact"));
}

function panel(title, className = "panel padded") {
  return node("section", {class: className}, node("h2", {class: "panel-title"}, title));
}

function formatStep(number) {
  return String(number).padStart(2, "0");
}

function route(routes, team) {
  const section = panel("Маршрут", "panel route");
  const list = node("ol", {class: "route-list"});
  for (const step of routes) {
    const active = team && !team.finished && step.number === team.stage;
    const done = team && (team.finished || step.number < team.stage);
    let status = "Закрыт";
    if (done) status = "Пройден";
    else if (active) status = "Текущий этап";
    else if (!team && step.number === 1) status = "После входа";
    const starting = !team && step.number === 1;
    const row = node("li", {},
      glyph(done ? "[+]" : active || starting ? "[>]" : "[ ]", "step-symbol"),
      node("div", {class: "step-content"},
        node("span", {class: "step-title"}, step.title),
        node("span", {class: "step-meta"}, glyph(formatStep(step.number)), status)));
    if (active) row.setAttribute("aria-current", "step");
    if (done) row.dataset.done = "";
    list.append(row);
  }
  section.append(list);
  if (team) {
    section.append(node("p", {class: "route-summary"}, `Ошибки: ${team.errors} · Баллы: ${team.score}`));
  }
  return section;
}

function field(label, type) {
  const input = node("input", {
    id: "terminal-input", name: type === "password" ? "code" : "answer",
    type, required: "", maxlength: 160, autocomplete: "off", autocapitalize: "off", spellcheck: "false",
  });
  const row = node("div", {class: "input-row"}, input);
  const form = node("form", {class: "play-form"},
    node("label", {class: "input-label", for: input.id}, label), row);
  return {input, row, form};
}

function guest(routes) {
  const title = node("span", {}, "Вход ", node("span", {class: "title-accent"}, "в терминал"));
  const intro = heading("Учебный практикум", title, "Исследуйте записи и файлы. Каждый верный ответ открывает следующий этап.");
  const login = node("section", {class: "login", "aria-label": "Войти в терминал"});
  const description = node("p", {id: "login-help", class: "answer-format"}, "Код команды — 6 цифр. Код преподавателя вводится в это же поле.");
  const {input, row, form} = field("Код доступа", "password");
  input.setAttribute("aria-describedby", description.id);
  const submit = button("Подключиться →", "button primary", "submit");
  row.append(submit);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    mutate(submit, "/api/login", {code: input.value}, {focusPage: true});
  });
  login.append(form, description, notices);
  return [
    node("section", {class: "guest-hero"}, node("div", {class: "guest-copy"}, intro, login), artwork()),
    node("div", {class: "guest-route"}, route(routes)),
  ];
}

function localLink(url) {
  const link = new URL(url, location.origin);
  return link.origin === location.origin && link.protocol === location.protocol ? link.href : null;
}

function assetList(assets) {
  const list = node("ul", {class: "assets"});
  for (const asset of assets) {
    const url = localLink(asset.url);
    if (!url) continue;
    const size = asset.bytes < 1024 ? `${asset.bytes} Б` :
      `${(asset.bytes / 1024).toLocaleString("ru", {maximumFractionDigits: 1})} КБ`;
    const format = (asset.name.split(".").at(-1) || "file").toUpperCase();
    const item = node("li", {}, node("div", {class: "asset-row"},
      glyph(`[${format}]`, "asset-format"),
      node("span", {class: "asset-name"}, asset.name, node("span", {class: "asset-size"}, size)),
      node("a", {class: "button quiet", href: url, download: asset.name, "aria-label": `Скачать ${asset.name}`},
        glyph("[v]"), "Скачать")));
    if (asset.sha256) {
      item.append(node("details", {class: "checksum"}, summaryToggle("Контрольная сумма SHA-256"),
        node("code", {}, asset.sha256)));
    }
    list.append(item);
  }
  return list;
}

function files(assets, referenceAssets = []) {
  const section = panel("Материалы этапа", "module-section");
  section.append(assetList(assets));
  if (referenceAssets.length) {
    section.append(node("div", {class: "reference-assets"},
      node("h3", {}, "Запись из предыдущего этапа"), assetList(referenceAssets)));
  }
  return section;
}

function touchKeyboard(input, russian) {
  const keys = node("div", {class: "touch-keys", role: "group", "aria-label": "Экранная клавиатура"});
  function draw() {
    keys.replaceChildren();
    const alphabet = russian ? "йцукенгшщзхъфывапролджэячсмитьбюё" : "QWERTYUIOPASDFGHJKLZXCVBNM";
    for (const char of "1234567890/-" + alphabet + " ") {
      const key = button(char === " " ? "Пробел" : char);
      key.addEventListener("click", () => edit(char));
      keys.append(key);
    }
    const language = button(russian ? "ABC" : "АБВ");
    language.addEventListener("click", () => {
      russian = !russian;
      draw();
      keys.querySelector(".key-language").focus();
    });
    language.classList.add("key-language");
    const backspace = button("Стереть");
    backspace.addEventListener("click", () => edit(""));
    keys.append(language, backspace);
  }
  function edit(char) {
    if (input.readOnly || editing) return;
    const start = input.selectionStart;
    const end = input.selectionEnd;
    if (char && input.value.length - (end - start) >= input.maxLength) return;
    input.setRangeText(char, char || start !== end ? start : Math.max(0, start - 1), end, "end");
  }
  draw();
  return keys;
}

function attempt(team, mission) {
  const section = panel("Проверка ответа", "module-section answer-section");
  const {input, row, form} = field("Ответ", "text");
  if (mission.input) {
    input.setAttribute("aria-describedby", "answer-format");
    form.append(node("p", {class: "answer-format", id: "answer-format"}, mission.input));
  }
  const submit = button("Отправить →", "button primary", "submit");
  row.append(submit);
  function showPending() {
    input.readOnly = Boolean(pendingAnswer);
    if (pendingAnswer) input.value = pendingAnswer.answer;
    submit.textContent = pendingAnswer ? "Повторить отправку →" : "Отправить →";
  }
  showPending();
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!pendingAnswer) {
      const answer = input.value.trim();
      if (!answer) {
        input.focus();
        showNotice("Введите ответ.", "error");
        return;
      }
      const bytes = crypto.getRandomValues(new Uint8Array(16));
      const qid = Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
      pendingAnswer = {qid, revision: team.revision, answer};
    }
    input.readOnly = true;
    await mutate(submit, teamApi + "/answer", pendingAnswer, {answer: true, focusPage: true});
    if (submit.isConnected) showPending();
  });
  if (mission.hint) {
    section.append(node("p", {class: "hint"}, mission.hint));
  } else if (mission.hint_available) {
    const hint = button("Открыть подсказку");
    hint.addEventListener("click", () => mutate(hint, teamApi + "/hint", {revision: team.revision}));
    section.append(hint);
  }
  section.append(form);
  if (kioskMode) section.append(touchKeyboard(input, team.stage === 4));
  section.append(notices);
  return section;
}

function journal(events) {
  const section = panel("Журнал команды", "journal");
  if (!events?.length) {
    section.append(node("p", {}, "Записи появятся после первой отправки ответа."));
    return section;
  }
  const list = node("ol", {class: "events"});
  for (const item of events.slice(0, 8)) {
    const date = eventDate(item.time);
    const time = date.toLocaleTimeString("ru", {hour: "2-digit", minute: "2-digit", second: "2-digit"});
    const tone = item.kind === "accepted" ? "positive" : item.kind === "wrong" ? "negative" : "";
    const symbol = item.kind === "accepted" ? "[+]" : item.kind === "wrong" ? "[-]" : "[?]";
    list.append(node("li", {},
      glyph(symbol, `glyph ${tone}`),
      node("time", {datetime: date.toISOString()}, time),
      node("span", {class: tone}, eventLabels[item.kind] || "Обновление",
        node("span", {class: "event-stage"}, `Этап ${formatStep(item.stage)}`))));
  }
  section.append(list);
  return section;
}

function eventDate(time) {
  return new Date(typeof time === "number" ? time * 1000 : time);
}

function participant({team, mission, routes, events}) {
  const title = team.finished ? "Маршрут завершён" : mission.title;
  const description = team.finished ? "Покажите преподавателю материалы, которые подтверждают ваши решения." : mission.description;
  const label = `${team.name} / ${team.title}`;
  const work = node("div", {class: "work-module"});
  if (team.finished) {
    const summary = panel("Итоги", "module-section");
    summary.append(node("p", {}, `Завершено этапов: ${routes.length}. Баллы: ${team.score}.`), notices);
    work.append(summary);
  } else {
    if (!kioskMode) work.append(files(mission.assets, mission.reference_assets));
    work.append(attempt(team, mission));
  }
  const task = node("div", {class: "task"},
    heading(label, title, description), work);
  if (!team.finished) {
    task.prepend(node("p", {class: "task-index"}, glyph("[>]"), `Этап ${formatStep(team.stage)} / ${formatStep(routes.length)}`));
  }
  return [
    node("div", {class: "workspace"}, task,
      node("aside", {class: "workspace-sidebar", "aria-label": "Состояние прохождения"}, route(routes, team), journal(events))),
  ];
}

function teacher({teams, selected, routes}) {
  const display = node("a", {class: "button", href: "/display", target: "_blank", rel: "noopener"}, "Открыть общий экран ↗");
  const csv = node("a", {class: "button", href: "/api/export"}, "Выгрузить CSV ↓");
  const refresh = button("Обновить");
  refresh.addEventListener("click", () => load({focusPage: true}));
  const toolbar = node("div", {class: "toolbar"},
    node("p", {}, `Команд: ${teams.length} · Завершили: ${teams.filter(({finished}) => finished).length}`),
    refresh, display, csv);
  if (selected !== null) {
    const clear = button("Очистить экран");
    clear.addEventListener("click", () => mutate(clear, "/api/select", {team_id: null}));
    toolbar.append(clear);
  }
  const page = node("div", {class: "teacher"}, toolbar, notices);
  if (!teams.length) page.append(node("p", {}, "Создайте команды на локальном узле."));

  const titles = new Map(routes.map(({number, title}) => [number, title]));
  for (const team of teams) {
    const state = team.finished ? "Маршрут завершён" : titles.get(team.stage);
    const done = Math.min(team.stage - 1, routes.length);
    const select = button(team.id === selected ? "На общем экране" : "Вывести на экран");
    select.disabled = team.id === selected;
    select.addEventListener("click", () => mutate(select, "/api/select", {team_id: team.id}, {
      focusId: `team-${team.id}`,
    }));
    const progress = node("div", {class: "team-progress"},
      glyph("["), glyph("+".repeat(done), "glyph positive"),
      glyph(".".repeat(routes.length - done)), glyph("]"),
      node("span", {}, `${done} / ${routes.length} этапов`));
    const section = node("article", {class: "team-row"},
      node("div", {class: "team-head"},
        node("div", {}, node("h2", {class: "panel-title", id: `team-${team.id}`, tabindex: "-1"}, team.name),
          node("p", {}, team.title)),
        node("div", {class: "team-overview"}, progress, node("p", {}, state)),
        node("p", {class: "team-score"}, `Баллы: ${team.score}`, node("span", {}, `Ошибки: ${team.errors}`)),
        select));
    const stages = node("ol", {class: "records"});
    for (const stage of team.stages) {
      const title = titles.get(stage.number) || `Этап ${stage.number}`;
      const row = node("li", {class: "stage-record"},
        node("strong", {}, `${formatStep(stage.number)} · ${title}`),
        node("span", {}, `Ошибки: ${stage.wrong} · ${stage.hint ? "Подсказка просмотрена" : "Без подсказки"}`));
      if (stage.number < team.stage) {
        const evidence = button(stage.evidence ? "Отменить подтверждение" : "Подтвердить решение");
        evidence.id = `evidence-${team.id}-${stage.number}`;
        evidence.setAttribute("aria-label", `${evidence.textContent}: ${team.name}, ${title}`);
        evidence.addEventListener("click", () => mutate(evidence, "/api/evidence", {
          team_id: team.id, stage: stage.number, confirmed: !stage.evidence,
        }, {focusId: evidence.id}));
        row.append(evidence);
      }
      stages.append(row);
    }
    const details = node("details", {class: "team-details"}, summaryToggle("Решения по этапам"), stages);
    details.open = expandedTeams.has(team.id);
    details.addEventListener("toggle", () => {
      if (details.open) expandedTeams.add(team.id);
      else expandedTeams.delete(team.id);
    });
    section.append(details);
    page.append(section);
  }
  return [
    heading("Панель преподавателя", "Ход практикума", "Выберите команду для общего экрана и отметьте проверенные решения."),
    page,
  ];
}

let teamSnapshot;
function snapshot(state) {
  return JSON.stringify({...state, led: undefined});
}

function render(state) {
  view.dataset.role = state.role;
  teamSnapshot = state.role === "team" ? snapshot(state) : undefined;
  logout.hidden = kioskMode || state.role === "guest";
  if (state.role !== "team") pendingAnswer = undefined;
  const content = state.role === "teacher" ? teacher(state) :
    state.role === "team" ? participant(state) : guest(state.routes);
  view.replaceChildren(...content);
  view.removeAttribute("aria-busy");
}

async function load({focusPage = false} = {}) {
  try {
    render(await request(teamApi + "/state"));
    showNotice();
    if (focusPage) view.querySelector("h1")?.focus();
  } catch (error) {
    if (view.hasAttribute("aria-busy")) {
      view.removeAttribute("aria-busy");
      const retry = button("Повторить подключение", "button primary");
      retry.addEventListener("click", load);
      view.replaceChildren(node("div", {class: "panel padded"}, retry, notices));
    }
    showNotice(error.message, "error");
  }
}

async function mutate(control, path, data, {answer = false, focusPage = false, focusId} = {}) {
  if (editing) return;
  editing = true;
  control.disabled = true;
  showNotice();
  try {
    const result = await request(path, data);
    const state = await request(teamApi + "/state");
    if (answer) pendingAnswer = undefined;
    render(state);
    const message = answer ? {
      accepted: ["Ответ принят.", "success"],
      wrong: ["Ответ не совпал. Проверьте материал и попробуйте ещё раз.", "error"],
      stale: ["Этап уже изменился. Показано текущее состояние команды.", ""],
      finished: ["Команда уже завершила маршрут.", ""],
    }[result.status] : null;
    if (message) showNotice(...message);
    if (focusId) document.getElementById(focusId)?.focus();
    else if (answer && result.status === "wrong") document.querySelector("#terminal-input")?.focus();
    else if (focusPage || !control.isConnected) view.querySelector("h1")?.focus();
  } catch (error) {
    if (answer && error.status >= 400 && error.status < 500) pendingAnswer = undefined;
    const retry = answer && pendingAnswer ? " Повторите отправку из этой формы." : "";
    showNotice(error.message + retry, "error");
  } finally {
    control.disabled = false;
    editing = false;
  }
}

function runDisplay() {
  view.dataset.role = "display";
  const displayHeading = node("div", {class: "display-heading"},
    heading("Общий экран", "Ожидание данных", "Экран обновится при подключении к локальному узлу."));
  const statusSymbol = glyph("[ ]", "display-symbol");
  const status = node("p", {class: "display-status", role: "status", hidden: ""});
  const timeline = node("div", {class: "display-route", hidden: ""});
  let signature;
  view.replaceChildren(displayHeading, node("div", {class: "display-readout"}, statusSymbol, status), timeline);
  view.removeAttribute("aria-busy");

  function updateStatus(text, kind = "") {
    status.hidden = false;
    if (status.dataset.kind !== kind) {
      status.dataset.kind = kind;
      status.parentElement.dataset.kind = kind;
      statusSymbol.textContent = {accepted: "[+]", wrong: "[-]", hint_ready: "[?]"}[kind] || "[ ]";
    }
    if (status.textContent !== text) status.textContent = text;
  }

  async function poll() {
    try {
      const {team, event, hint_available, routes} = await request("/api/display");
      const age = event ? Date.now() - eventDate(event.time).getTime() : Infinity;
      const kind = team && age >= -1000 && age < 2500 && ["accepted", "wrong"].includes(event.kind) ?
        event.kind : hint_available ? "hint_ready" : "";
      const next = JSON.stringify([team, routes]);
      showNotice();
      if (next !== signature) {
        signature = next;
        const headline = !team ? "Ожидание команды" : team.finished ? "Маршрут завершён" : team.name;
        const stage = routes.find(({number}) => number === team?.stage);
        const description = !team ? "Преподаватель выбирает команду на панели практикума." :
          team.finished ? team.name : `${team.title} · ${stage?.title || ""}`;
        displayHeading.replaceChildren(heading("Общий экран", headline, description));
        timeline.hidden = !team;
        timeline.replaceChildren();
        if (team) timeline.append(route(routes, team));
      }
      updateStatus(eventLabels[kind] ||
        (team?.finished ? "Все этапы пройдены" : team ? "Ожидание ответа" : "Команда не выбрана"), kind);
    } catch (error) {
      updateStatus("Обновление приостановлено");
      showNotice(error.message, "error");
    } finally {
      window.setTimeout(poll, 1000);
    }
  }

  poll();
}

logout.addEventListener("click", () => mutate(logout, "/api/logout", {}, {focusPage: true}));
async function syncTeam() {
  try {
    if (kioskMode || view.dataset.role === "team") {
      const before = teamSnapshot;
      const state = await request(teamApi + "/state");
      if (!editing && !pendingAnswer && before === teamSnapshot &&
          !view.querySelector('input[name="answer"]')?.value &&
          (snapshot(state) !== teamSnapshot || view.dataset.role !== "team")) {
        render(state);
        showNotice();
      }
    }
  } catch (error) {
    if (!editing && kioskMode) showNotice(error.message, "error");
  } finally {
    window.setTimeout(syncTeam, 1500);
  }
}

if (displayMode) runDisplay();
else {
  if (kioskMode) document.body.classList.add("kiosk");
  load().then(syncTeam);
}
