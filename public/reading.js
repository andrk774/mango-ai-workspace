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
  for (const match of text.matchAll(/[\p{L}\p{N}_$]+/gu)) {
    if (match.index <= start && match.index + match[0].length >= end)
      candidates.push([match.index, match.index + match[0].length]);
    if (match.index > start) break;
  }
  const stack = [],
    pairs = { "(": ")", "[": "]", "{": "}" };
  for (let i = 0; i < text.length; i++) {
    if("'\"\x60".includes(text[i])){
      const quote=text[i];while(++i<text.length&&text[i]!==quote)if(text[i]==="\\")i++;
      continue;
    }
    if (Object.hasOwn(pairs,text[i])) stack.push(i);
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
      jump(path, line);
    },
  );
  const seek = $("#seekLine");
  seek.oninput = () => {
    const line = +seek.value,
      mark = symbols.findLast(([n]) => n <= line);
    $("#seekLabel").textContent =
      "Строка " + line + (mark ? " · " + mark[1] : "");
    $("#seekPreview").textContent = data[line - 1].slice(0, 160);
  };
  seek.oninput();
}
function updateCursor(code) {
  const view = $("#cursorView");
  if (!view) return;
  const n = code.selectionDirection === "forward" ? code.selectionEnd : code.selectionStart;
  view.textContent =
    code.value.slice(Math.max(0, n - 14), n) +
    "│" +
    code.value.slice(n, n + 14);
  const a = code.value.slice(0, n).lastIndexOf("\n") + 1;
  const indent = code.value
    .slice(a)
    .match(/^[ \t]*/)[0]
    .replaceAll("\t", "    ").length;
  const label = "Отступ · " + indent;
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
