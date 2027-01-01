"use strict";
async function reviewRoom(target = project.rev, draft = null) {
  const { id, rev } = project;
  const valid = () => project?.id === id && project.rev === rev;
  const endpoint = url("/room");
  const post = (action, extra = {}) => {
    if (!valid()) throw Error("Обновите проект");
    return api(endpoint, { rev, target, action, ...extra });
  };
  const r = await post("open");
  if (!valid()) return;
  const choices = {
    pending: "В работе",
    approve: "Одобрить",
    change: "Нужны изменения",
    conflict: "Отказ по конфликту интересов",
  };
  const mine = r.reviews.find((x) => x.mine);
  if (draft && draft.serial !== (mine?.serial || 0)) draft = null;
  const shown = draft?.checked || mine?.checked || [];
  const verdict = draft?.verdict || mine?.verdict || "pending";
  const privateReason =
    draft?.privateReason ?? (mine?.verdict === "conflict" ? mine.note : "");
  const publicNote =
    draft?.publicNote ?? (mine?.verdict !== "conflict" ? mine?.note || "" : "");
  const checkedFiles = () =>
    [...document.querySelectorAll("#reviewPaths input:checked")].map(
      (v) => r.files[+v.value].path,
    );
  const button = (id, text) =>
    `<button type="button" id="${id}">${esc(text)}</button>`;
  dialog(
    "Рецензии · v" + target,
    `<p>${r.baseMissing ? "Предыдущий снимок удалён. Сопоставление и новые рецензии недоступны." : "Сравнение с " + (r.base ? "v" + r.base : "пустой копией") + "."} Имена авторов на этой карточке скрыты. Вопросы видны участникам проекта. Причину отказа видит только владелец и её автор.</p>
      <label>Снимок<select id="roomVersion">${project.versions.map((v) => `<option value="${v.rev}" ${v.rev === target ? "selected" : ""}>v${v.rev}</option>`).join("")}</select></label>
      <div class="row wrap">${button("followRoom", "Следить за показом")}${button("findHistory", "Искать в истории")}</div>
      <p>Независимых одобрений · ${r.approvals}. ${Object.entries(r.counts)
        .map(([key, n]) => esc(key) + " " + n)
        .join(" · ")}</p>
      <label>Фильтр по папке или расширению<input id="roomFilter" placeholder="tests/ или .py"></label>
      <div id="reviewPaths">${r.files
        .map(
          (
            f,
            i,
          ) => `<div><label><input type="checkbox" name="visited" value="${i}" ${shown.includes(f.path) ? "checked" : ""}> ${esc(f.path)} · ${esc(f.category)}${f.deleted ? " · удалён" : ""}</label>
       ${f.deleted ? "" : `<button type="button" data-show-file="${i}">Открыть снимок</button>`}</div>`,
        )
        .join("")}</div>
      ${r.limitedSamples?'<p class="warn">Неполная выборка. Проверьте файлы со сдвигом свыше 6000 строк и правки вне первых 5000 групп вручную.</p>':""}
      ${r.samples.length ? "<p>Образцы повторяющихся замен</p>" + r.samples.map((v) => `<small>${esc(v.path)} · строка ${v.line} · похожих ${v.count} · ${esc(v.before)} → ${esc(v.after)}${v.shortened?" · фрагмент":""}</small>`).join("") : ""}
      ${r.reviews
        .map(
          (
            v,
          ) => `<div class="entry"><b>${v.mine ? "Вы · " : esc(v.reviewer || "")} ${esc(choices[v.verdict])}</b>
        <small>Просмотрено · ${esc(v.checked.join(", ") || "—")}</small><p>${esc(v.note)}</p></div>`,
        )
        .join("")}
      ${r.agenda.length ? button("agenda", "Скачать открытые разногласия") : ""}
      ${
        r.readOnly
          ? "<p>Только просмотр</p>"
          : `<label>Моё заключение<select name="verdict">${Object.entries(
              choices,
            )
              .filter(([k]) => r.canVote || !["approve", "change"].includes(k))
              .map(
                ([k, v]) =>
                  `<option value="${k}" ${k === verdict ? "selected" : ""}>${esc(v)}</option>`,
              )
              .join("")}</select></label>
      <label id="roomPublic">Комментарий группе<textarea name="note" maxlength="600">${esc(publicNote)}</textarea></label>
      <label id="roomPrivate">Причина только для владельца<textarea name="privateReason" maxlength="600">${esc(privateReason)}</textarea></label>`
      }`,
    r.readOnly ? "" : "Сохранить рецензию",
    async (d) => {
      const checked = checkedFiles();
      if (r.readOnly) return;
      if (
        mine?.verdict === "conflict" &&
        d.verdict !== "conflict" &&
        d.note.trim() === mine.note
      )
        throw Error(
          "Удалите закрытую причину перед отправкой комментария группе.",
        );
      await post(d.verdict === "conflict" ? "conflict" : "progress", {
        checked,
        verdict: d.verdict === "conflict" ? "pending" : d.verdict,
        note: d.verdict === "conflict" ? d.privateReason : d.note,
        serial: mine?.serial || 0,
      });
      if (valid()) await reviewRoom(target);
    },
    true,
  );
  const editor = $("#dialogForm");
  if(owner() && target===rev && !r.readOnly)for(const x of r.reviews.filter(x=>x.reviewer)){
    const replacement=r.delegates.find(v=>v.reviewer===x.reviewer)?.replacement;
    const select=document.createElement("select"),button=document.createElement("button");
    for(const m of project.members.filter(m=>!m.rights.snapshot && m.name!==x.reviewer)){
      const item=new Option(m.name+(m.absent?" · вернётся "+new Date(1000*m.absent).toLocaleString():""),m.name,false,replacement===m.name);
      item.disabled=!!m.absent || !!m.rights.until && m.rights.until*1000<=Date.now();
      select.add(item);
    }
    button.type="button";button.textContent="Назначить вместо "+x.reviewer;
    button.disabled=!select.options.length;
    button.onclick=async()=>{try{if(!valid())return;await api(url("/assign"),{rev,reviewer:x.reviewer,replacement:select.value});notice("Участнику назначена проверка")}catch(e){notice(e.message)}};
    editor.prepend(select,button);
  }
  if (!r.readOnly) {
    const toggle = () => {
      const isPrivate = editor.elements.verdict.value === "conflict";
      editor.elements.privateReason.disabled = !isPrivate;
      editor.elements.note.disabled = isPrivate;
      $("#roomPublic").hidden = isPrivate;
      $("#roomPrivate").hidden = !isPrivate;
    };
    editor.elements.verdict.onchange = toggle;
    toggle();
  } else {
    for (const box of editor.querySelectorAll("input[name=visited]"))
      box.disabled = true;
  }
  const run = (fn) => async () => {
    try {
      await fn();
    } catch (e) {
      notice(e.message);
    }
  };
  $("#roomVersion").onchange = run(() => reviewRoom(+$("#roomVersion").value));
  $("#roomFilter").oninput = (e) => {
    for (const block of $("#reviewPaths").children)
      block.hidden = !block.innerText
        .toLowerCase()
        .includes(e.target.value.toLowerCase());
  };
  $("#findHistory").onclick = () => {
    dialog(
      "Поиск в сохранённых снимках",
      '<label>Точная строка<input name="phrase" required maxlength="600"></label><pre id="historyHits"></pre>',
      "Найти",
      async (d) => {
        const out = $("#historyHits");
        const result = await post("search", { note: d.phrase });
        if (valid() && out.isConnected)
          out.textContent =
            result.matches
              .map((m) => `v${m.version} · ${m.path} · ${m.line}`)
              .join("\n") || "Строка не найдена";
      },
    );
  };
  if ($("#agenda"))
    $("#agenda").onclick = () => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(
        new Blob([r.agenda.join("\n\n")], { type: "text/plain" }),
      );
      a.download = "agenda-v" + target + ".txt";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 15000);
    };
  for (const b of document.querySelectorAll("[data-show-file]"))
    b.onclick = run(async () => {
      const name = r.files[+b.dataset.showFile].path;
      const snapshot = await api(url("/versions/" + target));
      if (!valid() || !b.isConnected) return;
      const text = snapshot.files[name];
      const pending = r.readOnly
        ? null
        : {
            serial: mine?.serial || 0,
            verdict: editor.elements.verdict.value,
            publicNote: editor.elements.note.value,
            privateReason: editor.elements.privateReason.value,
            checked: checkedFiles(),
          };
      dialog(
        "Снимок v" + target + " · " + name,
        `<textarea readonly id="frozenFile" rows="16">${esc(text)}</textarea>
      <p>Выберите строку для показа. Слушатели увидят фрагмент с соседними строками.</p>
      ${r.canPresent ? button("projectLine", "Показать выбранную строку группе") : ""}${button("backReview", "К рецензиям")}`,
        "",
        null,
        true,
      );
      if ($("#projectLine"))
        $("#projectLine").onclick = run(async () => {
          const field = $("#frozenFile");
          await post("present", {
            path: name,
            line: field.value.slice(0, field.selectionStart).split("\n").length,
          });
          notice("Выбранная строка доступна группе");
        });
      $("#backReview").onclick = run(() => reviewRoom(target, pending));
    });
  $("#followRoom").onclick = () => {
    dialog(
      "Показ участника",
      '<pre id="followLines">Ожидаем выбор строки…</pre>' +
        button("endFollow", "Остановить просмотр"),
      "",
      null,
      true,
    );
    const dest = $("#followLines");
    $("#endFollow").onclick = () => modal.close();
    const watch = async () => {
      if (!valid() || !dest.isConnected || !modal.open) return;
      try {
        const reply = await post("read");
        if (valid() && dest.isConnected)
          dest.textContent = reply.active
            ? reply.path +
              " · v" +
              reply.rev +
              "\n" +
              reply.excerpt
                .map(
                  (x) =>
                    (x.line === reply.line ? "▶ " : "  ") +
                    x.line +
                    " " +
                    x.text,
                )
                .join("\n")
            : "Ожидаем выбор строки…";
      } catch {
        dest.textContent = "Показ недоступен";
        return;
      }
      setTimeout(watch, 2500);
    };
    watch();
  };
}

