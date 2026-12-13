// Generated from workbench.openapi.json by pnpm gen:api.

export type Claim = {
  id: string;
  title: string | null;
  status: string;
  domain: string | null;
};

export type ClaimsList = {
  items: Array<Claim>;
  next_cursor: null;
  claim_id: string | null;
  claim_codes?: boolean;
};

export type ResearchProofNote = {
  claim_id: string;
  node_id: string;
  draft_revision: string;
};

export type ResearchDirection = {
  title: string;
  question: string;
  deliverable: string;
  acceptance_criteria: string;
  required_capabilities: Array<string>;
  claim_id: string | null;
  proof_note: ResearchProofNote | null;
};

export type InputPin = {
  source_id: string;
  reference_id: string;
  sha256: string;
};

export type ResearchOffer = {
  id: string;
  direction: ResearchDirection;
  inputs: Array<InputPin>;
  created_at: string;
  input_status: "ready" | "needs_recheck" | "source_unavailable";
};

export type ResearchOfferDetail = {
  issue: ResearchOffer;
};

export type AutomationPauseRequest = {
  policy_id: string;
  fingerprint: string;
  revision: number;
  paused: boolean;
  reason: string;
};

export type AutomationPauseReview = {
  policy_id: string;
  claim_id: string;
  claim_title: string | null;
  statement: string | null;
  packet_id: string;
  packet_sha256: string;
  contract_sha256: string;
  lean_statement_id: string | null;
  lean_statement_sha256: string | null;
  priority: number;
  proof_timeout_seconds: number;
  proof_max_attempts: number;
  fingerprint: string;
  state: string;
  paused: boolean;
  pause_revision: number;
  approved: boolean;
  stopped: boolean;
  template: "lean-reuse" | "observe" | "proof";
  metric: "exact-closure" | "flow-interval-width";
  actions: Array<string>;
  model_rounds: number;
  budget_seconds: number;
  max_rounds: number;
  route_parallelism?: number;
  route_stall_limit?: number;
  requires_connection_review?: boolean;
};

export type AutomationPauseError = {
  error: string;
};
