"use strict";
let priorBundle = null;
function compareBundle(preview, recipient) {
  const body = JSON.parse(
    preview.payload.slice(preview.payload.indexOf("\n") + 1),
  );
  const key = JSON.stringify([me.user, project.id, path]);
  const lines = [
    body.question,
    ...body.attachments.flatMap((x) => [x.path, ...x.source.split("\n")]),
  ];
  const previous = priorBundle;
  priorBundle = { key, recipient, lines };
  const stats = preview.parts
    .map((p, i) => {
      const { counts, dates } = preview.stats[i];
      return `<p>${i + 1}. ${esc(p.path)} · ${Object.entries(counts)
        .map(([k, v]) => esc(k) + " " + v)
        .join(
          " · ",
        )}</p>${dates.map((dt, n) => `<small>Дата ${i + 1} ${n + 1} · ${esc(dt)}</small>`).join("")}`;
    })
    .join("");
  if (previous?.key !== key) return stats;
  const seen = new Map();
  for (const l of previous.lines) seen.set(l, (seen.get(l) || 0) + 1);
  const added = lines.filter((l) => {
    const n = seen.get(l) || 0;
    if (n) seen.set(l, n - 1);
    return !n;
  });
  return (
    stats +
    `<details open><summary>${previous.recipient === recipient ? "Получатель прежний" : esc(previous.recipient + " → " + recipient)} · новых строк ${added.length}</summary><pre>${esc(added.join("\n"))}</pre></details>`
  );
}
function guardPanel() {
  const snap = project;
  dialog(
    "Защита данных",
    '<p>Используйте вымышленные контакты. Сравниваются базовый фильтр почты и телефонов и текущий фильтр.</p><label>Пример<textarea name="text">demo@example.org и @demo_user</textarea></label>' +
      field(
        "expected",
        "Что нужно скрыть через запятую",
        "demo@example.org,@demo_user",
      ) +
      '<label>Префиксы проекта, по одному на строке<textarea name="blocked">' +
      esc((project.policy.blocked || []).join("\n")) +
      '</textarea></label><label>Проверяемые пути<textarea name="paths">public/info.md\nlocal-only/test.js</textarea></label><pre id="sampleOut"></pre>',
    "Проверить без сохранения",
    async (d) => {
      if (snap !== project) return;
      const r = await api(url("/filter-sample"), {
        rev: project.rev,
        ...d,
        blocked: parseLines(d.blocked),
        paths: parseLines(d.paths),
        expected: d.expected.split(",").map((x) => x.trim()),
      });
      if ($("#sampleOut") && snap === project)
        $("#sampleOut").textContent = [
          "Базовый · " + r.baseline,
          "Пропуски · " + r.previousMissed.join(", "),
          "Текущий · " + r.current,
          "Пропуски · " + r.missed.join(", "),
          ...r.paths.map(
            (p) =>
              p.path +
              " · " +
              (p.current ? "был закрыт" : "был разрешён") +
              " → " +
              p.reason,
          ),
        ].join("\n");
    },
    true,
  );
}
async function handoffPanel() {
  const snap = project;
  const { models, items } = await api(url("/handoffs"));
  if (snap !== project) return;
  if (owner()) {
    dialog(
      "Согласование запросов",
      items
        .map(
          (p, i) =>
            `<p>${esc(p.author)} · ${stamp(p.ts)}</p><button type="button" data-check="${i}">Изучить материалы</button>`,
        )
        .join("") || "Новых запросов нет",
    );
    document.querySelectorAll("[data-check]").forEach(
      (b) =>
        (b.onclick = async () => {
          try {
            const { author, task, proof } = items[+b.dataset.check];
            if (snap !== project) return;
            const d = JSON.parse(task),
              preview = await api(url("/preview"), d);
            if (snap !== project) return;
            const resolve = () =>
              api(url("/resolve"), { proof, rev: snap.rev });
            dialog(
              "Одобрение владельцем",
              `<p>От ${esc(author)} · ${esc(d.recipient)} · ${esc(d.model)}. Возможны расходы. Ответ увидит команда.</p><pre>${esc(preview.payload)}</pre><button type="button" id="refuse">Отклонить</button>`,
              "Согласовать и отправить от своего имени",
              async () => {
                if (snap !== project || dirty()) throw Error("Обновите проект");
                await api(url("/ask"), {
                  ...d,
                  confirm: true,
                  previewHash: preview.hash,
                  requestId: "handoff_" + proof,
                });

                modal.close();
                await reload();
              },
              true,
            );
            $("#refuse").onclick = () => {
              if (project === snap)
                resolve()
                  .then(() => modal.close())
                  .catch((e) => notice(e.message));
            };
          } catch (e) {
            notice(e.message);
          }
        }),
    );
    return;
  }
  if (!Object.keys(models).length)
    return dialog("Согласование", "Доступных облачных моделей у владельца нет");
  dialog(
    "Передать владельцу",
    '<p>Владелец проверит точный запрос. Заявка заменит предыдущую и действует сутки для этой версии. Диалог будет общим.</p><select name="provider">' +
      Object.keys(models)
        .map((k) => `<option>${k}</option>`)
        .join("") +
      '</select><textarea required name="question" maxlength="4000"></textarea>' +
      pathsList(),
    "Запросить согласование",
    async (d) => {
      if (snap !== project || dirty()) throw Error("Обновите проект");
      await api(url("/handoffs"), {
        ...d,
        rev: project.rev,
        path,
        paths: chosen(),
        mask: true,
        recipient: { gemini: "Google", claude: "Anthropic", codex: "OpenAI" }[
          d.provider
        ],
        model: models[d.provider],
      });
      modal.close();
      notice("Передано владельцу проекта");
    },
  );
}
async function skillQueue() {
  const key = "review-" + me.user;
  const items = await api("/api/review-queue");
  dialog(
    "Ожидают проверки",
    field(
      "filter",
      "Модули и расширения через запятую",
      localStorage.getItem(key) || "",
    ) + '<div id="queue"></div>',
  );
  const input = $("#dialogForm input");
  input.oninput = () => {
    localStorage.setItem(key, input.value);
    const filters = input.value
      .toLowerCase()
      .split(",")
      .map((x) => x.trim())
      .filter(Boolean);
    $("#queue").innerHTML =
      items
        .map((r, i) =>
          r.assigned ||
          !filters.length ||
          r.paths.some((p) => filters.some((f) => p.toLowerCase().includes(f)))
            ? `<button type="button" data-queue="${i}">${r.assigned ? "Назначено · " : ""}${esc(r.title)} · v${r.rev} · ${r.paths.length} файлов</button>`
            : "",
        )
        .join("") || "Совпадений нет";
    document.querySelectorAll("[data-queue]").forEach(
      (b) =>
        (b.onclick = async () => {
          try {
            const r = items[+b.dataset.queue];
            if (dirty()) throw Error("Сохраните файл");
            modal.close();
            await reload(r.project);
            if (project?.id === r.project) await reviewRoom(r.rev);
          } catch (e) {
            notice(e.message);
          }
        }),
    );
  };
  input.oninput();
}