async function timelineView() {
  const { id, rev } = project;
  const valid = () => project?.id === id && project.rev === rev;
  const post = (action, target = rev) =>
    api(url("/room"), { rev, target, action, path: path || "" });
  const { rows } = await post("timeline");
  if (!valid()) return;
  const batches = [];
  for (const row of rows) {
    const last = batches.at(-1);
    if (
      !last ||
      last.at(-1).ts - row.ts > 300 ||
      last.at(-1).rev !== row.rev + 1
    )
      batches.push([row]);
    else last.push(row);
  }
  const row = (x) => `<div class="entry"><b>v${x.rev} · ${stamp(x.ts)}</b>
   <p>${
     x.folders
       ? Object.entries(x.folders)
           .map(([k, n]) => esc(k) + " × " + n)
           .join(" · ") || "Без правок"
       : "Предыдущий снимок удалён"
   }</p>
   <p class="${x.expires ? "warn" : ""}">${x.expires ? "При следующем сохранении будут удалены снимок и связанные данные. " : ""}Рецензий · ${x.reviews} ${x.presentation ? "· Идёт показ" : ""}</p>
   ${x.rev > 1 && x.folders ? `<button type="button" data-delta="${x.rev}">Разобрать правки v${x.rev}</button>` : ""}</div>`;
  dialog(
    "Активность по папкам",
    `<p>Последовательные сохранения с интервалом до пяти минут объединены. Раскройте нужную группу.</p>
  ${batches.map((batch) => `<details ${batch.some((x) => x.expires) ? "open" : ""}><summary>v${batch[0].rev} — v${batch.at(-1).rev} · ${batch.length} сохр.</summary>${batch.map(row).join("")}</details>`).join("")}`,
    "",
    null,
    true,
  );
  for (const btn of modal.querySelectorAll("[data-delta]"))
    btn.onclick = async () => {
      const target = +btn.dataset.delta;
      try {
        const { changes } = await post("changes", target);
        if (!valid() || !btn.isConnected) return;
        const render = () =>
          changes
            .filter((x) => !$("#hideIndent").checked || !x.indent)
            .map(
              (
                x,
              ) => `<div class="entry"><b>${esc(x.path)} · ${x.indent ? "Отступы или переносы строк" : x.kind}</b>
      ${(x.moves || []).map(([a, b, n]) => `<p>Совпадает блок из ${n} строк · ${a} → ${b}</p>`).join("")}</div>`,
            )
            .join("") || "Нет отличий при выбранном фильтре";
        dialog(
          "Правки v" + target,
          `<label><input type="checkbox" id="hideIndent">Скрыть файлы, в которых менялись только отступы или переносы</label>
      <p class="warn">В Python, YAML и других языках отступы могут менять смысл. Сдвиг блока возможен и при вставке строк выше.</p><div id="deltas"></div>
      ${writable() && changes.some((x) => x.path === path && x.kind === "Изменён") ? `<button type="button" id="invertFile">Предпросмотр отмены в ${esc(path)}</button>` : ""}`,
          "",
          null,
          true,
        );
        $("#hideIndent").onchange = () => ($("#deltas").innerHTML = render());
        $("#hideIndent").onchange();
        if ($("#invertFile"))
          $("#invertFile").onclick = async () => {
            const current = path;
            try {
              const { text } = await post("inverse", target);
              if (valid() && path === current) await proposal(text);
            } catch (e) {
              notice(e.message);
            }
          };
      } catch (e) {
        notice(e.message);
      }
    };
}
