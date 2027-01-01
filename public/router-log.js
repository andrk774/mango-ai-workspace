"use strict";
// Only this explicit projection may leave the browser. No raw field/path names in the export.
const RouterLog = (() => {
  const dictionaries = new Map([
    [
      "watch-v1",
      new Map([
        ["main", "основной"],
        ["reserve", "резерв"],
        ["none", "маршрута нет"],
        ["unknown", "нет данных"],
      ]),
    ],
    [
      "watch-v2",
      new Map([
        ["main", "основной"],
        ["reserve", "резерв"],
        ["none", "маршрута нет"],
        ["unknown", "нет данных"],
      ]),
    ],
  ]);
  const valid = (x, min = 0) => Number.isSafeInteger(x) && x >= min;
  function parse(raw, step = 60) {
    if (!valid(step, 1) || step > 86400 || raw.length > 4 * 1024 ** 2)
      throw Error("Проверьте период и объём журнала.");
    const rows = [],
      schema = new Set(),
      gaps = [],
      missing = new Set();
    let report = null,
      previous,
      first;
    for (const [offset, line] of raw.split(/\r?\n/).entries()) {
      if (!line.trim()) continue;
      let item;
      const fail = () => {
        throw Error("Проверьте формат или порядок, строка " + (offset + 1));
      };
      try {
        item = JSON.parse(line);
      } catch {
        fail();
      }
      if (!item || Array.isArray(item) || typeof item !== "object") fail();
      if ("MissingSeconds" in item) {
        if (
          report ||
          !valid(item.MissingSeconds) ||
          typeof item.Complete !== "boolean"
        )
          fail();
        report = {
          missingSeconds: item.MissingSeconds,
          complete: item.Complete,
          partialTail: item.PartialTail === true,
        };
        continue;
      }
      if (
        report ||
        !valid(item.time, 1) ||
        ["noCounters","restart"].some(k=>k in item&&typeof item[k]!=="boolean") ||
        ["device","bench","boot","primary","spare","version"].some(k=>k in item&&typeof item[k]!=="string") ||
        item.uptime>1e10 || item.freeKiB>2**40 ||
        !valid(item.freeKiB, 1) ||
        typeof item.path !== "string" ||
        !valid(item.rx) ||
        !valid(item.tx) ||
        rows.length >= 20000 ||
        ("uptime" in item && !valid(item.uptime)) ||
        ("ifIndex" in item && !valid(item.ifIndex, 1)) ||
        (item.noCounters && (item.rx || item.tx || item.ifIndex)) ||
        (previous &&
          (previous.time >= item.time ||
            (previous.bench ?? "") !== (item.bench ?? "")))
      )
        fail();
      first ??= item.time;
      const at = item.time - first;
      // Mirror watch.go's tolerance for short scheduling delays.
      const slack = Math.min(1, Math.floor(step/2));
      if (previous && item.time - previous.time > step+slack) {
        gaps.push({
          from: previous.time - first + step,
          to: at,
          line: offset + 1,
        });
      }
      for (const key of Object.keys(item)) schema.add(key);
      const version =
        item.version ??
        (item.bench !== undefined || item.uptime !== undefined
          ? "watch-v2"
          : "watch-v1");
      const title = dictionaries.get(version)?.get(item.path);
      if (!title || item.path === "unknown") missing.add("статус канала");
      if (item.noCounters) missing.add("счётчики трафика");
      if (!item.ifIndex) missing.add("индекс интерфейса");
      const restart = !!previous && (
        item.restart === true ||
        !!(previous.boot && item.boot && previous.boot !== item.boot));
      const clockAdjustment=!!(previous?.uptime && item.uptime && !restart &&
        Math.abs((item.time-previous.time)-(item.uptime-previous.uptime))>2);
      rows.push({
        line: offset + 1,
        at,
        event: title ? item.path : null,
        label: title ?? null,
        version: dictionaries.has(version) ? version : null,
        device: String(item.primary ?? item.device ?? "").slice(0, 160),
        ifIndex: item.ifIndex ?? null,
        uptime: item.uptime ?? null,
        restart,
        clockAdjustment,
        transition: !previous || item.path !== previous.path || restart || clockAdjustment,
      });
      previous = item;
    }
    if (!rows.length && !report)
      throw Error("Загрузите замеры watch или его сводку.");
    const events = rows
      .filter((row) => row.transition)
      .map(({ line, at, event, restart, clockAdjustment }) => ({ line, at, event, restart, clockAdjustment }));
    const coverage =
      gaps.length || report?.missingSeconds || report?.partialTail
        ? "пробелы"
        : report?.complete
          ? "по отчёту полностью"
          : "границы неизвестны";
    return {
      rows,
      schema,
      missing: [...missing],
      exported: { events, gaps, coverage, report },
      firstOutage: rows.find((r) => r.event === "none")?.at ?? null,
    };
  }
  function compare(a, b) {
    const byTime = new Map(b.rows.map((row) => [row.at, row]));
    return {
      absent: [...a.schema].filter((k) => !b.schema.has(k)),
      added: [...b.schema].filter((k) => !a.schema.has(k)),
      changes: a.rows.flatMap((row) => {
        const next = byTime.get(row.at);
        return row.event && next?.event && row.event !== next.event
          ? [{ at: row.at, from: row.event, to: next.event }]
          : [];
      }),
    };
  }
  function simulate(samples, policy) {
    if (
      !["always", "never", "cap"].includes(policy.policy) ||
      typeof policy.selected !== "boolean" ||
      !valid(policy.limit) ||
      !Array.isArray(samples) ||
      samples.length > 5000
    )
      throw Error("Укажите корректные параметры политики");
    return samples.map((s, i) => {
      if (
        typeof s.up !== "boolean" ||
        typeof s.reserveActive !== "boolean" ||
        !valid(s.stable) ||
        !valid(s.hold) ||
        !valid(s.paid)
      )
        throw Error("Проверьте пробу " + (i + 1));
      if (s.up && (!s.reserveActive || s.stable >= s.hold)) return "main";
      if (
        policy.policy === "never" ||
        !policy.selected ||
        (policy.policy === "cap" && s.paid >= policy.limit)
      )
        return "deny";
      return "reserve";
    });
  }
  function difference(request) {
    const a = simulate(request.samples, request.a),
      b = simulate(request.samples, request.b);
    return a.flatMap((value, i) =>
      value === b[i] ? [] : [{ row: i + 1, a: value, b: b[i] }],
    );
  }
  return { parse, compare, simulate, difference };
})();

