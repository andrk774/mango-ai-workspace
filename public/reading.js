"use strict";
function streamLines(raw, level) {
  const text = String(raw ?? "")
    .replace(/\x1b\[[0-9;:?]*[ -/]*[@-~]/g, "")
    .replace(/\x1b\][^\x07\n]*(?:\x07|\n|$)/g, "")
    .replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]/g, "");
  const patterns = {
    errors: /error|exception|fatal|ошибк|критич/i,
    warnings: /warn|предупрежд/i,
  };
  return patterns[level]
    ? text
        .split("\n")
        .filter((line) => patterns[level].test(line))
        .join("\n") || "Совпадений нет"
    : text;
}
function exitHelp(exit) {
  const hint =
    {
      0: "Команда вернула успех",
      1: "Общая ошибка, проверьте stderr",
      2: "Проверьте параметры или путь",
      126: "Команду нельзя выполнить",
      127: "Команда не найдена",
      137: "Принудительное завершение, проверьте лимиты",
      143: "Получен сигнал завершения",
    }[exit] || "Значение зависит от команды";
  return Number.isInteger(exit)
    ? "Код " + exit + " · " + hint
    : "Код завершения не получен";
}
function findEnclosing(text, start, end) {
  const candidates = [];
  for (const match of text.matchAll(/[\p{L}\p{N}\p{M}_$]+/gu)) {
    if (match.index <= start && match.index + match[0].length >= end)
      candidates.push([match.index, match.index + match[0].length]);
    if (match.index > start) break;
  }
  const stack = [],
    pairs = { "(": ")", "[": "]", "{": "}" };
  for (let i = 0; i < text.length; i++) {
    if ("'\"\x60".includes(text[i])) {
      const quote = text[i];
      while (++i < text.length && text[i] !== quote) if (text[i] === "\\") i++;
      continue;
    }
    if (Object.hasOwn(pairs, text[i])) stack.push(i);
    else if (")]}".includes(text[i])) {
      const at = stack.pop();
      if (at === undefined || pairs[text[at]] !== text[i]) continue;
      if (at + 1 <= start && end <= i) candidates.push([at + 1, i]);
      if (at <= start && end <= i + 1) {
        const label =
          text
            .slice(Math.max(0, at - 200), at)
            .match(/[\p{L}\p{N}_$.]+$/u)?.[0] || "";
        candidates.push([at - label.length, i + 1]);
      }
    }
  }
  return candidates
    .filter(([a, b]) => a < start || b > end)
    .sort(([a, b], [c, d]) => b - a - d + c)[0];
}
function readerPanel() {
  const code = $("#code"),
    data = code.value.split("\n"),
    pos = code.value.slice(0, code.selectionStart).split("\n").length;
  const symbols = [];
  data.forEach((row, i) => {
    const match =
      /^\s*(?:async\s+)?(?:def|class|function)\s+([\p{L}_$][\p{L}\p{N}_$]*)/u.exec(
        row,
      );
    if (match) symbols.push([i + 1, match[1]]);
  });
  dialog(
    "Навигация по коду",
    `<label>Строка<input id="seekLine" type="range" value="${pos}" min="1" max="${data.length}"></label>
    <label><input type="checkbox" id="operators" checked> Произносить операторы</label>
    <label><input type="checkbox" id="punctuation"> Произносить разделители</label>
    <p id="seekLabel"></p><pre id="seekPreview"></pre>
    <label><input id="readerOn" type="checkbox" ${$("#cursorView") ? "checked" : ""}> Лупа и озвучивание отступа</label>
    <p>Включается для текущего редактора. Глубина показана в пробелах, табуляция считается за четыре.</p>
    <details><summary>Сочетания клавиш</summary>
    <p>Workspace · Ctrl+P для поиска, Ctrl+S для сохранения, Alt+Shift+F для JSON.</p>
    <details><summary>VS Code · Windows и Linux</summary><p>Файл Ctrl+P · сохранить Ctrl+S · формат Shift+Alt+F · сравнить текущий с сохранённым Ctrl+K, затем D.</p></details>
    <details><summary>PyCharm · Windows и Linux</summary><p>Файл Ctrl+Shift+N · сохранить Ctrl+S · формат Ctrl+Alt+L · сравнение выделенных файлов Ctrl+D в окне проекта.</p></details></details>`,
    "Перейти",
    () => {
      const line = +$("#seekLine").value,
        enabled = $("#readerOn").checked;
      $("#cursorView")?.remove();
      $("#readerIndent")?.remove();
      if (enabled) {
        $(".code").insertAdjacentHTML(
          "beforebegin",
          '<output id="cursorView" aria-live="off"></output><span class="visuallyHidden" id="readerIndent" role="status"></span>',
        );
      }
      if (enabled) {
        code.dataset.operators = $("#operators").checked ? "1" : "";
        code.dataset.punctuation = $("#punctuation").checked ? "1" : "";
      }
      jump(path, line);
      if (enabled) updateCursor(code);
    },
  );
  const seek = $("#seekLine");
  seek.oninput = () => {
    const line = +seek.value,
      mark = symbols.findLast(([n]) => n <= line);
    $("#seekLabel").textContent =
      "Строка " + line + (mark ? " · " + mark[1] : "");
    $("#seekPreview").textContent = [
      ...scopes(data, line - 1),
      data[line - 1].slice(0, 160),
    ].join("\n");
  };
  seek.oninput();
}
function updateCursor(code) {
  const view = $("#cursorView");
  if (!view) return;
  const n =
    code.selectionDirection === "forward"
      ? code.selectionEnd
      : code.selectionStart;
  view.textContent =
    code.value.slice(Math.max(0, n - 14), n) +
    "│" +
    code.value.slice(n, n + 14);
  const a = code.value.slice(0, n).lastIndexOf("\n") + 1;
  const indent = code.value
    .slice(a)
    .match(/^[ \t]*/)[0]
    .replaceAll("\t", "    ").length;
  const label =
    "Отступ · " +
    indent +
    " · " +
    describeCode(
      code.value.slice(a, a + 320).split("\n")[0],
      code.dataset.operators,
      code.dataset.punctuation,
    );
  if ($("#readerIndent").textContent !== label)
    $("#readerIndent").textContent = label;
}
document.addEventListener("paste", (e) => {
  const code = e.target;
  if (
    code.id !== "code" ||
    !code.value ||
    code.selectionStart !== 0 ||
    code.selectionEnd !== code.value.length ||
    code.readOnly
  )
    return;
  const paste = e.clipboardData?.getData("text/plain");
  if (
    paste == null ||
    !confirm(
      "Заменить весь файл? Сейчас " +
        byteSize(code.value) +
        " Б, после вставки " +
        byteSize(paste) +
        " Б.",
    )
  )
    e.preventDefault();
});

