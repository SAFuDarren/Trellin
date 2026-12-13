import { relative, sep } from "node:path";
import { fileURLToPath, URL } from "node:url";
import legacy from "./interface-legacy.json" with { type: "json" };

const root = fileURLToPath(new URL("../", import.meta.url));

// Keep exceptions local to a file and kind of violation. A migration must retire its allowance.
export function budget(filename) {
  const file = relative(root, filename).split(sep).join("/");
  const remaining = new Map(Object.entries(legacy[file] ?? {}));
  return {
    file,
    use(key) {
      const count = remaining.get(key) ?? 0;
      if (count <= 0) return false;
      if (count === 1) remaining.delete(key);
      else remaining.set(key, count - 1);
      return true;
    },
    unused() {
      if (remaining.size === 0) return;
      const keys = Array.from(remaining, ([key, count]) => key + " × " + count);
      return "Remove unused exceptions from scripts/interface-legacy.json for " + file + ": " + keys.join(", ");
    },
  };
}
