"use strict";
const savedAdvice = new Map();
function adviceParts(text) {
  const sessions = Array.from(
    text.matchAll(
      /\x60{3}(bash|sh|shell|console|terminal|zsh)\s*\n([\s\S]*?)\x60{3}/gi,
    ),
    (m) => m[2],
  );
  const standalone = text
    .split("\n")
    .filter((s) => /^\s*(?:\$ |>>> |❯ )/.test(s));
  const commands = sessions.flatMap((s) => {
    const lines = s.trimEnd().split("\n");
    return lines.some((l) => /^\s*(?:[$#❯]|>>>) /.test(l))
      ? lines.filter((l) => /^\s*(?:[$#❯]|>>>) /.test(l))
      : lines;
  });
  const clean = (l) => l.replace(/^\s*(?:[$#❯]|>>>) /, "");
  const refs = Array.from(
    new Set(
      text.match(
        /[\p{L}\d._/-]+\.(?:py|json|js|ts|toml|md|sql|css|html|txt|csv|yaml|yml)\b/gu,
      ) || [],
    ),
  );
  return {
    refs,
    commands: (commands.length ? commands : standalone).map(clean),
    checks: [
      ...text.matchAll(
        /\b(?:TODO|FIXME|TBD|YOUR_\w+|pass|NotImplementedError)\b|<[^>\n]{1,32}>|\.\.\./gi,
      ),
    ].map((m) => [m.index, m[0]]),
  };
}
async function advice(id) {
  const j = historyRows.find((x) => x.id === id);
  if (!j || j.status !== "done") return;
  const snap = project,
    answer = j.answer;
  const { refs, commands, checks } = adviceParts(answer);
  const key = me.user + "/" + project.id + "/" + id;
  const parts = answer.split(/\n\s*\n/);
  const before = project.versions.some((v) => v.rev === j.rev)
    ? (await api(url("/versions/" + j.rev))).files
    : null;
  if (snap !== project) return;
  const dependencies = new Set([
    j.path,
    ...refs,
    ...Object.keys(before || {}).filter((n) =>
      /\.(toml|lock)$|requirements.*txt|package.*json/.test(n),
    ),
  ]);
  const changed = before
    ? [...relatedFiles(dependencies, before)].filter(
        (n) => before[n] !== project.files[n],
      )
    : null;
  const conditions = j.prompt.split(/[\n;]+/).filter(Boolean);
  const memo = savedAdvice.get(key) || { conditions: [], notes: [], pins: [] };
  const choices = ["Нет ответа", "Подтверждено", "Противоречие"];
  const missing = refs.filter((x) => !Object.hasOwn(project.files, x));
  const grid = ["Память", "Зависимости", "Ограничения"]
    .map(
      (k, i) =>
        `<tr><th>${k}</th>${[0, 1].map((n) => `<td><input data-note="${2 * i + n}" value="${esc(memo.notes[2 * i + n])}"></td>`).join("")}</tr>`,
    )
    .join("");
  dialog(
    "Проверка ответа · v" + j.rev,
    `<p>${changed ? (changed.length ? "Перепроверьте рекомендации. Изменены файлы " + esc(changed.join(", ")) : "Упомянутые файлы не изменились") : "Исходная версия недоступна"}</p>
 <textarea id="adviceText" rows="10" readonly>${esc(answer)}</textarea>
 <p>Проверить вручную · ${checks.length}</p><div class="row wrap">${checks
   .slice(0, 200)
   .map(
     ([i, v]) =>
       `<button data-jump="${i}" type="button">${esc(v)} · ${i + 1}</button>`,
   )
   .join("")}</div>
 <details><summary>Условия задачи</summary>${conditions.map((q, i) => `<label>${esc(q)}<select data-condition="${i}">${options(choices, memo.conditions[i])}</select></label>`).join("")}</details>
 <details><summary>Сопоставить варианты из ответа</summary><table><tr><th>Свойство</th><th>Первый</th><th>Второй</th></tr>${grid}</table></details>
 ${commands.length ? "<details><summary>Ввод терминала без вывода</summary><pre>" + esc(commands.join("\n")) + '</pre><button id="copyInput" type="button">Копировать ввод</button>' + commands.map((c, i) => `<button type="button" data-command="${i}">Проверить команду ${i + 1}</button>`).join("") + "</details>" : ""}
 ${missing.length ? "Упомянутые отсутствующие файлы · " + esc(missing.join(", ")) : ""}
 ${missing.length && writable() ? `<details><summary>Добавить недостающий файл в проект</summary><p>Содержимое увидит команда. Для передачи модели потребуется отдельный просмотр.</p><select id="missingPath">${options(missing)}</select><textarea id="missingContent" maxlength="30000"></textarea><button id="makeSource" type="button">Сохранить как новый файл</button></details>` : ""}
 <p>Упомянутые файлы для следующего запроса</p>${refs
   .filter(
     (x) => Object.hasOwn(project.files, x) && !project.local_only?.includes(x),
   )
   .map((x) => checked("reference", x, false, x))
   .join("")}
 <button id="includeRefs" type="button">Выбрать вложения</button>
 <details><summary>Личная подборка до выхода из проекта</summary>${parts.map((p, i) => checked("pin", p, memo.pins.includes(p), String(i))).join("")}<pre id="pinned"></pre></details>
 ${writable() ? '<label>Контрпример<textarea id="repro" maxlength="8000"></textarea></label><label>Фактический вывод<textarea id="actual" maxlength="16000"></textarea></label><button type="button" id="reportIssue">Показать опровержение</button>' + (j.author === me.user ? '<button type="button" id="publishAnswer">Показать перед публикацией</button>' : "") : ""}`,
    "Закрыть",
    () => modal.close(),
    true,
  );
  const store = () => {
    memo.pins = [...document.querySelectorAll('[name="pin"]:checked')].map(
      (c) => parts[+c.value],
    );
    $("#pinned").textContent = memo.pins.join("\n\n");
    savedAdvice.set(key, memo);
  };
  $("#dialogForm").oninput = (e) => {
    const { condition, note } = e.target.dataset;
    if (condition != null) memo.conditions[+condition] = e.target.value;
    if (note != null) memo.notes[+note] = e.target.value;
    store();
  };
  store();
  document.querySelectorAll("[data-jump]").forEach(
    (b) =>
      (b.onclick = () => {
        const t = $("#adviceText"),
          i = +b.dataset.jump;
        t.focus();
        t.setSelectionRange(i, i + checks.find((x) => x[0] === i)[1].length);
        t.scrollTop =
          (t.scrollHeight * answer.slice(0, i).split("\n").length) /
            answer.split("\n").length -
          t.clientHeight / 2;
      }),
  );
  if ($("#copyInput"))
    $("#copyInput").onclick = () =>
      navigator.clipboard
        .writeText(commands.join("\n"))
        .catch(() => notice("Выделите ввод вручную"));
  document.querySelectorAll("[data-command]").forEach(
    (b) =>
      (b.onclick = () => {
        const v = commands[+b.dataset.command],
          inp = $("#run input");
        if (!inp)
          return notice(
            "Терминал недоступен или разрешены только готовые сценарии",
          );
        if (confirm("Только вставить в терминал без выполнения?\n" + v)) {
          inp.value = v;
          modal.close();
          inp.focus();
        }
      }),
  );
  if ($("#makeSource"))
    $("#makeSource").onclick = async () => {
      try {
        if (project !== snap || dirty()) throw Error("Сохраните текущий файл");
        const name = $("#missingPath").value,
          body = $("#missingContent").value;
        if (
          !body.trim() ||
          !missing.includes(name) ||
          Object.hasOwn(project.files, name)
        )
          throw Error("Проверьте путь и текст");
        if (!confirm("Создать " + name + " и открыть его команде проекта?"))
          return;
        await change(name, body, { createOnly: true });
        if (project?.id === snap.id && Object.hasOwn(project.files, name))
          await advice(id);
      } catch (e) {
        notice(e.message);
      }
    };
  $("#includeRefs").onclick = () => {
    const refs = new FormData($("#dialogForm")).getAll("reference");
    if (!$("#ask") || $("#ask select").value === "local")
      return notice("Сначала выберите модель с вложениями");
    contextDialog();
    document
      .querySelectorAll("[name=paths]")
      .forEach((c) => (c.checked = c.value === path || refs.includes(c.value)));
  };
  async function share(body, tag) {
    try {
      if (!body.trim() || dirty() || project !== snap)
        return notice("Заполните текст и сохраните файл");
      const rev = project.rev;
      const r = await api(url("/filter-sample"), { rev, text: body });
      if (project !== snap) return;
      const safe = r.current;
      dialog(
        "Публикация в проекте",
        `<p>Команда увидит только показанный текст. ${safe !== body ? "Обнаружены и скрыты контакты." : ""} Проверьте вручную.</p><pre>${esc(safe)}</pre>`,
        "Опубликовать отдельным файлом",
        async () => {
          if (project !== snap || dirty()) throw Error("Обновите проект");
          modal.close();
          await change(tag + "-" + j.id + ".md", safe, { createOnly: true });
        },
        true,
      );
    } catch (e) {
      notice(e.message);
    }
  }
  if ($("#publishAnswer"))
    $("#publishAnswer").onclick = () => share(answer, "advice");
  if ($("#reportIssue"))
    $("#reportIssue").onclick = () => {
      if (!$("#repro").value.trim() || !$("#actual").value.trim())
        return notice("Нужны пример и полученный результат");
      share(
        "Версия " +
          j.rev +
          " · ответ " +
          j.id +
          "\n\n" +
          $("#repro").value +
          "\n\nФактический вывод автора проверки\n" +
          $("#actual").value,
        "correction",
      );
    };
}
function orderedRows(text, start, end, to) {
  const rows = text.split("\n");
  const a = text.slice(0, start).split("\n").length - 1,
    b = text.slice(0, Math.max(start, end - 1)).split("\n").length;
  const moved = rows.splice(a, b - a);
  rows.splice(Math.min(to, rows.length), 0, ...moved);
  return rows.join("\n");
}
function lineTools() {
  const code = $("#code"),
    text = code.value,
    start = code.selectionStart,
    end = code.selectionEnd;
  const rows = text.split("\n"),
    source = text.slice(0, start).split("\n").length;
  const key = "keys-" + me.user;
  dialog(
    "Редактор и клавиатура",
    `<label>Перетащите маркер до нужной строки<input id="rowTarget" type="range" min="1" max="${rows.length}" value="${source}"></label><pre id="targetRow"></pre>${writable() ? '<button id="moveRows" type="button">Переместить выделенные строки</button>' : ""}
 ${checked("hand", "Кнопки слева", localStorage.getItem(key + "hand") === "1")}${checked("speak", "Озвучивать изменения отступа", localStorage.getItem(key + "speak") === "1")}
 ${field("shortcut", "Открыть лупу по Alt + Shift + буква A–Z, кроме F", localStorage.getItem(key) || "L", 'pattern="[A-EG-Za-eg-z]" maxlength="1" required')}
 <p>Ctrl + S · сохранить. Ctrl + P · навигация. Alt + Shift + F · форматировать JSON.</p>`,
    "Запомнить",
    (d) => {
      localStorage.setItem(key, d.shortcut.toUpperCase());
      for (const n of ["hand", "speak"])
        localStorage.setItem(key + n, d[n] ? "1" : "0");
      $(".foot").classList.toggle("leftKeys", !!d.hand);
      modal.close();
      code.focus();
    },
  );
  const target = $("#rowTarget");
  target.oninput = () =>
    ($("#targetRow").textContent =
      target.value + " · " + rows[target.value - 1]);
  target.oninput();
  if ($("#moveRows"))
    $("#moveRows").onclick = () => {
      if (text !== code.value || !code.isConnected) return;
      const result = orderedRows(text, start, end, +target.value - 1);
      code.value = result;
      code.dispatchEvent(new Event("input", { bubbles: true }));
      modal.close();
      const b = document.createElement("button");
      b.textContent = "Отменить перенос";
      b.id = "undoRows";
      $("#undoRows")?.remove();
      $(".foot").append(b);
      b.onclick = () => {
        b.remove();
        if (code.value !== result) return notice("Есть более новые правки");
        code.value = text;
        code.setSelectionRange(start, end);
        code.dispatchEvent(new Event("input", { bubbles: true }));
      };
    };
}
function paired(text, i) {
  const tokens = "([{",
    ends = ")]}",
    stack = [];
  let quote = "";
  for (let n = 0; n <= i && n < text.length; n++) {
    const ch = text[n];
    if (quote) {
      if (ch === "\\") n++;
      else if (ch === quote) quote = "";
      continue;
    }
    if ("'\"\x60".includes(ch)) {
      quote = ch;
      continue;
    }
    if (tokens.includes(ch)) stack.push(n);
    if (ends.includes(ch)) {
      const at = stack.pop();
      if (
        n === i &&
        at !== undefined &&
        tokens.indexOf(text[at]) === ends.indexOf(ch)
      )
        return at;
    }
  }
}
function editorAid() {
  const code = $("#code"),
    key = "keys-" + me.user;
  $(".foot").classList.toggle(
    "leftKeys",
    localStorage.getItem(key + "hand") === "1",
  );
  const live = document.createElement("span"),
    tip = document.createElement("output");
  live.className = "srOnly";
  live.setAttribute("aria-live", "polite");
  tip.className = "codeHint";
  tip.hidden = true;
  tip.setAttribute("aria-live", "off");
  $(".code").append(live, tip);
  let last = -1,
    dragging = false,
    point;
  const positionTip = () => {
    const box = code.parentElement.getBoundingClientRect(),
      x = point.x - box.left - tip.offsetWidth / 2,
      y = point.y - box.top,
      above = y - tip.offsetHeight - 14;
    tip.style.left = Math.max(0, Math.min(x, box.width - tip.offsetWidth)) + "px";
    tip.style.top =
      Math.max(0, Math.min(above >= 0 ? above : y + 18, box.height - tip.offsetHeight)) +
      "px";
  };
  const show = (e) => {
    if (e.type.startsWith("pointer")) {
      dragging = (e.buttons & 1) === 1 && !["pointerup", "pointercancel"].includes(e.type);
      if (dragging) point = { x: e.clientX, y: e.clientY };
    }
    if (e.type === "keyup" || e.type === "blur") dragging = false;
    const text = code.value,
      pos = code.selectionDirection === "forward" ? code.selectionEnd : code.selectionStart;
    const row = text.slice(0, pos).split("\n").length,
      line = text.split("\n")[row - 1],
      spaces = line.match(/^\s*/)[0].replace(/\t/g, "    ").length;
    if (
      last !== spaces &&
      !$("#readerIndent") &&
      localStorage.getItem(key + "speak") === "1"
    )
      live.textContent = "Отступ " + spaces;
    last = spaces;
    const at = paired(text, ")]}".includes(text[pos]) ? pos : pos - 1);
    tip.hidden = at == null && !dragging;
    tip.classList.toggle("drag", dragging);
    if (!dragging) {
      tip.style.removeProperty("left");
      tip.style.removeProperty("top");
    }
    tip.textContent = dragging
      ? text.slice(Math.max(0, pos - 9), pos) + "│" + text.slice(pos, pos + 9)
      : at == null
        ? ""
        : text.slice(0, at).split("\n").length +
          " · " +
          text
            .split("\n")
            [text.slice(0, at).split("\n").length - 1].trim()
            .slice(0, 90);
    if (dragging) positionTip();
  };
  for (const type of [
    "keyup",
    "click",
    "select",
    "selectionchange",
    "pointerdown",
    "pointerup",
    "pointercancel",
    "blur",
    "pointermove",
  ])
    code.addEventListener(type, (e) => {
      if (type !== "pointermove" || e.buttons) show(e);
    });
  // Releasing outside the textarea must also dismiss the magnifier.
  const release = (event) => {
    if (dragging && event.target !== code) show(event);
  };
  code.addEventListener("pointerdown", () => {
    const finish = (event) => {
      window.removeEventListener("pointerup", finish);
      window.removeEventListener("pointercancel", finish);
      release(event);
    };
    window.addEventListener("pointerup", finish);
    window.addEventListener("pointercancel", finish);
  });
  code.addEventListener("keydown", (e) => {
    if (
      e.altKey &&
      e.shiftKey &&
      !e.ctrlKey &&
      !e.metaKey &&
      e.code === "Key" + (localStorage.getItem(key) || "L")
    ) {
      e.preventDefault();
      readerPanel();
    }
  });
}
function colored(raw, level) {
  let tone = 0,
    result = "";
  const pattern =
    level === "errors"
      ? /error|exception|fatal|ошибк|критич/i
      : level === "warnings"
        ? /warn|предупрежд/i
        : null;
  for (const line of raw.split("\n")) {
    const show = !pattern || pattern.test(line);
    for (const part of line.split(/(\x1b\[(?:0|3[0-7]|39)m)/g)) {
      if (/^\x1b\[(?:0|3[0-7]|39)m$/.test(part)) {
        tone = +part.slice(2, -1);
        continue;
      }
      if (!show || !part) continue;
      const value = esc(
        part.replace(
          /[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]/g,
          (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"),
        ),
      );
      result +=
        tone >= 30 && tone <= 37
          ? `<span class="ansi${tone}">${value}</span>`
          : value;
    }
    if (show) result += "\n";
  }
  return result || "Совпадений нет";
}
function telemetry(data) {
  const t = data.telemetry;
  if (!t || !Array.isArray(t.series)) return "";
  const changes = Object.entries(t.changed || {}).map(
    ([name, status]) => status + " · " + name,
  );
  const first = t.series[0]?.[2];
  const scale = Math.max(1, (t.series.at(-1)?.[2] - first) / 1000);
  const rows = t.series.map(([ms, bytes, cpu]) => {
    const memory = bytes / 1048576;
    const wait = (cpu - first) / 1000;
    return `<div>${+ms} мс · ${memory.toFixed(1)} МиБ
      <meter aria-label="Память в МиБ" max="192" value="${memory}"></meter>
      · задержка ${wait.toFixed(1)} мс
      <meter aria-label="Суммарная задержка в мс" max="${scale}" value="${wait}"></meter></div>`;
  });
  const rates = (t.streams || []).map((s, i) =>
    `<p>${i ? "stderr" : "stdout"} · ${+s.bytes} Б · пропущено ${+s.omitted} Б · вне UTF-8 ${(s.invalid_fraction * 100).toFixed(2)}% · пик ${+s.peak} Б/с · ${s.first_ms == null ? "нет вывода" : "первый байт за " + (+s.first_ms) + " мс"}</p>`
  ).join("");
  return `<details><summary>Ресурсы и изменения · ${esc(t.tz)}</summary>${rates}Сразу после распаковки свободно ${(+t.diskFree / 1048576).toFixed(2)} МиБ. ${t.partial ? "Неполный обход." : ""}<pre>${esc(changes.join("\n") || "Изменений не найдено")}</pre>Память из 192 МиБ и суммарное время ограничения процессора${rows.join("") || " · нет данных"}</details>`;
}
function shellSnapshot(keys) {
  const bytes = keys.reduce((n, k) => n + byteSize(project.files[k]), 0);
  const tools = me.runtimeTools;
  return (
    "\nФайлов " +
    keys.length +
    " · " +
    bytes +
    " байт · оценка свободного места до накладных расходов " +
    Math.max(0, 16777216 - bytes) +
    " байт\n" +
    (tools?.python
      ? "Python " + tools.python + " · " + tools.image
      : "Нет проверенного манифеста среды")
  );
}
async function copyRange() {
  if (dirty()) throw Error("Сохраните рабочую копию");
  const el = $("#code"),
    raw = project.files[path];
  const toRaw = (i) =>
    el.value.slice(0, i).length +
    (raw.includes("\r\n") ? el.value.slice(0, i).split("\n").length - 1 : 0);
  if (raw.match(/\r\n/g) && raw.replaceAll("\r\n", "").match(/[\r\n]/))
    throw Error("Сначала приведите окончания строк к одному виду");
  const start = toRaw(el.selectionStart),
    end = toRaw(el.selectionEnd);
  const digest = Array.from(
    new Uint8Array(
      await crypto.subtle.digest("SHA-256", new TextEncoder().encode(raw)),
    ),
    (v) => v.toString(16).padStart(2, "0"),
  ).join("");
  const data = JSON.stringify({
    format: "mango-selection-v1",
    start,
    end,
    digest,
  });
  dialog(
    "Передать выделение в VS Code",
    "<p>Откройте тот же файл и выполните команду Mango · Принять выделение из буфера. Установите локальное расширение ide из репозитория.</p><pre>" +
      esc(data) +
      "</pre>",
    "Скопировать координаты",
    async () => {
      await navigator.clipboard.writeText(data);
      modal.close();
    },
  );
}
function relatedFiles(inputs, files) {
  const queue = new Set(inputs);
  for (const path of queue) {
    if (!Object.hasOwn(files, path)) continue;
    const source = files[path];
    const parent = path.split("/").slice(0, -1);
    const link = (value, suffixes, dir) => {
      const parts = dir.slice();
      for (const part of value.split("/")) {
        if (part === "..") {
          if (!parts.length) return;
          parts.pop();
        } else if (part && part !== ".") parts.push(part);
      }
      const name = parts.join("/");
      for (const suffix of suffixes)
        if (Object.hasOwn(files, name + suffix)) queue.add(name + suffix);
    };
    if (/\.[cm]?[jt]sx?$/.test(path)) {
      for (const m of source.matchAll(
        /(?:\bfrom\s*|\bimport\s*(?:\(\s*)?|\brequire\s*\(\s*)["'](\.{1,2}\/[\w./-]+)["']/g,
      ))
        link(
          m[1],
          ["", ".js", ".ts", ".tsx", "/index.ts", "/index.js"],
          parent,
        );
    }
    if (path.endsWith(".py")) {
      for (const m of source.matchAll(/^\s*(?:from|import)\s+([.\w]+)/gm)) {
        const local = m[1].match(/^\.+/)?.[0].length || 0;
        link(
          m[1].slice(local).replaceAll(".", "/"),
          [".py", "/__init__.py"],
          local ? parent.slice(0, Math.max(0, parent.length - local + 1)) : [],
        );
      }
    }
  }
  return queue;
}
