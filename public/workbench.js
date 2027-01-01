"use strict";
const drafts = new Map(),
  retries = new Map(),
  navBack = [],
  navFuture = [];
let escapeEditor = false,
  fontStep = 13,
  focusMode = false;
const draftKey = () => project.id + "/" + path;
const byteSize = (text) => new TextEncoder().encode(text).length;
const checked = (name, label, on = false, value = "1") =>
  '<label class="row"><input type="checkbox" name="' +
  name +
  '" value="' +
  esc(value) +
  '" ' +
  (on ? "checked" : "") +
  ">" +
  esc(label) +
  "</label>";
const field = (name, label, value = "", attrs = "") =>
  "<label>" +
  esc(label) +
  '<input name="' +
  name +
  '" value="' +
  esc(value) +
  '" ' +
  attrs +
  "></label>";
const options = (names, val) =>
  names
    .map(
      (n) =>
        "<option " + (val === n ? "selected" : "") + ">" + esc(n) + "</option>",
    )
    .join("");
const versionSelect = (name, label, rev = project.rev) =>
  "<label>" +
  esc(label) +
  '<select name="' +
  name +
  '">' +
  options(
    project.versions.map((v) => v.rev),
    rev,
  ) +
  "</select></label>";
const pathsList = (all = false) =>
  '<div class="stack choices">' +
  Object.keys(project.files)
    .filter((key) => all || !project.local_only?.includes(key))
    .map((k) => checked("paths", k, all || k === path, k))
    .join("") +
  "</div>";
const chosen = () => new FormData($("#dialogForm")).getAll("paths");
const allowSave = () =>
  (!owner() || !nextExpiry() || confirm("После записи исчезнет "+nextExpiry()+". Продолжить?")) &&
  (!active() || confirm("Сохранение отменит активное задание. Продолжить?"));
const parseLines = (s) =>
  s
    .split("\n")
    .map((x) => x.trim())
    .filter(Boolean);
