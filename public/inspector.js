"use strict";
// Pure, offline readers. No schema URLs or markup from an input are loaded.
const Inspector = (() => {
  const object = (v) => !!v && typeof v === "object" && !Array.isArray(v);
  const entries = (o) => (object(o) ? Object.entries(o) : []);
  const parse = (text) => JSON.parse(text);
  const lines = (text) => text.replaceAll("\r", "").split("\n");
  const array = (v) => (Array.isArray(v) ? v : []);
  const display = (v) => JSON.stringify(v)?.slice(0, 1200) ?? "—";
  const cap = (rows) => {
    if (rows.length > 10000)
      throw Error("Больше 10 000 результатов. Разделите входные данные.");
  };
  function dictionary(text) {
    const root = parse(text),
      map = new Map();
    if (!object(root)) throw Error("Нужен словарь JSON.");
    function walk(obj, path, depth) {
      if (depth > 40 || map.size > 5000)
        throw Error("Предел словаря — 5000 строк и 40 уровней.");
      for (const [key, val] of entries(obj)) {
        const id = path + "/" + key.replaceAll("~", "~0").replaceAll("/", "~1");
        if (object(val)) walk(val, id, depth + 1);
        else if (typeof val === "string") map.set(id, val);
        else throw Error("Ожидается строка в " + id);
      }
    }
    walk(root, "", 0);
    return map;
  }
  const variables = (text) =>
    JSON.stringify(
      (text.match(/\{[\w.]+\}|%\([a-zA-Z_]\w*\)[dfs]|%[dfs]/g) || []).sort(),
    );
  function translations(a, b, width, measure) {
    const base = dictionary(a),
      local = dictionary(b),
      rows = [],
      words = new Map();
    for (const [key, source] of base) {
      const target = local.get(key);
      if (target === undefined)
        rows.push("Нет перевода · наследуется " + key + " · " + source);
      else {
        rows.push("Переопределено " + key + " · " + target);
        if (variables(source) !== variables(target))
          rows.push("Подстановки " + key + " · " + source + " → " + target);
      }
      const shown = target ?? source;
      if (shown.trim() && shown.length <= 24) {
        if (!words.has(shown)) words.set(shown, []);
        words.get(shown).push(key);
      }
      if (measure && measure(shown + " " + shown) > width)
        rows.push(
          "Шире " + width + " px при удвоении · " + key + " · " + shown,
        );
    }
    for (const key of local.keys())
      if (!base.has(key)) rows.push("Лишний ключ " + key);
    for (const [word, keys] of words)
      if (keys.length > 1)
        rows.push("Проверьте контекст " + word + " · " + keys.join(", "));
    return rows;
  }
  function localeSamples(a) {
    const { one, few, many, date, locales } = parse(a);
    if (
      ![one, few, many].every((v) => typeof v === "string") ||
      !/^\d{4}-\d\d-\d\d$/.test(date) ||
      new Date(date).toISOString().slice(0, 10) !== date ||
      !array(locales).length ||
      locales.length > 20
    )
      throw Error("Проверьте формы, дату и список локалей.");
    const plural = new Intl.PluralRules("ru-RU");
    return [0, 1, 2, 5, 11]
      .map((n) => n + " " + { one, few, many }[plural.select(n)])
      .concat(
        locales.map(
          (locale) =>
            locale +
            " · " +
            new Intl.DateTimeFormat(locale, {
              dateStyle: "full",
              timeZone: "UTC",
            }).format(new Date(date)),
        ),
      );
  }
  function vtt(text) {
    const input = lines(text);
    if (!/^WEBVTT(?:\s|$)/.test(input[0])) throw Error("Нужен WEBVTT.");
    function time(s) {
      const m = /^(?:(\d{2,6}):)?([0-5]\d):([0-5]\d)\.(\d{3})$/.exec(s);
      if (!m) throw Error("Неверное время " + s);
      return ((Number(m[1] || 0) * 60 + +m[2]) * 60 + +m[3]) * 1000 + +m[4];
    }
    const cues = [],
      rows = [];
    input.forEach((line, i) => {
      if (!line.includes("-->")) return;
      const m = /^(\S+)\s+-->\s+(\S+)/.exec(line);
      if (!m) throw Error("Проверьте строку " + (i + 1));
      const start = time(m[1]),
        end = time(m[2]);
      if (end <= start)
        throw Error("Проверьте конец реплики в строке " + (i + 1));
      cues.push({ start, end, no: i + 1 });
    });
    let prev;
    for (const cue of cues.sort((a, b) => a.start - b.start)) {
      if (prev && prev.end > cue.start)
        rows.push(
          "Пересечение строк " +
            prev.no +
            " и " +
            cue.no +
            " · " +
            (Math.min(prev.end, cue.end) - cue.start) +
            " мс",
        );
      if (!prev || prev.end < cue.end) prev = cue;
    }
    return ["Реплик · " + cues.length, ...rows];
  }
  function jsonl(text, from) {
    const rows = [],
      data = lines(text);
    if (data.at(-1) === "") data.pop();
    for (let i = 0; i < data.length; i++) {
      try {
        const value = parse(data[i]);
        if (i + 1 >= from && i + 1 < from + 20)
          rows.push(i + 1 + " · " + display(value));
      } catch {
        rows.unshift("Первая ошибка в строке " + (i + 1));
        break;
      }
    }
    return rows;
  }
  function pagination(text) {
    const pages = parse(text),
      seen = new Map(),
      rows = [];
    if (!Array.isArray(pages) || !pages.length)
      throw Error("Нужен массив страниц с полем next.");
    for (const [i, page] of pages.entries()) {
      if (!object(page) || !Object.hasOwn(page, "next"))
        throw Error("Не указан next на странице " + (i + 1));
      const key = page.next;
      if (key === null || key === "") {
        rows.push("Конец на странице " + (i + 1));
        break;
      }
      if (!["number", "string"].includes(typeof key))
        throw Error("Нужен текстовый или числовой указатель.");
      if (seen.has(key)) {
        rows.push(
          "Повтор указателя на страницах " + seen.get(key) + " и " + (i + 1),
        );
        break;
      }
      seen.set(key, i + 1);
    }
    return rows.length ? rows : ["Запись оборвалась до конца списка"];
  }
  function contract(text) {
    const spec = parse(text);
    if (!/^3\./.test(spec.openapi) || !object(spec.paths))
      throw Error("Нужен OpenAPI 3 в JSON.");
    const ops = new Map(),
      fields = new Map(),
      rows = [],
      examples = [];
    const resolve = (node) => {
      const ref = node?.$ref;
      if (!ref) return node || {};
      if (typeof ref !== "string" || !ref.startsWith("#/"))
        throw Error("Обрабатываются только локальные ссылки #/.");
      let dest = spec;
      for (const part of ref.slice(2).split("/")) {
        const key = part.replaceAll("~1", "/").replaceAll("~0", "~");
        if (!object(dest) || !Object.hasOwn(dest, key))
          throw Error("Нет определения " + ref);
        dest = dest[key];
      }
      return dest;
    };
    let visits = 0;
    function scan(node, label, example, required, chain) {
      if (++visits > 30000 || chain.length > 36)
        throw Error("Слишком большая схема.");
      const s = resolve(node);
      if (chain.includes(s) && example === undefined) return;
      const type = s.type || (s.properties ? "object" : "");
      const unit = s["x-unit"] || s.unit || "";
      if (example === undefined)
        fields.set(label, { type: display(type), unit, required });
      if (s.oneOf || s.anyOf || s.allOf || s.$ref)
        rows.push("Нужна ручная проверка составной схемы · " + label);
      if (example !== undefined) {
        const actual =
          example === null
            ? "null"
            : Array.isArray(example)
              ? "array"
              : typeof example;
        const ok =
          !type ||
          [type].flat().includes(actual) ||
          ([type].flat().includes("integer") && Number.isInteger(example)) ||
          (example === null && s.nullable === true);
        if (!ok) {
          rows.push("Тип примера · " + label + " · " + actual + " → " + type);
          return;
        }
        if (object(example))
          for (const name of array(s.required))
            if (!Object.hasOwn(example, name))
              rows.push("Пропущено · " + label + "." + name);
      }
      for (const [name, value] of entries(s.properties)) {
        if (
          example !== undefined &&
          (!object(example) || !Object.hasOwn(example, name))
        )
          continue;
        scan(
          value,
          label + "." + name,
          example?.[name],
          array(s.required).includes(name),
          chain.concat(s),
        );
      }
      if (s.items && Array.isArray(example))
        example.forEach((item, i) =>
          scan(s.items, label + "[" + i + "]", item, false, chain.concat(s)),
        );
      if (s.items && example === undefined)
        scan(s.items, label + "[]", undefined, false, chain.concat(s));
    }
    for (const [url, item] of entries(spec.paths)) {
      const path = resolve(item);
      for (const [verb, op] of entries(path)) {
        if (!/^(get|post|put|patch|delete|options|head|trace)$/.test(verb))
          continue;
        const key = verb.toUpperCase() + " " + url;
        ops.set(key, op);
        const params = array(path.parameters)
          .concat(array(op.parameters))
          .map(resolve);
        const names = [...url.matchAll(/\{([^}]+)\}/g)].map((m) => m[1]);
        for (const n of names)
          if (
            !params.some(
              (p) => p.in === "path" && p.name === n && p.required === true,
            )
          )
            rows.push("Не объявлен обязательный параметр · " + key + " · " + n);
        for (const p of params)
          if (p.in === "path" && !names.includes(p.name))
            rows.push("Нет в пути · " + key + " · " + p.name);
        if (op.deprecated)
          rows.push(
            "Устаревает · " +
              key +
              " · до " +
              (op["x-sunset"] || "срок не указан") +
              " · " +
              (op["x-replacement"] || "замена неизвестна"),
          );
        const parts = entries(op.responses);
        if (op.requestBody) parts.push(["запрос", op.requestBody]);
        for (const [code, resp] of parts) {
          const res = resolve(resp),
            label = key + " · " + code;
          const media = res.content?.["application/json"];
          const s = resolve(media?.schema);
          rows.push(
            label +
              " · " +
              (res.description || "") +
              " · " +
              (media
                ? display(s.type || Object.keys(s.properties || {}))
                : "без схемы JSON"),
          );
          if (!media) continue;
          scan(s, label, undefined, res.required === true, []);
          const ex = entries(media.examples).map(([name, v]) => [
            name,
            resolve(v).value,
          ]);
          if (Object.hasOwn(media, "example"))
            ex.push(["пример", media.example]);
          if (Object.hasOwn(s, "example")) ex.push(["схема", s.example]);
          for (const [name, value] of ex)
            if (value !== undefined) {
              const title = label + " · " + name;
              examples.push([title, display(value)]);
              scan(s, title, value, false, []);
            }
        }
        cap(rows);
      }
    }
    return { ops, fields, rows, examples };
  }
  function compareApi(a, b) {
    const before = contract(a),
      current = contract(b || a),
      rows = [];
    for (const name of before.ops.keys())
      if (!current.ops.has(name)) rows.push("Исчез маршрут · " + name);
    for (const [key, field] of current.fields) {
      const old = before.fields.get(key);
      if (field.required && !old?.required)
        rows.push("Стало обязательным · " + key);
      if (old && field.type !== old.type)
        rows.push(
          "Изменился тип · " + key + " · " + old.type + " → " + field.type,
        );
      if (old && old.unit !== field.unit)
        rows.push(
          "Изменились единицы · " + key + " · " + old.unit + " → " + field.unit,
        );
    }
    return { rows: rows.concat(current.rows), examples: current.examples };
  }
  const modes = {
    api: [
      "OpenAPI 3 · операции и изменения",
      "Базовая и новая схемы JSON. Для одной схемы заполните первое поле. Учитываются application/json, локальные ссылки и x-unit. Составные типы требуют ручной проверки.",
      compareApi,
    ],
    pages: [
      "Циклы пагинации",
      'Массив ответов JSON, например [{"next":2},{"next":2}]',
      pagination,
    ],
    lang: [
      "Переводы и ширина строк",
      "Два вложенных словаря JSON. Число ниже задаёт ширину в пикселях при шрифте 16 px. Подстановки {name}, %s, %d, %f. Отсутствующие ключи считаются наследуемыми.",
      translations,
    ],
    locale: [
      "Даты и формы слов",
      "Образец JSON с тремя русскими формами, датой и локалями. Дата сравнивается по UTC.",
      localeSamples,
    ],
    vtt: [
      "Наложение субтитров",
      "Вставьте WebVTT. Номер обозначает строку времени.",
      vtt,
    ],
    jsonl: [
      "Просмотр JSONL",
      "Первые 20 записей с выбранного номера. Проверка идёт с начала до первой ошибки. Вывод строки ограничен 1200 знаками.",
      (a, b, n) => jsonl(a, n),
    ],
  };
  function open() {
    dialog(
      "Разбор данных",
      "<p>Обработка в браузере. Данные не передаются модели. До 2 МиБ на поле.</p>" +
        '<label>Проверка<select name="mode">' +
        entries(modes)
          .map(
            ([key, [title]]) => `<option value="${key}">${esc(title)}</option>`,
          )
          .join("") +
        "</select></label>" +
        '<p id="inspectHelp"></p><label>Исходные данные<textarea name="original" required rows="5" maxlength="2097152"></textarea></label>' +
        '<label>Для сравнения<textarea rows="4" name="second" maxlength="2097152"></textarea></label>' +
        '<label><span id="inspectN"></span><input type="number" name="limit" min="1" max="2097152"></label>' +
        '<div id="inspectorRows" aria-live="polite"></div>',
      "Проверить",
      () => {
        output.replaceChildren();
        const a = f.original.value,
          b = f.second.value;
        if ([a, b].some((s) => new Blob([s]).size > 2097152))
          throw Error("Размер поля превышает 2 МиБ.");
        const ctx = document.createElement("canvas").getContext("2d");
        ctx.font = "16px sans-serif";
        const value = modes[f.mode.value][2](
          a,
          b,
          +f.limit.value,
          (s) => ctx.measureText(s).width,
        );
        const rows = value.rows || value;
        if (value.examples?.length) {
          const select = document.createElement("select"),
            sample = document.createElement("pre");
          select.setAttribute("aria-label", "Пример ответа");
          for (const [i, [name]] of value.examples.entries())
            select.add(new Option(name, String(i)));
          select.onchange = () =>
            (sample.textContent = value.examples[+select.value][1]);
          output.append(select, sample);
          select.onchange();
        }
        if(f.mode.value==="lang"){
          const canvas=document.createElement("canvas");
          const labels=[...dictionary(b)].slice(0,50);
          canvas.width=Math.min(1600,+f.limit.value);canvas.height=labels.length*30;
          const c=canvas.getContext("2d");c.font="16px sans-serif";
          labels.forEach(([,v],i)=>{
            const t=v+" "+v;
            c.fillStyle=c.measureText(t).width>+f.limit.value?"#bd303d":"#126052";
            c.fillRect(0,30*i,canvas.width,26);c.fillStyle="white";c.fillText(t,2,i*30+19);
          });
          canvas.setAttribute("aria-label","Образцы удвоенного текста. Красным отмечен выход за край.");
          output.append(canvas);
        }
        const result = document.createElement("pre");
        result.textContent = rows.length
          ? rows
              .slice(0, 1000)
              .map((s) => s.slice(0, 1600))
              .join("\n")
          : "Совпадений нет";
        if (rows.length > 1000)
          result.textContent += "\nПоказано 1000 из " + rows.length;
        output.append(result);
      },
      true,
    );
    const f = $("#dialogForm").elements,
      output = $("#inspectorRows");
    f.mode.onchange = () => {
      output.replaceChildren();
      const mode = f.mode.value;
      $("#inspectHelp").textContent = modes[mode][1];
      f.second.parentElement.hidden = !["api", "lang"].includes(mode);
      f.second.required = mode === "lang";
      f.limit.parentElement.hidden = !["lang", "jsonl"].includes(mode);
      f.limit.value = mode === "lang" ? 256 : 1;
      $("#inspectN").textContent =
        mode === "lang" ? "Ширина, px" : "Начиная со строки";
      if (mode === "locale" && !f.original.value)
        f.original.value = JSON.stringify({
          one: "день",
          few: "дня",
          many: "дней",
          date: "2026-01-12",
          locales: ["ru-RU", "en-US", "de-DE"],
        });
    };
    f.mode.onchange();
  }
  return {
    open,
    translations,
    vtt,
    jsonl,
    localeSamples,
    pagination,
    compareApi,
  };
})();