function routerHistory() {
  dialog(
    "Журнал Mango Router",
    "<p>Локальный разбор watch JSONL. Для публикации скачайте шкалу без адресов. Показываем время от первого замера в секундах.</p>" +
      '<label>Журнал или сводка<textarea name="journal" rows="5" maxlength="4194304" required></textarea></label>' +
      '<label>Второй прогон для сравнения<textarea name="second" maxlength="4194304"></textarea></label>' +
      '<label>Период, с<input name="step" type="number" min="1" max="86400" value="60"></label>' +
      "<details><summary>Два расчёта failover по одному набору</summary><p>Автономная симуляция. Расход и лимит укажите в целых байтах. Параметры загружаются из открытого JSON с полями samples, a и b или из учебного примера.</p>" +
      '<textarea id="routeScenario" maxlength="262144"></textarea><button type="button" id="routeRun">Сравнить политики</button><pre id="routeDiff"></pre></details>' +
      '<div class="stack" id="watchView"></div>',
    "Разобрать",
    (d) => {
      const view = $("#watchView");
      const input = $("#dialogForm").elements.journal;
      view.replaceChildren();
      const sample = RouterLog.parse(d.journal, +d.step),
        out = sample.exported;
      function line(text) {
        const item = document.createElement("p");
        item.textContent = text;
        view.append(item);
      }
      if (d.second.trim()) {
        const result = RouterLog.compare(
          sample,
          RouterLog.parse(d.second, +d.step),
        );
        line(
          "Исчезли поля · " +
            (result.absent.join(", ") || "нет") +
            " · добавлены · " +
            (result.added.join(", ") || "нет"),
        );
        line(
          "Изменения решений при равном относительном времени · " +
            JSON.stringify(result.changes),
        );
      }
      line(
        "Покрытие · " +
          out.coverage +
          " · интервалов с пропусками " +
          out.gaps.length,
      );
      if (out.report)
        line("Сводка watch · пропущено секунд " + out.report.missingSeconds);
      if (sample.missing.length)
        line(
          "Потребуются дополнительные данные · " + sample.missing.join(", "),
        );
      const save = document.createElement("button");
      save.type = "button";
      save.textContent = "Скачать обезличенную шкалу";
      save.onclick = () => {
        const a = document.createElement("a");
        a.href = URL.createObjectURL(
          new Blob([JSON.stringify(out, null, 2)], {
            type: "application/json",
          }),
        );
        a.download = "router-timeline.json";
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      };
      view.append(save);
      if (sample.firstOutage !== null) {
        const answer = document.createElement("input"),
          check = document.createElement("button"),
          feedback = document.createElement("output");
        answer.type = "number";
        answer.placeholder = "Первая запись без маршрута, с";
        answer.setAttribute("aria-label", answer.placeholder);
        check.type = "button";
        check.textContent = "Проверить ответ";
        check.onclick = () =>
          (feedback.textContent =
            answer.value !== "" && +answer.value === sample.firstOutage
              ? "Верно"
              : "Проверьте первую отметку без маршрута");
        view.append(answer, check, feedback);
      }
      const source = d.journal.split("\n"),
        offsets = [0];
      for (const text of source) offsets.push(offsets.at(-1) + text.length + 1);
      const container = document.createElement("div");
      container.className = "readTable";
      const table = document.createElement("table");
      container.append(table);
      view.append(container);
      const boundaries = new Set(out.gaps.map((g) => g.line));
      for (const r of sample.rows
        .filter((x) => x.transition || x.line === 1 || boundaries.has(x.line))
        .slice(0, 1000)) {
        const tr = table.insertRow(),
          jump = document.createElement("button");
        jump.type = "button";
        jump.textContent = "Строка " + r.line;
        jump.onclick = () => {
          input.focus();
          input.setSelectionRange(offsets[r.line - 1], offsets[r.line] - 1);
        };
        tr.insertCell().append(jump);
        for (const val of [
          "+" + r.at + " с",
          r.version ?? "версия неизвестна",
          r.label ?? "код неизвестен",
          r.restart?"Перезапуск":r.clockAdjustment?"Изменение часов":"",
          r.device,
          "Индекс " + (r.ifIndex ?? "неизвестен"),
        ])
          tr.insertCell().textContent = val;
      }
      line("В таблице до 1000 смен статуса и границ пропусков.");
    },
    true,
  );
  const form = $("#dialogForm");
  form.elements.journal.value = $("#code").value;
  const scenario = {
    samples: [
      { up: true, reserveActive: false, stable: 60, hold: 5, paid: 0 },
      { up: false, reserveActive: true, stable: 0, hold: 5, paid: 500 },
    ],
    a: { policy: "always", limit: 500, selected: true },
    b: { policy: "cap", limit: 500, selected: true },
  };
  const source = $("#code").value;
  $("#routeScenario").value = source;
  try {
    RouterLog.difference(JSON.parse(source));
  } catch {
    $("#routeScenario").value = JSON.stringify(scenario, null, 2);
  }
  $("#routeRun").onclick = () => {
    try {
      $("#routeDiff").textContent = JSON.stringify(
        RouterLog.difference(JSON.parse($("#routeScenario").value)),
        null,
        2,
      );
    } catch {
      $("#routeDiff").textContent = "Проверьте JSON сценария.";
    }
  };
  for (const name of ["journal", "second", "step"])
    form.elements[name].oninput = () => $("#watchView").replaceChildren();
}
