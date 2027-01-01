import { budget } from "./interface-budget.mjs";

function property(node) {
  if (node.type !== "MemberExpression") return;
  return node.computed ? node.property.value : node.property.name;
}

function cameraCoordinate(node) {
  return (
    ["x", "y", "k", "scale", "zoom"].includes(property(node)) &&
    (node.object.name === "camera" || property(node.object) === "camera")
  );
}

function popup(node) {
  return node.attributes.some(({ name, value }) => {
    const literal = value?.value ?? value?.expression?.value;
    return name?.name === "popover" || (name?.name === "role" && ["menu", "listbox"].includes(literal));
  });
}

function nativeReason(source, node) {
  let before = source.getTokenBefore(node, { includeComments: true });
  while (before?.type === "JSXText" && /^\s+$/.test(before.value)) {
    before = source.getTokenBefore(before, { includeComments: true });
  }
  // A comment inside JSX is wrapped in its own expression container.
  if (before?.value === "}") before = source.getTokenBefore(before, { includeComments: true });
  return before && ["Line", "Block"].includes(before.type) && /^\s*trellin-native:\s*\S/.test(before.value);
}

export default {
  meta: { type: "problem", schema: [] },
  create(context) {
    const limits = budget(context.filename);
    const canvas = limits.file.startsWith("src/canvas/");
    function report(node, key, advice) {
      if (!limits.use(key)) context.report({ node, message: `[${key}] This file exceeds its legacy count. ${advice}` });
    }
    function gesture(node, key) {
      if (!canvas) report(node, key, "Use src/canvas/ for camera math and wheel handling.");
    }
    return {
      JSXOpeningElement(node) {
        if (limits.file.startsWith("src/ui/") || node.name.type !== "JSXIdentifier") return;
        const name = node.name.name;
        if (!/^[a-z]/.test(name)) return;
        const key = ["button", "select"].includes(name) ? name : popup(node) ? "popover" : null;
        if (!key || nativeReason(context.sourceCode, node)) return;
        report(
          node,
          key,
          "Use a shared control in src/ui/ or FloatingControls. Explain a native exception immediately before the element with /* trellin-native: reason */.",
        );
      },
      JSXAttribute(node) {
        if (["onWheel", "onWheelCapture"].includes(node.name.name)) gesture(node, "wheel");
      },
      CallExpression(node) {
        const name = node.callee.name ?? property(node.callee);
        if (name === "addEventListener" && node.arguments[0]?.value === "wheel") gesture(node, "wheel");
      },
      AssignmentExpression(node) {
        if (property(node.left) === "onwheel") gesture(node, "wheel");
        if (node.operator !== "=" && cameraCoordinate(node.left)) gesture(node, "camera");
      },
      BinaryExpression(node) {
        if (
          ["+", "-", "*", "/", "**", "%"].includes(node.operator) &&
          (cameraCoordinate(node.left) || cameraCoordinate(node.right))
        )
          gesture(node, "camera");
      },
      "Program:exit"(node) {
        const message = limits.unused();
        if (message) context.report({ node, message });
      },
    };
  },
};
