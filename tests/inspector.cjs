const { readFileSync } = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const tools = vm.runInNewContext(
  readFileSync(__dirname + "/../public/inspector.js", "utf8") + "\nInspector",
);
const doc = (changed) => {
  const type = changed ? "integer" : "string";
  const schema = {
    type: "object",
    required: changed ? ["delay"] : [],
    properties: { delay: { type, "x-unit": changed ? "ms" : "s" } },
  };
  const content = {
    "application/json": {
      schema,
      examples: {
        wrong: { value: { delay: "2" } },
        right: { value: { delay: 2 } },
      },
    },
  };
  const paths = {
    "/users/{id}": {
      get: {
        responses: { 400: { content } },
        deprecated: true,
        "x-sunset": "2028",
      },
    },
  };
  if (!changed) paths["/gone"] = { post: { responses: { 204: {} } } };
  return JSON.stringify({ openapi: "3.1.0", paths });
};
const result = tools.compareApi(doc(false), doc(true));
assert.equal(result.examples.length, 2);
for (const text of [
  "Исчез маршрут",
  "Изменился тип",
  "единицы",
  "Стало обязательным",
  "Не объявлен",
  "2028",
  "wrong.delay",
  "400",
])
  assert.ok(result.rows.join("\n").includes(text), text);
assert.ok(!result.rows.join("\n").includes("right.delay"));
assert.throws(() =>
  tools.compareApi(
    '{"openapi":"3.1.0","paths":{"/x":{"$ref":"https://example.org"}}}',
  ),
);
assert.match(tools.pagination('[{"next":0},{"next":0}]')[0], /Повтор/);
assert.match(tools.pagination('[{"next":null}]')[0], /Конец/);
const t = tools
  .translations(
    '{"a":"Open","b":"Open","c":{"d":"{name}"}}',
    '{"c":{"d":"{nick}"},"e":"x"}',
    5,
    (s) => s.length,
  )
  .join();
for (const part of [
  "Переопределено",
  "наследуется",
  "Лишний",
  "Подстановки",
  "контекст",
  "Шире",
  "/c/d",
])
  assert.ok(t.includes(part));
assert.match(
  tools
    .localeSamples(
      '{"one":"день","few":"дня","many":"дней","date":"2027-01-12","locales":["ru-RU","en-US"]}',
    )
    .join(),
  /0 дней,1 день,2 дня,5 дней,11 дней/,
);
assert.match(
  tools
    .vtt("WEBVTT\n\n00:01.000 --> 00:02.000\na\n\n00:01.200 --> 00:04.000\nb")
    .join(),
  /800 мс/,
);
assert.throws(() => tools.vtt("WEBVTT\n\n00:01.000 --> 00:00.200"));
assert.match(tools.jsonl("1\n2\n{}\nmalformed", 3).join(), /строке 4,3 · {}/);
console.log("PASS OpenAPI, pagination, localization, VTT, JSONL");
const reader = vm.runInNewContext(
  readFileSync(__dirname + "/../public/reading.js", "utf8") +
    "\n({streamLines,exitHelp,findEnclosing})",
  { document: { addEventListener() {} } },
);
assert.equal(
  reader.streamLines("\x1b[31mError A\x1b[0m\nWarning B\nInfo C", "errors"),
  "Error A",
);
assert.equal(reader.streamLines("Error A\nWarning B", "warnings"), "Warning B");
assert.match(reader.exitHelp(137), /Принудительное/);
assert.match(reader.exitHelp(44), /зависит/);
const text = "f(name, 2)";
assert.deepEqual([...reader.findEnclosing(text, 3, 3)], [2, 6]);
assert.deepEqual([...reader.findEnclosing(text, 2, 6)], [2, 9]);
assert.deepEqual([...reader.findEnclosing(text, 2, 9)], [0, 10]);
const climate = vm.runInNewContext(
  readFileSync(__dirname + "/../public/inspector.js", "utf8") +
    "\nsyntheticClimate",
);
assert.throws(() => climate(1440, 100, 22, 3, 0));
const climateRows = climate(60, 15, 21, 3, 2).trim().split("\n");
assert.equal(climateRows[0], "s,C,wind_m_s");
assert.equal(climateRows[1], "0,21.00,3.60");
assert.equal(climateRows.length, 61);
assert.match(climateRows[3], /^30,,/);
