// Run only in a disposable VS Code profile and desktop. Uses its clipboard.
"use strict";
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const vscode = require("vscode");

exports.run = async () => {
  const doc = await vscode.workspace.openTextDocument({
    content: "Mango 🥭\nстрока 2\n",
  });
  const editor = await vscode.window.showTextDocument(doc);
  const text = doc.getText();
  const start = text.indexOf("🥭");
  const end = text.indexOf(" 2");
  const data = {
    format: "mango-selection-v1",
    digest: crypto.createHash("sha256").update(text).digest("hex"),
    start,
    end,
  };
  const select = async (request) => {
    await vscode.env.clipboard.writeText(JSON.stringify(request));
    await vscode.commands.executeCommand("mango.select");
  };
  await select(data);
  assert.equal(doc.getText(editor.selection), text.slice(start, end));
  await select({ ...data, digest: "1".repeat(64), start: 0 });
  assert.equal(doc.getText(editor.selection), text.slice(start, end));
  await select({ ...data, end: text.length + 1 });
  assert.equal(doc.getText(editor.selection), text.slice(start, end));
  await vscode.env.clipboard.writeText("");
  console.log("PASS Mango VS Code integration · UTF-16, digest, bounds");
};