function syntheticClimate(count, step, temperature, wind, gap) {
  if (
    !Number.isInteger(count) ||
    count < 2 ||
    count > 1440 ||
    !Number.isInteger(step) ||
    step < 1 ||
    step * (count - 1) > 86400 ||
    !Number.isFinite(temperature) ||
    temperature < -80 ||
    temperature > 80 ||
    !Number.isFinite(wind) ||
    wind < 0 ||
    wind > 100 ||
    !Number.isInteger(gap) ||
    gap < 0 ||
    gap >= count
  )
    throw Error("Проверьте параметры. Длительность не должна превышать сутки.");
  const rows = ["s,C,wind_m_s"];
  for (let i = 0; i < count; i++) {
    const angle = (2 * Math.PI * i) / count;
    rows.push(
      [
        i * step,
        i === gap && gap ? "" : (temperature + 2 * Math.sin(angle)).toFixed(2),
        (wind * (1 + 0.2 * Math.cos(angle))).toFixed(2),
      ].join(","),
    );
  }
  return rows.join("\n") + "\n";
}
function sampleDialog() {
  dialog(
    "Климат для Mango Studio",
    "<p>Синтетический пример. Синусоидальные изменения температуры и ветра. Можно добавить один пропуск. Откройте CSV в лаборатории Studio, в разделе «Климат».</p>" +
      [
        ["Сколько измерений", 60],
        ["Шаг, с", 15],
        ["Средняя температура, °C", 21],
        ["Средний ветер, м/с", 3],
        ["Индекс пропуска температуры (0 — без пропуска)", 0],
      ]
        .map(
          ([label, value], i) =>
            "<label>" +
            label +
            '<input type="number" name="v' +
            i +
            '" value="' +
            value +
            '" step="any" required></label>',
        )
        .join(""),
    "Скачать учебный CSV",
    () => {
      const payload = syntheticClimate(
        ...Array.from(
          $("#dialogForm").querySelectorAll("input"),
          (el) => el.valueAsNumber,
        ),
      );
      const file = URL.createObjectURL(
        new Blob([payload], { type: "text/csv;charset=utf-8" }),
      );
      const link = document.createElement("a");
      link.href = file;
      link.download = "synthetic-climate-mango-studio.csv";
      link.click();
      setTimeout(() => URL.revokeObjectURL(file), 30000);
      modal.close();
    },
  );
}
function schemaDialog() {
  const model = {
    schema:
      "CREATE TABLE trip (id INTEGER PRIMARY KEY); CREATE TABLE ticket (id INTEGER, trip_id INTEGER NOT NULL REFERENCES trip(id));",
    unique: "id",
    before: [
      { id: 1, title: "", amount: 0.115 },
      { id: 1, title: "A", amount: 1 },
    ],
    after: [
      { id: 1, title: null, amount: 0.12 },
      { id: 1, title: "A", amount: 1 },
    ],
    model: { status: ["active", "paused"] },
    table: { status: ["active"], note: "optional" },
    migrations: { "001": null, "002": "001", "003": "001", "005": "004" },
    benchmark: true,
  };
  dialog(
    "Проверка данных",
    "<p>Пример отправляется вашему серверу Workspace в ограниченный анализатор. Текст схемы читается без выполнения SQL. Для внешних ключей используйте REFERENCES у столбца.</p>" +
      '<p>Для before и after по умолчанию важен порядок. Для сопоставления по ключу добавьте "keys":["id","city"]. Другие параметры JSON — "tolerance":{"amount":0.01}, "width":{"code":4}, "split":{"place":["city","country"]} по запятой и "totals":["city","amount"]. Для демонстрации индекса и каскада на фиксированном наборе SQLite в памяти включите benchmark. Время одного прогона зависит от нагрузки.</p>' +
      '<textarea name="example" rows="10" maxlength="64000" required>' +
      esc(JSON.stringify(model, null, 2)) +
      '</textarea><button type="button" id="dbSample" hidden>Скачать номера строк и поля</button><pre id="dbResult" aria-live="polite"></pre>',
    "Сверить",
    async () => {
      const output = $("#dbResult"),
        input = $("#dialogForm").elements.example,
        text = input.value;
      output.textContent = "";
      $("#dbSample").hidden = true;
      const response = await api(url("/validate-data"), {
        rev: project.rev,
        mode: "data",
        example: text,
      });
      if (output.isConnected && input.value === text) {
        output.textContent = response.lines.join("\n");
        const fields = response.lines.flatMap(line => {
          const match = /^Строка (\d+) · ([^·\n]+) · /.exec(line);
          return match ? [{row:Number(match[1]),field:match[2]}] : [];
        });
        const save = $("#dbSample");
        save.hidden = !fields.length;
        input.oninput = () => {save.hidden = true; output.textContent = "";};
        save.onclick = () => {
          const link = document.createElement("a");
          link.href = URL.createObjectURL(new Blob([JSON.stringify(fields)],{type:"application/json"}));
          link.download = "review-fields.json";
          link.click();
          setTimeout(()=>URL.revokeObjectURL(link.href), 30000);
        };
      }
    },
    true,
  );
}

