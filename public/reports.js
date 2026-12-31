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
      label,
      reason,
      skipped: !!skip && !failure,
      seconds,
      deadline,
    });
  }
  return cases;
}
function compareJUnit(previous, current) {
  const before = readJUnit(previous),
    after = readJUnit(current);
  const rows = [...after.values()];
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
  const missing = [...before].filter(([k]) => !after.has(k)).map(([, r]) => r);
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
    "<p>Оба отчёта обрабатываются на этом устройстве. Выберите XML до 2 МиБ каждый. Сверяем класс и имя, для повторений учитываем порядок. Для срока пересмотра укажите атрибут review-by в skipped, дата по UTC.</p>" +
      '<label>Базовый отчёт<input name="baseline" type="file" accept=".xml" required></label>' +
      '<label>Текущий отчёт<input name="current" type="file" accept=".xml" required></label>' +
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
      )
        result.innerHTML = compareJUnit(...texts);
    },
    true,
  );
  $("#dialogForm").onchange = () => $("#resultsJUnit").replaceChildren();
}
