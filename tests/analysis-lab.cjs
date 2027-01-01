const {
  machine,
  trace,
  preview,
  requirements,
  notebook,
} = require("../public/analysis-lab.js");
const { test } = require("node:test"),
  assert = require("node:assert/strict");
test("bounds, unreachable states, no exit and step history", () => {
  const data = {
    states: ["a", "b", "c", "x", "y"],
    start: "a",
    goal: "b",
    final: ["b"],
    edges: [
      { from: "a", to: "b", on: "x", max: 10 },
      { from: "a", to: "c", on: "x", min: 10 },
      { from: "c", to: "c", on: "stay" },
      { from: "x", to: "y", on: "unreachable" },
    ],
    previous: [{ from: "a", to: "c", on: "x", max: 10 }],
    events: [{ on: "x", value: 10 }, "skip"],
  };
  const result = machine(data);
  assert.deepEqual(result.конфликты, [[1, 2, 10]]);
  assert.deepEqual(result.недостижимы, ["x", "y"]);
  assert.deepEqual(result.безВыхода, ["c"]);
  assert.deepEqual(result.кратчайшийПуть, [1]);
  assert.deepEqual(result.изменены, [["a", "x", "c", "b"]]);
  assert.equal(result.остановка.осталось, 2);
  assert.deepEqual(result.внеПокрытия, [4]);
  assert.deepEqual(result.траектории, [[1], [2], [2, 3]]);
  assert.deepEqual(machine({ ...data, events: ["x", "unknown", "x"] }).шаги, [
    "a",
    "b",
  ]);
  assert.throws(() => machine({ ...data, start: "missing" }));
});
test("notebook imports with reordered cells, no code execution or saved output", () => {
  const a = {
      cell_type: "code",
      source: ["n = 5"],
      id: "a",
      metadata: { tags: ["parameters"] },
      execution_count: 4,
      outputs: [{ data: { "text/html": "<img src=x>" } }],
    },
    b = {
      cell_type: "code",
      source: "throw Error(n)",
      id: "b",
      execution_count: 2,
    };
  const current = {
    nbformat: 4,
    cells: [a, b],
    metadata: { widgets: { secret: true } },
  };
  const r = notebook({ current, before: { cells: [b, a] } });
  assert.deepEqual(r.копия.cells[0].source, a.source);
  assert.deepEqual(r.копия.metadata, {});
  assert.equal(r.ячейки[0].вывод, "");
  assert.equal(r.копия.cells[0].execution_count, null);
  assert.deepEqual(r.параметры, [["n", [2]]]);
  assert.equal(r.байтыВыводов[0][0], 1);
  assert.deepEqual(r.планМодулей[0].связи, [["n", 1, 2]]);
  assert.deepEqual(r.нарушенПорядок, [[2, 2, 4]]);
  assert.equal(r.перемещения.length, 2);
  assert.deepEqual(r.правки, []);
  assert.equal(notebook({ ...current, cells: [a, a] }).копия, null);
});
test("trace union, unit conversion and missing parents", () => {
  const spans = [
    { id: "a", name: "root", start: 0, end: 100 },
    { id: "b", parent: "a", name: "read", start: 10, end: 60 },
    {
      id: "c",
      parent: "a",
      name: "read",
      unit: "ns",
      start: 30e6,
      end: 80e6,
      queued: 18e6,
    },
    { id: "d", parent: "e", name: "background", start: -50, end: 1000 },
  ];
  const r = trace({
    spans,
    root: "a",
    unit: "ms",
    previous: [{ ...spans[0], end: 90 }],
  });
  const m = r.этапы.find((x) => x.имя === "root");
  assert.equal(m.своёВремя, 30);
  assert.equal(m.разница, 10);
  assert.equal(r.этапы.at(-1).очередь, 12);
  assert.deepEqual(r.безРодителя, [4]);
  assert.deepEqual(r.последниеЗависимости, [1, 3]);
  assert.equal(r.повторныеВызовы.length, 1);
  assert.ok(!JSON.stringify(r.хроника).includes("read"));
  assert.throws(() => trace({ spans }));
  assert.throws(() =>
    trace({ unit: "ms", spans: [{ ...spans[0], parent: "b" }, spans[1]] }),
  );
});
test("rules and explicit revisions", () => {
  const r = requirements({
    rules: [
      {
        id: "1",
        text: "Не отправлять",
        short: "Отправлять",
        optional: true,
        question: "Куда?",
      },
      {
        id: "2",
        text: "Ответить за 30 секунд",
        before: "Ответить за 1 минуту",
        question: "Куда?",
      },
    ],
    examples: [{ rule: "1", input: "x", expected: "y" }, { rule: "0" }],
    flags: ["alpha", "beta"],
  });
  assert.deepEqual(r.безПримеров, ["2"]);
  assert.equal(r.решения.length, 4);
  assert.deepEqual(r.сверитьОтрицания, ["1"]);
  assert.equal(r.вопросы[0][1], 2);
  assert.equal(r.изменилисьПределы.length, 1);
  assert.equal(r.пересмотр.length, 1);
  assert.equal(r.показ[0].обязательно, false);
});
test("literal values, length, duplicate markers, JSON", () => {
  const template = "{{a}}\n{{a}}",
    values = { a: "{{b}}", b: "abc" };
  const r = preview({ template, values, limit: 10, previous: "123456789" });
  assert.equal(r.текст, "{{b}}\n{{b}}");
  assert.deepEqual(r.лишниеПоля, ["b"]);
  assert.equal(r.былоЧастей, 1);
  assert.equal(r.частей, 2);
  assert.deepEqual(r.вхождения, [["a", [1, 2]]]);
  assert.equal(
    preview({ template: "{{missing}}", values }).одобрениеДопустимо,
    false,
  );
  assert.equal(
    JSON.parse(
      preview({ template: '"{{v}}"', values: { v: 'a"\nz' }, json: true })
        .текст,
    ),
    'a"\nz',
  );
});

test("Критический путь выбирает только зависимости результата", () => {
  const spans = [
    { id: "z", name: "background", start: 0, end: 900 },
    { id: "a", name: "short", start: 0, end: 30 },
    { id: "b", name: "slow", start: 0, end: 80 },
    { id: "reply", name: "final", start: 90, end: 110, after: ["a", "b"] },
  ];
  assert.deepEqual(
    trace({ spans, unit: "ms", response: "reply" }).критическийПуть,
    { ms: 100, path: [3, 4] },
  );
  assert.throws(() =>
    trace({
      spans: [
        ...spans,
        { id: "bad", name: "early", start: 3, end: 30, after: ["b"] },
      ],
      unit: "ms",
      response: "bad",
    }),
  );
});
