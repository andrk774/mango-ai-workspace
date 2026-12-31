"use strict";
// Read data locally. No eval, DOM parsing or network access.
const StudioImport = (() => {
  const unit = {
    dht: "°C",
    ds: "°C",
    pressure: "hPa",
    humidity: "%",
    lux: "lx",
    ads: "ADC",
    analog: "ADC",
    frequency: "Hz",
  };
  const requireData = (ok, msg) => {
    if (!ok) throw Error(msg);
  };
  function circuit(r) {
    requireData(
      r?.format === "mango-flow-review-1" &&
        typeof r.revision === "string" &&
        Array.isArray(r.nodes) &&
        r.nodes.length > 0 &&
        r.nodes.length <= 36 &&
        Array.isArray(r.edges) &&
        r.edges.length <= 72 &&
        Array.isArray(r.profiles) &&
        r.profiles.length <= 50 &&
        r.profiles.some((p) => p.board === r.board) &&
        r.lines &&
        typeof r.lines === "object",
      "Откройте файл Flow-Review.json из Mango Studio",
    );
    const ids = new Set();
    for (const n of r.nodes) {
      requireData(
        Number.isSafeInteger(n.id) &&
          !ids.has(n.id) &&
          typeof n.type === "string" &&
          /^[A-Za-z][A-Za-z0-9]{0,29}$/.test(n.type) &&
          typeof n.unit === "string" &&
          Array.isArray(n.pins) &&
          n.pins.length <= 10 &&
          n.pins.every(Number.isSafeInteger),
        "Проверьте номер, тип, единицы и выводы узла",
      );
      ids.add(n.id);
    }
    requireData(
      r.edges.every((e) => Array.isArray(e) && ids.has(e[0]) && ids.has(e[1])),
      "Неизвестный узел в связи",
    );
    return r;
  }
  function report(r, board = r.board) {
    circuit(r);
    const profile = r.profiles.find((p) => p.board === board);
    requireData(profile?.allowed, "Нет спецификации платы");
    const occupied = new Map(),
      issues = [],
      parts = new Map();
    for (const n of r.nodes) {
      if (Object.hasOwn(unit, n.type) && n.unit !== unit[n.type])
        issues.push(
          `#${n.id} · ${n.type} · указано ${n.unit || "—"}, ожидается ${unit[n.type]}`,
        );
      for (const pin of n.pins) {
        if (
          !Array.isArray(profile.allowed[n.type]) ||
          !profile.allowed[n.type].includes(pin)
        )
          issues.push(`#${n.id} · недоступен GPIO ${pin}`);
        if (occupied.has(pin))
          issues.push(
            `GPIO ${pin} повторён в #${occupied.get(pin)} и #${n.id}`,
          );
        occupied.set(pin, n.id);
      }
      if (n.physical) {
        if (!parts.has(n.type)) parts.set(n.type, []);
        parts.get(n.type).push(n.id);
      }
    }
    return [
      r.revision,
      profile.label,
      "Проверка явных назначений GPIO и единиц из файла. Шины и электрические пределы проверяйте отдельно.",
      ...(issues.length ? issues : ["Явных конфликтов не обнаружено"]),
      "Компоненты · позиции по номерам узлов. Номиналы деталей в схеме не указаны.",
      ...[...parts].map(
        ([k, ids]) =>
          k + " × " + ids.length + " · " + ids.map((i) => "#" + i).join(", "),
      ),
      "Соединения",
      ...r.edges.map((e) => "#" + e[0] + " → #" + e[1]),
    ].join("\n");
  }
  function locate(r, rev, log) {
    requireData(
      r.revision === rev.trim(),
      "Идентификатор сборки не совпадает со схемой",
    );
    const line = log.match(/\.ino:(\d+)(?::\d+)?:/i)?.[1];
    const node = r.nodes.find((n) => n.id === r.lines[line]);
    requireData(line && node, "Нет связи со строкой .ino в этой копии");
    return node.id;
  }
  function scenario(r, output, mode="classic") {
    circuit(r);
    if(mode!=="classic"){
      const vector=r.vectors?.[mode],expected=vector?.expected?.[output];
      requireData(["boundary","fault","noise"].includes(mode)&&typeof vector?.csv==="string"&&vector.csv.length<64000&&
       r.nodes.some(n=>n.id===output)&&Array.isArray(expected)&&expected.length===vector.csv.split("\n").length-1&&
       expected.every(Number.isFinite),"Выберите выход схемы с записью симулятора Studio");
      return {csv:vector.csv,out:output,expected};
    }
    const node = (id) => r.nodes.find((n) => n.id === id);
    const parent = (id) => node(r.edges.find((e) => e[1] === id)?.[0]);
    const end = node(output),
      op = parent(output);
    const toggle = op?.type === "toggle";
    const button = toggle ? parent(op.id) : op;
    requireData(
      button?.type === "button" && end?.type === "led",
      "Поддерживается кнопка → [переключатель] → светодиод",
    );
    return {
      csv: `ms,#${button.id}\n0,0\n10,1\n50,1\n80,0\n120,0\n140,1\n180,1`,
      out: output,
      expected: toggle ? [0, 0, 1, 1, 1, 1, 0] : [0, 0, 1, 1, 0, 0, 1],
    };
  }
  function race(a, b) {
    for (const r of [a, b]) {
      const triple = (t) =>
        Array.isArray(t) && t.length === 3 && t.every(Number.isFinite);
      const gates = r?.course?.points;
      requireData(
        Array.isArray(gates) &&
          gates.length <= 512 &&
          gates.every(triple) &&
          Array.isArray(r.splits) &&
          r.splits.length > 0 &&
          r.splits.length <= gates.length &&
          r.splits.every(
            (v, i, all) =>
              Number.isFinite(v) && v > (i ? all[i - 1] : 0) && v <= 301,
          ),
        "Проверьте координаты и время ворот в повторе",
      );
    }
    const route = (r) => JSON.stringify([r.course.origin, r.course.points]);
    requireData(route(a) === route(b), "Маршруты не совпадают");
    const delta = (v, i) => v[i] - (v[i - 1] || 0);
    return a.splits
      .slice(0, b.splits.length)
      .map((_, i) => ({
        gate: i + 1,
        delta: delta(b.splits, i) - delta(a.splits, i),
      }));
  }
  function lab(csv, first, last, observation, hypothesis) {
    const [header, ...rows] = csv.trim().split(/\r?\n/);
    requireData(
      /^ms,A(,B)?$/.test(header) &&
        rows.length <= 4096 &&
        Number.isInteger(first) &&
        Number.isInteger(last) &&
        first >= 1 &&
        last >= first &&
        last <= rows.length,
      "Проверьте заголовок и диапазон строк измерений",
    );
    let prev = -1;
    for (const row of rows) {
      const [t, ...values] = row.split(",");
      requireData(
        t.trim() &&
          Number.isFinite(+t) &&
          +t >= 0 &&
          +t > prev &&
          values.length === header.split(",").length - 1 &&
          values.every((x) => x === "NaN" || x === "" || Number.isFinite(+x)),
        "Время должно расти. Для пропусков используйте NaN",
      );
      prev = +t;
    }
    requireData(observation.trim(), "Добавьте наблюдение");
    return [
      "Замеры Studio · строки " + first + "–" + last,
      header,
      ...rows.slice(first - 1, last),
      "Наблюдение ученика",
      observation.trim(),
      "Гипотеза · требует проверки",
      hypothesis.trim() || "—",
    ].join("\n");
  }
  function materials(text) {
    requireData(text.trim() && text.length<=8000,"Скопируйте до 8000 знаков из макетки");
    const parts=new Map();
    for(const [i,row] of text.trim().toUpperCase().split(/\r?\n/).filter(r=>r.trim()).entries()){
      const [type,a,b,v,power,...extra]=row.trim().split(/\s+/);
      const valid=k=>/^[PNA-J]([1-9]|[12][0-9]|30)$/.test(k);
      const number=x=>Number.isFinite(+x)&&+x>=.001&&+x<=1e9;
      requireData(["R","W","B","C"].includes(type)&&valid(a)&&(type==="B"?["0","90"].includes(b):valid(b))&&
        !extra.length&&(type==="R"?(!v||number(v))&&(!power||number(power)):!v),"Проверьте строку "+(i+1));
      const label=type==="R"&&v?+v+" Ω · "+(power?+power+" Вт":"мощность не указана"):
        type==="B"?b+"°":type==="W"?"провод":"нет номинала";
      const key=type+" | "+label;
      if(!parts.has(key))parts.set(key,[]);
      parts.get(key).push("#"+(i+1)+" "+a+"–"+b);
    }
    return ["Тип | Номинал | Шт. | Позиции",...[...parts].map(([key,points])=>key+" | "+points.length+" | "+points.join(", "))].join("\n");
  }
  function instruments(text){
    const available=[["мультиметр","мультиметр · V, A, Ω"],["вольтметр","мультиметр · V"],["амперметр","мультиметр · A"],
        ["омметр","мультиметр · Ω"],["прозвон","мультиметр · Ω"],["источник питания","внешнее питание P1/N1"]];
    const absent=["осциллограф","частотомер","анализатор","генератор","ваттметр","термометр","микроскоп","спектрометр","манометр","логгер"];
    const list=[...available,...absent.map(x=>[x,"нет на макетке"])];
    return text.toLowerCase().split("\n").flatMap((line,i)=>list.filter(([key])=>line.includes(key)).map(([key,how])=>`Строка ${i+1} · ${key} → ${how}`)).join("\n")||"Нет знакомых названий. Проверьте вручную.";
  }
  return { circuit, report, locate, scenario, race, lab, materials, instruments };
})();

