"use strict";
const $ = (s) => document.querySelector(s),
  app = $("#app"),
  modal = $("#modal");
const esc = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (ch) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        ch
      ],
  );
Object.assign(shapes, {
  Spark:
    '<path d="M10 3l2.3 6.7L19 12l-6.7 2.3L10 21l-2.3-6.7L1 12l6.7-2.3Z"/><path d="M19 2v6m-3-3h6M20 17v4m-2-2h4"/>',
  Terminal: '<path d="m4 6 6 6-6 6m9 0h7"/>',
  Send: '<path d="M12 20V4m-7 7 7-7 7 7"/>',
  Branch:
    '<circle cx="6" cy="5" r="3"/><circle cx="18" cy="7" r="3"/><circle cx="6" cy="19" r="3"/><path d="M6 8v8m0-1q12 0 12-5"/>',
});
const ico = (id, cls = "") =>
  `<svg aria-hidden="true" class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round">${shapes[id] || shapes.File}</svg>`;
const btn = (a, label, icon, id = "", cls = "") =>
  `<button type="button" data-a="${a}" data-id="${esc(id)}" class="${cls}">${icon ? ico(icon) : ""}${esc(label)}</button>`;
const mini = (a, label, icon, id = "", cls = "flat") =>
  `<button type="button" data-a="${a}" data-id="${esc(id)}" title="${esc(label)}" aria-label="${esc(label)}" class="${cls}">${ico(icon)}</button>`;
const stamp = (t) =>
  new Date(t * 1000).toLocaleString("ru-RU", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
const brand =
  '<div class="brand"><img src="/static/mango.svg" alt=""><div>Mango AI<em>Workspace</em></div></div>';
const roles = { owner: "Владелец", read: "Только чтение", edit: "Редактор" };
let me,
  project,
  path,
  historyRows = [],
  tab = "source",
  timer,
  watch,
  epoch = 0,
  selected = "local",
  toolResult,
  askPending = false,
  modalAction;
const url = (suffix = "") => "/api/projects/" + project.id + suffix;
const writable = () => project.role !== "read" && !project.policy.archived;
const owner = () => project.role === "owner";
const inProgress = (job) => ["queued", "running"].includes(job.status);
const active = () => historyRows.some(inProgress);
const dirty = () =>
  project &&
  $("#code") &&
  $("#code").value !== project.files[path].replace(/\r\n?/g, "\n");
const lose = () =>
  !dirty() || confirm("Есть несохранённые изменения. Закрыть без сохранения?");
function notice(t) {
  if (modal.open && $("#modal [role=alert]")) {
    $("#modal [role=alert]").textContent = t;
    return;
  }
  const box = $("#notice");
  box.textContent = t;
  box.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => (box.hidden = true), 4800);
}
let interfaceReady=true,returnPoint=null, resumeIndex=0;
function interfaceState(ready){
  interfaceReady=ready;
  const submit=$("#dialogForm:has(#diffTotals) button[type=submit]");
  if(submit&&!submit.hasAttribute("data-busy"))submit.disabled=!ready;
  const save=$("[data-a=save]");
  if(!ready&&save)save.disabled=true;
}
function retryNotice(hint){
  if(!hint)return "";
  if(/^\d+$/.test(hint))return " · Повторите через "+hint+" с";
  const when=Date.parse(hint);
  return Number.isFinite(when)?" · Повторите после "+new Date(when).toLocaleString():"";
}

