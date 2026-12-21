// SPDX-License-Identifier: Apache-2.0
/**
 * Shared optimistic mutation helper for reversible, local-first workbench actions (#229).
 *
 * Optimistic policy (B4, B7):
 * - MAY be optimistic (immediate cache update + rollback on error + Undo toast when reversible):
 *   - Project map layout edits: link, unlink, flip direction, move card, reset layout (`useProjectCanvas`).
 *   - Idea card moves and visibility toggles (`useProjectCanvasIdeas`, `useIdeaVisibility`).
 *   - Local-only layout resizing (`useLayout.ts`) and unsent composer drafts (`ConversationEditors.tsx`).
 * - MUST NOT be optimistic (server-confirmed only; show confirmation with View, never Undo):
 *   - Recorded decisions and append-only records: evidence review (`approve` / `return`),
 *     premise proposals/decisions, goal reviews, clarification decisions, theorem/lemma confirmations,
 *     Squad run approvals, source writebacks, and revision-checked server drafts (`expected_revision`).
 *   - Use standard `useMutation` + invalidation on success for those actions.
 *
 * Do not add ad hoc `onMutate` / `setQueryData` rollback logic for reversible actions listed above;
 * route them through `useOptimisticMutation`.
 */
import { useRef } from "react";
import { useMutation, useQueryClient, type QueryKey } from "@tanstack/react-query";

export type OptimisticContext<TData> = {
  key: QueryKey;
  serializedKey: string;
  previous: TData | undefined;
  seq: number;
};

export type OptimisticMutationOptions<TData, TVariables, TResult = TData> = {
  queryKey: QueryKey | ((variables: TVariables) => QueryKey);
  mutationFn: (variables: TVariables) => Promise<TResult>;
  optimisticUpdate: (current: TData | undefined, variables: TVariables) => TData | undefined;
  /** Map server reply to cached query data. Defaults to using the reply directly as `TData`. */
  applyResult?: (result: TResult, variables: TVariables, current: TData | undefined) => TData | undefined;
  /** Additional query keys to invalidate once the latest mutation settles. */
  invalidateKeys?: QueryKey[] | ((variables: TVariables) => QueryKey[]);
  /** If true (default), re-syncs `queryKey` with the server when the latest mutation settles. */
  invalidateOnSettle?: boolean;
  onSuccess?: (result: TResult, variables: TVariables, context: OptimisticContext<TData>) => void;
  onError?: (error: unknown, variables: TVariables, context: OptimisticContext<TData> | undefined) => void;
  onSettled?: (
    result: TResult | undefined,
    error: unknown | null,
    variables: TVariables,
    context: OptimisticContext<TData> | undefined,
  ) => void;
};

function resolveKey<TVariables>(
  key: QueryKey | ((variables: TVariables) => QueryKey),
  variables: TVariables,
): QueryKey {
  return typeof key === "function" ? key(variables) : key;
}

/**
 * Applies an optimistic cache update synchronously, guards against out-of-order
 * concurrent responses with a per-key sequence counter, rolls back on failure,
 * and invalidates on settle.
 */
export function useOptimisticMutation<TData, TVariables, TResult = TData>(
  options: OptimisticMutationOptions<TData, TVariables, TResult>,
) {
  const queries = useQueryClient();
  const latestSeq = useRef(new Map<string, number>());
  const prepared = useRef<OptimisticContext<TData>[]>([]);
  const optionsRef = useRef(options);
  optionsRef.current = options;

  function applyOptimistic(variables: TVariables): OptimisticContext<TData> {
    const currentOptions = optionsRef.current;
    const key = resolveKey(currentOptions.queryKey, variables);
    const serializedKey = JSON.stringify(key);
    const seq = (latestSeq.current.get(serializedKey) ?? 0) + 1;
    latestSeq.current.set(serializedKey, seq);

    // Cancel in-flight fetches without delaying the synchronous optimistic paint.
    void queries.cancelQueries({ queryKey: key, exact: true });
    const previous = queries.getQueryData<TData>(key);
    const next = currentOptions.optimisticUpdate(previous, variables);
    if (next !== undefined) queries.setQueryData<TData>(key, next);
    return { key, serializedKey, previous, seq };
  }

  const mutation = useMutation<TResult, unknown, TVariables, OptimisticContext<TData>>({
    mutationFn: (variables) => optionsRef.current.mutationFn(variables),
    onMutate: (variables) => prepared.current.shift() ?? applyOptimistic(variables),
    onSuccess: (result, variables, context) => {
      const currentOptions = optionsRef.current;
      if (context && latestSeq.current.get(context.serializedKey) === context.seq) {
        const current = queries.getQueryData<TData>(context.key);
        const next = currentOptions.applyResult
          ? currentOptions.applyResult(result, variables, current)
          : (result as unknown as TData);
        if (next !== undefined) queries.setQueryData<TData>(context.key, next);
      }
      currentOptions.onSuccess?.(result, variables, context);
    },
    onError: (error, variables, context) => {
      const currentOptions = optionsRef.current;
      if (context && latestSeq.current.get(context.serializedKey) === context.seq) {
        queries.setQueryData<TData | undefined>(context.key, context.previous);
        void queries.invalidateQueries({ queryKey: context.key, exact: true });
      }
      currentOptions.onError?.(error, variables, context);
    },
    onSettled: (result, error, variables, context) => {
      const currentOptions = optionsRef.current;
      const isLatest = Boolean(context && latestSeq.current.get(context.serializedKey) === context.seq);
      if (context && isLatest) {
        const invalidateTarget = currentOptions.invalidateOnSettle ?? true;
        if (invalidateTarget && !error) {
          void queries.invalidateQueries({ queryKey: context.key, exact: true });
        }
        const extras =
          typeof currentOptions.invalidateKeys === "function"
            ? currentOptions.invalidateKeys(variables)
            : currentOptions.invalidateKeys;
        if (extras?.length) {
          for (const extraKey of extras) void queries.invalidateQueries({ queryKey: extraKey });
        }
      }
      currentOptions.onSettled?.(result, error, variables, context);
    },
  });

  const mutate: typeof mutation.mutate = (variables, callOptions) => {
    prepared.current.push(applyOptimistic(variables));
    mutation.mutate(variables, callOptions);
  };
  const mutateAsync: typeof mutation.mutateAsync = (variables, callOptions) => {
    prepared.current.push(applyOptimistic(variables));
    return mutation.mutateAsync(variables, callOptions);
  };
  return { ...mutation, mutate, mutateAsync };
}