const briefTemplates = new Map();
function compileBrief(d) {
  let examples, glossary;
  try {
    examples = JSON.parse(d.examples);
    glossary = JSON.parse(d.glossary);
  } catch {
    throw Error("Проверьте JSON примеров и словаря.");
  }
  if (!Array.isArray(examples) || !Array.isArray(glossary))
    throw Error("Укажите массивы.");
  const seen = new Map();
  const canonical = (value) =>
    JSON.stringify(value, (_, v) =>
      v && typeof v === "object" && !Array.isArray(v)
        ? Object.fromEntries(
            Object.keys(v)
              .sort()
              .map((k) => [k, v[k]]),
          )
        : v,
    );
  for (const [i, example] of examples.entries()) {
    if (
      !example ||
      !Object.hasOwn(example, "input") ||
      !Object.hasOwn(example, "output")
    )
      throw Error("Пример " + (i + 1) + " · укажите input и output");
    const a = canonical(example.input),
      b = canonical(example.output);
    if (seen.has(a) && seen.get(a) !== b)
      throw Error("Противоречие для одного входа в примере " + (i + 1));
    seen.set(a, b);
  }
  if (d.version && !/^\d{1,3}(?:\.\d{1,3}){0,2}$/.test(d.version))
    throw Error("Проверьте минимальную версию языка.");
  const wording = [
    d.goal,
    d.language + (d.version ? " от " + d.version : ""),
    d.rules,
    d.frozen ? "Не изменять функции " + d.frozen : "",
    examples.length ? "Примеры\n" + d.examples : "",
    ...glossary
      .filter((v) => v?.include === true)
      .map((v) => v.term + " — " + v.meaning),
  ]
    .filter(Boolean)
    .join("\n");
  if (wording.length > 4000) throw Error("Сократите задание до 4000 символов.");
  return wording;
}
function taskBrief() {
  const target = $("textarea[name=question]"),
    key = JSON.stringify([me.user, project.id, path]);
  const prior = briefTemplates.get(key) || {};
  dialog(
    "Условия задачи",
    "<p>Примеры и словарь останутся только в текущем окне. Вопрос появится в редакторе для проверки перед отправкой.</p>" +
      '<label>Требуемое поведение<textarea name="goal" required></textarea></label>' +
      '<label>Ограничения<textarea name="rules"></textarea></label>' +
      '<label>Язык<select name="language"><option>Python</option><option>JavaScript</option><option>TypeScript</option></select></label>' +
      field("version", "Минимальная версия", "") +
      field("frozen", "Неизменяемые функции", "") +
      '<label>Открытые вопросы автора<textarea name="questions"></textarea></label>' +
      '<label>Примеры · массив JSON с input и output<textarea name="examples">[]</textarea></label>' +
      '<label>Словарь · поля term, meaning и include<textarea name="glossary">[]</textarea></label>' +
      '<button type="button" id="briefSave">Сохранить условие до выхода, без примеров</button><pre id="briefPreview"></pre><div id="briefChanges" aria-live="polite"></div>',
    "Перенести в черновик",
    (d) => {
      const text = compileBrief(d);
      if (!target?.isConnected) throw Error("Редактор вопроса закрыт.");
      target.value = text;
      target.dispatchEvent(new Event("input", { bubbles: true }));
      modal.close();
    },
    true,
  );
  const form = $("#dialogForm"),
    fields = form.elements;
  for (const [name, value] of Object.entries(prior)) fields[name].value = value;
  fields.language.onchange = () => {
    fields.version.value = "";
    form.oninput();
  };
  form.oninput = () => {
    const data = Object.fromEntries(new FormData(form));
    try {
      $("#briefPreview").textContent = compileBrief(data);
    } catch (e) {
      $("#briefPreview").textContent = e.message;
    }
    const old = (prior.rules || "").split("\n"),
      next = data.rules.split("\n");
    const list=$("#briefChanges");
    list.replaceChildren();
    if(prior.rules!==undefined){
      for(let i=0;i<Math.max(old.length,next.length);i++){
        if(old[i]===next[i])continue;
        const mark=document.createElement("mark");
        mark.textContent="Строка "+(i+1)+" · "+(old[i]||"")+" → "+(next[i]||"");
        list.append(mark,document.createElement("br"));
      }
    }
  };
  $("#briefSave").onclick = () => {
    const d = Object.fromEntries(new FormData(form));
    briefTemplates.set(
      key,
      Object.fromEntries(
        ["goal", "rules", "language", "version", "questions", "frozen"].map(
          (k) => [k, d[k]],
        ),
      ),
    );
    $("#briefSave").textContent = "Условие сохранено";
  };
  form.oninput();
}

function protectedChanges(before, after, names) {
  const blocks = (source, name) => {
    const result = [],
      lines = source.split("\n");
    for (let i = 0; i < lines.length; i++) {
      const match = lines[i].match(
        /^(\s*)(?:async\s+)?(?:def|function)\s+([\w$]+)\s*\(/,
      );
      if (match?.[2] !== name) continue;
      const start = i;
      while (
        i + 1 < lines.length &&
        (!lines[i + 1].trim() ||
          lines[i + 1].match(/^\s*/)[0].length > match[1].length)
      )
        i++;
      result.push(
        lines
          .slice(start, i + 1)
          .join("\n")
          .trimEnd(),
      );
    }
    return result;
  };
  return names
    .split(",")
    .map((s) => s.trim())
    .filter(
      (n) =>
        n &&
        JSON.stringify(blocks(before, n)) !== JSON.stringify(blocks(after, n)),
    );
}
