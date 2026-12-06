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