function describeCode(line, operators, punctuation) {
  const symbols = {
    "=": "присваивание",
    "==": "равно",
    "!=": "не равно",
    ">": "больше",
    "<": "меньше",
    "(": "открывающая скобка",
    ")": "закрывающая скобка",
    ",": "запятая",
    ":": "двоеточие",
  };
  return line
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/([A-Z])([A-Z][a-z])/g, "$1 $2")
    .replace(
      /==|!=|[=><(),:]/g,
      (s) =>
        " " +
        ((/[=<>!]/.test(s) ? operators : punctuation) ? symbols[s] : "") +
        " ",
    );
}
function scopes(lines, pos) {
  const result = [];
  for (let i = 0; i < pos; i++) {
    const line = lines[i];
    if (!line.trim() || line.trim().startsWith("#")) continue;
    const indent = line.match(/^\s*/)[0].replaceAll("\t", "    ").length;
    while (result.length && result.at(-1).indent >= indent) result.pop();
    if (
      /^(?:async\s+)?(?:class|def|if|for|while|elif|else|with|try|except)\b.*:\s*$/.test(
        line.trim(),
      )
    )
      result.push({ indent, line: line.trim().slice(0, 120) });
  }
  return result.map((v) => v.line);
}
function traceFrames(raw, base, current) {
  const lines = raw.split(/\r?\n/),
    frames = [];
  const norm = (s) =>
    s
      .replaceAll("\\", "/")
      .replace(/^\/job\//, "")
      .replace(/^\.\//, "");
  let branch = "";
  for (let j = 0; j < lines.length; j++) {
    const divider = lines[j].match(/^\s*[|+ -]*-{2,}\s*(\d+)\s*-{2,}/);
    if (divider) branch = divider[1];
    const m = lines[j].match(
      /^\s*(?:\|\s*)*File "([^"]+)", line (\d+), in (.+)$/,
    );
    if (!m) continue;
    const key = norm(m[1]),
      line = +m[2],
      fn = m[3].trim();
    const last = frames.at(-1);
    if (
      last?.path === key &&
      line === last.line &&
      last.fn === fn &&
      branch === last.branch
    ) {
      last.count++;
      continue;
    }
    const source = Object.hasOwn(base, key)
      ? base[key].split("\n")[line - 1]
      : undefined;
    const fresh = Object.hasOwn(current, key) ? current[key].split("\n") : [];
    let position = line - 1;
    if (source !== undefined && fresh[position] !== source) {
      const positions = fresh.flatMap((s, i) => (s === source ? [i] : []));
      if (positions.length === 1) position = positions[0];
      else {
        const old = base[key].split("\n");
        const def = new RegExp(
          "^\\s*(?:async\\s+)?def\\s+" +
            (fn.match(/^[a-zA-Z_]\w*$/) ? fn : "(?!)") +
            "\\b",
        );
        const prev = old.slice(0, line).findLastIndex((s) => def.test(s)),
          next = fresh.findIndex((s) => def.test(s));
        if (prev >= 0 && next >= 0) position += next - prev;
      }
    }
    const pointer = lines[j + 2]?.match(/^(\s*)([~^]+)$/);
    frames.push({
      path: key,
      line,
      fn,
      branch,
      count: 1,
      source,
      now: fresh[position],
      position: position + 1,
      length: pointer?.[2].length,
      column: pointer
        ? Math.max(
            1,
            pointer[1].length - 3 + (source?.match(/^\s*/)[0].length || 0),
          )
        : null,
    });
  }
  return {
    frames,
    truncated: !raw.includes("Traceback (most recent call last)"),
    hint: /\bKeyError:/.test(raw)
      ? "Сопоставьте ожидаемые и доступные ключи словаря."
      : /\bIndexError:/.test(raw)
        ? "Сравните индекс с длиной списка."
        : "",
  };
}
function traceDialog() {
  const snap = project;
  dialog(
    "Стек вызовов Python",
    '<label>Снимок на момент ошибки<select name="revision">' +
      snap.versions
        .map((v) => '<option value="' + v.rev + '">' + v.rev + "</option>")
        .join("") +
      '</select></label><label>Трассировка<textarea name="stack" required maxlength="64000"></textarea></label>' +
      '<label>Второй стек для сравнения<textarea name="other" maxlength="64000"></textarea></label><div id="traceResult"></div>',
    "Разобрать",
    async (d) => {
      const output = $("#traceResult");
      output.replaceChildren();
      const base =
        +d.revision === snap.rev
          ? snap.files
          : (await api(url("/versions/" + Number(d.revision)))).files;
      if (!output.isConnected || snap !== project) return;
      const fresh = { ...snap.files, [path]: $("#code").value };
      const first = traceFrames(d.stack, base, fresh);
      const desc = (r) => r.path + " · " + r.fn + " · " + r.line;
      const note = (t) => {
        const p = document.createElement("p");
        p.textContent = t;
        output.append(p);
      };
      if (first.truncated) note("Начало стека может быть обрезано.");
      if (first.hint) note(first.hint);
      if (d.other) {
        const second = traceFrames(d.other, base, fresh);
        let n = 0;
        while (
          n < first.frames.length &&
          n < second.frames.length &&
          desc(first.frames[n]) === desc(second.frames[n])
        )
          n++;
        note(
          "Общих кадров " +
            n +
            " · далее " +
            (first.frames[n]?.fn ?? "конец") +
            " / " +
            (second.frames[n]?.fn ?? "конец"),
        );
      }
      let branch = "",
        parent = output;
      for (const r of first.frames) {
        if (r.branch && r.branch !== branch) {
          branch = r.branch;
          parent = document.createElement("details");
          const label = document.createElement("summary");
          label.textContent = "Ветвь " + branch;
          parent.append(label);
          parent.open = true;
          output.append(parent);
        }
        const item = document.createElement("details"),
          title = document.createElement("summary"),
          body = document.createElement("pre");
        title.textContent =
          r.fn +
          " × " +
          r.count +
          " · " +
          (r.source === undefined ? "вне проекта" : r.path + " · " + r.line);
        item.open = r.source !== undefined;
        body.textContent =
          r.source === undefined
            ? desc(r)
            : "Тогда " +
              r.line +
              " · " +
              r.source +
              "\nСейчас " +
              r.position +
              " · " +
              (r.now ?? "нет строки") +
              (r.column ? "\nУказатель · столбец " + r.column : "");
        if (r.source !== undefined && r.column) {
          const mark = document.createElement("mark");
          mark.textContent = r.source.slice(
            r.column - 1,
            r.column - 1 + r.length,
          );
          body.append(
            "\n",
            r.source.slice(0, r.column - 1),
            mark,
            r.source.slice(r.column - 1 + r.length),
          );
        }
        item.append(title, body);
        parent.append(item);
      }
      const safe = document.createElement("button");
      safe.type = "button";
      safe.textContent = "Копировать имена функций";
      safe.onclick = async () => {
        try {
          await navigator.clipboard.writeText(
            first.frames
              .map((r) => (/^[\p{L}_][\p{L}\p{N}_]*$/u.test(r.fn) ? r.fn : "…"))
              .join("\n"),
          );
          safe.textContent = "Скопировано";
        } catch {
          safe.textContent = "Буфер обмена недоступен";
        }
      };
      output.append(safe);
    },
    true,
  );
  $("#dialogForm").elements.stack.value =
    historyRows.find((x) => x.kind === "shell")?.answer || "";
}

