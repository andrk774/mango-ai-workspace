"use strict";
const vm = require("node:vm");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const program = fs.readFileSync(
  path.resolve(__dirname, "../public/tutor.js"),
  "utf8",
);
const context = vm.createContext(
  {},
  { codeGeneration: { strings: false, wasm: false } },
);
const K = vm.runInContext(program + "\nTutorKit", context);
const t = K.lesson();
const original = K.sample.source;
const fixed = original.replace(">= 0", "> 0");
assert.equal(t.count, 1);
assert.equal(K.check(t, original).pass, false);
assert.equal(K.check(t, fixed).pass, true);
assert.equal(K.check(t, t.answers[1]).pass, true);
assert.equal(K.check(t, fixed + "\n").format, false);
assert.deepEqual([...K.check(t, " " + fixed).outside], [1]);
assert.equal(K.check(t, original.replace(">= 0", "< 0")).pass, false);
assert.equal(
  K.check(t, original.replace(">= 0", "globalThis.executed=true")).pass,
  false,
);
assert.equal(context.executed, undefined);
const custom = {
  title: "Найдите нули",
  source: "let result = []\nfor (let x of xs)\n  if (x) result.push(x)",
  allowed: "1, 2-3",
  answers: "let result = []\nfor (let x of xs)\n  if (x === 0) result.push(x)",
  steps: "1 | Список | Новый массив\n2 | Обход | До конца массива",
  hints: "Сравните с нулём\nИспользуйте строгую проверку",
};
assert.equal(K.check(K.lesson(custom), custom.answers).pass, true);
for (const allowed of ["1-999", "0", "-3", "3-1", "1,", "3x", "1-2"])
  assert.throws(() => K.lesson({ ...custom, allowed }));
assert.throws(() => K.lesson({ ...custom, answers: custom.source }));
assert.throws(() =>
  K.lesson({ ...custom, steps: "1 | Шаг | Текст\n1 | Дубль | Текст" }),
);
assert.throws(() =>
  K.lesson({
    ...custom,
    answers:
      custom.answers + "\n---\n" + custom.answers.replace("let", "const"),
  }),
);
const marked = K.grade(t, [2, 5, 4, 3, 6]);
assert.deepEqual(marked.map ? Array.from(marked, (a) => a.correct) : [], [
  true,
  false,
  true,
  false,
  true,
]);
assert.match(marked[1].note, /последнего/);
const order = [1, 2, 3, 4, 5, 6];
assert.ok(K.ordered(t, order));
assert.equal(
  K.ordered(
    t,
    K.shuffled(order, () => 0.9999),
  ),
  false,
);
assert.equal(K.ordered(t, [1, 2, 3, 4, 4, 6]), false);
assert.equal(K.ordered(t, order.slice(1)), false);
for (const [kind, expected] of [
  ["sum", [[], [1], [1, 1], [1, 1, -1], [1, 1, -1, 0]]],
  ["positive", [[], [1], [1], [1], [1, 1]]],
  ["unique", [[], [1], [1, 0], [1, 0, -2], [1, 0, -2]]],
]) {
  const frames = K.trace(kind, "1, 0, -2, 1");
  assert.deepEqual(
    Array.from(frames, (o) => [...o.values]),
    expected,
  );
}
for (const bad of [
  "",
  "1,,2",
  "2.5",
  "1e4",
  "99999999",
  "alert(1)",
  Array(41).fill(1).join(","),
])
  assert.throws(() => K.trace("sum", bad));
