import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { resolve } from "node:path";
import { test } from "node:test";
import { ESLint } from "eslint";
import stylelint from "stylelint";
import legacy from "./interface-legacy.json" with { type: "json" };
import { budget } from "./interface-budget.mjs";

const eslint = new ESLint();

async function violations(source, filePath = "src/pages/Example.tsx") {
  const [result] = await eslint.lintText(source, { filePath });
  assert.equal(result.fatalErrorCount, 0);
  return result.messages.filter((message) => message.ruleId === "workbench/interface");
}

async function styles(code, file = "src/features/demo.css") {
  const { results } = await stylelint.lint({ code, codeFilename: resolve(file) });
  return results[0].warnings.map(({ text }) => text);
}

test("use shared controls outside ui, including for menus and popovers", async () => {
  const native = "<><button /><select /><div popover /><div role='menu' /><div role='listbox' /></>";
  assert.equal((await violations(native)).length, 5);
  assert.deepEqual(await violations(native, "src/ui/Picker.tsx"), []);
  assert.deepEqual(await violations('<Popover className="project-canvas-popover" />'), []);
  assert.equal((await violations("// trellin-native:   \n<button />")).length, 1);
  assert.deepEqual(await violations("<>{/* trellin-native: browser picker */}<select /></>"), []);
  assert.deepEqual(await violations("<>\n  {/* trellin-native: browser picker */}\n  <select />\n</>"), []);
  assert.deepEqual(await violations("// trellin-native: file picker needs a native trigger\n<button />"), []);
});

test("a new native control in a legacy file exceeds the count, removing one retires it", async () => {
  const file = Object.keys(legacy).find((key) => legacy[key].button === 1 && Object.keys(legacy[key]).length === 1);
  if (!file) return;
  assert.deepEqual(await violations("<button />", file), []);
  const [added] = await violations("<><button /><button /></>", file);
  assert.match(added.message, /exceeds its legacy count/);
  const [removed] = await violations("<SharedButton />", file);
  assert.match(removed.message, /Remove unused exceptions/);
});

test("wheel handling and camera arithmetic belong to the canvas", async () => {
  const gestures = `
    window.addEventListener("wheel", zoom);
    const view = <section onWheel={zoom} onWheelCapture={pan} />;
    const x = camera.x + dx;
    const k = start.camera.k * scale;
    camera.x += dx;
    canvas.onwheel = zoom;`;
  assert.equal((await violations(gestures)).length, 7);
  assert.deepEqual(await violations(gestures, "src/canvas/Stage.tsx"), []);
  assert.deepEqual(await violations('window.addEventListener("resize", fit); const x = point.x + dx;'), []);
  assert.equal((await violations("addEventListener('wheel', zoom)", "src/ui/Map.tsx")).length, 1);
});

test("style checks reject literal colours, type, layers and corners, including fallbacks", async () => {
  const warnings = await styles(`.demo {
    color: #fff; background: linear-gradient(red, var(--ink)); border: 1px solid rgb(1 2 3);
    font-size: 12px; z-index: 8; border-radius: 5px; border-start-end-radius: var(--radius-card, 3px);
    box-shadow: 0 0 1px var(--edge, #333);
  }`);
  assert.equal(warnings.length, 8);
  for (const warning of warnings) assert.match(warning, /Use .*token/);
  assert.deepEqual(
    await styles(`.demo {
    color: var(--ink); background: color-mix(in srgb, var(--main) 50%, transparent);
    font-size: var(--type-body-size); z-index: var(--layer-dialog); border-radius: var(--radius-card) 0;
    background-image: url("#fff"); content: "red"; animation-name: orange;
  }`),
    [],
  );
});

test("only root token declarations in the shared stylesheets may define literal colours", async () => {
  const code = ':root { --ink: #222 } :root[data-theme="dark"] { --ink: #eee } .action { color: #222 }';
  assert.equal((await styles(code, "src/styles/foundation.css")).filter((text) => text.includes("colour")).length, 1);
  assert.equal((await styles(code)).length, 3);
});

test("var(--math) is restricted to formula rules outside legacy allowances", async () => {
  assert.deepEqual(await styles(".formula { font-family: var(--math); }"), []);
  assert.deepEqual(await styles(".table .math { font-family: var(--math); }"), []);
  assert.deepEqual(await styles(".formula { font: var(--type-body-size) var(--math); }"), []);
  const warnings = await styles(".card-title { font-family: var(--math); } .entry { font: 16px/1.4 var(--math); }");
  assert.equal(warnings.length, 2);
  for (const warning of warnings) {
    assert.match(warning, /var\(--math\)/);
    assert.match(warning, /var\(--sans\)/);
    assert.match(warning, /var\(--mono\)/);
  }
});

test("legacy allowances are finite, file-specific and retired when no longer used", () => {
  for (const [file, limits] of Object.entries(legacy)) {
    assert.ok(existsSync(file), "Remove the allowance for deleted file " + file);
    const current = budget(resolve(file));
    assert.match(current.unused(), /Remove unused exceptions/);
    for (const [key, count] of Object.entries(limits)) {
      assert.ok(Number.isSafeInteger(count) && count > 0);
      for (let index = 0; index < count; index++) assert.ok(current.use(key));
      assert.equal(current.use(key), false);
      assert.equal(budget(resolve("src/new.tsx")).use(key), false);
    }
    assert.equal(current.unused(), undefined);
  }
});