function studioPanel() {
  const { id, rev } = project;
  const valid = () => project?.id === id && project.rev === rev && modal.open;
  dialog(
    "Разбор данных Studio",
    `<p>Файлы читаются в браузере. Только запись опыта можно явно сохранить в проект. Сохранённый файл виден участникам.</p>
    <details open><summary>Электроника и Flow</summary>
    <p>В Studio откройте Flow и нажмите Workspace. Загрузите полученный Flow-Review.json.</p>
    <input type="file" id="flowCopy" accept=".json">
    <div id="flowInspect"></div></details>
    <details><summary>Два повтора FPV</summary>
    <label>Базовый заезд<input type="file" id="flightOne" accept=".json"></label>
    <label>Второй заезд<input type="file" id="flightTwo" accept=".json"></label>
    <button type="button" id="flightCompare">Сравнить отрезки</button><pre id="flightDiff"></pre></details>
    <details><summary>Ведомость и приборы виртуальной макетки</summary>
    <label>Монтаж из Studio<textarea id="billParts" rows="4" maxlength="8000" placeholder="R A1 B1 1000 0.25"></textarea></label>
    <label>Инструкция или отчёт<textarea maxlength="8000" id="deviceNotes"></textarea></label>
    <button type="button" id="checkKit">Составить ведомость и сверить приборы</button><pre id="kitReport"></pre>
    <small>Поиск названий по словарю для макетки Studio. Не проверяет безопасность схемы.</small></details>
    <details><summary>Дневник измерений</summary>
    <label>Измерения CSV из лаборатории Studio<textarea id="meterRows" placeholder="ms,A"></textarea></label>
    <label>С первой строки данных<input id="labFirst" type="number" value="1" min="1"></label>
    <label>По строку<input id="labLast" type="number" value="1" min="1"></label>
    <label>Что вы наблюдали<textarea id="labNotes" maxlength="2048"></textarea></label>
    <label>Гипотеза модели, если есть<textarea id="labIdea" maxlength="2048"></textarea></label>
    <button type="button" id="labPreview">Предпросмотр записи</button></details>`,
    "",
    null,
    true,
  );
  const run = (fn) => async () => {
    try {
      $("#modal [role=alert]").textContent = "";
      await fn();
    } catch (e) {
      if (valid()) notice(e.message);
    }
  };
  const load = async (el) => {
    const file = $(el).files[0];
    if (!file || file.size > 8 * 1024 ** 2)
      throw Error("Выберите файл до 8 МиБ");
    try {
      return JSON.parse(await file.text());
    } catch {
      throw Error("Ошибка формата JSON");
    }
  };
  $("#checkKit").onclick=run(()=>{
    const bill=$("#billParts").value.trim();
    $("#kitReport").textContent=(bill?StudioImport.materials(bill)+"\n":"")+StudioImport.instruments($("#deviceNotes").value);
  });
  $("#flowCopy").onchange = run(async () => {
    const dest = $("#flowInspect");
    const key = $("#flowCopy").files[0];
    dest.replaceChildren();
    const r = StudioImport.circuit(await load("#flowCopy"));
    if (!valid() || !dest.isConnected || $("#flowCopy").files[0] !== key)
      return;
    dest.innerHTML = `<label>Профиль платы<select id="flowBoard">${r.profiles.map((p) => `<option value="${esc(p.board)}" ${p.board === r.board ? "selected" : ""}>${esc(p.label)}</option>`).join("")}</select></label>
    <pre id="flowReport"></pre><label>Идентификатор из сборки<input id="buildRev"></label>
    <label>Сообщение компилятора<input id="inoError" placeholder="MangoFlow.ino:10:5: error"></label>
    <button type="button" id="findPart">Найти узел</button>
    <label>Узел схемы<select id="partChoice">${r.nodes.map((n) => `<option value="${n.id}">#${n.id} · ${esc(n.type)}</option>`).join("")}</select></label>
    <pre id="partInfo"></pre><label>Сценарий<select id="flowMode"><option value="classic">Кнопка → LED · контрольный пример</option><option value="boundary">Пороги</option><option value="fault">Отказы</option><option value="noise">Шум с фиксированным начальным значением</option></select></label>
    <small>Для последних трёх режимов ожидаемые результаты записаны симулятором Studio при экспорте.</small><button type="button" id="flowTest">Подготовить тест выхода</button><pre id="flowVector"></pre>`;
    const show = () => {
      const n = r.nodes.find((n) => n.id === +$("#partChoice").value);
      $("#partInfo").textContent =
        "#" +
        n.id +
        " " +
        n.type +
        " · GPIO " +
        (n.pins.join(", ") || "—") +
        "\n" +
        r.edges
          .filter(([a, b]) => a === n.id || b === n.id)
          .map(([a, b]) => "#" + a + " → #" + b)
          .join("\n");
      $("#flowVector").textContent = "";
    };
    $("#flowBoard").onchange = run(() => {
      $("#flowReport").textContent = StudioImport.report(
        r,
        $("#flowBoard").value,
      );
    });
    $("#flowBoard").onchange();
    $("#partChoice").onchange = show;
    show();
    $("#findPart").onclick = run(() => {
      $("#partChoice").value = StudioImport.locate(
        r,
        $("#buildRev").value,
        $("#inoError").value,
      );
      show();
    });
    $("#flowTest").onclick = run(() => {
      const s = StudioImport.scenario(r, +$("#partChoice").value,$("#flowMode").value);
      $("#flowVector").textContent =
        "Вход для симулятора\n" +
        s.csv +
        "\nОжидается на #" +
        s.out +
        "\n" +
        s.expected.join(", ");
    });
  });
  $("#flightCompare").onclick = run(async () => {
    const dest = $("#flightDiff");
    dest.textContent = "";
    const rows = StudioImport.race(
      ...(await Promise.all(["#flightOne", "#flightTwo"].map(load))),
    );
    if (valid() && dest.isConnected)
      dest.textContent =
        "Общие отрезки второго заезда относительно первого\n" +
        rows
          .map(
            (x) =>
              "До ворот " +
              x.gate +
              " · " +
              (x.delta > 0 ? "потеря " : x.delta < 0 ? "выигрыш " : "") +
              Math.abs(x.delta).toFixed(3) +
              " с",
          )
          .join("\n");
  });
  $("#labPreview").onclick = run(() => {
    if (!valid() || !writable() || dirty())
      throw Error("Нужны права записи и сохранённая копия проекта");
    const name = "studio-log-" + Date.now() + ".txt";
    const text = StudioImport.lab(
      $("#meterRows").value,
      +$("#labFirst").value,
      +$("#labLast").value,
      $("#labNotes").value,
      $("#labIdea").value,
    );
    dialog(
      "Новая запись · " + name,
      "<pre>" + esc(text) + "</pre>",
      "Сохранить участникам проекта",
      async () => {
        if (!valid() || dirty()) throw Error("Проект изменился");
        await change(name, text, { createOnly: true });
      },
      true,
    );
  });
}
