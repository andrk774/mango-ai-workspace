"use strict";
const crypto = require("node:crypto");
function verifiedRange(text, data) {
  if (
    data?.format !== "mango-selection-v1" ||
    crypto.createHash("sha256").update(text).digest("hex") !== data.digest ||
    !Number.isSafeInteger(data.start) ||
    !Number.isSafeInteger(data.end) ||
    data.start < 0 ||
    data.start > data.end ||
    data.end > text.length
  )
    throw Error("Проверьте версию файла и границы выделения");
  return [data.start, data.end];
}
exports.verifiedRange = verifiedRange;
exports.activate = (ctx) => {
  const v = require("vscode");
  ctx.subscriptions.push(
    v.commands.registerCommand("mango.select", async () => {
      try {
        const raw = await v.env.clipboard.readText(),
          editor = v.window.activeTextEditor;
        if (raw.length > 1024 || !editor)
          throw Error("Откройте соответствующую рабочую копию");
        const [start, end] = verifiedRange(
          editor.document.getText(),
          JSON.parse(raw),
        );
        editor.selection = new v.Selection(
          editor.document.positionAt(start),
          editor.document.positionAt(end),
        );
        editor.revealRange(editor.selection);
      } catch (e) {
        v.window.showErrorMessage(
          "Проверьте версию файла и данные выделения Mango",
        );
      }
    }),
  );
};
