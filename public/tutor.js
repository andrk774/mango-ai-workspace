"use strict";
// Pure functions for the local classroom. All learner input stays inert.
const TutorKit = (() => {
  const ok = (value, message) => {
    if (!value) throw Error(message);
  };
  const text = (value, cap = 2048) => {
    ok(
      typeof value === "string" &&
        value.trim() &&
        value.length <= cap &&
        !/[\x00-\x08\x0b-\x1f\x7f]/.test(value),
      "Заполните поля и проверьте длину текста",
    );
    return value;
  };
  const lines = (code) => text(code, 12000).split("\n");
  const source = [
    "def positives(values):",
    "    result = []",
    "    for n in values:",
    "        if n >= 0:",
    "            result.append(n)",
    "    return result",
  ].join("\n");
  const sample = {
    title:
      "Оставьте только положительные числа. Для [0, 1, -2] должен получиться [1].",
    source,
    allowed: "4",
    answers: [
      source.replace(">= 0", "> 0"),
      source.replace("n >= 0", "0 < n"),
    ].join("\n---\n"),
    hints:
      "Проверьте, должен ли ноль попадать в ответ.\nИщите нестрогое сравнение в условии.",
    steps: [
      "2 | Создать пустой список | Вызов функции каждый раз создаёт новый список.",
      "3 | Взять очередное число | Цикл завершается после последнего элемента.",
      "4 | Отобрать подходящее число | Именно здесь решается судьба нуля.",
      "5 | Сохранить прошедшее проверку число | append добавляет элемент в конец.",
      "6 | Передать результат | Выход расположен после цикла.",
    ].join("\n"),
  };
  function lesson(raw = sample) {
    const source = lines(raw.source);
    ok(
      source.length >= 2 &&
        source.length <= 30 &&
        source.every((s) => s.trim() && s.length <= 400),
      "Укажите от 2 до 30 непустых строк длиной до 400 символов",
    );
    const allowed = new Set();
    for (const part of text(raw.allowed, 160).split(",")) {
      const m = /^(\d+)(?:-(\d+))?$/.exec(part.trim());
      ok(
        m &&
          +m[1] > 0 &&
          +(m[2] ?? m[1]) <= source.length &&
          +m[1] <= +(m[2] ?? m[1]),
        "Укажите существующие строки, например 2, 4-5",
      );
      for (let n = +m[1]; n <= +(m[2] ?? m[1]); n++) allowed.add(n);
    }
    const encoded=text(raw.answers,48000);
    const answers=encoded.startsWith("json:")?JSON.parse(encoded.slice(5)):encoded.split("\n---\n");
    ok(Array.isArray(answers)&&answers.length&&answers.every(a=>typeof a==="string"),"Проверьте JSON эталонов");
    ok(
      answers.length <= 8 && new Set(answers).size === answers.length,
      "До восьми разных эталонов",
    );
    let count = null;
    for (const answer of answers) {
      const a = lines(answer);
      const changes = a
        .map((s, i) => (s !== source[i] ? i + 1 : 0))
        .filter(Boolean);
      ok(
        a.length === source.length &&
          changes.length &&
          changes.every((n) => allowed.has(n)) &&
          (count === null || count === changes.length),
        "У эталонов должно быть одинаковое число исправленных строк в разрешённых зонах",
      );
      count = changes.length;
    }
    const steps = text(raw.steps, 6000)
      .split("\n")
      .map((row) => {
        const fields = row.split("|").map((x) => x.trim());
        const [n, name, note] = fields;
        ok(
          fields.length === 3 &&
            /^\d+$/.test(n) &&
            source[+n - 1] &&
            name &&
            note,
          "Для каждого шага введите номер строки | описание | комментарий",
        );
        return { line: +n, name, note };
      });
    ok(
      steps.length >= 2 &&
        steps.length <= source.length &&
        new Set(steps.map((x) => x.line)).size === steps.length,
      "Нужны разные номера строк и хотя бы два шага",
    );
    const hints = text(raw.hints)
      .split("\n")
      .map((s) => text(s, 300));
    ok(hints.length <= 10, "Не более десяти подсказок");
    return {
      title: text(raw.title, 400),
      source,
      answers,
      allowed,
      count,
      hints,
      steps,
    };
  }
  function check(task, draft) {
    const rows = draft.split("\n");
    const changed = [],
      outside = [];
    for (let i = 0; i < Math.max(rows.length, task.source.length); i++) {
      if (rows[i] === task.source[i]) continue;
      changed.push(i + 1);
      if (!task.allowed.has(i + 1)) outside.push(i + 1);
    }
    const format = rows.length === task.source.length;
    const variant = task.answers.indexOf(draft);
    return {
      pass: format && !outside.length && variant >= 0,
      variant,
      changed,
      outside,
      format,
    };
  }
  function feedback(task, draft, failed = 0) {
    const r = check(task, draft);
    const attempts = failed + (r.pass ? 0 : 1);
    return { ...r, attempts, hints: task.hints.slice(0, attempts) };
  }
  function submit(task, code, stop, edge, share = false) {
    const result = check(task, code);
    ok(result.pass, "Сначала исправьте пример по эталону");
    ok(
      stop.trim() && edge.trim(),
      "Поясните завершение алгоритма и приведите краевой случай",
    );
    const entry = {
      title: task.title,
      code,
      stop: text(stop),
      edge: text(edge),
    };
    // Group results only reference mentor-provided strings, never free-form answers.
    return {
      entry,
      group:
        share === true
          ? { variant: result.variant, lines: result.changed }
          : null,
    };
  }
  function card(task, wrong, day) {
    ok(
      !check(task, wrong).pass && wrong.trim(),
      "Нужен пример с подтверждённым расхождением",
    );
    const date = new Date(day + "T00:00:00Z");
    ok(
      /^\d{4}-\d\d-\d\d$/.test(day) &&
        Number.isFinite(+date) &&
        date.toISOString().slice(0, 10) === day,
      "Укажите дату повторения",
    );
    return {
      question: task.title,
      example: wrong,
      solution: task.answers[0],
      review: day,
    };
  }
  function shuffled(a, random = Math.random) {
    const values = a.slice();
    for (let i = values.length - 1; i > 0; i--) {
      const j = Math.floor(random() * (i + 1));
      [values[i], values[j]] = [values[j], values[i]];
    }
    if (values.length > 1 && values.every((v, i) => v === a[i]))
      values.push(values.shift());
    return values;
  }
  function grade(task, match) {
    return task.steps.map(({ line, note }, i) => ({
      correct: line === match[i],
      note,
    }));
  }
  function shareCopy(task, group) {
    ok(
      group && Number.isInteger(group.variant) && task.answers[group.variant],
      "Сначала сдайте решение с согласием на сравнение",
    );
    return {
      format: "mango-example-v1",
      title: task.title,
      source: task.source.join("\n"),
      answer: task.answers[group.variant],
      share: true,
    };
  }
  function readCopy(task, copy) {
    ok(
      copy?.format === "mango-example-v1" &&
        copy.share === true &&
        copy.title === task.title &&
        copy.source === task.source.join("\n") &&
        typeof copy.answer === "string" &&
        Object.keys(copy).length === 5,
      "Проверьте согласие и исходное упражнение",
    );
    const r = check(task, copy.answer);
    ok(r.pass, "Решение не совпадает с вариантом наставника");
    return { variant: r.variant, lines: r.changed };
  }
  function ordered(task, indices) {
    const correct = task.answers[0].split("\n");
    return (
      indices.length === task.source.length &&
      new Set(indices).size === indices.length &&
      indices.every(
        (n, i) => Number.isInteger(n) && correct[n - 1] === correct[i],
      )
    );
  }
  function trace(kind, input) {
    const tokens = text(input, 400)
      .split(",")
      .map((x) => x.trim());
    ok(
      tokens.length <= 40 && tokens.every((s) => /^-?\d{1,6}$/.test(s)),
      "Введите до 40 целых чисел из 1–6 цифр через запятую",
    );
    ok(["positive", "sum", "unique"].includes(kind), "Нет такого примера");
    const rows = [{ n: null, values: [] }],
      out = [];
    for (const n of tokens.map(Number)) {
      if (kind === "sum") out.push((out.at(-1) || 0) + n);
      if (kind === "unique" && !out.includes(n)) out.push(n);
      if (kind === "positive" && n > 0) out.push(n);
      rows.push({ n, values: out.slice() });
    }
    return rows;
  }
  return {
    sample,
    lesson,
    check,
    feedback,
    submit,
    card,
    shuffled,
    grade,
    ordered,
    shareCopy,
    readCopy,
    trace,
  };
})();

