const vm = require("node:vm");
const fs = require("node:fs");
const { execFileSync } = require("node:child_process");
const assert = require("node:assert/strict");
const S = vm.runInNewContext(
  fs.readFileSync(__dirname + "/../public/studio.js", "utf8") +
    "\nStudioImport",
);
const a = {
  course: {
    points: [
      [1, 2, 3],
      [2, 3, 4],
    ],
  },
  splits: [1, 3],
};
assert.equal(S.race(a, { ...a, splits: [2, 5] })[1].delta, 1);
assert.equal(S.race(a, { ...a, splits: [2] }).length, 1);
assert.throws(() => S.race(a, { ...a, splits: [5, 2] }));
assert.throws(() =>
  S.race(a, {
    ...a,
    course: {
      points: [
        [1, 2, 3],
        [2, 4, 3],
      ],
    },
  }),
);
assert.match(
  S.lab("ms,A\n10,1\n20,2", 2, 2, "answer", "maybe"),
  /20,2\nНаблюдение ученика\nanswer\nГипотеза/,
);
assert.throws(() => S.lab("ms,A\n10,1\n10,2", 1, 2, "answer", ""));
assert.throws(() => S.circuit({ format: "mango-flow-review-1" }));
const stub = {
  format: "mango-flow-review-1",
  revision: "a",
  profiles: [{ board: "x", label: "Test", allowed: {} }],
  board: "x",
  nodes: [{ id: 1, type: "dht", unit: "mA", pins: [1] }],
  edges: [],
  lines: { 7: 1 },
};
assert.match(S.report(stub), /ожидается °C/);
assert.match(S.report(stub), /недоступен GPIO/);
assert.throws(() => S.locate(stub, "b", "file.ino:7:5:"));
assert.equal(S.locate(stub, "a", "file.ino:7:5:"), 1);
if (process.argv[2]) {
  const dir = require("node:path").resolve(process.argv[2]);
  const r = JSON.parse(
    execFileSync(process.execPath, ["tests/workspace.cjs", "json"], {
      cwd: dir,
    }),
  );
  const g = require(dir + "/flow/graph"),
    e = require(dir + "/studio/engineering");
  assert.match(S.report(r), /Явных конфликтов не обнаружено/);
  assert.match(S.report(r, "s3"), /недоступен GPIO/);
  assert.match(S.report(r), /led × 1/);
  const line = Object.keys(r.lines)[0];
  assert.equal(
    S.locate(r, r.revision, "MangoFlow.ino:" + line + ":1: error"),
    r.lines[line],
  );
  for(const mode of ["boundary","fault","noise"]){
    const sample=S.scenario(r,3,mode);
    assert.deepEqual(e.simulate(g.make(),sample.csv).samples.map(x=>x.values[3]),[...sample.expected])
  }
  const test = S.scenario(r, 3);
  assert.deepEqual(
    e.simulate(g.make(), test.csv).samples.map((row) => row.values[test.out]),
    [...test.expected],
  );
  r.nodes.splice(1, 1);
  r.edges = [[1, 3, 0]];
  const t = S.scenario(r, 3);
  assert.deepEqual(
    e
      .simulate(g.make("dev", ["button", "led"]), t.csv)
      .samples.map((row) => row.values[2]),
    [...t.expected],
  );
  console.log("PASS Studio export -> workspace -> Flow simulation");
}
console.log("PASS FPV, lab and board checks");
const bill=S.materials("R A1 B1 1000 0.25\nR A2 B2 1000 0.25\nC A3 B3");
assert.match(bill,/1000 Ω · 0.25 Вт \| 2/);
assert.match(bill,/нет номинала/);
assert.match(S.instruments("Используй амперметр и осциллограф"),/мультиметр · A[\s\S]*нет на макетке/);