function csvRows(text, separator) {
  if (text.length>262144 || ![",",";","\t","|"].includes(separator)) throw Error("Проверьте размер таблицы и разделитель.");
  const rows=[];
  let row=[],field="",quoted=false,closed=false;
  text=text.replace(/^\ufeff/,"").replace(/\r\n?/g,"\n");
  const commit=()=>{row.push(field);field="";closed=false;if(row.length>300)throw Error("Не более 300 столбцов.");};
  for(let i=0;i<text.length;i++) {
    const c=text[i];
    if(quoted) {
      if(c!=='"')field+=c;
      else if(text[i+1]==='"'){field+='"';i++;}
      else {quoted=false;closed=true;}
    } else if(c===separator)commit();
    else if(c==="\n") {commit();rows.push(row);row=[];}
    else if(c==='"' && !field && !closed)quoted=true;
    else if(closed||c==='"')throw Error("Некорректные кавычки CSV.");
    else field+=c;
    if(rows.length>10000)throw Error("Не более 10 000 строк.");
  }
  if(quoted)throw Error("Не закрыта кавычка.");
  if(row.length||field||closed){commit();rows.push(row);}
  return rows;
}
function detectSeparator(text) {
  const scores=[];
  for(const key of [",",";","\t","|"]) {
    try {
      const sample=csvRows(text,key).slice(0,30);
      if(sample.length>1&&sample[0].length>1)
        scores.push({key,score:sample.filter(row=>row.length===sample[0].length).length/sample.length});
    }catch{}
  }
  scores.sort((a,b)=>b.score-a.score);
  if(!scores.length||scores[0].score===scores[1]?.score)throw Error("Выберите разделитель вручную.");
  return scores[0];
}
function auditTable(grid,decimal,ranges,sequence) {
  if(!grid.length)throw Error("Нужна непустая таблица.");
  const [columns,...rows]=grid;
  const valid=columns.every(c=>c.trim())&&new Set(columns).size===columns.length;
  const warnings=[];
  if(!valid)warnings.push("Назначьте разные непустые имена столбцам перед выгрузкой JSON.");
  if(!ranges || typeof ranges!=="object" || Array.isArray(ranges))throw Error("Проверьте границы.");
  const bounds=Object.entries(ranges);
  for(const [k,v] of bounds)if(!columns.includes(k)||!Array.isArray(v)||v.length!==2||!v.every(Number.isFinite)||v[0]>v[1])
    throw Error("Проверьте пределы для "+k);
  const seen=new Set();
  let empty=0,missing=0,rectangular=true;
  const keys=new Map(columns.map((c,j)=>[c,j]));
  if(sequence&&!keys.has(sequence))throw Error("Укажите существующий столбец.");
  rows.forEach((row,i)=>{
    const tag="Строка "+(i+2)+" · ";
    if(row.length!==columns.length){
      rectangular=false;
      warnings.push(tag+(row.length<columns.length?"нет поля "+columns[row.length]:"лишнее поле "+(columns.length+1)));
    }
    for(const cell of row)if(!cell.trim())empty++;else if(/^(N\/?A|NULL)$/i.test(cell.trim()))missing++;
    for(const [key,[min,max]] of bounds){
      const s=row[keys.get(key)]?.trim();
      if(!s)continue;
      const value=decimal===","?s.includes(".")?NaN:Number(s.replace(",",".")):Number(s);
      if(!Number.isFinite(value)||value<min||value>max)warnings.push(tag+"проверьте "+key);
    }
    if(sequence){
      const value=row[keys.get(sequence)]?.trim();
      if(!value || !Number.isSafeInteger(+value))warnings.push(tag+"проверьте номер");
      else if(seen.has(+value))warnings.push(tag+"повтор "+value);
      else seen.add(+value);
    }
  });
  const order=[...seen].sort((a,b)=>a-b);
  for(let i=1;i<order.length;i++)if(order[i]>order[i-1]+1)warnings.push("Пропуск от "+(order[i-1]+1)+" до "+(order[i]-1));
  return {empty,missing,warnings,
    sample:grid.map((r,i)=>r.map((v,j)=>i===0?"col"+(j+1):v?"x":"")),
    objects:valid&&rectangular?rows.map(r=>Object.fromEntries(columns.map((k,j)=>[k,r[j]]))):null};
}
function localTable() {
  dialog("Проверка CSV",
    '<label>Текст с заголовками<textarea name="source" maxlength="262144" rows="5"></textarea></label>'+
    '<label>Разделитель<select name="separator"><option value="">Определить</option><option>,</option><option>;</option><option>|</option><option value="tab">Табуляция</option></select></label>'+
    '<label>Десятичный знак<select name="decimal"><option>.</option><option>,</option></select></label>'+
    '<label>Пределы по столбцам в JSON<input name="ranges" value="{}" placeholder=\'{"t":[0,50]}\'></label>'+
    '<label>Столбец номера записи<input name="sequence"></label><div id="tableResult" class="stack"></div>',
    "Проверить",d=>{
      const view=$("#tableResult");view.replaceChildren();
      const guess=d.separator?{key:d.separator==="tab"?"\t":d.separator}:detectSeparator(d.source);
      const grid=csvRows(d.source,guess.key);
      const result=auditTable(grid,d.decimal,JSON.parse(d.ranges),d.sequence);
      const summary=document.createElement("pre");
      summary.textContent="Разделитель "+JSON.stringify(guess.key)+(guess.score?" · совпадение ширины "+Math.round(100*guess.score)+"%":"")+
        "\nПустые поля "+result.empty+" · NA или NULL "+result.missing+"\n"+result.warnings.slice(0,500).join("\n");
      view.append(summary);
      for(const [title,data] of [["Скачать JSON",result.objects],["Скачать форму без значений",result.sample]]) {
        const button=document.createElement("button");
        button.type="button";button.disabled=!data;button.textContent=title;
        button.onclick=()=>{
          const a=document.createElement("a");
          a.href=URL.createObjectURL(new Blob([JSON.stringify(data)],{type:"application/json"}));
          a.download=data===result.sample?"sample.json":"table.json";a.click();
          setTimeout(()=>URL.revokeObjectURL(a.href),30000);
        };
        view.append(button);
      }
      const table=document.createElement("table"),container=document.createElement("div");
      container.className="readTable";
      grid.forEach((r,i)=>{
        const tr=table.insertRow();
        for(const v of r)tr.insertCell().textContent=v;
        if(i===1)tr.className="controlRecord";
      });
      container.append(table);view.append(container);
    },true);
  $("#dialogForm").elements.source.value=$("#code").value;
  $("#dialogForm").oninput=()=>$("#tableResult").replaceChildren();
}