assert.throws(() => K.trace("custom", "1"));
assert.equal(K.feedback(t, fixed).hints.length, 0);
const first = K.feedback(t, original);
assert.equal(first.hints.length, 1);
assert.equal(K.feedback(t, original, first.attempts).hints.length, 2);
assert.equal(K.feedback(t, original, 99).hints.length, 2);
assert.throws(() => K.submit(t, fixed, "", "empty"));
assert.throws(() => K.submit(t, fixed, "done", "   "));
assert.throws(() => K.submit(t, original, "done", "empty"));
const personal = K.submit(t, fixed, "private stop", "private edge");
assert.equal(personal.group, null);
assert.equal(personal.entry.edge, "private edge");
assert.throws(() => K.shareCopy(t, personal.group));
const entry = K.submit(t, fixed, "private stop", "private edge", true);
const copy = K.shareCopy(t, entry.group);
assert(!JSON.stringify(copy).includes("private"));
assert.equal(K.readCopy(t, copy).variant, 0);
assert.throws(() => K.readCopy(t, { ...copy, share: false }));
assert.throws(() => K.readCopy(t, { ...copy, author: "private" }));
assert.throws(() => K.readCopy(t, { ...copy, answer: original }));
assert.throws(() => K.readCopy(K.lesson(custom), copy));
assert.throws(() => K.card(t, fixed, "2028-02-29"));
assert.throws(() => K.card(t, original, "2027-02-29"));
const card = K.card(t, original, "2028-02-29");
assert.equal(card.solution, fixed);
assert.equal(card.example, original);
assert.equal(card.review, "2028-02-29");
console.log(
  "PASS local tasks, line ranges, comments, ordering, traces, feedback, portfolio, review, group consent",
);
if (process.argv.includes("--browser")) {
  require("node:child_process").execFileSync(
    "python",
    [
      "-c",
      String.raw`
import json, shutil
from playwright.sync_api import sync_playwright
with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path=shutil.which("chromium"))
 p=b.new_page(viewport={"width":390,"height":780})
 errors=[]
 p.on("pageerror",lambda e:errors.append(str(e)))
 p.on("request",lambda r:errors.append(r.url))
 p.set_default_timeout(3000)
 p.set_content('<dialog id="modal"></dialog>')
 p.add_style_tag(path="public/style.css")
 p.add_script_tag(content="""
 const $=s=>document.querySelector(s),modal=$("#modal");
 function dialog(title,html){modal.innerHTML='<form id="dialogForm" class="inner stack">'+html+'<div role="alert"></div></form>';modal.showModal();}
 """)
 p.add_script_tag(path="public/tutor.js")
 p.evaluate("tutorPanel()")
 def expand(item):
    p.locator("details:has(#t"+item+") > summary").click()
 expand("Create")
 p.click("#tBundleGet")
 assert "answers" in p.input_value("#tBundle")
 p.click("#tBundleSet")
 p.click("#tCreate")
 expand("Create")
 p.click("#tCheck")
 assert "ноль" in p.inner_text("#tHint")
 original=p.input_value("#tDraft")
 p.fill("#tDraft","<script>window.foo=1</script>"+original)
 assert "пределами" in p.inner_text("#tDiff")
 p.fill("#tDraft",original.replace(">= 0","> 0"))
 p.fill("#tStop","private stop")
 p.fill("#tEdge","private edge")
 p.check("#tShare")
 p.click("#tSend")
 assert "Принято" in p.inner_text("#tStatus")
 expand("Card")
 p.click("#tCard")
 assert "Эталон" in p.inner_text("#tCards")
 expand("Card")
 expand("Group")
 copy=p.input_value("#tCopy")
 assert "private" not in copy
 p.fill("#tImport",copy)
 p.click("#tCompare")
 assert "работ 2" in p.inner_text("#tGroup")
 p.click("#tAnother")
 assert not p.is_checked("#tShare")
 assert not p.input_value("#tCopy")
 expand("Group")
 expand("Read")
 for i in range(5):p.select_option("#tLine"+str(i),str(i+2))
 p.click("#tReadCheck")
 assert p.inner_text("#tNotes").count("Верно")==5
 expand("Read")
 expand("Arrange")
 p.locator("#tArrange button:enabled").first.click()
 assert p.locator("#tArrange pre").count()==6
 expand("Arrange")
 expand("Begin")
 p.click("#tNext")
 assert "[3]" in p.inner_text("#tFrame")
 p.click("#tBack")
 assert "[]" in p.inner_text("#tFrame")
 expand("Begin")
 expand("Collection")
 with p.expect_download() as event:
    p.click("#tSave")
 assert json.loads(event.value.path().read_text())[0]["stop"]=="private stop"
 p.evaluate("modal.close()")
 p.wait_for_selector("#tDraft",state="detached")
 assert not errors,errors
 b.close()
 print("PASS classroom dialog, consent, feedback, step controls and portfolio download")
`,
    ],
    { cwd: path.join(__dirname, ".."), stdio: "inherit" },
  );
}
