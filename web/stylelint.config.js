import colors from "color-name";
import parse from "postcss-value-parser";
import stylelint from "stylelint";
import { budget } from "./scripts/interface-budget.mjs";

const ruleName = "workbench/design-tokens";
const tokenSheets = new Set(["src/styles/foundation.css", "src/styles/workbench.css"]);
const themeRoot = /^:root(?:\[data-theme=["']?(?:light|dark)["']?\])?$/;
const literalColour = /^(?:rgba?|hsla?|hwb|(?:ok)?l(?:ab|ch)|color|device-cmyk)$/i;

function tokenKind(prop, value) {
  const size = prop === "font-size" || prop === "z-index" || /^border(?:-\w+-\w+)?-radius$/.test(prop);
  let kind;
  parse(value).walk((node) => {
    if (node.type === "function") {
      if (node.value.toLowerCase() === "url") return false;
      if (literalColour.test(node.value)) kind = "colour";
    }
    if (node.type !== "word") return;
    const word = node.value.toLowerCase();
    if (
      word.startsWith("#") ||
      (Object.hasOwn(colors, word) &&
        /^(?:--|.*color|background|border|.*shadow|outline|fill|stroke|text-decoration|column-rule)/.test(prop))
    )
      kind = "colour";
    if (word === "0" && prop.endsWith("-radius")) return;
    if (size && !word.startsWith("--") && !["inherit", "unset", "initial", "revert", "auto"].includes(word)) {
      kind = prop;
    }
  });
  return kind;
}

const formulaSelector = /(?:^|[\s>+~,(])\.(?:formula|math)(?=$|[\s>+~,):.[])/;

function usesMathToken(prop, value) {
  if (prop !== "font-family" && prop !== "font") return false;
  let found = false;
  parse(value).walk((node) => {
    if (node.type === "function" && node.value.toLowerCase() === "var") {
      const first = node.nodes.find((child) => child.type === "word");
      if (first?.value === "--math") found = true;
    }
  });
  return found;
}

function isFormulaRole(selector = "") {
  return selector
    .split(",")
    .map((part) => part.trim())
    .every((part) => part.length > 0 && formulaSelector.test(part));
}

const rule = () => (root, result) => {
  const limits = budget(root.source.input.file);
  function report(node, message) {
    stylelint.utils.report({ node, result, ruleName, message });
  }
  root.walkDecls((decl) => {
    const { prop, value } = decl;
    if (prop.startsWith("--") && tokenSheets.has(limits.file) && themeRoot.test(decl.parent.selector)) return;
    const lowered = prop.toLowerCase();
    const key = prop + ": " + value;
    const kind = tokenKind(lowered, value);
    if (kind && !limits.use(key))
      report(decl, `[${key}] Use a shared ${kind} token with var(--…) from the root theme.`);
    if (usesMathToken(lowered, value) && !isFormulaRole(decl.parent.selector) && !limits.use(key))
      report(
        decl,
        `[${key}] Use var(--math) only for formula rules (.formula or .math). Use var(--sans) for interface text or var(--mono) for code and Lean.`,
      );
  });
  const message = limits.unused();
  if (message) report(root, message);
};

rule.ruleName = ruleName;
export default {
  plugins: [stylelint.createPlugin(ruleName, rule)],
  rules: { [ruleName]: true },
};
