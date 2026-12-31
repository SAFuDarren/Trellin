import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type {
  PaperReadingSnapshot,
  ReadingPaper,
  ReadingPaperIngestResponse,
  ReadingPromoteResponse,
  ReadingRemarkResponse,
  ReadingSourceResponse,
  ReadingPaperResponse,
} from "./claims.generated";

export type {
  PaperReadingSnapshot,
  ReadingPaper,
  ReadingPaperIngestResponse,
  ReadingPromoteResponse,
  ReadingRemarkResponse,
  ReadingSourceResponse,
  ReadingPaperResponse,
};

export type ReadingTriageFilter = "all" | "unread" | "deep_read" | "skipped" | "finished";

const ROOT = "/api/reading";
export const readingKey = (session: string) => ["reading", session] as const;

export function usePaperReading(session: string, triage: ReadingTriageFilter = "all", query = "") {
  const params = new URLSearchParams();
  if (triage !== "all") params.set("triage", triage);
  if (query.trim()) params.set("q", query.trim());
  const suffix = params.toString() ? `?${params.toString()}` : "";
  return useQuery({
    queryKey: [...readingKey(session), triage, query.trim()],
    queryFn: ({ signal }) => api<PaperReadingSnapshot>(session, `${ROOT}${suffix}`, { signal }),
    retry: false,
  });
}

export function useSaveReadingSource(session: string) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (payload: {
      id?: string;
      name: string;
      source_type: "arxiv" | "crossref" | "local" | "manual";
      topics: string[];
      digest_enabled?: boolean;
    }) => api<ReadingSourceResponse>(session, `${ROOT}/sources`, { data: payload }),
    onSuccess: () => void queries.invalidateQueries({ queryKey: readingKey(session) }),
  });
}

export function useIngestReadingPaper(session: string) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (payload: {
      title: string;
      authors?: string;
      source: string;
      source_id?: string;
      version?: string;
      published_at?: string;
      landing_url?: string;
      core_claim: string;
      method_summary?: string;
      result_summary?: string;
    }) => api<ReadingPaperIngestResponse>(session, `${ROOT}/ingest`, { data: payload }),
    onSuccess: () => void queries.invalidateQueries({ queryKey: readingKey(session) }),
  });
}

export function useTriageReadingPaper(session: string) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (payload: {
      paper_id: string;
      triage_state?: "unread" | "deep_read" | "skipped" | "finished";
      progress_percent?: number;
      last_position?: string;
    }) => api<ReadingPaperResponse>(session, `${ROOT}/triage`, { data: payload }),
    onSuccess: () => void queries.invalidateQueries({ queryKey: readingKey(session) }),
  });
}

export function useAddReadingRemark(session: string) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (payload: {
      paper_id: string;
      kind?: "remark" | "highlight" | "discussion";
      anchor?: string;
      text: string;
    }) => api<ReadingRemarkResponse>(session, `${ROOT}/remarks`, { data: payload }),
    onSuccess: () => void queries.invalidateQueries({ queryKey: readingKey(session) }),
  });
}

export function usePromoteReadingIdea(session: string) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (payload: {
      paper_id: string;
      title: string;
      note?: string;
      relation?: "extension" | "corollary" | "related" | "note";
      anchor_claim_id?: string | null;
      remark_ids?: string[];
    }) => api<ReadingPromoteResponse>(session, `${ROOT}/promote`, { data: payload }),
    onSuccess: () => {
      void queries.invalidateQueries({ queryKey: readingKey(session) });
      void queries.invalidateQueries({ queryKey: ["project-canvas", session] });
    },
  });
}
