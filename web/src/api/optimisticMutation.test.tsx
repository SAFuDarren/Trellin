// SPDX-License-Identifier: Apache-2.0
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { useOptimisticMutation } from "./optimisticMutation";

function makeWrapper(client: QueryClient) {
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("useOptimisticMutation", () => {
  it("applies optimistically, commits server result, and invalidates on settle", async () => {
    const key = ["canvas", "s1"];
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(key, { count: 1 });
    const invalidateSpy = vi.spyOn(client, "invalidateQueries");
    const req = deferred<{ count: number }>();

    const { result } = renderHook(
      () =>
        useOptimisticMutation<{ count: number }, number>({
          queryKey: key,
          mutationFn: () => req.promise,
          optimisticUpdate: (current, delta) => ({ count: (current?.count ?? 0) + delta }),
        }),
      { wrapper: makeWrapper(client) },
    );

    act(() => {
      result.current.mutate(2);
    });
    // Synchronous optimistic paint before server settles.
    expect(client.getQueryData(key)).toEqual({ count: 3 });

    await act(async () => {
      req.resolve({ count: 4 });
      await req.promise;
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(client.getQueryData(key)).toEqual({ count: 4 });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: key, exact: true });
  });

  it("rolls back to the snapshot on error and calls onError", async () => {
    const key = ["canvas", "s2"];
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(key, { links: ["a->b"] });
    const onError = vi.fn();
    const req = deferred<{ links: string[] }>();

    const { result } = renderHook(
      () =>
        useOptimisticMutation<{ links: string[] }, string>({
          queryKey: key,
          mutationFn: () => req.promise,
          optimisticUpdate: (current, removed) => ({
            links: (current?.links ?? []).filter((link) => link !== removed),
          }),
          onError,
        }),
      { wrapper: makeWrapper(client) },
    );

    act(() => {
      result.current.mutate("a->b");
    });
    expect(client.getQueryData(key)).toEqual({ links: [] });

    await act(async () => {
      req.reject(new Error("boom"));
      await req.promise.catch(() => {});
    });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(client.getQueryData(key)).toEqual({ links: ["a->b"] });
    expect(onError).toHaveBeenCalledTimes(1);
  });

  it("ignores out-of-order responses and stale errors from earlier mutations", async () => {
    const key = ["canvas", "s3"];
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(key, { x: 0 });
    const first = deferred<{ x: number }>();
    const second = deferred<{ x: number }>();
    const queue = [first, second];

    const { result } = renderHook(
      () =>
        useOptimisticMutation<{ x: number }, number>({
          queryKey: key,
          mutationFn: () => queue.shift()!.promise,
          optimisticUpdate: (_, x) => ({ x }),
          invalidateOnSettle: false,
        }),
      { wrapper: makeWrapper(client) },
    );

    act(() => {
      result.current.mutate(10);
      result.current.mutate(20);
    });
    expect(client.getQueryData(key)).toEqual({ x: 20 });

    // Second request succeeds first.
    await act(async () => {
      second.resolve({ x: 20 });
      await second.promise;
    });
    expect(client.getQueryData(key)).toEqual({ x: 20 });

    // First request later fails; must NOT roll back the newer committed state.
    await act(async () => {
      first.reject(new Error("stale"));
      await first.promise.catch(() => {});
    });
    expect(client.getQueryData(key)).toEqual({ x: 20 });
  });
});