function endings(text, original) {
  const eols = original.match(/\r\n?|\n/g) || [];
  let i = 0;
  return text.replace(/\n/g, () => eols[i++] || eols[0] || "\n");
}
function quotaClock() {
  const now = new Date(),
    next = new Date(now);
  next.setUTCHours(24, 0, 0, 0);
  const mins = Math.ceil((next - now) / 60000);
  return (
    "у вас " +
    next.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }) +
    " · через " +
    Math.floor(mins / 60) +
    " ч " +
    (mins % 60) +
    " мин"
  );
}
function guardQuestion() {
  const q = $("#ask textarea");
  if (!q) return;
  const suspect =
    /-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|github_pat_\w{25,}|gh[pousr]_\w{32,}|sk-(?:ant-|proj-)[\w-]{20,}/.test(
      q.value,
    );
  $("#secret").hidden = !suspect;
  $("#ask button[type=submit]").disabled = suspect || askPending;
}
function providerSite() {
  if (!$("#site")) return;
  const provider = $("#ask select").value;
  $("#site").textContent =
    provider === "local"
      ? ""
      : (provider === "ollama" ? me.site + " · " : "") + me.retention[provider];
}
function initEditor() {
  editorAid();
  if ($("#ask")) {
    const q = $("#ask textarea");
    q.value = drafts.get(draftKey()) || "";
    q.oninput = () => {
      drafts.set(draftKey(), q.value);
      guardQuestion();
    };
    $("#ask select").onchange = providerSite;
    providerSite();
    guardQuestion();
  }
  $(".code").classList.add("zoom" + fontStep);
  $(".frame").classList.toggle("reading", focusMode);
  if (canFormatJSON())
    $("#code").setAttribute("aria-keyshortcuts", "Alt+Shift+F");
  escapeEditor = false;
}
function canFormatJSON() {
  return (
    writable() &&
    /\.json$/i.test(path) &&
    JSON.parse(project.tools).includes("json")
  );
}
document.addEventListener("input", (e) => {
  if (e.target.id !== "projectQuery") return;
  const term = e.target.value.toLowerCase();
  for (const b of document.querySelectorAll("aside [data-a=open]")) {
    const item = me.projects.find((p) => p.id === b.dataset.id);
    b.hidden = ![item.title, item.owner, item.source]
      .join(" ")
      .toLowerCase()
      .includes(term);
  }
});
function editorKey(e) {
  const code = $("#code");
  if (e.isComposing) return false;
  if (
    (e.ctrlKey || e.metaKey) &&
    (e.code === "KeyP" || e.key.toLowerCase() === "p")
  ) {
    e.preventDefault();
    navigation();
    return true;
  }
  if (
    e.target.getAttribute("role") === "tab" &&
    ["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)
  ) {
    e.preventDefault();
    const names = Object.keys(project.files);
    const i =
      e.key === "Home"
        ? 0
        : e.key === "End"
          ? names.length - 1
          : (names.indexOf(path) +
              (e.key === "ArrowLeft" ? -1 : 1) +
              names.length) %
            names.length;
    act("file", names[i]).then(() => $(".tabs .selected").focus());
    return true;
  }
  if (e.target !== code) return false;
  if (
    e.altKey &&
    e.shiftKey &&
    !e.ctrlKey &&
    !e.metaKey &&
    (e.code === "KeyF" || e.key.toLowerCase() === "f") &&
    writable() &&
    /\.json$/i.test(path)
  ) {
    e.preventDefault();
    if (!e.repeat) {
      if (!canFormatJSON())
        notice("Включите «Форматирование JSON» в расширениях проекта");
      else act("tool", "json").catch((err) => notice(err.message));
    }
    return true;
  }
  if (e.key === "Escape") {
    escapeEditor = true;
    return true;
  }
  if (e.key === "Tab" && escapeEditor) {
    escapeEditor = false;
    return true;
  }
  escapeEditor = false;
  if (!writable() || !path.endsWith(".py")) return false;
  const text = code.value,
    a = code.selectionStart,
    b = code.selectionEnd;
  if (e.key === "Enter" && a === b && !e.ctrlKey) {
    const line = text.slice(text.lastIndexOf("\n", a - 1) + 1, a);
    code.setRangeText(
      "\n" +
        line.match(/^[ \t]*/)[0] +
        (/:\s*(?:#.*)?$/.test(line) ? "    " : ""),
      a,
      b,
      "end",
    );
  } else if ((e.ctrlKey || e.metaKey) && e.code === "Slash") {
    const start = a ? text.lastIndexOf("\n", a - 1) + 1 : 0;
    const end = text.indexOf("\n", b > a && text[b - 1] === "\n" ? b - 1 : b);
    const lines = text.slice(start, end < 0 ? text.length : end).split("\n");
    const remove = lines.every((s) => /^\s*# /.test(s));
    code.setRangeText(
      lines
        .map((s) =>
          remove ? s.replace(/^(\s*)# /, "$1") : s.replace(/^(\s*)/, "$1# "),
        )
        .join("\n"),
      start,
      end < 0 ? text.length : end,
      "select",
    );
  } else return false;
  e.preventDefault();
  sync();
  return true;
}
function remember(stack = navBack) {
  const code = $("#code");
  if (!code) return;
  stack.push([path, code.selectionStart, code.selectionEnd, code.scrollTop]);
  if (stack.length > 100) stack.shift();
  if (stack === navBack) navFuture.length = 0;
}
function jump(name, line = 1, col = 1, len = 0) {
  if (!Object.hasOwn(project.files, name)) throw Error("Нет такого файла");
  if (name !== path && !lose()) return;
  remember();
  modal.close();
  if (name !== path) {
    path = name;
    tab = "source";
    render();
  } else if (tab !== "source") act("tab", "source");
  const code = $("#code"),
    lines = code.value.split("\n");
  if (
    (!lines[line - 1] && lines[line - 1] !== "") ||
    col > lines[line - 1].length + 1
  )
    throw Error("Проверьте номер строки и столбца");
  const start =
    lines.slice(0, line - 1).reduce((n, l) => n + l.length + 1, 0) + col - 1;
  code.focus();
  code.setSelectionRange(start, start + len);
  code.scrollTop = Math.max(
    0,
    (line - 4) * parseFloat(getComputedStyle(code).lineHeight),
  );
  sync();
}
function navigation() {
  const names = Object.keys(project.files);
  const simple = path
    .split("/")
    .pop()
    .replace(/^test_/, "");
  const paired = names.find(
    (k) =>
      k !== path &&
      k.split("/").pop() ===
        (path.split("/").pop().startsWith("test_") ? simple : "test_" + simple),
  );
  const tree = (prefix = "") => {
    const folders = new Set(),
      items = [];
    for (const name of names.filter((n) => n.startsWith(prefix))) {
      const part = name.slice(prefix.length).split("/");
      if (part.length === 1)
        items.push(
          btn(
            "jump",
            part[0],
            "File",
            JSON.stringify([name]),
            name === path ? "soft" : "flat",
          ),
        );
      else folders.add(prefix + part[0] + "/");
    }
    for (const folder of folders)
      items.push(
        "<details " +
          (path.startsWith(folder) ? "open" : "") +
          "><summary>" +
          esc(folder.slice(prefix.length)) +
          "</summary>" +
          tree(folder) +
          "</details>",
      );
    return '<div class="tree">' + items.join("") + "</div>";
  };
  dialog(
    "Поиск и редактор",
    "<details><summary>Папки и файлы</summary>" +
      tree() +
      "</details>" +
      '<div class="row wrap">' +
      (!project.rights.snapshot ? btn("reviewRoom", "Рецензии и показ") : "") +
      (!project.rights.snapshot?btn("guardPanel","Защита данных")+btn("skillQueue","Очередь проверок")+(writable()?btn("handoffPanel","Согласование запросов"):""):"")+
      btn("studioPanel", "Лаборатория Studio") +
      btn("tutorPanel", "Учебная мастерская") +
      btn("analysisPanel", "Мастерская анализа") +
      btn("copyRange","Выделение для VS Code")+
      btn("lineTools","Строки и клавиатура")+
      btn("readPanel", "Строка и лупа") +
      btn("enclose", "Расширить выделение") +
      btn("parallelReports","Части запуска JUnit")+
      btn("junit", "Сравнить JUnit") +
      (!project.rights.snapshot ? btn("traceLog","Стек вызовов Python") : "")+
      (writable() ? btn("taskBrief","Условия задачи") : "")+
    btn("focusReader","Чтение по фрагментам")+btn("singleSwitch","Один переключатель")+
      btn("localTable", "Проверить CSV") +
      btn("routerHistory", "Журнал Mango Router") +
      btn("inspectData", "Проверить API и переводы") +
      btn("climateSample", "Данные для Mango Studio") +
      btn("back", "Назад") +
      btn("forward", "Вперёд") +
      (paired ? btn("jump", paired, "", JSON.stringify([paired])) : "") +
      (!project.rights.snapshot && JSON.parse(project.tools).includes("review")
        ? btn("checks", "Проверить проект")
        : "") +
      (writable()
        ? btn("move", "Переместить") + btn("saveNote", "Сохранить с пояснением")
        : "") +
      btn("zoom", "−", null, "-2") +
      btn("zoom", "+", null, "2") +
      btn("reading", focusMode ? "Вернуть панели" : "Только код") +
      btn("invisible", "Скрытые символы") +
      btn("split", "Рядом с файлом") +
      btn("wrap", "Читать с переносом") +
      (path.endsWith(".md") ? btn("markdown", "Читать Markdown") : "") +
      "</div>" +
      "<small>Ctrl+P для поиска · " +
      (canFormatJSON() ? "Alt+Shift+F для форматирования JSON · " : "") +
      "Ctrl+/ для комментариев Python · Escape и Tab для выхода из редактора</small>" +
      '<div class="row">' +
      field("line", "Строка", "1", 'type="number" min="1" required') +
      field("col", "Столбец", "1", 'type="number" min="1" required') +
      "</div>",
    "Перейти",
    (d) => jump(path, +d.line, +d.col),
    true,
  );
  // Keep the search input outside the coordinate form so Enter never submits both.
  $("#dialogForm").insertAdjacentHTML(
    "beforebegin",
    '<div class="project-search">' +
      '<input id="searchFiles" role="combobox" autocomplete="off" aria-autocomplete="list" aria-expanded="false" aria-controls="matches" aria-describedby="searchHelp" placeholder="Путь по частям или текст проекта" aria-label="Поиск по проекту">' +
      '<small id="searchHelp">↑ ↓ Выбрать результат · Enter Открыть</small>' +
      '<div id="matches" role="listbox" aria-label="Результаты поиска" hidden></div>' +
      '<small id="noMatch" role="status"></small></div>',
  );
  const search = $("#searchFiles"),
    matches = $("#matches");
  let items, index;
  function selectMatch(next) {
    items[index]?.setAttribute("aria-selected", "false");
    index = next;
    const item = items[index];
    item.setAttribute("aria-selected", "true");
    search.setAttribute("aria-activedescendant", item.id);
    if (next === 0) matches.scrollTop = 0;
    else item.scrollIntoView({ block: "nearest" });
  }
  search.focus();
  search.oninput = () => {
    const term = search.value.trim().toLowerCase(),
      parts = term.split(/\s+/);
    const paths = [],
      hits = [];
    const option = (target, content) =>
      '<button type="button" tabindex="-1" role="option" aria-selected="false" data-a="jump" data-id="' +
      esc(JSON.stringify(target)) +
      '">' +
      content +
      "</button>";
    const group = (label, list) =>
      list.length
        ? '<div role="group" aria-label="' +
          label +
          '"><h3>' +
          label +
          " · " +
          list.length +
          "</h3>" +
          list.join("") +
          "</div>"
        : "";
    if (term)
      for (const name of names) {
        if (parts.every((p) => name.toLowerCase().includes(p)))
          paths.push(option([name], ico("File") + esc(name)));
        if (hits.length >= 200) continue;
        const lines = (name === path ? $("#code").value : project.files[name])
          .replace(/\r\n?/g, "\n")
          .split("\n");
        for (let i = 0; i < lines.length && hits.length < 200; i++) {
          const col = lines[i].toLowerCase().indexOf(term);
          if (col >= 0)
            hits.push(
              option(
                [name, i + 1, col + 1, term.length],
                ico("CodeXml") +
                  "<span>" +
                  esc(name) +
                  " · стр. " +
                  (i + 1) +
                  "<code>" +
                  (col > 20 ? "…" : "") +
                  esc(lines[i].slice(Math.max(0, col - 20), col)) +
                  "<mark>" +
                  esc(lines[i].slice(col, col + Math.min(term.length, 60))) +
                  "</mark>" +
                  esc(lines[i].slice(col + term.length, col + 60)) +
                  (lines[i].length > col + 60 ? "…" : "") +
                  "</code></span>",
              ),
            );
        }
      }
    matches.innerHTML =
      group("Пути файлов", paths) + group("Строки кода", hits);
    items = matches.querySelectorAll('[role="option"]');
    items.forEach((item, i) => (item.id = "match-" + i));
    matches.hidden = !items.length;
    search.setAttribute("aria-expanded", String(!matches.hidden));
    $("#noMatch").textContent = term && !items.length ? "Совпадений нет" : "";
    if (items.length) selectMatch(0);
    else search.removeAttribute("aria-activedescendant");
  };
  search.onkeydown = (e) => {
    if (e.isComposing || !items?.length || e.altKey || e.metaKey || e.ctrlKey)
      return;
    if (e.key === "Enter") {
      e.preventDefault();
      items[index].click();
    } else if (e.key === "ArrowUp" || e.key === "ArrowDown") {
      e.preventDefault();
      const delta = e.key === "ArrowUp" ? -1 : 1;
      selectMatch((index + delta + items.length) % items.length);
    }
  };
}
function jobAnswer(j) {
  let text = j.answer || statusText[j.status];
  if (j.status === "queued") text += " · впереди " + j.ahead;
  if (["running", "queued"].includes(j.status))
    text += " · с " + stamp(j.updated) + " · до " + stamp(j.updated + 240);
  if (j.visibility === "private") text = "Личный диалог · " + text;
  if (j.visibility === "once") text = "Разовый ответ · " + statusText[j.status];
  if (j.kind === "chat" && j.details?.truncated)
    text += "\nОтвет прерван по лимиту. Замена отключена.";
  return text;
}
function codeBlocks(text) {
  return [
    ...text.matchAll(
      /(?:^|\n)\x60{3}[^\n]*\n([\s\S]*?)\r?\n\x60{3}[ \t]*(?=\r?\n|$)/g,
    ),
  ].map((m) => m[1]);
}
function offer(j) {
  return (
    writable() &&
    j.status === "done" &&
    j.rev === project.rev &&
    !j.details?.truncated &&
    codeBlocks(j.answer).length > 0
  );
}
function modelProposal(j) {
  if (!j || !offer(j)) throw Error("Предложение недоступно");
  const blocks = codeBlocks(j.answer);
  dialog(
    "Проверить правку",
    '<label>Блок кода<select id="which">' +
      options(
        blocks.map((_, i) => i + 1),
        1,
      ) +
      "</select></label>" +
      field("dest", "Путь файла", path, "required") +
      '<label>Текст для сравнения<textarea rows="12" name="text"></textarea></label>' +
      (path.endsWith(".py")
        ? checked("single", "Заменить только одноимённую функцию")
        : ""),
    "Сравнить",
    async (d) => {
      const name = d.dest;
      if (path !== name && Object.hasOwn(project.files, name))
        throw Error("Этот путь занят");
      let text = d.text;
      let report = name;
      if (name.endsWith(".py")) {
        const info = await api(url("/inspect"), {
          path: name,
          rev: project.rev,
          text,
          single: !!d.single,
        });
        if (info.syntax) throw Error(info.syntax);
        text = info.text;
        if (info.removed.length)
          report += " · Исчезнут определения " + info.removed.join(", ");
        if (info.unknown.length)
          report +=
            " · Модули вне стандартной библиотеки и проекта " +
            info.unknown.join(", ");
      }
      return compare({ path: name, text }, report, "Проверьте изменения", () =>
        change(name, text, { job: j.id, createOnly: name !== path }),
      );
    },
    true,
  );
  const swap = () => {
    $("#dialogForm textarea").value = blocks[+$("#which").value - 1];
  };
  $("#which").onchange = swap;
  swap();
}
function contextDialog(shell = false) {
  const form = $(shell ? "#run" : "#ask");
  const question = form.querySelector("input,textarea,select").value;
  const provider = shell ? "shell" : $("#ask select").value;
  const local = provider === "local",
    remote = !shell && !local,
    model = me.providers[provider],
    recipient = me.recipients?.[provider],
    tick = epoch,
    file = path,
    version = project.rev;
  const checkCurrent = () => {
    if (
      tick !== epoch || !form.isConnected || path !== file ||
      version !== project?.rev || dirty() ||
      (!shell && form.elements.provider.value !== provider) ||
      (remote && (!model || !recipient || me.providers[provider] !== model ||
        me.recipients?.[provider] !== recipient || project.local_only?.includes(file)))
    )
      throw Error("Выбор изменился. Сохраните файл и проверьте запрос заново.");
  };
  checkCurrent();
  const code = $("#code");
  const start = code.value.slice(0, code.selectionStart).split("\n").length;
  const end = code.value
    .slice(0, Math.max(code.selectionStart, code.selectionEnd - 1))
    .split("\n").length;
  const privacy =
    '<label>Видимость<select name="visibility"><option value="team">Все участники и будущие читатели</option><option value="private">Только я</option>' +
    (provider === "ollama"
      ? '<option value="once">Разовый ответ без записи текста</option>'
      : "") +
    "</select></label>";
  const modes =
    '<label>Фрагмент<select name="mode"><option value="whole">Файлы целиком</option><option value="range">Строки текущего файла</option><option value="signatures">Сигнатуры Python</option><option value="diff">Изменения от версии</option></select></label>';
  const fields = shell
    ? '<label>Часовой пояс<select name="tz"><option>UTC0</option><option>MSK-3</option><option>EST5</option></select></label><label>Стандартный ввод<textarea name="stdin" maxlength="8192"></textarea></label>'
    : local
      ? ""
      : modes +
        '<div class="row wrap">' +
        field("start", "От строки", start, 'type="number" min="1"') +
        field("end", "До строки", end, 'type="number" min="1"') +
        versionSelect("base", "Базовая версия", project.versions[1]?.rev) +
        field(
          "context",
          "Соседних строк",
          3,
          'type="number" min="0" max="10"',
        ) +
        "</div>" +
        checked(
          "alias",
          "Скрыть пути вложений. Упоминания в тексте сохранятся",
        ) +
        checked("mask", "Заменить телефоны и почту", true) +
        '<label>Исключить строки после извлечения. На строку три числа через пробел — номер вложения, от и до<textarea name="omit"></textarea></label>'+
        '<label>Открыть отдельные даты в формате ГГГГ/ММ/ДД. На строку номер вложения и номер даты из просмотра<textarea name="reveal"></textarea></label>'+
        field("names", "Заменить имена через запятую") +
        checked("hints", "Только подсказка без решения") +
        checked("english", "Пояснения по-английски") +
        (provider === "ollama"
          ? field(
              "output",
              "Предел ответа в токенах",
              768,
              'type="number" min="1" max="4096"',
            )
          : "");
  dialog(
    shell ? "Подготовить команду" : "Состав запроса",
    "<p>" +
      esc(shell ? "Команда без сети" : modelLabel(provider, model)) +
      "</p><label>" +
      (shell ? "Команда" : "Вопрос") +
      '<textarea required name="question" maxlength="4000"></textarea></label>' +
      (shell ? "" : privacy) +
      (local
        ? ""
        : "<small>Отметьте файлы. Снимите все отметки для запроса без вложений.</small>" +
          pathsList(shell) +
          '<small id="estimate"></small>') +
      fields,
    shell ? "К подтверждению" : local ? "Запустить проверку" : "Предпросмотр",
    async (d) => {
      const extra = shell
        ? { paths: chosen(), stdin: d.stdin,tz:d.tz }
        : { visibility: d.visibility };
      if (!shell && !local) {
        Object.assign(extra, {
          paths: chosen(),
          alias: !!d.alias,
          mask: !!d.mask,
          omit:parseLines(d.omit).map(l=>l.split(/\s+/).map(Number)),
          reveal:parseLines(d.reveal).map(l=>l.split(/\s+/).map(Number)),
          hints: !!d.hints,
          names: d.names
            .split(",")
            .map((n) => n.trim())
            .filter(Boolean),
          language: d.english ? "en" : "ru",
          output: +d.output || 768,
        });
        if (d.mode === "range")
          Object.assign(extra, { start: +d.start, end: +d.end });
        if (d.mode === "diff")
          Object.assign(extra, { base: +d.base, context: +d.context });
        if (d.mode === "signatures") extra.signatures = true;
      }
      const send = () => {
        checkCurrent();
        modal.close();
        return task(
          form,
          { question: d.question, command: d.question, provider },
          extra,
          true,
        ).catch((e) => notice(e.message));
      };
      if (local) return send();
      if (shell) {
        if (
          confirm(
            "Запуск без сети. Вывод видят все участники.\n" +
              d.question +
              "\n" +
              extra.paths.join("\n")+shellSnapshot(extra.paths)+" · "+d.tz,
          )
        )
          return send();
        return;
      }
      checkCurrent();
      const pending = $("#dialogForm");
      Object.assign(extra, { model, recipient });
      const preview = await api(url("/preview"), {
        ...extra,
        path: file,
        provider,
        question: d.question,
        rev: version,
      });
      if (!modal.open || !pending.isConnected) return;
      checkCurrent();
      extra.previewHash = preview.hash;
      dialog(
        "Передать в " + modelLabel(provider, model) + "?",
        "<p>Получатель · <b>" + esc(recipient) + "</b></p>" +
          '<p class="warn">' +
          esc(provider === "ollama" ? me.site : "Возможны расходы") +
          " · " +
          esc(me.retention[provider]) +
          " · " +
          esc(
            {
              team: "История для команды",
              private: "Личный диалог",
              once: "Разовый ответ",
            }[extra.visibility],
          ) +
          "</p>" +
          compareBundle(preview,recipient+" · "+model)+
          "<small>Примерно " +
          preview.tokens +
          " токенов. Резерв ответа " +
          preview.reserve +
          '</small><pre class="diff" id="preview">' +
          esc(preview.payload) +
          "</pre>",
        "Подтвердить отправку",
        send,
        true,
      );
    },
    true,
  );
  const q = $("#dialogForm textarea[name=question]");
  q.value = question;
  if (shell && Object.keys(project.policy.scripts || {}).length)
    q.readOnly = true;
  if (!shell)
    q.oninput = () =>
      q.setCustomValidity(
        /-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|github_pat_\w{25,}|gh[pousr]_\w{32,}|sk-(?:ant-|proj-)[\w-]{20,}/.test(
          q.value,
        )
          ? "Удалите ключ"
          : "",
      );
  if (!local) {
    const update = () => {
      const parts = chosen().map((k) => [
        k,
        Math.ceil(byteSize(project.files[k]) / 3),
      ]);
      $("#estimate").textContent =
        "Оценка для целых файлов · " +
        parts.map(([k, t]) => k + " ≈ " + t).join(" · ") +
        " · всего ≈ " +
        parts.reduce((n, p) => n + p[1], 0) +
        " токенов";
    };
    $("#dialogForm").onchange = update;
    update();
  }
}

function memberDialog(member) {
  const rights = member?.rights || {};
  const list = project.members
    .map(
      (m) =>
        '<div class="entry spread">' +
        esc(m.name) +
        " · " +
        (m.rights.snapshot ? "Текущий снимок" : roles[m.role]) +
        (m.rights.until ? " · до "+new Date(m.rights.until*1000).toLocaleString() : "") +
        (m.rights.reviewAfter*1000<Date.now() ? " · пересмотрите права" : "") +
        (owner()
          ? '<div class="row">' +
            btn("editRights", "Права", "", m.name) +
            btn("remove", "Отозвать", "X", m.name) +
            "</div>"
          : "") +
        "</div>",
    )
    .join("");
  const settings =
    field("name", "Логин", member?.name || "", "required maxlength=40") +
    '<label>Права<select name="role"><option value="read">Чтение</option><option value="edit" ' +
    (member?.role === "edit" ? "selected" : "") +
    ">Редактор</option></select></label>" +
    '<details><summary>Ограничения и разрешения</summary><div class="stack">' +
    checked(
      "snapshot",
      "Только текущий снимок без истории и заданий (для чтения)",
      rights.snapshot,
    ) +
    checked(
      "future",
      "История только с момента предоставления доступа",
      rights.future,
    ) +
    checked(
      "archive",
      "Разрешить ZIP. Запрет не мешает ручному копированию",
      rights.archive !== false,
    ) +
    field("until","Доступ до, по UTC",rights.until ? new Date(rights.until*1000).toISOString().slice(0,16) : "",'type="datetime-local"') +
    field("reason","Основание для журнала проекта",rights.reason||"","maxlength=120") +
    "<small>Для редакторов</small>" +
    checked("shell", "Терминал", rights.shell === true) +
    checked("ollama", "Передача кода в Ollama", rights.ollama === true) +
    checked("tools", "Настройка встроенных проверок", rights.tools) +
    field("folder", "Рабочая папка, например docs", rights.folder) +
    field(
      "limit",
      "Личный дневной лимит задач",
      rights.limit ?? "",
      'type="number" min="0"',
    ) +
    "</div></details>";
  dialog(
    "Участники",
    '<p class="muted">Обычные читатели видят общие запросы и вывод терминала. Редакторы используют квоту владельца.</p><div class="entry">' +
      esc(project.owner) +
      " · Владелец</div>" +
      list +
      (owner() ? settings : btn("leave", "Покинуть проект")),
    owner() ? "Сохранить доступ" : "",
    (d) =>
      access({
        ...d,
        until: d.until ? Date.parse(d.until+"Z")/1000 : null,
        shell: !!d.shell,
        ollama: !!d.ollama,
        archive: !!d.archive,
        snapshot: !!d.snapshot,
        future: !!d.future,
        tools: !!d.tools,
        limit: d.limit === "" ? null : +d.limit,
      }),
  );
}
function projectDialog() {
  const sizes = Object.entries(project.files)
    .map(([k, v]) => [k, byteSize(v)])
    .sort((a, b) => b[1] - a[1]);
  dialog(
    "О проекте",
    "<h2>" +
      esc(project.title) +
      "</h2><small>" +
      esc(project.source) +
      " · " +
      sizes.length +
      " файлов · доступно " +
      (2097152 - sizes.reduce((sum, x) => sum + x[1], 0)) +
      " Б</small>" +
      "<details><summary>Крупнейшие файлы</summary>" +
      sizes
        .slice(0, 10)
        .map(
          ([k, n]) => '<div class="entry">' + esc(k) + " · " + n + " Б</div>",
        )
        .join("") +
      "</details>" +
      checked("pin", "Закрепить проект", project.personal.pin) +
      field("note", "Личная заметка", project.personal.note, "maxlength=500") +
      (project.rights.archive === false
        ? ""
        : btn("export", "Скачать ZIP", "Download")) +
      (owner()
        ? btn("editSettings", "Название и стартовый файл") +
          btn("policy", "Приватность и лимиты", "Lock") +
          btn("destroy", "Удалить проект", "Trash2", "", "danger")
        : btn("leave", "Покинуть проект")),
    "Сохранить для меня",
    (d) => updateProject("/personal", { note: d.note, pin: !!d.pin }),
  );
}
async function updateProject(endpoint, data, next = path) {
  await api(url(endpoint), data);
  modal.close();
  await reload(project.id, next);
}
function versionTools() {
  dialog(
    "Действия с версиями",
    versionSelect("target", "Версия", project.versions[1]?.rev) +
      versionSelect(
        "base",
        "Сравнить от версии",
        project.versions.at(-1)?.rev,
      ) +
      '<div class="row wrap">' +
      btn("diffPair", "Сравнить пару") +
      btn("fileHistory", "История файла") +
      (owner()
        ? btn("restoreOne", "Вернуть текущий файл") +
          btn("mark", "Метка версии") +
          btn("fork", "Создать ответвление")
        : "") +
      "</div>" +
      (project.rights.archive === false
        ? ""
        : btn("exportVersion", "Выбрать файлы для ZIP")),
    "",
    null,
    true,
  );
}
async function saveFile(note = "") {
  const code = $("#code"),
    original = path,
    pid = project.id;
  const text = endings(code.value, project.files[path]);
  try {
    await change(path, text, { note });
  } catch (error) {
    if (project?.id !== pid || path !== original) throw error;
    const remote = await api(url());
    if (remote.rev === project.rev) throw error;
    const same = project.files[path] === remote.files[path];
    if (remote.files[path] === text) {
      project.files[path] = text;
      project.rev = remote.rev;
      sync();
      notice("Сохранение подтверждено. Новые правки остались в редакторе.");
      return;
    }
    const combined = same
      ? "<p>Другой файл изменён. Перенести правку на версию " +
        remote.rev +
        "?</p>"
      : "<details><summary>Общий исходник</summary><pre>" +
        esc(project.files[path]) +
        "</pre></details><p>Текущая версия " +
        remote.rev +
        "</p><pre>" +
        esc(remote.files[path] ?? "Файл удалён") +
        "</pre>";
    dialog(
      "Согласуйте правки",
      combined +
        '<label>Ваш текст<textarea name="merged" rows="12"></textarea></label>',
      "Сохранить новую версию",
      async (d) => {
        if (!allowSave()) return;
        await api(
          url("/files"),
          {
            rev: remote.rev,
            path,
            text: endings(d.merged, project.files[path]),
            note,
          },
          "PUT",
        );
        modal.close();
        await reload();
      },
      true,
    );
    $("#dialogForm textarea").value = code.value;
  }
}
function splitCells(line) {
  const cells=[""];
  for(let i=0;i<line.length;i++){
    if(line[i]==="\\" && /[\\|]/.test(line[i+1]||""))cells[cells.length-1]+=line[++i];
    else if(line[i]==="|")cells.push("");
    else cells[cells.length-1]+=line[i];
  }
  if(cells[0]==="")cells.shift();
  if(cells.at(-1)==="")cells.pop();
  return cells;
}
function markdown(text) {
  const lines=text.split("\n"),parts=[],refs=new Set(),notes=new Set();
  const inline=value=>value.split(/(\x60[^\x60]*\x60)/).map((word,j)=>{
    if(j%2)return "<code>"+esc(word.slice(1,-1))+"</code>";
    return esc(word).replace(/\*\*([^*]+)\*\*/g,"<strong>$1</strong>");
  }).join("");
  const row=(line,tag)=>"<tr>"+splitCells(line).map(c=>"<"+tag+">"+inline(c.trim())+"</"+tag+">").join("")+"</tr>";
  for(let i=0;i<lines.length;i++){
    const line=lines[i],fence=/^ {0,3}(\x60{3,}|~{3,})/.exec(line);
    if(fence){
      const block=[],close=new RegExp("^ {0,3}"+fence[1][0]+"{"+fence[1].length+",}\\s*$");
      while(++i<lines.length&&!close.test(lines[i]))block.push(lines[i]);
      parts.push('<div><button type="button" data-copy-block>Скопировать код</button><pre><code>'+esc(block.join("\n"))+'</code></pre></div>');
      continue;
    }
    for(const m of line.matchAll(/\[\^([^\]\s]{1,80})\](:?)/g))(m[2]?notes:refs).add(m[1]);
    const heading=line.match(/^(#{1,6}) (.*)/),step=line.match(/^(\s*)(\d{1,8})[.)] (.*)/),task=line.match(/^[-*] \[([ xX])\] (.*)/);
    if(heading)parts.push("<h"+heading[1].length+">"+inline(heading[2])+"</h"+heading[1].length+">");
    else if(line.includes("|") && /^[ |:-]+$/.test(lines[i+1]||"") && lines[i+1].includes("-")){
      parts.push('<div class="readTable"><table>'+row(line,"th"));i++;
      while(lines[i+1]?.includes("|"))parts.push(row(lines[++i],"td"));
      parts.push("</table></div>");
    }else if(step){
      const depth=Math.min(8,Math.floor(step[1].replaceAll("\t","    ").length/2));
      parts.push("<div>".repeat(depth)+'<ol start="'+step[2]+'"><li>'+inline(step[3])+"</li></ol>"+"</div>".repeat(depth));
    }else if(task){
      parts.push('<label><input type="checkbox" data-step="'+i+'" '+(task[1]!==" "?"checked":"")+">"+inline(task[2])+"</label>");
    }else if(line.trim())parts.push('<p><button type="button" data-line="'+(i+1)+'" title="Открыть строку">'+(i+1)+"</button> "+inline(line)+"</p>");
  }
  for(const key of refs)if(!notes.has(key))parts.push("<p>Нет пояснения · "+esc(key)+"</p>");
  for(const key of notes)if(!refs.has(key))parts.push("<p>Сноска не используется · "+esc(key)+"</p>");
  return parts.join("");
}
const articleSteps=new Map();
function renderMarkdown(code){
  dialog(path,'<p>Снимок № '+project.rev+(code.value!==project.files[path]?" · черновик":"")+
    '</p><button type="button" id="printArticle">Печать</button><div class="markdown">'+markdown(code.value)+'</div>',"",null,true);
  $("#printArticle").onclick=()=>window.print();
  for(const b of document.querySelectorAll("[data-copy-block]"))b.onclick=async()=>{
    try{await navigator.clipboard.writeText(b.nextElementSibling.textContent);b.textContent="Скопировано";}
    catch{b.textContent="Выделите текст для копирования";}
  };
  for(const b of document.querySelectorAll(".markdown [data-line]"))b.onclick=()=>jump(path,+b.dataset.line,1,code.value.split("\n")[+b.dataset.line-1].length);
  for(const b of document.querySelectorAll(".markdown [data-step]")){
    const k=JSON.stringify([me.user,project.id,path,project.rev,b.dataset.step]);
    b.checked=articleSteps.get(k)??b.checked;
    b.onchange=()=>articleSteps.set(k,b.checked);
  }
}

async function workbench(action, id) {
  const code = $("#code"),
    rev = project.rev;
  const selectedVersion = () => +$("#dialogForm [name=target]").value;
  switch (action) {
    case "focusReader":return focusReader();
    case "singleSwitch":return singleSwitch();
    case "parallelReports": return parallelReports();
    case "traceLog":return traceDialog();
    case "taskBrief":return taskBrief();
    case "localTable": return localTable();
    case "routerHistory": return routerHistory();
    case "reviewRoom": return reviewRoom();
    case "skillQueue": return skillQueue();
    case "guardPanel": return guardPanel();
    case "handoffPanel": return handoffPanel();
    case "studioPanel": return studioPanel();
    case "tutorPanel": return tutorPanel();
    case "analysisPanel": return analysisPanel();
    case "copyRange": return copyRange();
    case "lineTools":return lineTools();
    case "advice":return advice(id);
    case "readPanel": return readerPanel();
    case "enclose": {
      const range=findEnclosing(code.value,code.selectionStart,code.selectionEnd);
      modal.close();code.focus();
      if(range)code.setSelectionRange(...range);
      else notice("Границы не найдены");
      return;
    }
    case "climateSample": return sampleDialog();
    case "inspectData": return Inspector.open();
    case "junit":
      return reportsDialog();
    case "navigate":
      return navigation();
    case "jump":
      return jump(...JSON.parse(id));
    case "back":
    case "forward": {
      const src = action === "back" ? navBack : navFuture,
        dest = action === "back" ? navFuture : navBack;
      if (!src.length) throw Error("Нет переходов");
      if (!lose()) return;
      const [name, a, b, scroll] = src.pop();
      dest.push([path, code.selectionStart, code.selectionEnd, code.scrollTop]);
      if (!Object.hasOwn(project.files, name)) throw Error("Файл недоступен");
      modal.close();
      path = name;
      render();
      $("#code").focus();
      $("#code").setSelectionRange(a, b);
      $("#code").scrollTop = scroll;
      sync();
      return;
    }
    case "zoom":
      fontStep = Math.max(11, Math.min(23, fontStep + Number(id)));
      $(".code").className = "code zoom" + fontStep;
      return;
    case "reading":
      focusMode = !focusMode;
      $(".frame").classList.toggle("reading", focusMode);
      updateJobTabs();
      modal.close();
      code.focus();
      return;
    case "invisible":
      return dialog(
        "Скрытые символы",
        "<pre>" +
          esc(
            code.value
              .replace(/\t/g, "→  ")
              .replace(/ +$/gm, (s) => "·".repeat(s.length))
              .replace(
                /[\p{Cf}\u0000-\u0008\u000B-\u001F]/gu,
                (c) => "[U+" + c.codePointAt(0).toString(16) + "]",
              ),
          ) +
          "</pre>",
        "",
        null,
        true,
      );
    case "split": {
      dialog(
        "Сопоставить файлы",
        '<select id="peer">' +
          options(
            Object.keys(project.files),
            Object.keys(project.files).find((k) => k !== path),
          ) +
          '</select><div class="split"><pre>' +
          esc(code.value) +
          '</pre><pre id="second"></pre></div>',
        "",
        null,
        true,
      );
      const show = () =>
        ($("#second").textContent = project.files[$("#peer").value]);
      $("#peer").onchange = show;
      show();
      return;
    }
    case "wrap":
      return dialog(
        "Чтение с переносом",
        "<ol class='wrapped'>" +
          code.value
            .split("\n")
            .map((l) => "<li>" + esc(l) + "</li>")
            .join("") +
          "</ol>",
        "",
        null,
        true,
      );
    case "markdown": return renderMarkdown(code);
    case "context":
      return contextDialog();
    case "shellOptions":
      return contextDialog(true);
    case "erase":
      if (
        confirm(
          "Удалить вопрос и ответ из текущей базы? В старых резервных копиях они могут оставаться.",
        )
      ) {
        await api(url("/jobs/" + id + "/erase"), {});
        historyRows = historyRows.filter((job) => job.id !== id);
        await refreshJobs();
        renderJobs();
      }
      return;
    case "history": {
      dialog(
        "Поиск по заданиям",
        '<input id="historySearch" placeholder="Текст запроса или вывода"><select id="historyPath"><option value="">Все файлы</option>' +
          options([...new Set(historyRows.map((j) => j.path))]) +
          '</select><select id="historyAuthor"><option value="">Все авторы</option>' +
          options([...new Set(historyRows.map((j) => j.author))]) +
          '</select><div id="historyList"></div>',
        "",
        null,
        true,
      );
      const search = () => {
        $("#historyList").innerHTML = historyRows
          .filter(
            (j) =>
              (!$("#historyPath").value ||
                j.path === $("#historyPath").value) &&
              (!$("#historyAuthor").value ||
                j.author === $("#historyAuthor").value) &&
              (j.prompt + "\n" + j.answer)
                .toLowerCase()
                .includes($("#historySearch").value.toLowerCase()),
          )
          .map(
            (j) =>
              "<details><summary>" +
              esc(
                j.path +
                  " · " +
                  j.author +
                  " · v" +
                  j.rev +
                  " · " +
                  j.prompt.slice(0, 70),
              ) +
              "</summary><pre>" +
              esc(j.prompt + "\n" + jobAnswer(j)) +
              "</pre></details>",
          )
          .join("");
      };
      $("#dialogForm").oninput = search;
      search();
      return;
    }
    case "streams": {
      const data = historyRows.find((j) => j.id === id).details;
      dialog(
        "Среда команды",
        "<small>" +
          esc(data.image) +
          " · Python " +
          esc(data.python) +
          " · " +
          data.memoryMiB +
          " МиБ · " +
          data.pids +
          " процессов · " +
          data.cpus +
          ' CPU</small><select id="stream"><option>stdout</option><option>stderr</option></select><pre id="streamText"></pre>' +
          '<p>'+esc(exitHelp(data.exit))+'</p><label>Строки<select id="severity"><option value="all">Все</option><option value="errors">Ошибки</option><option value="warnings">Предупреждения</option></select></label>'+
          telemetry(data)+btn("quoteError", "Добавить выделение в вопрос", "", id),
        "",
        null,
        true,
      );
      const show = () =>
        ($("#streamText").innerHTML = colored(data[$("#stream").value], $("#severity").value));
      $("#severity").onchange=show;
      $("#stream").onchange = show;
      show();
      return;
    }
    case "quoteError": {
      const selection = getSelection(),
        q = $("#ask textarea");
      if (
        !q ||
        !selection.rangeCount ||
        !$("#streamText").contains(
          selection.getRangeAt(0).commonAncestorContainer,
        ) ||
        !selection.toString()
      )
        throw Error("Выделите строки вывода");
      const value =
        q.value +
        "\nv" +
        historyRows.find((j) => j.id === id).rev +
        "\n" +
        selection.toString();
      if (value.length > 4000) throw Error("Сократите выделение");
      q.value = value;
      q.dispatchEvent(new Event("input"));
      modal.close();
      return;
    }
    case "editRights":
      return memberDialog(project.members.find((m) => m.name === id));
    case "leave":
      if (lose() && confirm("Покинуть рабочую копию?")) {
        await api(url("/leave"), {});
        modal.close();
        await reload(null);
      }
      return;
    case "editSettings":
      return dialog(
        "Настройки проекта",
        field("title", "Название", project.title, "required maxlength=64") +
          '<label>Стартовый файл<select name="start">' +
          options(Object.keys(project.files), project.policy.start || path) +
          "</select></label>" +
          checked(
            "archived",
            "Архив · запретить изменения и задания",
            project.policy.archived,
          ),
        "Сохранить",
        (d) => updateProject("/settings", { ...d, archived: !!d.archived }),
      );
    case "policy":
      return dialog(
        "Приватность и лимиты",
        checked(
          "cloud",
          "Разрешить облачные модели владельцу",
          project.policy.cloud !== false,
        ) +
          '<label>Закрытые для моделей пути, по одному в строке<textarea name="blocked">' +
          esc((project.policy.blocked || []).join("\n")) +
          "</textarea></label>" +
          field(
            "days",
            "Срок диалогов в сутках, 0 отключает очистку по времени",
            project.policy.days || 0,
            'type="number" min="0" max="3650"',
          ) +
          '<label>Среда терминала<select name="runtime"><option value="">По настройке сервера</option>' +
          options(["runsc", "kata", "kata-runtime"], project.policy.runtime) +
          "</select></label>" +
          '<label>Разрешённые сценарии JSON. Пустой объект разрешает произвольные команды<textarea name="scripts" rows="3" placeholder=&quot;tests&quot;>' +
          esc(JSON.stringify(project.policy.scripts || {}, null, 2)) +
          '</textarea></label><small>Пример {"tests":"python -m unittest"}. Содержимое самих файлов может менять поведение команды.</small>' +
          field(
            "reserve",
            "Резерв дневных заданий для терминала",
            project.policy.reserve || 0,
            'type="number" min="0"',
          ) +
          '<p class="warn">Смена правил отменит текущие обращения к моделям. Сокращение срока удалит старые беседы из рабочей базы.</p>',
        "Применить",
        (d) =>
          updateProject("/policy", {
            cloud: !!d.cloud,
            previous_blocked: project.policy.blocked || [],
            blocked: parseLines(d.blocked),
            days: +d.days,
            reserve: +d.reserve,
            runtime: d.runtime,
            scripts: JSON.parse(d.scripts),
          }),
      );
    case "move":
      if (lose())
        return dialog(
          "Переместить файл",
          (project.local_only?.includes(path)
            ? '<p class="warn">Передача моделям останется запрещённой. Владелец сможет пересмотреть новый путь в настройках приватности.</p>' : "") +
          field("dest", "Новый путь", path, "required maxlength=240"),
          "Переместить",
          (d) =>
            allowSave() &&
            updateProject("/move", { rev, path, dest: d.dest }, d.dest),
        );
      return;
    case "saveNote":
      return dialog(
        "Сохранить с пояснением",
        field("note", "Причина изменения", "", "maxlength=250 required"),
        "Сохранить",
        (d) => saveFile(d.note),
      );
    case "versionTools":
      return versionTools();
    case "diffPair":
      return compare(
        {
          base: +$("#dialogForm [name=base]").value,
          target: selectedVersion(),
        },
        "Текущая версия останется неизменной",
        "Сравнение версий",
      );
    case "fileHistory": {
      const data = await api(url("/history?path=" + encodeURIComponent(path)));
      return dialog(
        path,
        "<p>Изменения · " +
          esc(data.revs.join(", ")) +
          "</p>" +
          (data.gaps.length
            ? "Есть пропуски истории перед версиями " +
              esc(data.gaps.join(", "))
            : ""),
      );
    }
    case "restoreOne": {
      const target = selectedVersion(),
        source = await api(url("/versions/" + target));
      if (!Object.hasOwn(source.files, path))
        throw Error("Файл отсутствует в этой версии");
      return compare(
        { path, text: source.files[path] },
        path + " · v" + target,
        "Вернуть один файл",
        () => allowSave() && updateProject("/restore", { rev, target, path }),
      );
    }
    case "mark": {
      const target = selectedVersion();
      return dialog(
        "Метка версии " + target,
        field(
          "label",
          "Пустое поле удаляет метку",
          project.versions.find((v) => v.rev === target).label || "",
          "maxlength=64",
        ),
        "Сохранить",
        (d) => updateProject("/mark", { target, label: d.label }),
      );
    }
    case "fork": {
      const target = selectedVersion();
      return dialog(
        "Независимая копия версии " + target,
        field("title", "Название", "", "maxlength=64 required"),
        "Создать",
        async (d) => {
          const copy = await api(url("/fork"), { target, title: d.title });
          modal.close();
          await reload(copy.id);
        },
      );
    }
    case "exportVersion": {
      const target = selectedVersion(),
        data = await api(url("/versions/" + target));
      return dialog(
        "Экспорт версии " + target,
        '<div class="choices">' +
          Object.keys(data.files)
            .map((k) => checked("paths", k, true, k))
            .join("") +
          "</div>",
        "Скачать ZIP",
        () => {
          const names = chosen();
          if (!names.length) throw Error("Отметьте файлы");
          const params = new URLSearchParams({ rev: target });
          if (names.length !== Object.keys(data.files).length)
            for (const k of names) params.append("paths", k);
          location.assign(url("/export?" + params));
          modal.close();
        },
      );
    }
    case "schemas":return schemaDialog();
    case "dependencies":{
      const id=project.id;
      const result=await api(url("/validate-data"),{rev,mode:"deps"});
      if(project?.id===id&&project.rev===rev)dialog("Зависимости снимка",'<p>Локальная проверка package-lock v2/v3, манифестов Python и прямых импортов. Имена пакетов и модулей могут отличаться.</p><pre>'+esc(result.lines.join("\n"))+'</pre>',"",null,true);
      return;
    }
    case "explainPy":
    case "checks": {
      if (dirty()) throw Error("Сначала сохраните файл");
      const target = id ? +id : null;
      const data = await api(url("/checks"), { rev, target, hints: action === "explainPy" });
      dialog(
        "Замечания проекта",
        '<div class="stack">' +
          versionSelect(
            "base",
            "Показать новые по сравнению с",
            project.versions[1]?.rev,
          ) +
          btn("newIssues", "Только новые") +
          btn("checks", "Все замечания") +
          btn("schemas","Проверить данные и индексы") +
          btn("dependencies","Зависимости снимка") +
          btn("explainPy", "Разобрать Python по строкам") +
          (action === "explainPy" ? "<p>Эвристические подсказки для ручной проверки. Код не выполнялся. Имена с подчёркиванием в начале исключены из поиска пропущенных аргументов.</p>" : "") +
          (data.issues
            .map((i) =>
              btn(
                "jump",
                i.path + " · " + i.line + " · " + i.message,
                "",
                JSON.stringify([i.path, i.line]),
              ),
            )
            .join("") || "Замечаний нет") +
          "</div>",
        "",
        null,
        true,
      );
      return;
    }
    case "newIssues":
      return workbench("checks", $("#dialogForm [name=base]").value);
  }
}
