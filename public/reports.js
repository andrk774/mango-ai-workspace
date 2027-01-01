"use strict";
// JUnit never leaves the browser. Reject DTDs, malformed and oversized documents.
function readJUnit(xml) {
  const invalid = () => {
    throw Error("Проверьте формат JUnit XML и имена тестов.");
  };
  if (xml.length > 2097152 || /<!DOCTYPE|<!ENTITY/i.test(xml)) invalid();
  const doc = new DOMParser().parseFromString(xml, "application/xml");
  if (
    doc.querySelector("parsererror") ||
    !["testsuites", "testsuite"].includes(doc.documentElement.localName)
  )
    invalid();
  const cases = new Map(),
    counts = new Map();
  const nodes = doc.getElementsByTagNameNS("*", "testcase");
  if (nodes.length > 10000)
    throw Error("В одном файле допустимо до 10 000 тестов.");
  for (const node of nodes) {
    const owner =
      node.getAttribute("classname") ||
      node.parentElement.getAttribute("name") ||
      "";
    const name = node.getAttribute("name")?.trim();
    if (!name || name.length + owner.length > 1000) invalid();
    const key = JSON.stringify([owner, name]);
    const pos = (counts.get(key) || 0) + 1;
    counts.set(key, pos);
    const label =
      (owner ? owner + " · " : "") + name + (pos > 1 ? " #" + pos : "");
    const failure = Array.from(node.children).find((c) =>
      ["failure", "error"].includes(c.localName),
    );
    const skip = Array.from(node.children).find(
      (c) => c.localName === "skipped",
    );
    const reason = failure
      ? [
          failure.getAttribute("type"),
          failure.getAttribute("message") ||
            failure.textContent.split("\n", 1)[0],
        ]
          .filter(Boolean)
          .join(" · ")
          .slice(0, 240) || "Сбой без описания"
      : "";
    const deadline = skip?.getAttribute("review-by");
    const time = node.getAttribute("time");
    const seconds =
      time && /^\d+(?:\.\d+)?$/.test(time) && Number(time) <= 1e9
        ? Number(time)
        : null;
    cases.set(key + ":" + pos, {
      group: key,
      label,
      setup: failure?.localName === "error",
      attempts: Array.from(node.children).filter((c) =>
        ["flakyError", "flakyFailure", "rerunFailure", "rerunError"].includes(
          c.localName,
        ),
      ).length,
      reason,
      skipped: !!skip && !failure,
      seconds,
      deadline,
    });
  }
  for (const test of cases.values())
    test.ambiguous = counts.get(test.group) > 1;
  const root = doc.documentElement;
  cases.worker = root.getAttribute("worker");
  cases.environment = root.getAttribute("environment");
  cases.build = root.getAttribute("build");
  cases.revision = root.getAttribute("revision");
  cases.setup = Array.from(doc.getElementsByTagNameNS("*", "error"))
    .filter((n) => n.parentElement.localName === "testsuite")
    .map((n) => ({ label: n.parentElement.getAttribute("name") || "Набор" }));
  cases.warnings = [];
  const summary = { tests: cases.size, failures: 0, errors: 0, skipped: 0 };
  for (const test of cases.values()) {
    if (test.setup) summary.errors++;
    else if (test.reason) summary.failures++;
    if (test.skipped) summary.skipped++;
  }
  for (const [key, total] of Object.entries(summary)) {
    if (root.hasAttribute(key) && String(total) !== root.getAttribute(key))
      cases.warnings.push(
        key + " · заявлено " + root.getAttribute(key) + ", найдено " + total,
      );
  }
  return cases;
}
function compareJUnit(previous, current, approved = false) {
  const before = readJUnit(previous),
    after = readJUnit(current);
  if (
    before.revision &&
    after.revision &&
    before.revision !== after.revision &&
    !approved
  )
    throw Error("Ревизии отличаются, подтвердите сравнение.");
  const rows = [...after.values()];
  const ambiguous = new Set(
    [...before.values(), ...rows]
      .filter((r) => r.ambiguous)
      .map((r) => r.group),
  );
  const groups = new Map();
  const today = new Date().toISOString().slice(0, 10);
  for (const r of rows)
    if (r.reason) {
      if (!groups.has(r.reason)) groups.set(r.reason, []);
      groups.get(r.reason).push(r);
    }
  const timed = rows
    .filter((x) => x.seconds != null)
    .sort((a, b) => b.seconds - a.seconds);
  const sum = (rs) => rs.reduce((n, r) => n + r.seconds, 0);
  const slow = timed.slice(0, 5);
  const share =
    sum(timed) > 0
      ? Math.round((100 * sum(slow)) / sum(timed)) + " %"
      : "нет данных";
  const list = (title, items) =>
    "<details open><summary>" +
    esc(title) +
    " · " +
    items.length +
    "</summary><ol>" +
    items
      .slice(0, 100)
      .map((r) => "<li>" + esc(r.label) + "</li>")
      .join("") +
    "</ol>" +
    (items.length > 100 ? "Показаны первые 100." : "") +
    "</details>";
  const missing = [...before]
    .filter(([k, r]) => !after.has(k) && !ambiguous.has(r.group))
    .map(([, r]) => r);
  const overdue = rows.filter(
    (r) =>
      r.skipped &&
      /^\d{4}-\d\d-\d\d$/.test(r.deadline) &&
      !isNaN(Date.parse(r.deadline)) &&
      new Date(r.deadline).toISOString().startsWith(r.deadline) &&
      r.deadline < today,
  );
  return (
    (rows.length
      ? "<b>Тестов в отчёте · " + rows.length + "</b>"
      : '<p class="warn">Тесты не найдены. Успешный запуск не подтверждён.</p>') +
    "<p>Сборка · " +
    esc(after.build || "н/д") +
    " · Ревизия " +
    esc(after.revision || "н/д") +
    " · Время " +
    sum(timed).toFixed(3) +
    " с · Без замера " +
    (rows.length - timed.length) +
    "</p>" +
    list("Расхождения итогов", [
      ...before.warnings.map((x) => ({ label: "База · " + x })),
      ...after.warnings.map((x) => ({ label: "Текущий · " + x })),
    ]) +
    list(
      "Неоднозначное сопоставление",
      [...ambiguous].map((k) => ({ label: JSON.parse(k).join(" · ") })),
    ) +
    list("Сбои подготовки набора", after.setup) +
    list(
      "Ошибки выполнения или подготовки",
      rows.filter((r) => r.setup),
    ) +
    list(
      "Повторы",
      rows
        .filter((r) => r.attempts)
        .map((r) => ({
          label: r.label + " · дополнительных попыток " + r.attempts,
        })),
    ) +
    list("Исчезли из отчёта", missing) +
    list(
      "Пропущены",
      rows.filter((r) => r.skipped),
    ) +
    list(
      "Просрочен пересмотр",
      overdue.map((r) => ({ label: r.label + " · " + r.deadline })),
    ) +
    list(
      "До пяти самых медленных · доля измеренного времени " + share,
      slow.map((r) => ({ label: r.label + " · " + r.seconds + " с" })),
    ) +
    "<b>Группы сбоев · " +
    groups.size +
    "</b>" +
    [...groups]
      .slice(0, 100)
      .map(([reason, items]) => list(reason, items))
      .join("") +
    (groups.size > 100 ? "Показаны первые 100 групп." : "")
  );
}
function reportsDialog() {
  dialog(
    "Сравнение JUnit",
    "<p>Оба отчёта обрабатываются на этом устройстве. Выберите XML до 2 МиБ каждый. Сверяем класс и имя, совпадающие имена считаем неоднозначными. Для срока пересмотра укажите атрибут review-by в skipped, дата по UTC.</p>" +
      '<label>Базовый отчёт<input name="baseline" type="file" accept=".xml" required></label>' +
      '<label>Текущий отчёт<input name="current" type="file" accept=".xml" required></label>' +
      '<label><input name="different" type="checkbox"> Сравнить разные ревизии</label>' +
      '<div class="stack" id="resultsJUnit" aria-live="polite"></div>',
    "Сравнить",
    async () => {
      const result = $("#resultsJUnit"),
        form = $("#dialogForm");
      const pair = ["baseline", "current"].map(
        (k) => form.elements[k].files[0],
      );
      result.replaceChildren();
      if (pair.some((f) => !f || f.size > 2097152))
        throw Error("Выберите два файла до 2 МиБ каждый.");
      const texts = await Promise.all(pair.map((f) => f.text()));
      if (
        result.isConnected &&
        pair.every(
          (f, i) => f === form.elements[["baseline", "current"][i]].files[0],
        )
      ) {
        result.innerHTML = compareJUnit(
          ...texts,
          form.elements.different.checked,
        );
        const copy = document.createElement("button");
        copy.type = "button";
        copy.textContent = "Скопировать сводку без журналов";
        const tests = readJUnit(texts[1]);
        const lines = [
          ...tests.setup.map((x) => x.label),
          ...tests.warnings,
          ...[...tests.values()]
            .filter((r) => r.reason || r.skipped || r.ambiguous)
            .map((r) => r.label),
        ];
        copy.onclick = async () => {
          try {
            await navigator.clipboard.writeText(lines.join("\n"));
            copy.textContent = "Скопировано";
          } catch {
            copy.textContent = "Буфер обмена недоступен";
          }
        };
        result.append(copy);
      }
    },
    true,
  );
  $("#dialogForm").onchange = () => $("#resultsJUnit").replaceChildren();
}