function focusReader() {
  const lines = $("#code").value.split("\n");
  dialog(
    "Чтение по фрагментам",
    "<p>Выберите шрифт по образцу 0 O o · 1 I l</p>" +
      '<label>Шрифт<select id="readerFace"><option value="mono">Моноширинный</option><option value="sans">Интерфейс</option></select></label>' +
      '<label>Начало<input id="readerStart" type="range" min="1" max="' +
      lines.length +
      '" value="1"></label>' +
      '<label>Строк в фокусе<input id="readerSize" type="number" min="1" max="100" value="3"></label>' +
      '<pre id="facePreview">0 O o · 1 I l</pre><ol class="wrapped" id="focusedRows"></ol>',
    "",
    null,
    true,
  );
  const area = $("#focusedRows");
  for (const line of lines.slice(0, 10000)) {
    const li = document.createElement("li");
    li.textContent = line;
    area.append(li);
  }
  if (lines.length > 10000) {
    $("#readerStart").max = 10000;
    notice("Доступны первые 10 000 строк.");
  }
  const refresh = () => {
    const start = +$("#readerStart").value - 1,
      limit = start + (+$("#readerSize").value || 1);
    for (const [index, row] of Array.from(area.children).entries())
      row.classList.toggle("mutedLine", index < start || index >= limit);
    area.children[start]?.scrollIntoView({ block: "nearest" });
    for (const node of [area, $("#facePreview")])
      node.classList.toggle("useSans", $("#readerFace").value === "sans");
  };
  for (const name of ["#readerStart", "#readerSize", "#readerFace"])
    $(name).oninput = refresh;
  refresh();
}
// Keyboard scan mode is opt-in and only runs in this dialog.
function singleSwitch() {
  dialog(
    "Управление одним переключателем",
    '<p>Нажимайте пробел при подсветке действия. Escape закрывает окно.</p><div class="stack" id="switchList"></div>',
  );
  const group = $("#switchList"),
    choices = [
      ["Поиск по проекту", () => act("navigate")],
      ["Вернуться к редактору", () => modal.close()],
      ...Object.keys(project.files).map((name) => [
        "Открыть " + name,
        () => act("file", name),
      ]),
    ];
  for (const [name, run] of choices) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = name;
    button.onclick = () => {
      modal.close();
      run();
    };
    group.append(button);
  }
  let index = 0;
  group.firstElementChild.focus();
  const timer = setInterval(() => {
    if (!group.isConnected || !modal.open) {
      clearInterval(timer);
      return;
    }
    index = (index + 1) % choices.length;
    group.children[index].focus();
  }, 1600);
}