async function api(u, data, method = data === undefined ? "GET" : "POST") {
  if (method!=="GET" && u.startsWith("/api/projects/") && !interfaceReady)
    throw Error("Обновите интерфейс и проверьте версию проекта.");
  const file = data instanceof File;
  const r = await fetch(u, {
    method,
    headers: {
      "X-Mango": "1",
      "X-Mango-UI": "2",
      "Content-Type": file ? "application/zip" : "application/json",
    },
    body: file ? data : JSON.stringify(data),
    cache: "no-store",
  }).catch(()=>{throw Error("Нет связи с сервером. Проверьте подключение.")});
  if(r.headers.get("X-Mango-UI") && r.headers.get("X-Mango-UI")!=="2")interfaceState(false);
  const val = await r
    .json()
    .catch(() => ({ detail: "Проверьте связь с сервером" }));
  if (!r.ok) {
    if (r.status === 401 && me) {
      signIn();
      throw Error("Сеанс завершён");
    }
    const endpoint = u.split("?")[0];
    if ((r.status === 404 || (r.status===403 && val.detail==="Доступна только текущая копия")) && project && (
      endpoint === url() || endpoint === url("/jobs") ||
      (endpoint.startsWith(url("/")) && val.detail === "Проект недоступен")
    )) {
      clearProjectView();
      me.projects = [];
      await reload(null);
      throw Error("Доступ к проекту закрыт");
    }
    const code=r.headers.get("X-Mango-Incident");
    const wait=r.status===503 ? r.headers.get("Retry-After") : null;
    throw Error((val.detail || "Не удалось выполнить операцию")+retryNotice(wait)+(code?" · Код "+code:""));
  }
  return val;
}
function dialog(title, html, submit = "", fn = null, wide = false) {
  modalAction = fn;
  modal.className = wide ? "wide" : "";
  modal.innerHTML = `<div class="bar spread"><h2>${esc(title)}</h2>${mini("close", "Закрыть", "X")}</div><form id="dialogForm" class="inner stack">${html}<div role="alert"></div>${submit ? `<button class="primary" type="submit">${esc(submit)}</button>` : ""}</form>`;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
}
function clearProjectView(keepDrafts = false) {
  if (!keepDrafts) {
    articleSteps.clear();briefTemplates.clear();studySession.clear();
    drafts.clear();
    retries.clear();
    lastTransfer=null;priorBundle=null;savedAdvice.clear();
  }
  navBack.length = navFuture.length = 0;
  unreadJobs.clear();
  focusMode = false;
  clearInterval(watch);
  project = path = toolResult = null;
  tab = "source";
  selected = "local";
  historyRows = [];
  modalAction = null;
  modal.close();
  modal.replaceChildren();
  app.replaceChildren();
  $("#notice").replaceChildren();
  $("#notice").hidden = true;
}
function signIn() {
  epoch++;
  clearProjectView();
  me = null;interfaceReady=true;returnPoint=null;
  app.innerHTML = `<div class="authwrap"><form class="auth stack" id="login">${brand}<h1>Вход в мастерскую</h1><p class="muted">Файлы, терминал и помощники ваших проектов</p><label>Логин<input required autocomplete="username" name="name" autofocus></label><label>Пароль<input required type="password" name="password" autocomplete="current-password"></label><div role="alert"></div><button class="primary">Войти ${ico("ChevronRight")}</button></form></div>`;
  api("/api/identity")
    .then((v) => {
      if (v.enabled)
        $("#login")?.insertAdjacentHTML(
          "beforeend",
          '<a class="btn" href="/auth/start">Войти через Mango ID</a>',
        );
    })
    .catch(() => {});
}
function sidebar() {
  return `<div class="shade" data-a="menu"></div><aside>${brand}${btn("new", "Новый проект", "Plus", "", "new")}<div><div class="hint">Проекты · ${me.projects.length}</div><input id="projectQuery" aria-label="Найти проект" placeholder="Поиск проектов">${me.projects.map((p) => `<button data-a="open" data-id="${p.id}" class="${p.id === project?.id ? "picked" : ""}">${ico(p.id === project?.id ? "FolderOpen" : "Folder")}<span class="cut">${p.pin ? "★ " : ""}${p.archived ? "Архив · " : ""}${esc(p.title)}${me.projects.some((x) => x.id !== p.id && x.title === p.title) ? " · " + esc(p.owner) + " · " + esc(p.id.slice(0, 6)) : ""}</span></button>`).join("")}</div>
 <div class="block">${btn("import", "Импорт ZIP", "ArrowUpFromLine")}${btn("github", "Из GitHub", "Branch")}</div>
 ${project?.rights.snapshot ? btn("leave", "Покинуть проект", "LogOut") : project ? `<div class="block"><div class="hint">Управление</div>${btn("versions", "История версий", "History")}${btn("members", "Участники", "Users")}${btn("plugins", "Расширения", "Boxes")}${btn("usage", "Использование", "Activity")}${btn("events", "Журнал", "List")}${btn("settings", "О проекте", "Settings")}</div>` : ""}
 <div class="row me"><div class="avatar">${esc(me.user[0].toUpperCase())}</div><div class="grow cut">${esc(me.user)}<br><small>${esc(me.service.site)}</small></div>${mini("sessions", "Сеансы и готовность", "ShieldCheck")}${mini("logout", "Выйти", "LogOut")}</div></aside>`;
}
function editor() {
  return `<div class="card editor"><div class="tabs" role="tablist" aria-label="Файлы проекта">${Object.keys(
    project.files,
  )
    .map(
      (k) =>
        `<button role="tab" aria-selected="${k === path}" tabindex="${k === path ? 0 : -1}" data-a="file" data-id="${esc(k)}" class="${path === k ? "selected" : ""}">${ico(k.endsWith(".py") ? "CodeXml" : "FileText")}${esc(k)}</button>`,
    )
    .join(
      "",
    )}${writable() ? mini("add", "Создать файл", "Plus", "", "add") : ""}</div>
 <div class="code"><div class="nums" aria-hidden="true"></div><textarea id="code" aria-label="Редактор файла" spellcheck="false" autocapitalize="off" autocomplete="off" ${writable() ? "" : "readonly"}></textarea></div>
 <div class="foot"><div class="row">${mini("navigate", "Поиск и редактор", "Search")}<span id="line"></span><span id="remaining" class="muted"></span></div><div class="row">${writable() ? mini("deleteFile", "Удалить файл", "Trash2") + btn("save", "Сохранить", "Check", "", "soft") : ""}${project.rights.snapshot ? "" : mini("plugins", "Инструменты файла", "Boxes")}</div></div></div>`;
}
function term() {
  const scripts = Object.keys(project.policy.scripts || {});
  const command = scripts.length
    ? '<select name="command" aria-label="Сценарий">' +
      options(scripts) +
      "</select>"
    : '<input name="command" aria-label="Команда" placeholder="python main.py" maxlength="4000" required autocomplete="off">';
  return `<section class="card terminal"><div class="spread top"><h3 class="row">${ico("Terminal")} Терминал</h3><div class="row"><small>${me.online ? "Docker · без сети" : "Исполнитель отключён"}</small>${writable() && me.online && project.rights.shell !== false ? mini("shellOptions", "Файлы и ввод", "Settings") : ""}${mini("runner", "Как запустить", "Info")}</div></div><pre id="console"></pre>
 ${writable() && me.online && project.rights.shell !== false ? `<form class="row" id="run"><b>❯</b>${command}<button title="Выполнить">${ico("Play")}</button></form>` : ""}</section>`;
}
const modelLabel = (provider, model) =>
  provider === "local"
    ? me.names[provider]
    : `${me.names[provider]} (${model})`;