const studySession=new Map();

function tutorPanel() {
  const K = TutorKit,
    q = (id) => document.getElementById("t" + id);
  const b = (id, name) =>
    '<button type="button" id="t' + id + '">' + name + "</button>";
  const area = (id, name, rows = 2, max = 2048) =>
    "<label>" +
    name +
    '<textarea id="t' +
    id +
    '" rows="' +
    rows +
    '" maxlength="' +
    max +
    '" spellcheck="false"></textarea></label>';
  const p = (id) => '<pre role="status" id="t' + id + '"></pre>';
  const open = (title) =>
    "<details><summary>" + title + '</summary><div class="stack">';
  const end = "</div></details>";
  const fields = [
    ["title", "Задача", 2, 400],
    ["source", "Исходник с ошибкой", 6, 12000],
    ["allowed", "Строки для правки, например 2, 4-5", 1, 160],
    [
      "answers",
      "Правильные варианты целиком. Разделяйте строкой из трёх дефисов или укажите json: и массив строк",
      9,
      48000,
    ],
    ["hints", "Подсказки по порядку, каждая на своей строке", 3, 2048],
    ["steps", "Чтение кода · номер строки | шаг | комментарий", 5, 6000],
  ];
  dialog(
    "Учебная мастерская",
    `
   <p>Текстовая проверка по образцам наставника, включая пробелы. Код не запускается. Скачайте работы до закрытия окна. Можно явно оставить один черновик решения до выхода из проекта на этой вкладке.</p>
   ${open("Наставнику · подготовить упражнение")}
   ${area("Bundle", "Обмен заданием JSON · содержит эталоны и подсказки", 3, 154000)}
   ${b("BundleGet", "Сформировать текст задания")}${b("BundleSet", "Заполнить поля из текста задания")}
   <p>Подготовьте от 2 до 30 непустых строк. Варианты должны менять одинаковое число строк. Для нового задания начнётся отдельное сравнение группы.</p>
   ${fields.map(([id, label, rows, max]) => area(id, label, rows, max)).join("")}
   ${b("Create", "Открыть копию для ученика")}${p("Created")}${end}
   <pre id="tPrintSheet"></pre><div>${b("Print","Распечатать задание")}${b("PrintKey","Напечатать ключ отдельно")}</div>
   ${open("Удаление лишней строки")}
   <pre>1. n = 7
2. other = n + 1
3. print(n)</pre>
   <label>Номер строки без влияния на ответ<input id="tUseless" type="number" min="1" max="3"></label>
   ${b("RemoveOne","Проверить выбор")}${p("Removed")}${end}
   ${open("Оценка наставника")}
   <p>Решение, объяснение и краевой случай. Отметьте выполненное и задайте баллы.</p>
   ${["Решение","Объяснение","Краевой случай"].map((name,i)=>'<label><input type="checkbox" id="tDone'+i+'">'+name+'<input id="tWeight'+i+'" type="number" min="1" max="100" value="1"></label>').join("")}
   ${b("GradeWork","Записать баллы")}${p("Score")}${end}
   <h3 id="tTitle"></h3><pre id="tView"></pre>
   ${area("Draft", "Исправьте учебную копию", 7, 12000)}
   <div>${b("Pause","Оставить черновик")}${b("Resume","Продолжить черновик")}${b("Forget","Забыть черновик")}</div>${p("Progress")}
   ${p("Diff")}<div class="row">${b("Check", "Проверить правку")}${b("Reset", "Сбросить правку")}</div>
   ${p("Hint")}
   ${area("Stop", "Когда алгоритм завершится?")}${area("Edge", "Какой краевой случай стоит проверить?")}
   <div><input type="checkbox" id="tShare"> <label for="tShare">Разрешаю показать группе совпавший образец и результат проверки без моих пояснений</label></div>
   ${b("Send", "Сдать в портфолио")}${p("Status")}
   ${open("Чтение кода · найдите строку для каждого шага")}
     <div id="tRead" class="stack"></div>${b("ReadCheck", "Показать комментарии наставника")}${p("Notes")}
   ${end}
   ${open("Восстановите порядок строк готового решения")}
     <p>Расставьте строки первого исправленного варианта наставника.</p>
     <div id="tArrange" class="stack"></div>${b("Order", "Сверить порядок")}${p("OrderResult")}
   ${end}
   ${open("Алгоритмы · пройдите встроенный пример по шагам")}
    <label>Пример<select id="tAlgorithm">
    <option value="positive">Только положительные числа</option>
    <option value="sum">Нарастающая сумма</option>
    <option value="unique">Удаление повторов</option></select></label>
    <label>Список<input id="tNumbers" maxlength="400" value="3, 0, -1, 3, 8"></label>
    ${b("Begin", "Начать заново")}${p("Frame")}
    <div class="row">${b("Back", "Назад")}${b("Next", "Следующий шаг")}</div>
   ${end}
   ${open("Прогноз и разбор алгоритма")}
     <p>Какой список получим в конце выбранного выше примера? Введите ответы через запятую.</p>
     <input id="tPredict" aria-label="Ваш прогноз">
     <label><input id="tConfident" type="checkbox"> Уверен в ответе</label>
     ${b("Forecast","Показать итог")}${p("ReviewForecast")}
     <p>Утверждение «Отбор только положительных чисел всегда сохраняет длину списка». Выберите контрпример.</p>
     <select id="tCounter"><option>1, 2</option><option>0, 1</option></select>
     ${b("CheckCounter","Сверить пример")}${p("CounterView")}
     ${b("Swap","Поменяться ролями")}${p("Partner")}
   ${end}
   ${open("Карточки · разберите последнюю неудачную проверку")}
     <label>Дата повторения<input type="date" id="tDate"></label>
     ${b("Card", "Создать из ошибки")}${p("Cards")}
     ${b("SaveCards", "Скачать карточки JSON")}
   ${end}
   ${open("Портфолио · принятые решения")}
     ${p("Collection")}${b("Save", "Скачать работы JSON")}
   ${end}
   ${open("Группа · добровольное сравнение одной задачи")}
    <p>Показывайте только этот раздел. В группе видны совпавшие образцы без личных пояснений. Повторяющиеся копии учитываются один раз. Для раздельной работы передайте наставнику только текст из поля «Копия для группы».</p>
    ${area("Copy", "Копия для группы · после сдачи с согласием", 3, 60000)}
    ${area("Import", "Вставьте одну добровольно переданную копию JSON", 3, 60000)}
    ${b("Compare", "Проверить и добавить к сравнению")}
    ${b("Another", "Ещё одна попытка")}${p("Summary")}
    <div class="choices" id="tGroup"></div>
   ${end}`,
    "",
    null,
    true,
  );
  const sessionKey=JSON.stringify([me.user,project.id]);
  let conditions={...K.sample};
  let task = K.lesson(),
    attempts = 0,
    wrong = "",
    frames = [],
    step = 0,
    group = [],
    submitted = false;
  const portfolio = [],
    cards = [];
  const say = (id, value) => {
    q(id).textContent = value;
  };
  function on(id, fn) {
    q(id).onclick = () => {
      const err = $("#modal [role=alert]");
      err.textContent = "";
      try {
        fn();
      } catch (error) {
        err.textContent = error.message;
        err.scrollIntoView({ block: "nearest" });
      }
    };
  }
  function download(name, data) {
    if (!data.length) throw Error("Нет записей для выгрузки");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
    );
    a.download = "Mango-" + name + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  }
  for (const [id] of fields) q(id).value = K.sample[id];
  function diff() {
    const r = K.check(task, q("Draft").value);
    say(
      "Diff",
      (r.format ? "" : "Сохраните число строк. ") +
        (r.outside.length
          ? "Правка за пределами зоны · " + r.outside.join(", ")
          : "Изменено строк · " + r.changed.length + " из " + task.count),
    );
    say("Status", "");
  }
  function compare() {
    const dest = q("Group");
    dest.replaceChildren();
    say("Summary", "Добровольных решений · " + group.length);
    const table = document.createElement("table"),
      row = table.insertRow();
    for (const variant of new Set(group.map((g) => g.variant))) {
      const work = group.filter((g) => g.variant === variant);
      const cell = row.insertCell(),
        pre = document.createElement("pre");
      pre.textContent =
        "Вариант " +
        (variant + 1) +
        " · работ " +
        work.length +
        "\n✓ Эталон совпал\n✓ Зона соблюдена · строки " +
        work[0].lines.join(", ") +
        "\n" +
        task.answers[variant];
      cell.append(pre);
    }
    if (group.length) dest.append(table);
  }
  function restart() {
    attempts = 0;
    wrong = "";
    submitted = false;
    q("Send").disabled = false;
    q("Draft").value = task.source.join("\n");
    q("Edge").value = q("Stop").value = "";
    q("Share").checked = false;
    q("Copy").readOnly = true;
    q("Copy").value = q("Import").value = "";
    for (const id of ["Draft", "Share", "Edge", "Stop", "Reset", "Check"])
      q(id).disabled = false;
    for (const id of ["Hint", "Notes", "OrderResult"]) say(id, "");
    say("Title", task.title);
    say(
      "View",
      task.source
        .map(
          (line, i) =>
            (task.allowed.has(i + 1) ? "✎ " : "  ") + (i + 1) + "  " + line,
        )
        .join("\n"),
    );
    diff();
    const ids = task.source.map((_, i) => i + 1);
    q("Read").replaceChildren();
    for (const item of K.shuffled(task.steps)) {
      const label = document.createElement("label"),
        select = document.createElement("select");
      label.textContent = item.name;
      select.id = "tLine" + task.steps.indexOf(item);
      select.onchange = () => say("Notes", "");
      select.add(new Option("Строка…", ""));
      ids.forEach((n) => select.add(new Option(String(n), String(n))));
      label.append(select);
      q("Read").append(label);
    }
    const order = K.shuffled(ids);
    function arrange() {
      q("Arrange").replaceChildren();
      order.forEach((n, i) => {
        const row = document.createElement("div"),
          code = document.createElement("pre");
        code.textContent = task.answers[0].split("\n")[n - 1];
        row.append(code);
        for (const dir of [-1, 1]) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.textContent = dir === 1 ? "↓ Вниз" : "↑ Вверх";
          btn.disabled = !order[i + dir];
          btn.onclick = () => {
            [order[i + dir], order[i]] = [order[i], order[i + dir]];
            say("OrderResult", "");
            arrange();
          };
          row.append(btn);
        }
        q("Arrange").append(row);
      });
    }
    arrange();
    on("Order", () =>
      say(
        "OrderResult",
        K.ordered(task, order)
          ? "Порядок восстановлен"
          : "Пока не совпадает. Проверьте вложенность блоков.",
      ),
    );
    compare();
  }
  function check() {
    const draft = q("Draft").value;
    const r = K.feedback(task, draft, attempts);
    attempts = r.attempts;
    if (!r.pass && draft.trim()) wrong = draft;
    say("Hint", r.hints.map((v, i) => i + 1 + ". " + v).join("\n"));
    say(
      "Status",
      r.pass
        ? "Правка совпала с эталоном"
        : "Нет совпадения. Неудачных попыток · " + attempts,
    );
    return r.pass;
  }
  on("BundleGet", () => {
    const raw = Object.fromEntries(fields.map(([id]) => [id, q(id).value]));
    K.lesson(raw);
    q("Bundle").value = JSON.stringify(raw);
  });
  on("BundleSet", () => {
    let raw;
    try {
      raw = JSON.parse(q("Bundle").value);
    } catch {
      throw Error("Ожидается учебное задание JSON");
    }
    if (!raw || typeof raw !== "object")
      throw Error("Ожидается учебное задание JSON");
    K.lesson(raw);
    for (const [id] of fields) q(id).value = raw[id];
    say("Created", "Проверьте образцы и откройте копию для ученика");
  });
  on("Create", () => {
    const raw=Object.fromEntries(fields.map(([id]) => [id, q(id).value]));
    const next=K.lesson(raw);
    if(q("Draft").value!==task.source.join("\n")&&JSON.stringify(raw)!==JSON.stringify(conditions)&&
       !confirm("Условие изменилось. Начать новую редакцию? Отмена оставит прежнюю работу для отдельного завершения."))return;
    task=next;conditions=raw;
    group = [];
    imports.clear();
    restart();
    say("Created", "Новая копия готова");
  });
  function resumeOptions(){
    q("Resume").disabled=q("Forget").disabled=!studySession.has(sessionKey);
  }
  on("Pause",()=>{
    if(studySession.has(sessionKey)&&!confirm("Заменить предыдущий черновик?"))return;
    studySession.set(sessionKey,{conditions,draft:q("Draft").value,edge:q("Edge").value,stop:q("Stop").value,attempts});
    resumeOptions();
    say("Progress","Черновик сохранён в памяти вкладки. При выходе он будет удалён.");
  });
  on("Forget",()=>{
    studySession.delete(sessionKey);
    resumeOptions();
    say("Progress","Черновик удалён");
  });
  on("Resume",()=>{
    const saved=studySession.get(sessionKey);
    if(!saved)return;
    if(JSON.stringify(saved.conditions)!==JSON.stringify(conditions)){
      if(!confirm("Условие изменилось. Завершить старую редакцию отдельно? Текущая работа в этом окне будет заменена."))return;
    }else if(q("Draft").value!==task.source.join("\n")&&!confirm("Вернуться к сохранённой копии?"))return;
    conditions=saved.conditions;
    task=K.lesson(conditions);
    for(const [id] of fields)q(id).value=conditions[id];
    group=[];imports.clear();restart();
    attempts=saved.attempts;q("Draft").value=saved.draft;
    q("Edge").value=saved.edge;q("Stop").value=saved.stop;
    diff();
    say("Progress","Восстановлен черновик. Согласие на обмен необходимо отметить заново.");
  });
  resumeOptions();
  q("Draft").oninput = diff;
  on("Check", check);
  on("Reset", () => {
    q("Draft").value = task.source.join("\n");
    diff();
  });
  on("ReadCheck", () => {
    const match = task.steps.map((s, i) => +q("Line" + i).value);
    if (match.some((n) => !n)) throw Error("Выберите строку для каждого шага");
    say(
      "Notes",
      K.grade(task, match)
        .map(
          ({ correct, note }, i) =>
            (correct ? "✓ Верно" : "× Попробуйте ещё") +
            " · " +
            task.steps[i].name +
            "\n" +
            note,
        )
        .join("\n\n"),
    );
  });
  on("Send", () => {
    if (submitted || !check()) return;
    if (portfolio.length >= 100)
      throw Error("Скачайте 100 работ и откройте тренажёр заново");
    const r = K.submit(
      task,
      q("Draft").value,
      q("Stop").value,
      q("Edge").value,
      q("Share").checked,
    );
    portfolio.push(r.entry);
    if (r.group) {
      group.push(r.group);
      q("Copy").value = JSON.stringify(K.shareCopy(task, r.group));
    }
    for (const id of ["Draft", "Share", "Edge", "Stop", "Reset", "Check"])
      q(id).disabled = true;
    say(
      "Collection",
      portfolio
        .map((x) => x.total?x.title+" · "+x.earned+" из "+x.total:[x.title, x.code, x.stop, x.edge].join("\n"))
        .join("\n\n"),
    );
    compare();
    submitted = true;
    q("Send").disabled = true;
    say(
      "Status",
      "Принято · работ в портфолио " +
        portfolio.length +
        ". Для новой попытки откройте раздел «Группа» ниже.",
    );
  });
  on("Another", restart);
  on("Compare", () => {
    let copy;
    try {
      copy = JSON.parse(q("Import").value);
    } catch {
      throw Error("Ожидается копия для группы в формате JSON");
    }
    const checked=K.readCopy(task, copy);
    if(imports.has(checked.variant))throw Error("Такой ответ уже загружен");
    imports.add(checked.variant);
    group.push(checked);
    q("Import").value = "";
    compare();
  });
  on("Save", () => download("portfolio", portfolio));
  on("SaveCards", () => download("cards", cards));
  const tomorrow = new Date();
  tomorrow.setDate(tomorrow.getDate() + 1);
  q("Date").value = [
    tomorrow.getFullYear(),
    tomorrow.getMonth() + 1,
    tomorrow.getDate(),
  ]
    .map((n) => String(n).padStart(2, "0"))
    .join("-");
  on("Card", () => {
    if (cards.length >= 100)
      throw Error("Скачайте 100 карточек и откройте тренажёр заново");
    const card = K.card(task, wrong, q("Date").value);
    cards.push(card);
    wrong = "";
    say(
      "Cards",
      cards
        .map((x) =>
          [x.review, x.question, x.example, "Эталон", x.solution].join("\n"),
        )
        .join("\n\n"),
    );
  });
  function frame() {
    const row = frames[step];
    q("Back").disabled = step === 0;
    q("Next").disabled = step === frames.length - 1;
    say(
      "Frame",
      "Шаг " +
        step +
        " из " +
        (frames.length - 1) +
        (step ? " · взяли " + row.n : "") +
        "\n[" +
        row.values.join(", ") +
        "]",
    );
  }
  function begin() {
    frames = K.trace(q("Algorithm").value, q("Numbers").value);
    step = 0;
    frame();
  }
  on("RemoveOne",()=>say("Removed",q("Useless").value==="2"?"Верно. Значение other далее не читается.":"Проверьте, где задаётся и используется n."));
  for(const [key,withAnswers] of [["Print",false],["PrintKey",true]])on(key,()=>{
    say("PrintSheet",task.title+"\n"+(withAnswers?task.answers.join("\n\n"):task.source.join("\n")+"\n\nЗаметки\n__________________\n__________________"));
    window.print();say("PrintSheet","");
  });
  on("GradeWork",()=>{
    let total=0,earned=0;
    for(let i=0;i<3;i++){
      const weight=+q("Weight"+i).value;
      if(!Number.isInteger(weight)||weight<1||weight>100)throw Error("Допустимо от 1 до 100 баллов.");
      total+=weight;if(q("Done"+i).checked)earned+=weight;
    }
    if(portfolio.length>=100)throw Error("Скачайте портфолио и откройте тренажёр заново.");
    portfolio.push({title:task.title,earned,total});
    say("Score",earned+" из "+total+" · сохранено в портфолио");
  });
  let listener=false;
  const mistakes=new Map(),imports=new Set();
  on("Swap",()=>{
    listener=!listener;
    say("Partner",listener?"Слушатель · Что произойдёт на пустом входе?":"Автор · Почему выбран этот порядок действий?");
  });
  on("Forecast",()=>{
    const algo=q("Algorithm").value;
    const actual=K.trace(algo,q("Numbers").value).at(-1).values.join(", ");
    const guess=q("Predict").value.trim();
    const ok=guess.replaceAll(" ","")===actual.replaceAll(" ","");
    if(!ok&&q("Confident").checked)mistakes.set(algo,(mistakes.get(algo)||0)+1);
    say("ReviewForecast","Прогноз ["+guess+"] · эталон ["+actual+"] · "+(ok?"Верно":"Сверьте шаги")+" · уверенных ошибок по теме "+(mistakes.get(algo)||0));
  });
  on("CheckCounter",()=>say("CounterView",q("Counter").value==="0, 1"?"Верно. Ноль исключён, длина меняется с 2 на 1.":"Оба числа проходят отбор."));
  on("Begin", begin);
  for (const id of ["Algorithm", "Numbers"])
    q(id).oninput = () => {
      q("Back").disabled = q("Next").disabled = true;
      say("Frame", "Для нового списка нажмите «Начать заново»");
    };
  on("Back", () => {
    step--;
    frame();
  });
  on("Next", () => {
    step++;
    frame();
  });
  // Purge hidden form values on close. A replacement dialog must be left alone.
  const current = q("Draft");
  modal.addEventListener(
    "close",
    () => {
      if (current.isConnected && !modal.open) modal.replaceChildren();
    },
    { once: true },
  );
  restart();
  begin();
}
