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
