// SPDX-License-Identifier: Apache-2.0

export type BatchOutcomeStatus = "succeeded" | "failed" | "skipped";

export type BatchOutcome = {
  id: string;
  label?: string;
  status: BatchOutcomeStatus;
  error?: string;
};

export type BatchRunResult = {
  actionId: string;
  actionLabel: string;
  outcomes: BatchOutcome[];
  succeeded: number;
  failed: number;
  skipped: number;
  failedIds: string[];
  undo?: () => void;
};

export type BatchAction = {
  id: string;
  label: string;
  destructive?: boolean;
  execute: (
    ids: readonly string[],
  ) => Promise<{ outcomes: BatchOutcome[]; undo?: () => void }> | { outcomes: BatchOutcome[]; undo?: () => void };
};

export function summarizeBatchOutcomes(
  actionId: string,
  actionLabel: string,
  outcomes: readonly BatchOutcome[],
  undo?: () => void,
): BatchRunResult {
  let succeeded = 0;
  let failed = 0;
  let skipped = 0;
  const failedIds: string[] = [];
  for (const outcome of outcomes) {
    if (outcome.status === "succeeded") succeeded++;
    else if (outcome.status === "failed") {
      failed++;
      failedIds.push(outcome.id);
    } else {
      skipped++;
    }
  }
  return {
    actionId,
    actionLabel,
    outcomes: [...outcomes],
    succeeded,
    failed,
    skipped,
    failedIds,
    undo: succeeded > 0 ? undo : undefined,
  };
}

/**
 * Execute an item-level mutation across selected IDs using `Promise.allSettled`
 * so a single failure never reverts or hides already-succeeded items.
 */
export async function runBatchPerItem(
  ids: readonly string[],
  labelOf: (id: string) => string,
  worker: (id: string) => Promise<void> | void,
): Promise<BatchOutcome[]> {
  const settled = await Promise.allSettled(ids.map((id) => Promise.resolve().then(() => worker(id))));
  return settled.map((result, index) => {
    const id = ids[index]!;
    if (result.status === "fulfilled") {
      return { id, label: labelOf(id), status: "succeeded" as const };
    }
    const reason = result.reason;
    const error = reason instanceof Error ? reason.message : String(reason ?? "Unknown error");
    return { id, label: labelOf(id), status: "failed" as const, error };
  });
}