function assistant() {
  const offline = project.local_only?.includes(path);
  return `<section class="card ai"><div class="top spread"><div class="row"><div class="symbol">${ico("Spark")}</div><div><h2>Помощник</h2><small id="audience">Видят все, включая будущих читателей</small></div></div>${writable() ? mini("context", "Состав запроса и приватность", "File") : ""}${mini("history", "Поиск по заданиям", "Search")}${mini("models", "Подключение моделей", "SlidersHorizontal")}</div><div class="body" id="chat"></div>
 ${
   writable()
     ? `<form class="ask stack" id="ask"><div class="context">${ico("File")}<span class="cut">${esc(path)} · v${project.rev}</span></div>
       ${offline ? '<small class="warn">Конфиденциально · только локальный анализ</small>' : ""}
       <textarea name="question" maxlength="4000" placeholder="Задайте вопрос о файле…" aria-label="Вопрос" required></textarea><div role="alert" id="secret" hidden>Похоже на ключ. Удалите его до отправки.</div><small id="site"></small><div class="spread"><select name="provider" aria-label="Модель">${Object.keys(
         me.providers,
       )
         .filter(
           (k) =>
             k === "local" ||
             (!offline && (k === "ollama"
               ? project.rights.ollama !== false
               : owner() && project.policy.cloud !== false)),
         )
         .map(
           (k) =>
             `<option value="${k}" ${selected === k ? "selected" : ""}>${esc(modelLabel(k, me.providers[k]))}</option>`,
         )
         .join(
           "",
         )}</select><button type="submit" title="Отправить" class="primary">${ico("Send")}</button></div></form>`
     : '<div class="foot">Режим чтения</div>'
 }</section>`;
}
function render() {
  if (!project) {
    app.innerHTML = `<div class="frame">${sidebar()}<div class="center"><header>${mini("menu", "Меню", "Menu", "", "mobile flat")}</header><section class="empty stack">${ico("Spark", "stars")}<h1>Начните с рабочей копии</h1><p>Создайте проект или импортируйте тексты из ZIP и GitHub. Файлы на компьютере останутся без изменений.</p><div class="row wrap">${btn("new", "Новый проект", "Plus", "", "primary") + btn("import", "Из архива", "FileArchive") + btn("github", "Из GitHub", "Branch")}</div></section></div></div>`;
    return;
  }
  app.innerHTML = `<div class="frame">${sidebar()}<div class="center"><header><div class="row tools">${mini("menu", "Меню", "Menu", "", "flat mobile")}<div class="title"><h1 class="cut">${esc(project.title)}</h1><div class="minor">${ico("Branch")} Версия ${project.rev} · ${roles[project.role]}</div></div></div>
 <div class="row"><span class="capsule narrowhide">${ico("ShieldCheck")} Рабочая копия</span>${mini("reload", "Обновить", "RefreshCw")}${project.rights.snapshot ? "" : mini("members", "Доступ", "UserPlus")}${project.rights.snapshot || project.rights.archive === false ? "" : btn("export", "Экспорт", "Download", "", "primary")}</div></header>
 <div class="grid ${tab}"><div class="column">${editor()}${term()}</div>${assistant()}</div>
 <div class="status spread"><div class="row">${ico("Lock")} Исходная папка не подключена</div><div class="row">${ico("Clock3")} Сохранено ${stamp(project.updated)}</div></div>
 <div class="mobiletabs">${[
   ["source", "Файлы", "CodeXml"],
   ["shell", "Терминал", "Terminal"],
   ["chat", "Помощник", "Spark"],
 ]
   .map(([id, label, ic]) =>
     btn("tab", label, ic, id, "flat " + (id === tab ? "active" : "")),
   )
   .join("")}</div></div></div>`;
  $("#code").value = project.files[path];
  initEditor();
  sync();
  $("#code").onscroll = (e) => ($(".nums").scrollTop = e.target.scrollTop);
  $(".tabs .selected")?.scrollIntoView({ inline: "nearest", block: "nearest" });
  for (const button of document.querySelectorAll(
    ".mobiletabs [data-id]:not([data-id=source])",
  ))
    button.insertAdjacentHTML(
      "beforeend",
      '<span class="job-status" aria-live="polite"></span>',
    );
  renderJobs();
}
function sync() {
  const code = $("#code");
  if (!code) return;
  updateCursor(code);
  const lines = code.value.split("\n").length;
  if ($(".nums").dataset.n != lines) {
    $(".nums").textContent = Array.from(
      { length: Math.min(lines, 20000) },
      (_, i) => i + 1,
    ).join("\n");
    $(".nums").dataset.n = lines;
  }
  $("#line").textContent =
    "Стр. " +
    code.value.slice(0, code.selectionStart).split("\n").length +
    (dirty() ? " · Изменено" : "");
  const save = $("[data-a=save]");
  const left = 262144 - byteSize(endings(code.value, project.files[path]));
  $("#remaining").textContent =
    "UTF-8 · " + left.toLocaleString("ru-RU") + " Б";
  if (save) save.disabled = !interfaceReady || !dirty() || left < 0;
}
const statusText = {
  queued: "В очереди",
  running: "Выполняется",
  done: "Завершено",
  failed: "Ошибка",
  expired: "Истекло время",
  cancelled: "Отменено",
};
const unreadJobs = new Set();
const compact = matchMedia("(max-width: 760px)");
compact.addEventListener("change", () => {
  if (project) updateJobTabs();
});
function updateJobTabs() {
  for (const kind of ["shell", "chat"]) {
    const badge = $('.mobiletabs [data-id="' + kind + '"] .job-status');
    const job = historyRows.find(
      (j) => j.kind === kind && (kind === "shell" || j.path === path),
    );
    if (job && !focusMode && (!compact.matches || tab === kind))
      unreadJobs.delete(job.id);
    const status =
      job && (inProgress(job) || unreadJobs.has(job.id)) ? job.status : "";
    if (badge.dataset.status === status) continue;
    badge.dataset.status = status;
    badge.title = statusText[status] || "";
    const icon =
      status === "done"
        ? "Check"
        : status && inProgress(job)
          ? "Clock3"
          : "CircleAlert";
    badge.innerHTML = status
      ? ico(icon) + '<span class="sr-only">' + esc(badge.title) + "</span>"
      : "";
  }
}
function updateHistory(jobs, initial = false) {
  if (initial) unreadJobs.clear();
  else {
    const previous = new Map(historyRows.map((j) => [j.id, j]));
    for (const id of unreadJobs)
      if (!jobs.some((j) => j.id === id)) unreadJobs.delete(id);
    for (const job of jobs) {
      const old = previous.get(job.id);
      if (inProgress(job) || (old && !inProgress(old))) continue;
      // Fast local tasks may finish between two polls.
      unreadJobs.add(job.id);
      if (old && (job.kind === "shell" || job.path === path))
        notice(
          (job.kind === "shell" ? "Команда" : "Помощник") +
            " · " +
            statusText[job.status],
        );
    }
  }
  historyRows = jobs;
}
function jobTiming(j) {
  if (["queued", "running"].includes(j.status)) return `<small>С начала задачи: ${Math.max(0, Math.floor(Date.now()/1000-j.created))} с · первый ответ ещё не получен</small>`;
  if (!j.metrics) return "";
  try {
    const m=JSON.parse(j.metrics), n=(v,s)=>Number.isFinite(v)&&v>=0?`${Math.round(v*10)/10} ${s}`:"не измерено";
    return `<small>Запрос: ${n(m.request_ms,"мс")} · загрузка: ${n(m.load_ms,"мс")} · decode: ${n(m.decode_tokens_per_second,"ток/с")} · оценка и реальные токены ${n(m.estimate,"")} / ${n(m.actual,"")} · TTFT не измерено (ответ целиком)</small>`;
  } catch { return ""; }
}
function renderJobs() {
  if (!project) return;
  updateJobTabs();
  const visible = [...historyRows].reverse();
  const chat = $("#chat"),
    top = chat.scrollTop;
  const stay =
    top + chat.clientHeight < chat.scrollHeight - 30 && chat.childElementCount;
  const stop = (j) =>
    ["queued", "running"].includes(j.status) &&
    (j.author === me.user || owner())
      ? btn("cancel", "Отменить", "Square", j.id)
      : "";
  const terms = visible.filter((j) => j.kind === "shell").slice(-8);
  $("#console").innerHTML = terms.length
    ? terms
        .map(
          (j) =>
            `<b>❯ ${esc(j.prompt)}</b>  <small>v${j.rev}</small>\n${esc(jobAnswer(j))} ${stop(j)}${j.details?.image ? btn("streams", "Потоки и среда", "", j.id) : ""}`,
        )
        .join("\n")
    : me.online
      ? "Каждая команда запускается в новой копии.\nФайлы после завершения не сохраняются."
      : "Подключите исполнитель на сервере.\nИнструкция доступна по кнопке ⓘ.";
  $("#console").scrollTop = $("#console").scrollHeight;
  const messages = visible.filter((j) => j.kind === "chat" && j.path === path);
  const quick = Object.entries(me.plugins)
    .filter(([k]) => JSON.parse(project.tools).includes(k))
    .map(([k, v]) =>
      btn("tool", v, k === "review" ? "ShieldCheck" : "CodeXml", k),
    )
    .join("");
  $("#chat").innerHTML = messages.length
    ? messages
        .map(
          (j) =>
            `<div class="bubble mine multiline"><small>${esc(j.author)} · v${j.rev}</small>${esc(j.prompt)}</div><div class="bubble multiline"><small>${esc(modelLabel(j.provider, j.model))} · ${stamp(j.created)}</small>${esc(jobAnswer(j))}${jobTiming(j)}${j.status==="done"&&j.answer?btn("advice","Разобрать ответ","",j.id):""}${stop(j)}${offer(j) ? btn("proposal", "Проверить правку", "Branch", j.id) : ""}${j.author === me.user && !["queued", "running"].includes(j.status) ? mini("erase", "Удалить диалог", "Trash2", j.id) : ""}</div>`,
        )
        .join("")
    : `<div class="intro">${ico("Spark", "stars")}<h2>Разберём файл?</h2><p>Локальная проверка находит функции, ошибки синтаксиса Python и заметки TODO без отправки кода в сеть.</p></div><div class="suggestions">${quick}${btn("plugins", "Все расширения", "Boxes")}</div>`;
  chat.scrollTop = stay ? top : messages.length ? chat.scrollHeight : 0;
}
async function reload(id = project?.id, next = path) {
  let tick = ++epoch;
  clearInterval(watch);
  const state = await api("/api/me");
  if(epoch===tick)interfaceState(state.uiVersion===2);
  state.service=await api("/api/availability");
  if(state.service.readOnly) {
    interfaceState(false);
    notice("Только чтение. Проверьте подключение тома и свободное место.");
  }
  if (epoch !== tick) return;
  if (project && (me.user !== state.user || !state.projects.some((p) => p.id === project.id))) {
    clearProjectView();
    me = state;
  }
  if (!state.projects.some((p) => p.id === id)) id = state.projects[0]?.id;
  const [data, jobs] = id
    ? await Promise.all([
        api("/api/projects/" + id),
        state.projects.find((p) => p.id === id).snapshot
          ? []
          : api("/api/projects/" + id + "/jobs"),
      ])
    : [null, []];
  if (epoch !== tick) return;
  if (id !== project?.id) {
    clearProjectView(true);
    next = data?.policy.start;
  }
  me = state;
  updateHistory(jobs, id !== project?.id);
  project = data;
  path =
    data &&
    (Object.hasOwn(data.files, next)
      ? next
      : Object.hasOwn(data.files, "main.py")
        ? "main.py"
        : Object.keys(data.files)[0]);
  render();
  updateBulletin(state.service.bulletin);
  watch = setInterval(
    () =>
      refreshJobs(tick).catch((e) => {
        if (me) notice(e.message);
      }),
    active() ? 2200 : 9000,
  );
}
let pollSequence = 0;
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && project) refreshJobs().catch((err) => notice(err.message));
});
async function refreshJobs(tick = epoch) {
  if (!project || tick !== epoch) return;
  if (project.rights.snapshot) {
    await api(url());
    return;
  }
  const head = historyRows[0],
    seq = ++pollSequence;
  // Refresh older entries too. Deletion or expiry need not change the newest row.
  const known =
    historyRows.length > 1 ? "" : head ? head.id + "." + head.status : "empty";
  const jobs = await api(url("/jobs?known=" + encodeURIComponent(known)));
  if (tick !== epoch || seq !== pollSequence || !jobs) return;
  if (JSON.stringify(historyRows) === JSON.stringify(jobs)) return;
  updateHistory(jobs);
  renderJobs();
}
async function compare(args, text, label, onApply) {
  const tick = epoch,
    original = path;
  const diff = await api(url("/compare"), { rev: project.rev, ...args });
  if (tick !== epoch || original !== path) return;
  const html = diff.diff
    .split("\n")
    .map(
      (line) =>
        `<span class="${line.startsWith("+") ? "plus" : line.startsWith("-") ? "minus" : ""}">${esc(line)}</span>`,
    )
    .join("\n");
  dialog(
    label,
    `<p class="muted">${esc(text)}</p><p id="diffTotals">Файлов добавится · ${diff.added}, удалится · ${diff.removed}, изменится · ${diff.changed}</p>${diff.partial ? '<p class="warn">Просмотр сокращён. Проверьте весь файл перед заменой.</p>' : ""}<pre class="diff">${html || "Нет изменений"}</pre>` +
      (diff.partial && typeof args.text === "string"
        ? `<details><summary>Полный новый текст</summary><pre>${esc(args.text)}</pre></details>`
        : ""),
    diff.diff && onApply ? "Применить к копии" : "",
    onApply,
    true,
  );
  interfaceState(interfaceReady);
}
async function change(name, text, extra = {}) {
  if (!allowSave()) return;
  const id = project.id,
    tick = epoch,
    current = $("#code").value,
    original = path;
  const saved = await api(
    url("/files"),
    { path: name, text, rev: project.rev, ...extra },
    "PUT",
  );
  if (tick !== epoch || path !== original) return;
  if ($("#code").value !== current && name === path && text != null) {
    project.files[path] = text;
    project.rev = saved.rev;
    sync();
    notice(
      "Сохранена версия " +
        saved.rev +
        ". Последующие правки остались в редакторе.",
    );
    return;
  }
  modal.close();
  await reload(id, name);
  notice("Рабочая копия сохранена");
}
// Keep the input rules in sync with files.github and files.unpack.
const maxZipBytes = 4 * 1024 ** 2;
function repoError(value) {
  const parts = value.split("/");
  if (parts.length !== 2 || !parts[0] || !parts[1])
    return "Укажите owner/repo без ссылки на GitHub.";
  if (!/^[a-zA-Z0-9][a-zA-Z0-9-]{0,38}$/.test(parts[0]))
    return "Имя владельца должно начинаться с латинской буквы или цифры. Допустим также дефис. Максимум 39 знаков.";
  if (!/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}$/.test(parts[1]))
    return "Начните имя репозитория с латинской буквы или цифры. Далее допустимы также точка, дефис и подчёркивание. Максимум 100 знаков.";
  return "";
}
function branchError(value) {
  if (!value)
    return "Укажите ветку, например feature/ui, или 40-значный идентификатор коммита.";
  if (value.length > 65) return "Имя ветки не может быть длиннее 65 знаков.";
  if (value.includes("..")) return "Уберите две точки подряд.";
  for (const part of value.split("/")) {
    if (!part)
      return "Проверьте разделители «/». Пример имени ветки — feature/ui.";
    if (!/^[a-zA-Z0-9][a-zA-Z0-9_.-]*$/.test(part))
      return "Начните каждую часть с латинской буквы или цифры. Далее допустимы также точка, дефис и подчёркивание.";
    if (part.endsWith(".") || part.endsWith(".lock"))
      return "Части имени ветки не могут заканчиваться на точку или .lock.";
  }
  return "";
}
function watchImportField(input, check) {
  const hint = document.getElementById(input.getAttribute("aria-describedby"));
  function validate() {
    const error = check(input.value);
    input.setCustomValidity(error);
    input.setAttribute("aria-invalid", String(!!error));
    hint.textContent = error;
  }
  input.oninput = input.oninvalid = validate;
  if (input.type !== "file") input.onblur = validate;
}
function newProject(a) {
  const title =
    '<label>Название<input required maxlength="64" name="title" placeholder="Мой проект"></label>';
  const importField = (name, label, attrs) =>
    '<div class="import-field">' +
    field(
      name,
      label,
      name === "branch" ? "main" : "",
      attrs + ' required aria-describedby="' + name + 'Error"',
    ) +
    '<small class="danger" role="status" id="' +
    name +
    'Error"></small></div>';
  const fields =
    a === "new"
      ? '<label>Шаблон<select name="template"><option value="python">Python · начало работы</option><option value="blank">Только README</option></select></label>'
      : a === "import"
        ? importField("file", "Архив проекта", 'type="file" accept=".zip"') +
          '<div id="zipInfo" role="status"></div>'
        : importField(
            "repo",
            "Публичный репозиторий",
            'placeholder="owner/repo"',
          ) +
          importField(
            "branch",
            "Ветка или 40-значный идентификатор коммита",
            'placeholder="feature/ui"',
          );
  dialog(
    {
      new: "Новый проект",
      github: "Импорт из GitHub",
      import: "Загрузить ZIP",
    }[a],
    title +
      fields +
      (a === "new"
        ? ""
        : '<p class="warn">Проверьте отсутствие секретов. Только текст UTF-8, до 300 файлов, 256 КиБ на файл и 2 МиБ в сумме. Размер ZIP до 4 МиБ.</p>'),
    "Создать копию",
    async (d) => {
      const form = $("#dialogForm"),
        submit = form.querySelector("[type=submit]");
      let result;
      if (a === "import") {
        if (d.file.size > maxZipBytes) throw Error("ZIP больше 4 МиБ");
        submit.textContent = "Импортируем…";
        form.elements.file.disabled = form.elements.title.disabled = true;
        try {
          result = await api(
            "/api/import?title=" + encodeURIComponent(d.title),
            d.file,
          );
        } finally {
          submit.textContent = "Создать копию";
          form.elements.file.disabled = form.elements.title.disabled = false;
        }
      } else
        result = await api(a === "new" ? "/api/projects" : "/api/github", d);
      if (!modal.open || !form.isConnected) return;
      modal.close();
      await reload(result.id);
    },
  );
  const fieldsByName = $("#dialogForm").elements;
  if (a === "github") {
    watchImportField(fieldsByName.repo, repoError);
    watchImportField(fieldsByName.branch, branchError);
  } else if (a === "import") {
    const file = fieldsByName.file;
    const info = $("#zipInfo"),
      button = $("#dialogForm [type=submit]");
    watchImportField(file, () => {
      const zip = file.files[0];
      info.textContent = zip
        ? zip.name + " · " + zip.size.toLocaleString("ru-RU") + " Б"
        : "";
      const tooLarge = zip && zip.size > maxZipBytes;
      button.disabled = !!tooLarge;
      file.form.querySelector("[role=alert]").textContent = "";
      if (!zip) return "Выберите ZIP-архив.";
      return tooLarge
        ? "ZIP больше 4 МиБ. Выберите архив меньшего размера."
        : "";
    });
  }
}
function nextExpiry() {
  return (project?.versions||[]).filter(v=>v.rev>1 && v.rev<=project.rev+1-30 && v.label==null).map(v=>"v"+v.rev).join(", ");
}
function versions() {
  dialog(
    "История версий",
    `<p class="muted">Первая копия, до 5 меток и последние 30 версий. Восстановление создаёт новую версию.</p>${nextExpiry()?`<p class="warn">При следующем сохранении исчезнет ${nextExpiry()}. Закрепите нужный снимок меткой.</p>`:""}${btn("timeline","Активность по папкам")}${btn("versionTools", "Действия с версиями", "Branch")}${project.versions.map((v) => `<div class="spread entry"><div><b>v${v.rev} · ${esc(v.label || v.note)}</b><small>${stamp(v.ts)} · ${esc(v.author)}</small></div>${v.rev !== project.rev ? btn("compare", "Сравнить", "Branch", v.rev) : '<span class="capsule">Сейчас</span>'}</div>`).join("")}`,
  );
}
function members() {
  memberDialog();
}
async function access(d) {
  await api(url("/members"), d);
  modal.close();
  await reload();
  members();
}
function plugins() {
  const enabled = JSON.parse(project.tools);
  dialog(
    "Расширения",
    `<p class="muted">Встроенные инструменты работают на сервере без внешних запросов. Владелец выбирает набор для всего проекта.</p>${enabled.includes("review") ? btn("checks", "Проверить проект", "ShieldCheck") : ""}${Object.entries(
      me.plugins,
    )
      .map(
        ([k, v]) =>
          `<div class="entry spread"><h3>${esc(v)}</h3><div class="row">${enabled.includes(k) ? btn("tool", "Запуск", "Play", k, "soft") : ""}${owner() || project.rights.tools ? btn("toggle", enabled.includes(k) ? "Выключить" : "Включить", "", k) : ""}</div></div>`,
      )
      .join("")}`,
  );
}
function usage() {
  dialog(
    "Использование за сутки",
    `<p>${owner() ? `${project.today} из ${me.limit} задач владельца по всем проектам. Облачные запросы · ${project.cloudToday} из ${me.cloudLimit}.` : ""} Обновление в 00:00 UTC, ${quotaClock()}.</p>${(project.byProject || []).map((p) => `<small>${esc(p.title || "Удалённые проекты")} · ${p.requests}</small>`).join("")}
 ${project.usage.map((u) => `<div class="entry"><h3>${esc(me.names[u.provider] || "Терминал")} · ${esc(u.model)}</h3><p>Задач: ${u.requests} · Вход: ${u.input ?? "—"} · Выход: ${u.output ?? "—"}</p><small>${u.priced ? `По ${u.priced} из ${u.requests} запросов: $${Number(u.cost).toFixed(5)}` : "Стоимость не сообщена"}</small></div>`).join("") || "В этом проекте пока нет задач."}
 <p class="muted">Показаны известные токены и расходы модели в долларах США. Учитываются также попытки, отмены и локальные команды. Электричество и сервер не включены.</p>
 ${btn("aiActivity", "Журнал запросов ИИ", "Spark", "", "soft")}`,
  );
}
async function modelInfo() {
  const state = await api(url('/model-status'));
  const labels = {not_configured:'Не настроена', invalid_configuration:'Проверьте настройки адреса', unavailable:'Сервер не отвечает', not_installed:'Модель не установлена', installed:'Установлена, загрузится при запросе', ready:'Загружена в память'};
  dialog(
    "Подключение моделей · " + (labels[state.state] || state.state),
    `<p class="muted">Рабочие профили задаёт администратор. Внешние провайдеры могут требовать оплату. Доступ к Claude не нужен для работы с другими моделями.</p>${Object.entries(
      me.names,
    )
      .map(
        ([k, v]) =>
          `<div class="entry spread"><b>${esc(v)}</b><small>${esc(me.providers[k] || "Не настроено")}</small></div>`,
      )
      .join(
        "",
      )}<p>Для локальной модели настройте OLLAMA_URL и OLLAMA_MODEL на сервере. Для CLI нужны отдельные образы и ключи исполнителя. Список обновляется при перезагрузке проекта.</p>`,
  );
}
async function act(a, id) {
  if (a === "menu") return $(".frame").classList.toggle("open");
  if (a === "close") return modal.close();
  if (a === "aiActivity") {
    const tick = epoch;
    const rows = await api(url("/ai-activity"));
    if (tick !== epoch || !modal.open) return;
    return dialog(
      "Журнал запросов ИИ",
      `<p class="muted">До 40 последних запросов проекта. Тексты файлов, вопросов и ответов в журнал не входят.</p>` +
        (rows.map((j) => `<div class="entry"><b>${esc(me.names[j.provider])} · ${esc(j.model)}</b>
          <p>${stamp(j.created)} · ${esc(statusText[j.status] || j.status)}</p>
          <small>№ ${esc(j.id)}</small></div>`).join("") || "Запросов пока нет."),
    );
  }
  $(".frame")?.classList.remove("open");
  if (
    [
      "open",
      "reload",
      "file",
      "new",
      "import",
      "github",
      "add",
      "deleteFile",
      "logout",
      "versions",
      "toggle",
      "members",
      "settings",
      "proposal",
    ].includes(a) &&
    !lose()
  )
    return;
  if (a === "endSession") {
    await api("/api/sessions/"+id+"/close",{});
    a="sessions";
  }
  if (a==="sessions") {
    const service=await api("/api/availability");
    const rows=await api("/api/sessions");
    const fmt=t=>new Date(1000*t).toLocaleString();
    return dialog("Сеансы и готовность",
      "<p>Редактор и встроенная проверка доступны. Терминал "+(service.terminal?"доступен":"недоступен")+
      (service.verified?" · проверено "+fmt(service.verified):"")+"</p>"+
      (matchMedia("(display-mode: standalone)").matches?"<p>Приложение уже установлено.</p>":"<p id=installStatus>"+(!("serviceWorker" in navigator)||!window.isSecureContext?"Установка недоступна. Добавьте обычную закладку.":"В меню браузера выберите установку приложения. Если кнопки нет, добавьте обычную закладку.")+"</p>")+
      rows.map(r=>'<div class="spread entry">До '+fmt(r.until)+" · "+esc(r.ref.slice(0,6))+(r.current?" · Этот сеанс":btn("endSession","Закрыть","X",r.ref))+"</div>").join(""));
  }
  if (a === "logout") {
    await api("/api/logout", {});
    signIn();
    return;
  }
  if (a === "reload") return reload();
  if (a === "open") return reload(id);
  if (["new", "import", "github"].includes(a)) return newProject(a);
  if (a === "tab") {
    tab = id;
    $(".grid").className = "grid " + id;
    updateJobTabs();
    document
      .querySelectorAll(".mobiletabs button")
      .forEach((b) => b.classList.toggle("active", b.dataset.id === id));
    return;
  }
  if (a === "file") {
    remember();
    path = id;
    toolResult = null;
    render();
    return;
  }
  if (a === "save") return saveFile();
  if (a === "deleteFile") {
    if (Object.keys(project.files).length === 1)
      throw Error("В проекте должен остаться хотя бы один файл");
    return compare({ path, text: null }, path, "Удалить файл", () =>
      change(path, null),
    );
  }
  if (a === "add")
    return dialog(
      "Создать файл",
      '<label>Путь внутри копии<input required name="name" maxlength="240" placeholder="src/example.py"></label><small>Для локального анализа без отправки модели поместите файл в папку «Конфиденциально», например Конфиденциально/отчёт.txt.</small>',
      "Создать",
      (d) => {
        if (Object.hasOwn(project.files, d.name))
          throw Error("Файл уже существует");
        return change(d.name, "");
      },
    );
  if (a === "export") {
    if (dirty()) throw Error("Сначала сохраните файл");
    location.assign(url("/export?rev=" + project.rev));
    return;
  }
  if (a === "timeline") return timelineView();
  if (a === "versions") return versions();
  if (a === "compare")
    return compare(
      { target: +id },
      `v${project.rev} → v${id}. Будут восстановлены файлы проекта.`,
      "Сравнение версий",
      owner()
        ? async () => {
            await api(url("/restore"), { rev: project.rev, target: +id });
            modal.close();
            await reload();
            notice("Версия восстановлена");
          }
        : null,
    );
  if (a === "members") return members();
  if (a === "remove") return access({ name: id, role: "remove" });
  if (a === "plugins") return plugins();
  if (a === "toggle") {
    await api(url("/plugins"), {
      key: id,
      enabled: !JSON.parse(project.tools).includes(id),
    });
    await reload();
    return plugins();
  }
  if (a === "tool") {
    if (dirty()) throw Error("Сначала сохраните файл");
    const tick = epoch,
      original = path;
    const t = await api(url("/tool"), { key: id, path, rev: project.rev });
    if (tick !== epoch || original !== path) return;
    if (t.proposal && writable()) return proposal(t.proposal);
    return dialog(me.plugins[id], `<pre>${esc(t.answer)}</pre>`);
  }
  if (a === "proposal")
    return modelProposal(historyRows.find((j) => j.id === id));
  if (a === "usage" || a === "events") {
    const tick = epoch;
    const stats = await api(url());
    if (tick !== epoch) return;
    for (const key of ["byProject", "usage", "today", "cloudToday", "events"])
      project[key] = stats[key];
    if (a === "usage") return usage();
  }
  if (a === "events")
    return dialog(
      "Журнал проекта",
      project.events
        .map(
          (e) =>
            `<div class="entry">${esc(e.note)}<small>${esc(e.author)} · ${stamp(e.ts)}</small></div>`,
        )
        .join(""),
    );
  if (a === "models") return modelInfo();
  if (a === "runner")
    return dialog(
      "Исполнитель Docker",
      "<p>Терминал запускает команду в отдельном контейнере без сети. Он получает только текущую версию проекта. Рабочий каталог уничтожается после завершения команды.</p><p>Попросите администратора запустить worker.py на сервере и обновите проект. Веб-приложению не нужен доступ к Docker.</p>",
    );
  if (a === "cancel") {
    await api(url("/jobs/" + id + "/cancel"), {});
    return refreshJobs();
  }
  if (a === "settings") return projectDialog();
  if (a === "destroy")
    return dialog(
      "Удалить проект",
      `<p class="warn">Будут удалены файлы, история и доступ участников. Предыдущие резервные копии сохраняются до ротации.</p><label>Введите название «${esc(project.title)}»<input name="title" required></label>`,
      "Удалить",
      async (d) => {
        await api(url("/delete"), { rev: project.rev, title: d.title });
        modal.close();
        await reload(null);
      },
    );
  return workbench(a, id);
}
async function proposal(text) {
  if (dirty()) return notice("Сохраните файл перед сравнением");
  const original = path,
    version = project.rev,
    pid = project.id;
  const frozen=briefTemplates.get(JSON.stringify([me.user,project.id,path]))?.frozen||"";
  const changed=protectedChanges(project.files[path],text,frozen);
  const label=changed.length?"Проверьте защищённые функции · "+changed.join(", "):"Предложенные изменения";
  return compare({ path, text }, path, label, async () => {
    if (
      project.id !== pid ||
      version !== project.rev ||
      original !== path ||
      dirty()
    )
      throw Error("Проект изменился");
    await change(original, text);
  });
}
let lastTransfer=null;
async function task(form, d, options = {}, approved = false) {
  if (dirty()) throw Error("Сначала сохраните файл · "+path);
  if (active() || askPending)
    throw Error("Дождитесь ответа или отмените текущее задание");
  const shell = form.id === "run";
  const provider = shell ? "shell" : d.provider,
    model = shell || provider === "local" ? undefined : me.providers[provider],
    question = shell ? d.command : d.question;
  if (!question.trim()) throw Error("Введите текст");
  const tick = epoch;
  const data = { ...options, provider, question, path, rev: project.rev, confirm: true };
  if (shell && !approved && !confirm(`Выполнить в одноразовом контейнере без сети?\n${question}\nВывод видят участники проекта.${shellSnapshot(Object.keys(project.files))}`))
    return;
  if (!shell && provider !== "local") {
    if (project.local_only?.includes(path) || data.paths?.some((key) => project.local_only?.includes(key)))
      throw Error("Конфиденциальный файл. Выберите локальный анализ.");
    if (approved) {
      if (!data.previewHash || !model || !data.recipient ||
          data.model !== model || data.recipient !== me.recipients?.[provider])
        throw Error("Выбор изменился. Проверьте запрос заново.");
      return sendTask(form, data, tick);
    }
    data.model = model;
    data.recipient = me.recipients?.[provider];
    if (!data.model || !data.recipient)
      throw Error("Обновите страницу и выберите доступную модель");
    const current = () => tick === epoch && path === data.path && project?.rev === data.rev &&
      form.isConnected && !dirty() && form.elements.question.value === data.question &&
      form.elements.provider.value === provider && me.providers[provider] === data.model &&
      me.recipients?.[provider] === data.recipient;
    const preview = await api(url("/ask-preview"), { ...data, confirm: false });
    if (!current() || modal.open) return;
    dialog(
      "Передать файл и вопрос?",
      `<div class="entry"><small>Получатель</small><b>${esc(data.recipient)} · ${esc(me.names[provider])}</b>
        <small>Модель</small><b>${esc(data.model)}</b></div>
      <label class="row"><input type="checkbox" id="maskContacts" checked>Скрыть контакты перед отправкой</label>
      <small id="maskStatus" role="status"></small><small id="redactions"></small><div id="previousPreview"></div>
      <div class="entry"><small>Файл целиком · версия ${data.rev}</small><b id="sendPath"></b>
        <details><summary>Показать содержимое</summary><pre id="sendBody"></pre></details></div>
      <div class="entry"><small>Ваш вопрос</small><p id="sendQuestion" class="multiline"></p></div>
      <p class="warn">Проверьте текст вручную. Участники проекта видят файл, вопрос и ответ. Получатель может сохранить отправленные данные и списать плату.</p>
      ${btn("close", "Отмена", "", "", "soft")}`,
      "Передать один раз",
      async () => {
        if (!current() || $("#maskContacts").checked !== data.mask_contacts)
          throw Error("Выбор изменился. Закройте окно и проверьте запрос заново.");
        lastTransfer={project:project.id,path:data.path,hide:toggle.checked,recipient:data.recipient+" · "+data.model,
          lines:($("#sendBody").textContent+"\n"+$("#sendQuestion").textContent).split("\n")};
        modal.close();
        try {
          await sendTask(form, data, tick);
        } catch (err) {
          notice(err.message);
        }
      },
    );
    const toggle = $("#maskContacts");
    const showDelivery = () => {
      const hide = toggle.checked;
      data.mask_contacts = hide;
      data.preview_digest = hide ? preview.masked_digest : preview.original_digest;
      $("#sendPath").textContent = hide ? preview.path : data.path;
      $("#sendBody").textContent = hide ? preview.body : project.files[data.path];
      $("#sendQuestion").textContent = hide ? preview.question : data.question;
      const shown=$("#sendBody").textContent;
      const all=[shown,$("#sendQuestion").textContent,$("#sendPath").textContent].join("\n");
      const raw=[project.files[data.path],data.question,data.path].join("\n");
      const changes=token=>Math.max(0,all.split(token).length-raw.split(token).length);
      $("#redactions").textContent=`Заменено в файле, пути и вопросе · почта ${changes("[email]")}, телефоны ${changes("[телефон]")}, контакты ${changes("[контакт]")}`;
      const recipient=data.recipient+" · "+data.model;
      const previous=$("#previousPreview");
      previous.replaceChildren();
      if(lastTransfer?.project===project.id && lastTransfer.path===data.path && lastTransfer.hide===hide){
        const counts=new Map();
        for(const line of lastTransfer.lines)counts.set(line,(counts.get(line)||0)+1);
        const lines=(shown+"\n"+$("#sendQuestion").textContent).split("\n");
        const inserted=lines.filter(line=>{
          if(!counts.get(line))return true;
          counts.set(line,counts.get(line)-1);
          return false;
        });
        const target=lastTransfer.recipient!==recipient?"Получатель изменился · "+lastTransfer.recipient+" → "+recipient:"Получатель прежний";
        previous.innerHTML=`<details><summary>${esc(target)}. Новых строк · ${inserted.length}</summary><pre class="plus">${esc(inserted.join("\n"))}</pre></details>`;
      }
      $("#maskStatus").textContent = !hide
        ? "Модель получит исходный текст вместе с контактами."
        : preview.changed ? "В показанной копии скрыты найденные контакты. Исходник сохранён."
        : "Почта, телефоны и имена в соцсетях не распознаны. Возможны пропуски.";
    };
    toggle.addEventListener("change", showDelivery);
    showDelivery();
    return;
  }
  return sendTask(form, data, tick);
}
async function sendTask(form, data, tick) {
  if (askPending || active()) throw Error("Дождитесь завершения задания");
  const key = project.id + JSON.stringify(data);
  data.requestId =
    retries.get(key) ||
    Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) =>
      n.toString(16).padStart(2, "0"),
    ).join("");
  retries.set(key, data.requestId);
  const draft = draftKey();
  askPending = true;
  try {
    const op = api(url("/ask"), data);
    const poll = setInterval(() => {
      if (tick === epoch) refreshJobs(tick).catch(() => {});
    }, 1500);
    try {
      const result = await op;
      retries.delete(key);
      if (data.visibility === "once" && tick === epoch)
        dialog(
          "Разовый ответ",
          `<pre>${esc(result.answer || statusText[result.status])}</pre>`,
        );
    } finally {
      clearInterval(poll);
    }
    if (tick !== epoch) return;
    const input = form.querySelector("input,textarea");
    if (input?.value === data.question) input.value = "";
    if (data.provider !== "shell" && drafts.get(draft) === data.question)
      drafts.delete(draft);
  } finally {
    askPending = false;
    guardQuestion();
    if (tick === epoch) {
      await refreshJobs(tick);
      clearInterval(watch);
      watch = setInterval(
        () => refreshJobs(tick).catch(() => {}),
        active() ? 2000 : 9000,
      );
    }
  }
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-a]");
  if (!b) return;
  e.preventDefault();
  b.disabled = true;
  act(b.dataset.a, b.dataset.id)
    .catch((err) => notice(err.message))
    .finally(() => {
      b.disabled = false;
      if (b.dataset.a === "save") sync();
    });
});
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target,
    button = f.querySelector("button:not([type=button])");
  if (!button || button.disabled) return;
  const d = Object.fromEntries(new FormData(f));
  button.disabled = true;
  button.dataset.busy='1';
  try {
    if (f.id === "login") {
      await api("/api/login", d);
      await reload();
    } else if (f.id === "dialogForm") await modalAction?.(d);
    else await task(f, d);
  } catch (err) {
    const issue = f.querySelector("[role=alert]:not(#secret)");
    if (issue) issue.textContent = err.message;
    else notice(err.message);
  } finally {
    delete button.dataset.busy;
    button.disabled = !interfaceReady && !!f.querySelector("#diffTotals");
    if (f.id === "ask") guardQuestion();
  }
});
document.addEventListener("input", (e) => {
  if (e.target.id === "code") sync();
});
document.addEventListener("selectionchange", () => {
  if (document.activeElement === $("#code")) sync();
});
document.addEventListener("change", (e) => {
  if (e.target.name === "provider") selected = e.target.value;
});
document.addEventListener("keydown", (e) => {
  if (!project || modal.open || e.isComposing || e.keyCode === 229) return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
    e.preventDefault();
    if (writable() && dirty()) $("[data-a=save]").click();
  }
  if (editorKey(e)) return;
  if (e.target.id === "code" && e.key === "Tab" && writable() && !e.shiftKey) {
    e.preventDefault();
    e.target.setRangeText(
      "    ",
      e.target.selectionStart,
      e.target.selectionEnd,
      "end",
    );
    sync();
  }
});
window.addEventListener("beforeunload", (e) => {
  if (dirty()) {
    e.preventDefault();
    e.returnValue = true;
  }
});
function offerUpgrade(probe) {
  if (!probe.waiting || document.querySelector("#updateApp")) return;
  const action=document.createElement("button");
  action.id="updateApp";action.type="button";
  action.textContent="Доступно обновление · перезапустить";
  document.body.append(action);
  action.onclick=()=>{
    if(dirty()||askPending||modal.open||drafts.size){
      notice("Сначала сохраните правки и завершите работу с вопросами.");
      return;
    }
    if(!probe.waiting)return location.reload();
    navigator.serviceWorker.addEventListener("controllerchange",()=>{
      if(!dirty()&&!askPending&&!modal.open&&!drafts.size)location.reload();
    },{once:true});
    probe.waiting.postMessage("activate");
  };
}
if ("serviceWorker" in navigator)
  navigator.serviceWorker.register("/sw.js").then(probe=>{
    offerUpgrade(probe);
    probe.addEventListener("updatefound",()=>probe.installing?.addEventListener("statechange",()=>offerUpgrade(probe)));
  }).catch(() => {});
