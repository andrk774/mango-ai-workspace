"use strict";
// Explicit local inputs. Never execute notebook cells, templates or user expressions.
const AnalysisLab = (() => {
  const check = (v, msg = "Проверьте структуру данных") => {
    if (!v) throw Error(msg);
  };
  const text = (s, n = 240) => {
    check(typeof s === "string" && s.length > 0 && s.length <= n);
    return s;
  };
  const list = (a, max = 1000) => {
    check(Array.isArray(a) && a.length <= max);
    return a;
  };
  const unique = (a) => [...new Set(a)];
  const json = (o) => JSON.stringify(o, null, 2);
  const interval = (t) => [t.min ?? -Infinity, t.max ?? Infinity];
  const fits = (t, v) => {
    const [lo, hi] = interval(t);
    return v >= lo && v <= hi;
  };
  function machine(d) {
    const states = list(d.states, 150).map((s) => text(s, 80)),
      start = text(d.start);
    check(
      states.includes(start) && unique(states).length === states.length,
      "Проверьте начальную вершину и дубли",
    );
    const edges = list(d.edges, 450),
      goals = list(d.final || [], 150);
    const adj = new Map(states.map((s) => [s, []])),
      clashes = [];
    check(goals.every((s) => adj.has(s)) && (!d.goal || adj.has(d.goal)));
    for (const [i, e] of edges.entries()) {
      const [lo, hi] = interval(e);
      check(
        adj.has(e.from) &&
          adj.has(e.to) &&
          text(e.on, 80) &&
          typeof lo === "number" &&
          typeof hi === "number" &&
          lo <= hi,
        "Проверьте переход " + (i + 1),
      );
      const group = adj.get(e.from);
      for (const a of group)
        if (a.on === e.on) {
          const [x, y] = interval(a),
            min = Math.max(lo, x),
            max = Math.min(hi, y);
          if (min <= max) {
            check(clashes.length < 200, "Слишком много неоднозначных условий");
            clashes.push([a.i + 1, i + 1, Math.max(min, Math.min(max, 0))]);
          }
        }
      group.push({ ...e, i });
    }
    const paths = new Map([[start, []]]),
      queue = [start];
    for (const s of queue)
      for (const e of adj.get(s))
        if (!paths.has(e.to)) {
          paths.set(e.to, [...paths.get(s), e.i + 1]);
          queue.push(e.to);
        }
    const exits = new Set(goals);
    for (let changed = true; changed; ) {
      changed = false;
      for (const e of edges)
        if (exits.has(e.to) && !exits.has(e.from)) {
          exits.add(e.from);
          changed = true;
        }
    }
    const events = list(d.events || [], 500),
      history = [start];
    let stopped = null;
    for (const [i, v] of events.entries()) {
      const event = typeof v === "string" ? { on: v } : v;
      check(
        Number.isFinite(event.value ?? 0),
        "Нужен числовой параметр события",
      );
      const allowed = adj
        .get(history.at(-1))
        .filter((e) => e.on === event.on && fits(e, event.value ?? 0));
      if (allowed.length !== 1) {
        stopped = {
          шаг: i + 1,
          причина: allowed.length ? "Неоднозначность" : "Неизвестное событие",
          осталось: events.length - i,
        };
        break;
      }
      history.push(allowed[0].to);
    }
    const key = (e) =>
      JSON.stringify([e.from, e.on, e.min ?? null, e.max ?? null]);
    const old = new Map(list(d.previous || [], 450).map((e) => [key(e), e.to]));
    return {
      конфликты: clashes,
      недостижимы: states.filter((s) => !paths.has(s)),
      безВыхода: queue.filter((s) => !exits.has(s)),
      кратчайшийПуть: d.goal ? (paths.get(d.goal) ?? null) : undefined,
      шаги: history,
      остановка: stopped,
      переходы: edges.map((e, i) => [i + 1, e.from, e.on, e.to]),
      изменены: edges
        .filter((e) => old.has(key(e)) && old.get(key(e)) !== e.to)
        .map((e) => [e.from, e.on, old.get(key(e)), e.to]),
      траектории: edges.flatMap((e, i) =>
        paths.has(e.from) ? [[...paths.get(e.from), i + 1]] : [],
      ),
      внеПокрытия: edges.flatMap((e, i) => (paths.has(e.from) ? [] : [i + 1])),
    };
  }
  function notebook(data) {
    const d = data.current || data,
      cells = list(d.cells, 500);
    check(d.nbformat === 4, "Нужен блокнот ipynb версии 4");
    const code = (c) =>
      typeof c.source === "string"
        ? c.source
        : list(c.source, 10000)
            .map((s) => {
              check(typeof s === "string");
              return s;
            })
            .join("");
    const ids = new Map(),
      order = [],
      moved = [],
      changed = [],
      parts = [],
      weights = [],
      duplicates = [];
    let last = 0,
      parameters = new Set();
    const prev = new Map(
      list(data.before?.cells || [], 500).flatMap((c, i) =>
        c.id ? [[c.id, { i, src: code(c) }]] : [],
      ),
    );
    for (const [i, c] of cells.entries()) {
      check(["code", "markdown", "raw"].includes(c.cell_type));
      const src = code(c),
        n = i + 1;
      if (c.id !== undefined) {
        check(/^[a-zA-Z0-9_-]{1,64}$/.test(text(c.id)));
        if (ids.has(c.id)) duplicates.push([c.id, ids.get(c.id), n]);
        ids.set(c.id, n);
        if (prev.has(c.id)) {
          const old = prev.get(c.id);
          if (i !== old.i) moved.push([c.id, old.i + 1, n]);
          if (src !== old.src) changed.push(c.id);
        }
      }
      if (c.cell_type === "code") {
        if (c.execution_count != null) {
          const num = c.execution_count;
          check(Number.isSafeInteger(num) && num >= 0);
          if (num <= last) order.push([n, num, last]);
          last = num;
        }
        weights.push([
          n,
          new TextEncoder().encode(JSON.stringify(c.outputs || [])).length,
        ]);
        if (c.metadata?.tags?.includes("parameters"))
          for (const m of src.matchAll(/^([A-Za-z_]\w*)\s*=(?!=)/gm))
            parameters.add(m[1]);
      }
      const defs = [
        ...src.matchAll(/^(?:def |class )?([a-zA-Z_]\w*)\s*(?:=(?!=)|\()/gm),
      ].map((m) => m[1]);
      parts.push({
        номер: n,
        тип: c.cell_type,
        заголовок: src.split("\n")[0].slice(0, 70),
        имена: unique(defs),
        текст: src,
        вывод: list(c.outputs || [], 2000)
          .map((o) => o.text ?? o.data?.["text/plain"] ?? o.evalue ?? "")
          .flat()
          .join(""),
      });
    }
    check(parameters.size <= 200, "Слишком много параметров");
    const modules = [],
      defined = new Map();
    let group;
    for (const cell of parts) {
      if (!group || (cell.тип === "markdown" && /^#+ /.test(cell.текст))) {
        group = { раздел: cell.заголовок, ячейки: [], входы: [], связи: [] };
        modules.push(group);
      }
      group.ячейки.push(cell.номер);
      if (cell.тип !== "code") continue;
      for (const word of new Set(cell.текст.match(/[A-Za-z_]\w*/g) || [])) {
        const source = defined.get(word);
        if (source && !cell.имена.includes(word)) {
          if (!group.ячейки.includes(source)) group.входы.push(word);
          group.связи.push([word, source, cell.номер]);
        }
      }
      for (const word of cell.имена) defined.set(word, cell.номер);
    }
    const params = [...parameters].map((name) => [
      name,
      parts
        .filter(
          (p) =>
            p.тип === "code" &&
            !p.имена.includes(name) &&
            p.текст.split(/\W/).includes(name),
        )
        .map((p) => p.номер),
    ]);
    const clean = {
      nbformat: 4,
      nbformat_minor: d.nbformat_minor ?? 5,
      metadata: {},
      cells: cells.map((c, i) => ({
        id: c.id ?? "cell_" + (i + 1),
        cell_type: c.cell_type,
        source: c.source,
        metadata: {},
        ...(c.cell_type === "code"
          ? { outputs: [], execution_count: null }
          : {}),
      })),
    };
    const seen = new Set(ids.keys());
    for (const [i, c] of clean.cells.entries())
      if (!cells[i].id) {
        while (seen.has(c.id)) c.id += "_";
        seen.add(c.id);
      }
    return {
      ячейки: parts,
      нарушенПорядок: order,
      байтыВыводов: weights.sort((a, b) => b[1] - a[1]),
      повторы: duplicates,
      перемещения: moved,
      правки: changed,
      параметры: params,
      планМодулей: modules,
      копия: duplicates.length ? null : clean,
    };
  }
  function trace(d) {
    const scale = { ms: 1, us: 0.001, ns: 0.000001, s: 1000 };
    const rows = list(d.spans, 800),
      ids = new Map();
    check(rows.length, "Трасса пуста");
    for (const [i, r] of rows.entries()) {
      const factor = scale[r.unit ?? d.unit];
      check(
        typeof factor === "number" &&
          Number.isFinite(r.start) &&
          Number.isFinite(r.end) &&
          r.start <= r.end,
        "Нужны начало, конец и единицы s, ms, us или ns",
      );
      check(
        !ids.has(text(r.id)) && r.id !== r.parent && text(r.name),
        "Повтор номера этапа",
      );
      if (r.queued != null)
        check(Number.isFinite(r.queued) && r.queued <= r.start);
      ids.set(r.id, {
        i: i + 1,
        name: r.name,
        start: r.start * factor,
        end: r.end * factor,
        parent: r.parent,
        after: list(r.after || [], 100),
        children: [],
        status: r.status,
        wait: r.queued == null ? null : (r.start - r.queued) * factor,
      });
    }
    const orphan = [],
      skew = [],
      stages = [...ids.values()].sort((a, b) => a.start - b.start);
    for (const s of stages) {
      if (!s.parent) continue;
      const parent = ids.get(s.parent);
      if (!parent) {
        orphan.push(s.i);
        continue;
      }
      if (s.start < parent.start) skew.push(s.i);
      parent.children.push(s);
    }
    const earliest = stages[0].start,
      output = [],
      groups = new Map();
    for (const s of stages) {
      let cursor = s.start,
        union = 0;
      for (const c of s.children) {
        union += Math.max(
          0,
          Math.min(c.end, s.end) - Math.max(cursor, c.start),
        );
        cursor = Math.max(cursor, c.end);
      }
      const prior = groups.get(s.name) || [];
      prior.push({
        этап: s.i,
        код: s.status,
        пауза: prior.length ? s.start - prior.at(-1).end : null,
        end: s.end,
      });
      groups.set(s.name, prior);
      output.push({
        этап: s.i,
        имя: s.name,
        отНачала: s.start - earliest,
        длительность: s.end - s.start,
        своёВремя: s.end - s.start - union,
        очередь: s.wait,
      });
      const visited = new Set();
      for (let t = s; t; t = ids.get(t.parent)) {
        check(!visited.has(t), "Цикл в дереве вызовов");
        visited.add(t);
      }
    }
    const root = ids.get(d.root) || stages.find((s) => !s.parent);
    if (d.root) check(ids.has(d.root), "Неизвестный корневой вызов");
    // Explicit dependencies model the critical path. Ignore unrelated background spans.
    const response = d.response ? ids.get(d.response) : root;
    if (d.response) check(response, "Неизвестный итоговый этап");
    const cache = new Map(),
      running = new Set();
    function route(stage) {
      if (cache.has(stage)) return cache.get(stage);
      check(!running.has(stage), "Цикл зависимостей");
      running.add(stage);
      let best = { ms: 0, path: [] };
      for (const ref of stage.after) {
        const previous = ids.get(ref);
        check(
          previous && previous.end <= stage.start,
          "Нужен завершённый предшественник",
        );
        const prev = route(previous);
        if (prev.ms > best.ms || !best.path.length) best = prev;
      }
      running.delete(stage);
      const result = {
        ms: best.ms + (stage.end - stage.start),
        path: [...best.path, stage.i],
      };
      cache.set(stage, result);
      return result;
    }
    const critical = response?.after.length ? route(response) : null;
    const chain = [];
    for (let t = root; t; ) {
      chain.push(t.i);
      t = t.children
        .filter((c) => c.start >= t.start && c.end <= t.end)
        .sort((a, b) => b.end - a.end)[0];
    }
    const prev = d.previous
      ? trace({ unit: d.unit, spans: d.previous }).этапы
      : [];
    const count = new Map();
    for (const s of output) {
      const n = count.get(s.имя) || 0;
      const old = prev.filter((r) => r.имя === s.имя)[n];
      if (old) s.разница = s.длительность - old.длительность;
      count.set(s.имя, n + 1);
    }
    return {
      этапы: output,
      безРодителя: orphan,
      сдвигЧасов: skew,
      последниеЗависимости: chain,
      критическийПуть: critical,
      повторныеВызовы: [...groups]
        .filter(([, v]) => v.length > 1)
        .map(([k, v]) => [k, v.map(({ end, ...r }) => r)]),
      хроника: output.map(
        (s) =>
          "Узел " +
          s.этап +
          " · +" +
          s.отНачала +
          " мс · " +
          s.длительность +
          " мс",
      ),
    };
  }
  function requirements(d) {
    const rules = list(d.rules, 100),
      examples = list(d.examples, 300);
    check(Object.keys(d.terms || {}).length <= 100);
    const termAnswers = Object.entries(d.terms || {}).map(([term, defs]) => [
      term,
      list(defs, 12),
      rules.filter((r) => r.text.includes(term)).map((r) => r.id),
    ]);
    const known = new Set(rules.map((r) => text(r.id)));
    check(known.size === rules.length);
    const missing = rules
      .filter((r) => !examples.some((e) => e.rule === r.id))
      .map((r) => r.id);
    const flagged = [],
      changes = [],
      optional = [],
      questions = new Map();
    const negative = (s) =>
      /(?:^|\s)(?:не|нельзя|запрещено|без)(?:[., ]|$)/i.test(s);
    const limits = (s) =>
      [
        ...s.matchAll(
          /(?:\d+(?:[.,]\d+)?|одна|один|две|два)\s*(?:секунд[а-я]*|минут[а-я]*|мс|рублей|%|МБ|ГБ)/gi,
        ),
      ].map((x) => x[0]);
    for (const r of rules) {
      text(r.text, 4000);
      if (r.short && negative(r.short) !== negative(r.text)) flagged.push(r.id);
      if (r.optional) optional.push(r.id);
      if (r.before && json(limits(r.before)) !== json(limits(r.text)))
        changes.push([r.id, ...limits(r.before), "→", ...limits(r.text)]);
      if (r.question) {
        const q = text(r.question);
        questions.set(q, (questions.get(q) || 0) + 1);
      }
    }
    const flags = list(d.flags || [], 8).map((x) => text(x, 50));
    check(unique(flags).length === flags.length);
    return {
      термины: termAnswers,
      безПримеров: missing,
      сверитьОтрицания: flagged,
      рекомендации: optional,
      изменилисьПределы: changes,
      ограничения: rules
        .map((r) => [r.id, limits(r.text)])
        .filter((row) => row[1].length),
      вопросы: [...questions].sort((a, b) => b[1] - a[1]),
      решения: Array.from({ length: 2 ** flags.length }, (_, i) =>
        Object.fromEntries(flags.map((f, n) => [f, !!(i & (2 ** n))])),
      ),
      показ: examples
        .filter((e) => known.has(e.rule))
        .map((e) => ({
          ввод: e.input,
          итог: e.expected,
          основание: e.rule,
          обязательно: !optional.includes(e.rule),
        })),
      пересмотр: examples.filter(
        (e) =>
          !known.has(e.rule) ||
          rules.some(
            (r) => r.id === e.rule && r.before != null && r.before !== r.text,
          ),
      ),
    };
  }
  function preview(d) {
    text(d.template, 30000);
    const sample = d.values;
    check(sample && typeof sample === "object" && !Array.isArray(sample));
    const limit = d.limit ?? 160;
    check(Number.isSafeInteger(limit) && limit > 0);
    const uses = new Map(),
      missing = [];
    let expanded = 0;
    const apply = (tmpl) =>
      text(tmpl, 30000)
        .split("\n")
        .map((s, i) =>
          s.replace(/\{\{([A-Za-z_]\w*)\}\}/g, (m, k) => {
            if (!uses.has(k)) uses.set(k, new Set());
            uses.get(k).add(i + 1);
            if (
              !Object.hasOwn(sample, k) ||
              sample[k] == null ||
              sample[k] === ""
            ) {
              if (!(d.optional || []).includes(k)) missing.push([k, i + 1]);
              return "";
            }
            const val = sample[k];
            check(
              ["string", "number", "boolean"].includes(typeof val) &&
                String(val).length < 4000,
            );
            expanded += String(val).length;
            check(expanded <= 300000, "Слишком большой результат");
            return d.json
              ? JSON.stringify(String(val)).slice(1, -1)
              : String(val);
          }),
        )
        .join("\n");
    const count = (s) => Math.ceil([...s].length / limit);
    const output = apply(d.template);
    if (d.json) JSON.parse(output);
    const result = {
      текст: output,
      пропуски: missing,
      одобрениеДопустимо: !missing.length,
      строкиСЛишнимиПробелами: output
        .split("\n")
        .flatMap((s, i) =>
          !s.trim() || / {2,}|^\s|\s$/.test(s) ? [i + 1] : [],
        ),
      вхождения: [...uses].map(([k, v]) => [k, [...v]]),
      лишниеПоля: Object.keys(sample).filter((k) => !uses.has(k)),
      частей: count(output),
    };
    if (d.previous) result.былоЧастей = count(apply(d.previous));
    return result;
  }
  function translation(d) {
    check(d.format === "MangoTravel/Text1" && Number.isSafeInteger(d.tour));
    const seen = new Set(),
      rows = list(d.rows, 200).map((r) => {
        const id = text(r.id, 50);
        check(
          !seen.has(id) &&
            /^(title|description|includes|program|cancellation)\.\d+$/.test(id),
        );
        seen.add(id);
        const locked = list(r.locked || [], 100).map((k) => text(k, 40));
        return {
          id,
          source: text(r.source, 8000),
          target: r.target ? text(r.target, 8000) : "",
          locked,
        };
      });
    check(rows.length > 0);
    return { format: "MangoTravel/Review1", tour: d.tour, rows };
  }
  return { machine, notebook, trace, requirements, preview, translation };
})();
if (typeof module !== "undefined") module.exports = AnalysisLab;

function listPlaces(items = []) {
  if (
    !Array.isArray(items) ||
    items.length > 40 ||
    !items.every((r) =>
      [r.original, r.local, r.region].every(
        (s) => typeof s === "string" && s.trim() && s.length <= 100,
      ),
    )
  )
    throw Error("Проверьте местные названия");
  return items;
}
function analysisPanel() {
  const tools = {
    translation: [
      "Перевод Travel",
      "Загрузите выбранные абзацы из карточки тура. Введите перевод вручную. Проверка сумм, кодов и отрицаний пройдёт при возврате в Travel.",
      {
        format: "MangoTravel/Text1",
        tour: 1,
        region: "Алтай",
        place: "Телецкое озеро",
        rows: [
          {
            id: "includes.0",
            source: "Трансфер не включён",
            target: "Transfer is not included",
            locked: [],
          },
        ],
      },
    ],
    machine: [
      "Состояния",
      "Задайте состояния и переходы. Шаги обозначены номерами строк таблицы. Диапазоны min и max включают границы.",
      {
        states: ["Черновик", "На проверке", "Принят"],
        start: "Черновик",
        goal: "Принят",
        final: ["Принят"],
        edges: [
          { from: "Черновик", on: "отправить", to: "На проверке" },
          { from: "На проверке", on: "согласовать", to: "Принят" },
        ],
        events: ["отправить", "согласовать"],
      },
    ],
    notebook: [
      "Блокнот",
      "Выберите ipynb или вставьте JSON. Для сравнения передайте версии в полях before и current. Вывод только текстовый.",
      {
        nbformat: 4,
        nbformat_minor: 5,
        metadata: {},
        cells: [
          {
            cell_type: "markdown",
            id: "note",
            source: "# Площадь\n$S = a^2$",
            metadata: {},
          },
          {
            cell_type: "code",
            id: "size",
            source: "a = 4",
            metadata: { tags: ["parameters"] },
            execution_count: 3,
            outputs: [],
          },
          {
            cell_type: "code",
            id: "area",
            source: "a ** 2",
            metadata: {},
            execution_count: 1,
            outputs: [{ text: "16", output_type: "stream", name: "stdout" }],
          },
        ],
      },
    ],
    trace: [
      "Трасса",
      "Интервалы start и end заданы в s, ms, us или ns. Корневой этап выбирается полем root. В previous можно добавить отрезки другого запуска.",
      {
        unit: "ms",
        root: "a",
        spans: [
          { id: "a", name: "Запрос", start: 0, end: 100 },
          {
            id: "b",
            name: "Справочник",
            parent: "a",
            start: 10,
            end: 60,
            queued: 4,
          },
          { id: "c", name: "Тариф", parent: "a", start: 30, end: 80 },
        ],
      },
    ],
    requirements: [
      "Требования",
      "Проверяются только введённые связи и явные числа. Смена отрицания — сигнал для ручной сверки. Тексты не отправляются модели.",
      {
        rules: [
          {
            id: "R1",
            text: "Не отправлять без согласия",
            short: "Отправлять",
            question: "Как получить согласие?",
          },
          {
            id: "R2",
            text: "Ответ за 30 секунд",
            before: "Ответ за 1 минуту",
            optional: true,
          },
        ],
        examples: [
          {
            rule: "R1",
            input: "Нет согласия",
            expected: "Письмо в черновиках",
          },
        ],
        flags: ["согласие", "подтверждение"],
        terms: { Ответ: ["уведомление", "результат"] },
      },
    ],
    preview: [
      "Шаблон",
      "Используйте вымышленные данные и поля в двойных фигурных скобках. В режиме json маркеры подставляются внутрь строк JSON.",
      {
        template: "Заказ {{order}}\nЗдравствуйте, {{name}} {{surname}}!",
        values: { order: "A123", name: "Анна", surname: "", unused: "пример" },
        optional: ["surname"],
        limit: 60,
        previous: "Заказ {{order}}",
      },
    ],
  };
  dialog(
    "Мастерская анализа",
    '<label>Инструмент<select id="labKind">' +
      Object.entries(tools)
        .map(([k, [n]]) => '<option value="' + k + '">' + n + "</option>")
        .join("") +
      '</select></label><p id="labHint" class="muted"></p><label>Локальный JSON или ipynb<input id="labFile" type="file" accept=".ipynb,.json,.txt"></label><label>Исходные данные<textarea id="labInput" rows="7" spellcheck="false" maxlength="2000000"></textarea></label><div class="row wrap"><button type="button" class="primary" id="labRun">Проверить</button><button type="button" id="labDemo">Пример</button><button type="button" id="labCurrent">Взять открытый файл</button></div><section id="labOut" class="stack" aria-live="polite"></section>',
    "",
    null,
    true,
  );
  const q = (id) => document.getElementById("lab" + id),
    kind = q("Kind"),
    input = q("Input"),
    out = q("Out"),
    file = q("File"),
    drafts = new Map();
  let active = kind.value,
    seq = 0;
  const stringify = (v) => JSON.stringify(v, null, 2);
  function add(tag, txt, parent = out) {
    const e = document.createElement(tag);
    e.textContent = txt;
    parent.append(e);
    return e;
  }
  function button(label, cb, parent = out) {
    const b = add("button", label, parent);
    b.type = "button";
    b.onclick = cb;
    return b;
  }
  function save(label, value, filename) {
    button(label, () => {
      const a = document.createElement("a");
      a.download = filename;
      a.href = URL.createObjectURL(
        new Blob([stringify(value)], { type: "application/json" }),
      );
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 20000);
    });
  }
  function run() {
    seq++;
    out.replaceChildren();
    try {
      if (input.value.length > 2000000) throw Error("Максимум 2 млн символов");
      const d = JSON.parse(input.value),
        r = AnalysisLab[kind.value](d);
      if (active === "translation") {
        add(
          "h3",
          [d.region, d.place].filter((s) => typeof s === "string").join(" · "),
        );
        for (const row of r.rows) {
          add("p", row.id + " · " + row.source);
          if (row.locked.length)
            add("small", "Защищено · " + row.locked.join(", "));
          const target = add("textarea", row.target);
          target.setAttribute("aria-label", "Перевод " + row.id);
          target.maxLength = 8000;
          target.oninput = () => (row.target = target.value);
          const places = listPlaces(d.places);
          for (const place of places)
            if (row.source.includes(place.original)) {
              button(
                [place.region, place.original, "→", place.local].join(" · "),
                () => {
                  target.setRangeText(
                    place.local,
                    target.selectionStart,
                    target.selectionEnd,
                    "end",
                  );
                  target.oninput();
                  target.focus();
                },
              );
            }
          const glossary = [
            ["юрта", "yurt (traditional dwelling)"],
            ["перевал", "mountain pass"],
            ["термы", "thermal baths"],
            ["кремль", "kremlin (fortified centre)"],
          ];
          for (const [key, t] of glossary)
            if (row.source.toLowerCase().includes(key)) {
              button("Вставить у курсора · " + t, () => {
                target.setRangeText(
                  t,
                  target.selectionStart,
                  target.selectionEnd,
                  "end",
                );
                target.oninput();
                target.focus();
              });
            }
        }
        save("Вернуть черновик в Travel", r, "travel-review.json");
        return;
      }
      if (active === "machine") {
        const head = add("h3", ""),
          nav = add("div", "");
        nav.className = "row wrap";
        let pos = 0;
        const prev = button("Назад", () => step(-1), nav),
          next = button("Вперёд", () => step(1), nav);
        function step(i) {
          pos += i;
          head.textContent =
            "Шаг " +
            pos +
            " · " +
            r.шаги[pos] +
            (d.events?.[pos] != null
              ? " · ожидается " + JSON.stringify(d.events[pos])
              : "");
          prev.disabled = !pos;
          next.disabled = pos === r.шаги.length - 1;
        }
        step(0);
        const line = add("p", "Выберите переход для пояснения");
        const graph = add("div", "");
        graph.setAttribute("role", "group");
        graph.setAttribute("aria-label", "Переходы автомата");
        for (const [i, from, event, to] of r.переходы) {
          const b = button(i + ". " + from + " → " + to + " · " + event, () => {
            line.textContent = stringify(d.edges[i - 1]);
          });
          graph.append(b);
          b.style.width = "100%";
          b.onfocus = b.onclick;
          const svg = document.createElementNS(
            "http://www.w3.org/2000/svg",
            "svg",
          );
          svg.setAttribute("viewBox", "0 0 340 52");
          svg.setAttribute("width", "100%");
          svg.setAttribute("aria-hidden", "true");
          const draw = (tag, attrs, s = "") => {
            const node = document.createElementNS(svg.namespaceURI, tag);
            for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
            node.textContent = s;
            svg.append(node);
          };
          draw("path", {
            d: "M96,27 Q170,-10 244,27 M235,17 L244,27 L230,28",
            fill: "none",
            stroke: "currentColor",
            "stroke-width": 2,
          });
          for (const [x, label] of [
            [47, from],
            [170, event],
            [293, to],
          ]) {
            if (x !== 170)
              draw("rect", {
                x: x - 45,
                y: 12,
                width: 90,
                height: 32,
                rx: 8,
                stroke: "currentColor",
                fill: "none",
              });
            draw(
              "text",
              {
                x,
                y: x === 170 ? 40 : 32,
                fill: "currentColor",
                "font-size": 11,
                "text-anchor": "middle",
              },
              label.length > 11 ? label.slice(0, 10) + "…" : label,
            );
          }
          b.append(svg);
        }
        save("Скачать траектории", r, "paths.json");
      }
      if (active === "trace") {
        const total = Math.max(
          1,
          ...r.этапы.map((s) => s.отНачала + s.длительность),
        );
        add("h3", "Время по этапам, мс");
        for (const s of r.этапы) {
          const label = add(
            "label",
            s.имя + " · " + s.отНачала + "–" + (s.отНачала + s.длительность),
          );
          const svg = document.createElementNS(
              "http://www.w3.org/2000/svg",
              "svg",
            ),
            bar = document.createElementNS(svg.namespaceURI, "rect");
          svg.setAttribute("viewBox", "0 0 600 14");
          svg.setAttribute("width", "100%");
          svg.setAttribute("aria-hidden", "true");
          bar.setAttribute("x", (600 * s.отНачала) / total);
          bar.setAttribute(
            "width",
            Math.max(1, (600 * s.длительность) / total),
          );
          bar.setAttribute("height", 14);
          bar.setAttribute("rx", 6);
          bar.setAttribute("fill", "#3da891");
          svg.append(bar);
          label.append(svg);
        }
        add(
          "small",
          "Цепочка последних зависимостей учитывает самый поздний вложенный вызов. Время ожидания других событий по одной трассе неизвестно.",
        );
        save("Скачать обезличенную хронику", r.хроника, "timeline.json");
      }
      if (active === "notebook") {
        if (r.копия) save("Скачать копию без выводов", r.копия, "clean.ipynb");
        else add("strong", "Повторяются ID ячеек. Экспорт остановлен.");
        const picker = add("select", "");
        picker.setAttribute("aria-label", "Перейти к ячейке");
        const cell = add("pre", "");
        for (const c of r.ячейки)
          picker.add(new Option(c.номер + " · " + c.заголовок));
        picker.onchange = () => {
          const c = r.ячейки[picker.selectedIndex];
          cell.textContent = c ? c.текст + "\n\n" + c.вывод : "Нет ячеек";
        };
        picker.onchange();
        delete r.ячейки;
        delete r.копия;
      }
      if (active === "requirements")
        save("Скачать таблицу решений", r, "requirements.json");
      if (active === "preview") {
        if (r.вхождения.length) {
          const picker = add("select", "");
          picker.setAttribute("aria-label", "Подсветить параметр");
          for (const [name, lines] of r.вхождения)
            picker.add(
              new Option(name + " · строки " + lines.join(", "), name),
            );
          const template = add("pre", "");
          template.className = "lab-template";
          picker.onchange = () => {
            const marker = "{{" + picker.value + "}}";
            template.replaceChildren();
            d.template.split(marker).forEach((chunk, i) => {
              if (i) add("mark", marker, template);
              template.append(document.createTextNode(chunk));
            });
          };
          picker.onchange();
        }
        for (const variant of ["Светлая тема", "Тёмная тема"]) {
          add("h4", variant);
          const rendered = add("pre", "");
          rendered.className =
            variant === "Светлая тема" ? "lab-paper" : "lab-dark";
          const gaps = r.текст.split(/( {2,}|^ +| +$)/gm);
          // Bound DOM size for highly repetitive templates. Line indices remain available.
          if (gaps.length > 4001) rendered.textContent = r.текст;
          else
            gaps.forEach((chunk, i) => {
              if (i % 2)
                add("mark", chunk, rendered).title = "Проверьте пробелы";
              else rendered.append(document.createTextNode(chunk));
            });
        }
        if (r.одобрениеДопустимо)
          save(
            "Сохранить проверенный текст",
            { text: r.текст },
            "preview.json",
          );
        save("Сохранить набор примеров", d, "example.json");
      }
      const details = add("details", "");
      details.open = true;
      add("summary", "Подробности проверки", details);
      add("pre", stringify(r), details);
    } catch (e) {
      out.textContent =
        e instanceof SyntaxError
          ? "Проверьте синтаксис JSON."
          : e instanceof TypeError
            ? "Проверьте поля по примеру."
            : e.message;
    }
  }
  function show(reset) {
    if (!reset) drafts.set(active, input.value);
    active = kind.value;
    q("Hint").textContent = tools[active][1];
    input.value =
      (!reset ? drafts.get(active) : null) ?? stringify(tools[active][2]);
    file.value = "";
    run();
  }
  kind.onchange = () => show(false);
  q("Demo").onclick = () => show(true);
  q("Run").onclick = run;
  input.oninput = () => {
    seq++;
    out.replaceChildren();
  };
  q("Current").onclick = () => {
    input.value = document.querySelector("#code")?.value ?? "";
    run();
  };
  file.onchange = async () => {
    const f = file.files[0],
      id = ++seq;
    if (!f) return;
    if (f.size > 2000000) {
      out.textContent = "Файл больше 2 МБ";
      return;
    }
    try {
      const raw = await f.text();
      if (id === seq && input.isConnected) {
        input.value = raw;
        run();
      }
    } catch {
      if (id === seq) out.textContent = "Не удалось прочитать файл";
    }
  };
  show(true);
}
