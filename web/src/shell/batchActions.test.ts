// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import { runBatchPerItem, summarizeBatchOutcomes } from "./batchActions";

describe("batchActions (#248)", () => {
  it("keeps successful outcomes on partial failure and exposes failed IDs for retry", async () => {
    const applied = new Set<string>();
    let failSecond = true;

    const worker = async (id: string) => {
      if (id === "b" && failSecond) throw new Error("Conflict");
      applied.add(id);
    };
    const labelOf = (id: string) => `Item ${id.toUpperCase()}`;

    const firstOutcomes = await runBatchPerItem(["a", "b", "c"], labelOf, worker);
    const first = summarizeBatchOutcomes("pin", "Pin selected", firstOutcomes, () => {
      for (const outcome of firstOutcomes) {
        if (outcome.status === "succeeded") applied.delete(outcome.id);
      }
    });

    expect(first.succeeded).toBe(2);
    expect(first.failed).toBe(1);
    expect(first.skipped).toBe(0);
    expect(first.failedIds).toEqual(["b"]);
    expect([...applied].sort()).toEqual(["a", "c"]);
    expect(first.outcomes.find((o) => o.id === "b")?.error).toBe("Conflict");

    // Retrying only failedIds succeeds without re-running succeeded items.
    failSecond = false;
    const retryOutcomes = await runBatchPerItem(first.failedIds, labelOf, worker);
    const retry = summarizeBatchOutcomes("pin", "Pin selected", retryOutcomes);
    expect(retry.succeeded).toBe(1);
    expect(retry.failed).toBe(0);
    expect([...applied].sort()).toEqual(["a", "b", "c"]);

    // Undo reverts only the originally succeeded items from the first run.
    first.undo?.();
    expect([...applied]).toEqual(["b"]);
  });

  it("omits undo when no items succeeded", () => {
    const result = summarizeBatchOutcomes(
      "pin",
      "Pin selected",
      [
        { id: "a", status: "skipped" },
        { id: "b", status: "failed", error: "Offline" },
      ],
      () => {
        throw new Error("should not be exposed");
      },
    );
    expect(result.succeeded).toBe(0);
    expect(result.failed).toBe(1);
    expect(result.skipped).toBe(1);
    expect(result.undo).toBeUndefined();
  });
});