function junitMatrix(reports, total) {
  if (
    !Number.isInteger(total) ||
    total < 1 ||
    total > 32 ||
    reports.length > 32
  )
    throw Error("Допустимо до 32 частей запуска");
  const workers = new Map(),
    cells = new Map(),
    runtimes = new Set();
  let first = null,
    caseCount = 0;
  for (const xml of reports) {
    const tests = readJUnit(xml),
      slot = +tests.worker;
    if (
      !Number.isInteger(slot) ||
      slot < 1 ||
      slot > total ||
      workers.has(slot)
    )
      throw Error("Проверьте атрибут worker от 1 до числа частей");
    const signature = JSON.stringify([tests.build, tests.revision]);
    if (!tests.build || !tests.revision || (first && first !== signature))
      throw Error("Нужны одинаковые build и revision у всех частей");
    first = signature;
    const environment = tests.environment || "worker " + slot;
    runtimes.add(environment);
    let elapsed = 0,
      unknown = 0;
    for (const test of tests.values()) {
      if (++caseCount > 20000) throw Error("Суммарно до 20 000 тестов");
      if (test.seconds === null) unknown++;
      else elapsed += test.seconds;
      if (!cells.has(test.label)) cells.set(test.label, new Map());
      const group = cells.get(test.label);
      group.set(
        environment,
        group.has(environment)
          ? "?"
          : test.reason
            ? "сбой"
            : test.skipped
              ? "пропуск"
              : "успех",
      );
    }
    workers.set(slot, { elapsed, unknown });
  }
  const missing = Array.from({ length: total }, (_, i) => i + 1).filter(
    (n) => !workers.has(n),
  );
  const complete = [...workers]
    .filter(([, value]) => !value.unknown)
    .sort((a, b) => b[1].elapsed - a[1].elapsed);
  const slowest = complete[0]?.[0];
  const wait = complete.map(([id, v]) => ({
    id,
    seconds: complete[0][1].elapsed - v.elapsed,
  }));
  return {
    missing,
    slowest,
    wait,
    grid: [
      ["Тест", ...runtimes],
      ...[...cells]
        .slice(0, 500)
        .map(([k, row]) => [k, ...[...runtimes].map((t) => row.get(t) ?? "—")]),
    ],
  };
}
function parallelReports() {
  dialog(
    "Параллельные проверки JUnit",
    "<p>Для каждой части укажите на корне XML атрибуты worker, build и revision. Необязательный environment задаёт систему и версию Python. Время ожидания оценено по сумме длительностей известных тестов.</p>" +
      '<input name="total" type="number" value="4" min="1" max="32"><input name="parts" type="file" multiple required accept=".xml"><div id="parallelOut"></div>',
    "Объединить",
    async (d) => {
      const dest = $("#parallelOut");
      const files = Array.from($("#dialogForm").elements.parts.files);
      if (files.length > 32 || files.reduce((n, f) => n + f.size, 0) > 8388608)
        throw Error("До 32 файлов общим объёмом до 8 МиБ.");
      const report = junitMatrix(
        await Promise.all(files.map((f) => f.text())),
        +d.total,
      );
      dest.textContent =
        "Отсутствуют части · " +
        (report.missing.join(", ") || "нет") +
        " · Самая долгая из измеренных · " +
        (report.slowest ?? "нет данных") +
        " · Ожидание в секундах " +
        report.wait.map((r) => r.id + " → " + r.seconds.toFixed(2)).join(", ") +
        " · Первые 500 тестов";
      const scroll = document.createElement("div"),
        table = document.createElement("table");
      scroll.className = "readTable";
      scroll.append(table);
      dest.append(scroll);
      for (const row of report.grid) {
        const tr = table.insertRow();
        for (const value of row) tr.insertCell().textContent = value;
      }
    },
    true,
  );
}
