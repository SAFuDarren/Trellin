/**
 * Readable presentation for checker-wrapped Lean statements (#155).
 *
 * Presentation only: never alters stored text or verification hashes.
 * Only strips wrappers added by `general_lean._implication` / `lean_parameters.scoped_term`
 * (each part wrapped as `(\n...\n)` with optional leading `∀ (...), ` binder prefix),
 * keeping every parenthesis that affects Lean parsing or meaning.
 */

const ANTECEDENT_LOOSE_KEYWORDS = new Set(["forall", "exists", "fun", "let", "have", "match", "if", "do", "by"]);

function isIdentChar(ch: string | undefined): boolean {
  if (!ch) return false;
  return /[A-Za-z0-9_?!']/.test(ch);
}

/**
 * Scan Lean text while skipping string literals, char literals, `--` line comments,
 * and nested `/- ... -/` block comments. Calls `visit(index, depth)` for every
 * non-comment, non-literal character with the bracket depth BEFORE processing `text[index]`.
 * Returning `false` from `visit` stops scanning early.
 */
function scanLean(text: string, visit: (index: number, depth: number) => boolean | void): void {
  let depth = 0;
  let i = 0;
  const n = text.length;
  while (i < n) {
    const ch = text[i]!;
    const next = text[i + 1];

    // Line comment: -- ... \n
    if (ch === "-" && next === "-") {
      i += 2;
      while (i < n && text[i] !== "\n") i += 1;
      continue;
    }

    // Nested block comment: /- ... -/
    if (ch === "/" && next === "-") {
      let commentDepth = 1;
      i += 2;
      while (i < n && commentDepth > 0) {
        if (text[i] === "/" && text[i + 1] === "-") {
          commentDepth += 1;
          i += 2;
        } else if (text[i] === "-" && text[i + 1] === "/") {
          commentDepth -= 1;
          i += 2;
        } else {
          i += 1;
        }
      }
      continue;
    }

    // Double-quoted string literal
    if (ch === '"') {
      i += 1;
      while (i < n) {
        if (text[i] === "\\") {
          i += 2;
          continue;
        }
        if (text[i] === '"') {
          i += 1;
          break;
        }
        i += 1;
      }
      continue;
    }

    // Character literal (only when not a prime suffix on an identifier like x')
    if (ch === "'" && !isIdentChar(text[i - 1])) {
      if (next === "\\" && i + 3 < n && text[i + 3] === "'") {
        i += 4;
        continue;
      }
      if (next && next !== "'" && next !== "\n" && text[i + 2] === "'") {
        i += 3;
        continue;
      }
    }

    if (visit(i, depth) === false) return;

    if (ch === "(" || ch === "[" || ch === "{" || ch === "⦃") {
      depth += 1;
    } else if (ch === ")" || ch === "]" || ch === "}" || ch === "⦄") {
      depth = Math.max(0, depth - 1);
    }
    i += 1;
  }
}

/**
 * Unwrap a single checker block `(\n...\n)` or `(\r\n...\r\n)` only when the opening `(`
 * at index 0 matches the closing `)` at the very end of the string.
 */
function unwrapSingleCheckerBlock(text: string): string | null {
  let openEnd = -1;
  if (text.startsWith("(\r\n")) openEnd = 3;
  else if (text.startsWith("(\n")) openEnd = 2;
  else return null;

  let closeStart = -1;
  if (text.endsWith("\r\n)")) closeStart = text.length - 3;
  else if (text.endsWith("\n)")) closeStart = text.length - 2;
  else return null;

  if (closeStart < openEnd) return null;

  let matchedEnd = -1;
  scanLean(text, (index, depth) => {
    if (index > 0 && depth === 0) {
      // Top-level returned to 0 before the end of text -> not a whole-text wrapper.
      matchedEnd = -2;
      return false;
    }
    if (index === text.length - 1 && depth === 1 && text[index] === ")") {
      matchedEnd = index;
    }
  });

  if (matchedEnd !== text.length - 1) return null;
  return text.slice(openEnd, closeStart);
}

/** Repeatedly unwrap whole checker `(\n...\n)` wrappers (never touches single-line parens). */
function unwrapCheckerBlock(text: string): string | null {
  let current = unwrapSingleCheckerBlock(text);
  if (current === null) return null;
  while (true) {
    const deeper = unwrapSingleCheckerBlock(current);
    if (deeper === null) return current;
    current = deeper;
  }
}

/**
 * Split a checker-formatted implication chain `(\n...\n) → (\n...\n)` at top-level ` → `.
 * Returns the unwrapped segments only when EVERY segment is a checker-wrapped block.
 */
function splitCheckerChain(text: string): string[] | null {
  const splitPoints: number[] = [];
  scanLean(text, (index, depth) => {
    if (depth === 0 && text.startsWith(" → ", index)) {
      splitPoints.push(index);
    }
  });

  const segments: string[] = [];
  let start = 0;
  for (const pos of splitPoints) {
    segments.push(text.slice(start, pos));
    start = pos + 3;
  }
  segments.push(text.slice(start));

  const unwrapped: string[] = [];
  for (const segment of segments) {
    const inner = unwrapCheckerBlock(segment);
    if (inner === null) return null;
    unwrapped.push(inner);
  }
  return unwrapped;
}

/**
 * Extract a leading binder prefix of the form `∀ (a : T) (b : U), ` (produced by
 * `lean_parameters.prefix`). Returns null unless the binder groups are balanced
 * and immediately followed by `, `.
 */
function extractBinderPrefix(text: string): { prefix: string; rest: string } | null {
  let start = 0;
  if (text.startsWith("∀ ")) start = 2;
  else if (text.startsWith("forall ")) start = 7;
  else return null;

  let commaIndex = -1;
  let sawBinderGroup = false;
  let valid = true;

  scanLean(text, (index, depth) => {
    if (index < start) return;
    if (depth === 0) {
      const ch = text[index]!;
      if (ch === ",") {
        commaIndex = index;
        return false;
      }
      if (ch === "(" || ch === "{" || ch === "[" || ch === "⦃") {
        sawBinderGroup = true;
        return;
      }
      if (ch === " " || ch === "\t") return;
      // Only accept explicit grouped binders before `, ` (matching lean_parameters.prefix).
      valid = false;
      return false;
    }
  });

  if (!valid || !sawBinderGroup || commaIndex < 0) return null;
  if (text[commaIndex + 1] !== " ") return null;
  return {
    prefix: text.slice(0, commaIndex + 1),
    rest: text.slice(commaIndex + 2),
  };
}

/**
 * Return true if an antecedent inside `A → B` needs parentheses to preserve Lean 4 precedence.
 * `→` is right-associative (prec 25), `↔` binds looser (prec 20), and prefix binders/keywords
 * (`∀`, `∃`, `fun`, `let`, etc.) extend through the rest of the expression.
 */
function needsAntecedentParens(part: string): boolean {
  if (part.includes("\n")) return true;
  let needs = false;
  scanLean(part, (index, depth) => {
    if (depth !== 0) return;
    const ch = part[index]!;
    if (ch === "→" || ch === "↔" || ch === "∀" || ch === "∃" || ch === "λ") {
      needs = true;
      return false;
    }
    if (part.startsWith("->", index) || part.startsWith("<->", index)) {
      needs = true;
      return false;
    }
    if (/[a-z]/.test(ch) && !isIdentChar(part[index - 1])) {
      let end = index + 1;
      while (end < part.length && isIdentChar(part[end])) end += 1;
      if (ANTECEDENT_LOOSE_KEYWORDS.has(part.slice(index, end))) {
        needs = true;
        return false;
      }
    }
  });
  return needs;
}

/**
 * Return true if the final goal inside `H → G` needs parentheses to preserve Lean 4 precedence.
 * In Lean 4, `↔` (prec 20) binds looser than `→` (prec 25), so `H → (P ↔ Q)` differs from `H → P ↔ Q`.
 */
function needsGoalParens(part: string): boolean {
  let needs = false;
  scanLean(part, (index, depth) => {
    if (depth !== 0) return;
    if (part[index] === "↔" || part.startsWith("<->", index)) {
      needs = true;
      return false;
    }
  });
  return needs;
}

function indentLines(text: string, prefix: string): string {
  return text
    .split("\n")
    .map((line) => (line.length > 0 ? prefix + line : line))
    .join("\n");
}

function formatPart(part: string, wrap: boolean): string {
  if (!wrap) return part;
  if (part.includes("\n")) return `(\n${part}\n)`;
  return `(${part})`;
}

/**
 * Render a stored Lean statement readably by removing only whole checker-added `(\n...\n)`
 * wrappers (with optional `lean_parameters.prefix` binders) while preserving meaning.
 * Returns `raw` unchanged whenever no checker wrapper is present.
 */
export function formatLeanStatement(raw: string): string {
  if (!raw) return raw;

  const direct = splitCheckerChain(raw);
  if (direct) return formatParts(direct, null);

  const prefixed = extractBinderPrefix(raw);
  if (prefixed) {
    const body = splitCheckerChain(prefixed.rest);
    if (body) return formatParts(body, prefixed.prefix);
  }

  return raw;
}

function formatParts(parts: string[], binderPrefix: string | null): string {
  if (parts.length === 1) {
    const body = parts[0]!;
    if (!binderPrefix) return body;
    return body.includes("\n") ? `${binderPrefix}\n${indentLines(body, "  ")}` : `${binderPrefix} ${body}`;
  }

  const formatted = parts.map((part, index) => {
    const isGoal = index === parts.length - 1;
    const wrap = isGoal ? needsGoalParens(part) : needsAntecedentParens(part);
    return formatPart(part, wrap);
  });
  const joined = formatted.join(" →\n");
  return binderPrefix ? `${binderPrefix}\n${indentLines(joined, "  ")}` : joined;
}