reload().catch((err) => {
  signIn();
  if (err.message !== "Войдите в рабочую область") notice(err.message);
});


function updateBulletin(item) {
  document.querySelector("#serviceNotice")?.remove();
  if (!item || item.until*1000<=Date.now()) return;
  const element=document.createElement("div");
  element.id="serviceNotice";element.setAttribute("role","status");element.className="entry";
  element.textContent=item.text;
  document.querySelector("aside")?.prepend(element);
  setTimeout(()=>element.remove(),Math.min(2147483647,item.until*1000-Date.now()));
}
setInterval(async()=>{
  if(!me || document.hidden)return;
  try{
    const service=await api("/api/availability");
    if(service.readOnly) interfaceState(false);
    updateBulletin(service.readOnly ? {text:"Только чтение. Проверьте том.",until:Math.ceil(Date.now()/1000)+40} : service.bulletin);
  }catch{}
},30000);


async function resumeWorkspace(){
  if(!project)return;
  const snap=project, id=++resumeIndex;
  interfaceState(false);
  try {
    const current=await api(url());
    if(project!==snap||id!==resumeIndex)return;
    if(current.rev!==snap.rev)throw Error("На сервере новая версия. Сохраните черновик и обновите страницу.");
    const health=await fetch("/health",{cache:"no-store"});
    if(project!==snap||id!==resumeIndex)return;
    if(!health.ok||health.headers.get("X-Mango-UI")!=="2")
      throw Error("Обновите интерфейс после сохранения черновика.");
    interfaceState(true);
    sync();
  }catch(e){if(project===snap&&id===resumeIndex)notice(e.message);}
}
document.addEventListener("resume",resumeWorkspace);
window.addEventListener("pageshow",e=>{if(e.persisted)resumeWorkspace()});


window.addEventListener("offline",()=>{
  if(project)returnPoint={user:me.user,id:project.id,section:tab};
});
window.addEventListener("online",async()=>{
  const state=returnPoint;returnPoint=null;
  if(!state||state.user!==me?.user||state.id!==project?.id)return;
  try{
    const valid=await api("/api/me");
    if(valid.user!==state.user){signIn();return}
    await resumeWorkspace();
    if(project?.id===state.id&&interfaceReady)act("tab",state.section);
  }catch(e){notice(e.message)}
});
