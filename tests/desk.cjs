const vm = require("node:vm"),
  assert = require("node:assert/strict"),
  fs = require("node:fs");
const { adviceParts, orderedRows, paired } = vm.runInNewContext(
  fs.readFileSync(__dirname + "/../public/desk.js", "utf8") +
    "\n;({adviceParts,orderedRows,paired})",
);
const result = adviceParts(
  "use a.py\n\x60\x60\x60console\n$ echo test\ntest\n$ exit\n\x60\x60\x60\nTODO",
);
assert.equal(result.commands.join(","), "echo test,exit");
assert.equal(result.refs[0], "a.py");
assert.equal(result.checks[0][1], "TODO");
assert.equal(orderedRows("a\nb\nc", 0, 2, 2), "b\nc\na");
assert.equal(paired("a(')')", 5), 1);
console.log("PASS desk");
const colored = vm.runInNewContext(
  fs.readFileSync(__dirname + "/../public/desk.js", "utf8") + "\ncolored",
  { esc: (x) => x.replaceAll("<", "&lt;") },
);
const out = colored("\x1b[31merror\x1b[0m\n\x1b[2J<img>", "all");
assert(
  out.includes("ansi31") &&
    out.includes("\\u001b[2J") &&
    !out.includes("<img>"),
);
const { verifiedRange } = require("../ide/extension");
const config = {
  format: "mango-selection-v1",
  start: 1,
  end: 3,
  digest: require("crypto").createHash("sha256").update("a🍋").digest("hex"),
};
assert.deepEqual(verifiedRange("a🍋", config), [1, 3]);
assert.throws(() => verifiedRange("b🍋", config));
const related = vm.runInNewContext(
  fs.readFileSync(__dirname + "/../public/desk.js", "utf8") + "\nrelatedFiles",
);
assert.deepEqual(
  [
    ...related(["lib/p.js"], {
      "lib/p.js": "import {foo} from '../index'",
      "index.js": "require('./lib/p')",
    }),
  ],
  ["lib/p.js", "index.js"],
);
assert.deepEqual(
  [
    ...related(["a.py"], {
      "a.py": "from lib.b import x",
      "lib/b.py": "from . import y",
    }),
  ],
  ["a.py", "lib/b.py"],
);

const context = {
  esc: (x) => x.replaceAll("<", "&lt;"),
  project: { files: { "demo.py": "print(1)" } },
  me: {},
  byteSize: (s) => Buffer.byteLength(s),
};
const view = vm.runInNewContext(
  fs.readFileSync(__dirname + "/../public/desk.js", "utf8") +
    "\n;({telemetry,shellSnapshot})",
  context,
);
assert.match(view.shellSnapshot(["demo.py"]), /Нет проверенного/);
context.me.runtimeTools = { python: "3.12.12", image: "pinned" };
assert.match(view.shellSnapshot(["demo.py"]), /Python 3.12.12 · pinned/);
const graph = view.telemetry({
  telemetry: {
    tz: "UTC0", diskFree: 5242880, changed: { "<x>": "создан" },
    series: [[0, 1048576, 500], [150, 2097152, 50500]],
  },
});
assert.match(graph, /max="192" value="2"/);
assert.match(graph, /max="50" value="50"/);
assert.match(graph, /создан · &lt;x>/);
assert(!graph.includes("<x>"));
console.log("PASS manifest, file changes and memory / CPU plots");
