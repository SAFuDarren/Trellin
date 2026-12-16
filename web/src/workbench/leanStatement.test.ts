import { describe, expect, it } from "vitest";
import { formatLeanStatement } from "./leanStatement";

describe("formatLeanStatement", () => {
  it("removes the checker wrapper from a single-goal statement", () => {
    const raw = "(\n∀ a b : Nat, a = b → b = a\n)";
    expect(formatLeanStatement(raw)).toBe("∀ a b : Nat, a = b → b = a");
  });

  it("handles CRLF checker wrappers and nested checker wrappers", () => {
    expect(formatLeanStatement("(\r\n∀ a : Nat, a = a\r\n)")).toBe("∀ a : Nat, a = a");
    expect(formatLeanStatement("(\n(\n∀ a : Nat, a = a\n)\n)")).toBe("∀ a : Nat, a = a");
  });

  it("preserves meaningful inner parentheses when stripping the whole checker wrapper", () => {
    expect(formatLeanStatement("(\n(a + b) * c = d\n)")).toBe("(a + b) * c = d");
    expect(formatLeanStatement("(\n(a = b) → (b = a)\n)")).toBe("(a = b) → (b = a)");
    expect(formatLeanStatement("(\n(a, b) = (b, a)\n)")).toBe("(a, b) = (b, a)");
  });

  it("places each hypothesis on its own line in multi-hypothesis statements", () => {
    const raw = "(\nn > 0\n) → (\nm > 0\n) → (\nn + m > 0\n)";
    expect(formatLeanStatement(raw)).toBe("n > 0 →\nm > 0 →\nn + m > 0");
  });

  it("keeps parentheses around antecedents that bind looser than or associate with arrow", () => {
    expect(formatLeanStatement("(\na = b → b = a\n) → (\nc = c\n)")).toBe("(a = b → b = a) →\nc = c");
    expect(formatLeanStatement("(\n∀ x : Nat, x = x\n) → (\n0 = 0\n)")).toBe("(∀ x : Nat, x = x) →\n0 = 0");
    expect(formatLeanStatement("(\nP ↔ Q\n) → (\nR\n)")).toBe("(P ↔ Q) →\nR");
    expect(formatLeanStatement("(\nexists x, P x\n) → (\nQ\n)")).toBe("(exists x, P x) →\nQ");
  });

  it("does not mistake identifiers containing keyword prefixes for binders", () => {
    expect(formatLeanStatement("(\nforall_pos n\n) → (\nletter_eq n\n)")).toBe("forall_pos n →\nletter_eq n");
  });

  it("keeps parentheses around a final goal containing top-level iff", () => {
    expect(formatLeanStatement("(\nh : True\n) → (\nP ↔ Q\n)")).toBe("h : True →\n(P ↔ Q)");
    // Right-associative arrow or universal quantifier in final goal needs no outer parens.
    expect(formatLeanStatement("(\nn > 0\n) → (\n∀ m : Nat, m + n > 0\n)")).toBe("n > 0 →\n∀ m : Nat, m + n > 0");
  });

  it("formats binder-prefixed single-goal and multi-hypothesis statements", () => {
    expect(formatLeanStatement("∀ (a : Nat) (b : Nat), (\na = b → b = a\n)")).toBe(
      "∀ (a : Nat) (b : Nat), a = b → b = a",
    );
    expect(formatLeanStatement("∀ (f : (Nat → Nat)), (\nf 0 = 0\n)")).toBe("∀ (f : (Nat → Nat)), f 0 = 0");
    expect(formatLeanStatement("∀ (n : Nat) (m : Nat), (\nn > 0\n) → (\nm > 0\n) → (\nn + m > 0\n)")).toBe(
      "∀ (n : Nat) (m : Nat),\n  n > 0 →\n  m > 0 →\n  n + m > 0",
    );
  });

  it("ignores parentheses inside strings, comments, and prime identifiers", () => {
    const withPrime = "(\n∀ x' : Nat, x' = x'\n)";
    expect(formatLeanStatement(withPrime)).toBe("∀ x' : Nat, x' = x'");

    const withCommentAndString = '(\n-- closing ) in comment\n/- nested /- ) -/ -/\n"hello )" = "hello )"\n)';
    expect(formatLeanStatement(withCommentAndString)).toBe(
      '-- closing ) in comment\n/- nested /- ) -/ -/\n"hello )" = "hello )"',
    );
  });

  it("leaves non-checker statements and meaningful wrappers completely untouched", () => {
    const unchanged = [
      "∀ n : Nat, n = 0 + n",
      "(a + b) * c = d",
      "(∀ n, 0 + n = n) → (∀ n, n + 0 = n) → ∀ n, n = 0 + n",
      "(a, b)",
      "_root_.Not (\n(\n0 = 1\n)\n)",
      "(\na = b\n) + (\nc = d\n)",
    ];
    for (const sample of unchanged) {
      expect(formatLeanStatement(sample)).toBe(sample);
    }
  });
});
