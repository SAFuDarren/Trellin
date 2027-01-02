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

export type LegacyClaimsList = {
  claims: Array<Claim>;
  claim_id: string | null;
  claim_codes?: boolean;
};

export type AtlasNode = {
  id: string;
  kind: string;
  status?: string | null;
  title?: string;
  citation?: string;
};

export type AtlasClaim = {
  id: string;
  title: string | null;
  domain: string | null;
  status: string;
  nodes: Array<AtlasNode>;
  edges: Array<Array<string>>;
  awaiting_review?: number;
  blocked?: number;
};

export type Atlas = {
  claims: Array<AtlasClaim>;
};

export type ImpactEntry = {
  id: string;
  kind: string;
  relation?: string;
  status?: string;
  title?: string;
  label?: string;
  claim_id?: string;
  claim_title?: string;
};

export type ImpactPreview = {
  basis_version_id?: string;
  affected?: Array<ImpactEntry>;
  scope?: Array<ImpactEntry>;
  includes_frozen_scope?: boolean;
};

export type ActiveClaimAgent = {
  claim_id: string;
  run_id: string;
  offer_id: string;
  agent_id: string;
  agent_name: string;
  role: "executor" | "reviewer";
  stage: "execute" | "review" | "rework" | "review-rework" | "report";
  state: "ready" | "running" | "completed" | "blocked";
  issue_title: string;
};

export type ActiveAgentsResponse = {
  agents: Array<ActiveClaimAgent>;
};

export type ObligationCount = {
  verified: number;
  total: number;
};

export type ClaimAssurance = {
  kind: string | null;
  review: string | null;
  supporting: Array<string>;
};

export type ProjectClaim = {
  id: string;
  title: string | null;
  status: string;
  domain: string | null;
  obligations?: ObligationCount;
  assurance?: ClaimAssurance;
  uses?: Array<string>;
};

export type ProjectCanvasClaimsResponse = {
  claims: Array<ProjectClaim>;
};

export type ProjectIntakeSource = {
  file: string;
  page?: number;
  quote: string;
};

export type ProjectIntakeItem = {
  id: string;
  kind: "definition" | "hypothesis" | "theorem";
  label: string;
  source: ProjectIntakeSource;
};

export type ProjectIntakeLink = {
  dependent: string;
  prerequisite: string;
};

export type ProjectCanvasIntake = {
  question: string;
  items: Array<ProjectIntakeItem>;
  links: Array<ProjectIntakeLink>;
};

export type ProjectCanvasIntakeResponse = {
  intake: ProjectCanvasIntake | null;
};

export type LeanSetupStatus = {
  state: "ready" | "needs_prepare" | "missing_toolchain" | "missing_mathlib" | "unsupported_platform";
  toolchain: string;
  platform_supported: boolean;
  project_prepared: boolean;
  toolchain_installed: boolean;
  toolchain_default: boolean;
  mathlib_ready: boolean;
  lean_core_ready: boolean;
  can_prepare: boolean;
  can_fetch_mathlib: boolean;
};

export type SourceWorkspaceSummary = {
  bound: boolean;
  folder_name: string | null;
  is_git: boolean;
  isolated_kind: "worktree" | "copy" | null;
  source_revision: string | null;
  source_mode: "direct" | "isolated" | null;
  status: string;
};

export type WritebackConsent = {
  format_version: 1;
  consented: boolean;
  enabled: boolean;
  allowed_prefixes: Array<string>;
  updated_at: string | null;
};

export type NativeModelProvider = {
  provider: string;
  status: string;
  models?: Array<string>;
};

export type NativeModelProvidersResponse = {
  providers: Array<NativeModelProvider>;
};

export type ActivityRecord = {
  id: string;
  kind: string;
  state: string;
  text?: string;
  at?: string | null;
  created_at?: string;
  submitted_at?: string | null;
  node_id?: string;
  fallback_node_id?: string;
  provider?: string;
  model_provider?: string;
  model?: string;
  effort?: string;
  audience?: string;
  current_scope?: boolean;
};

export type GuidanceNote = {
  id: string;
  node_id: string;
  text: string;
  created_at: string;
  submitted_at?: string | null;
  audience?: string;
  current_scope?: boolean;
};

export type ActivitySnapshot = {
  claim_id: string;
  activity: Array<ActivityRecord>;
  guidance?: Array<GuidanceNote>;
  guidance_channels?: Array<string>;
  guidance_available?: boolean;
  guidance_reason?: string;
  guidance_blocker?: string | null;
  proof_draft_available?: boolean;
};

export type LegacyAgentWorkResponse = {
  available: boolean;
  tasks: Array<Record<string, unknown>>;
};

export type ConversationsResponse = {
  threads: Array<Record<string, unknown>>;
};

export type TeamAgentsResponse = {
  agents: Array<Record<string, unknown>>;
};

export type TeamSquadsResponse = {
  templates: Array<Record<string, unknown>>;
  squads: Array<Record<string, unknown>>;
  presets: Array<Record<string, unknown>>;
};

export type SquadRunsResponse = {
  available: boolean;
  runs: Array<Record<string, unknown>>;
};

export type ModelConnectionsResponse = {
  connections: Array<Record<string, unknown>>;
};

export type IntakeGrantsResponse = {
  grants: Array<Record<string, unknown>>;
};

export type ProjectCanvasLayout = {
  positions: Record<string, unknown>;
  links: Array<Record<string, unknown>>;
};

export type ProjectCanvasIdeasResponse = {
  ideas: Array<Record<string, unknown>>;
};

export type ProjectCanvasFoundations = {
  nodes: Array<Record<string, unknown>>;
  edges: Array<Record<string, unknown>>;
};

export type DoctorCheck = {
  id: string;
  group: string;
  title: string;
  status: string;
  detail: string;
  fix?: string;
};

export type DoctorReport = {
  capabilities: Record<string, unknown>;
  checks: Array<DoctorCheck>;
};

export type GraphSnapshotResponse = {
  claim: Record<string, unknown>;
  focus_id?: string | null;
  nodes: Array<Record<string, unknown>>;
  edges: Array<Record<string, unknown>>;
  blockers?: Array<Record<string, unknown>>;
  ledger?: Record<string, unknown>;
};

export type InboxResponse = {
  items: Array<Record<string, unknown>>;
  review_identity?: Record<string, unknown>;
  clarification_review?: Record<string, unknown>;
};

export type LibraryResponse = {
  items: Array<Record<string, unknown>>;
};

export type TeamOverviewResponse = {
  jobs: Array<Record<string, unknown>>;
  agents: Array<Record<string, unknown>>;
  verifier: Record<string, unknown>;
  services: Array<Record<string, unknown>>;
  machine: Record<string, unknown>;
  budget: Record<string, unknown>;
};

export type ProgressResponse = {
  policies: Array<Record<string, unknown>>;
};

export type AutomationTemplatesResponse = {
  templates: Array<Record<string, unknown>>;
};

export type ThreadsResponse = {
  threads: Array<Record<string, unknown>>;
};

export type RoleModelsResponse = {
  roles: Record<string, unknown>;
  revision: number;
  authorized_connections: Array<Record<string, unknown>>;
};

export type DecisionRecordsResponse = {
  records: Array<Record<string, unknown>>;
};

export type ProofTaskResponse = {
  claim_id: string;
  title: string | null;
  state: string;
  blocker?: string | null;
  can_start: boolean;
  can_stop: boolean;
  local_model_allowed?: boolean;
  external_model_allowed?: boolean;
  scope: Record<string, unknown>;
  decisions: Array<Record<string, unknown>>;
  policy?: Record<string, unknown> | null;
  receipt?: Record<string, unknown> | null;
  adopted: boolean;
};

export type ProjectCanvasDispatchResponse = {
  available: boolean;
  runs: Array<Record<string, unknown>>;
};

export type ClarificationProposal = {
  token: string;
  proposition: string;
  parameters: Array<ClarificationParameter>;
};

export type ClarificationDetailResponse = {
  id: string;
  title: string;
  sensitivity: "restricted" | "public";
  questions: Array<string>;
  answers: Array<string> | null;
  reason: string | null;
  statement: string;
  kind: "target" | "conjecture";
  status: "waiting" | "answered" | "ready" | "continued" | "confirmed" | "stale" | "dismissed";
  next_id: string | null;
  proposal: ClarificationProposal | null;
  accepted: ClarificationAccepted | null;
};

export type ClarificationAccepted = {
  id: string;
  kind: "target" | "conjecture";
  claim_id: string | null;
};

export type ClarificationAnswerRequest = {
  answers: Array<string>;
  reason: string;
};

export type ClarificationPrepareRequest = {
  scope: "local" | "public";
};

export type ClarificationConfirmRequest = {
  token: string;
  reason: string;
};

export type EvidenceReviewRequest = {
  decision: "approve" | "return";
  reason: string;
};

export type EvidenceReviewResponse = {
  id: string;
  user_id: string;
};

export type ClarificationParameter = {
  name: string;
  type: string;
};

export type WorkingPreferenceItem = {
  id: string;
  revision: number;
  scope: "project" | "global";
  workspace_id: string | null;
  kind: "explicit" | "inferred";
  category: "questioning" | "evidence" | "workflow" | "communication" | "general";
  title: string;
  instruction: string;
  enabled: boolean;
  source_type: "manual" | "conversation";
  source_thread_id: string | null;
  source_thread_title: string | null;
  source_excerpt: string | null;
  created_at: string;
  updated_at: string;
};

export type WorkingPreferencesResponse = {
  workspace_id: string;
  learning_enabled: boolean;
  preferences: Array<WorkingPreferenceItem>;
};

export type WorkingPreferenceMutationResponse = {
  preference: WorkingPreferenceItem;
};

export type WorkingPreferenceDeleteResponse = {
  deleted: boolean;
  id: string;
};

export type WorkingPreferencesLearningResponse = {
  workspace_id: string;
  learning_enabled: boolean;
  updated_at: string;
};

export type WorkingPreferencesExtractResponse = {
  learned: Array<WorkingPreferenceItem>;
  learning_enabled: boolean;
};

export type ResearchReminderItem = {
  id: string;
  workspace_id: string;
  revision: number;
  title: string;
  note: string;
  due_at: string;
  timezone: string;
  target_kind: "chat" | "claim" | "review" | "task" | "workspace";
  target_id: string | null;
  target_label: string | null;
  target_href: string;
  status: "scheduled" | "snoozed" | "fired" | "cancelled";
  snoozed_until: string | null;
  created_at: string;
  updated_at: string;
};

export type ResearchNotificationItem = {
  id: string;
  workspace_id: string;
  dedupe_key: string;
  kind: "reminder_due" | "review_ready" | "decision_needed" | "digest_completed";
  title: string;
  body: string;
  target_kind: string;
  target_id: string | null;
  target_label: string | null;
  target_href: string;
  occurred_at: string;
  read_at: string | null;
  dismissed_at: string | null;
  created_at: string;
};

export type NotificationPreferences = {
  enabled_events: Array<string>;
  channels: Array<string>;
  updated_at: string | null;
};

export type NotificationsInboxResponse = {
  workspace_id: string;
  unread_count: number;
  reminders: Array<ResearchReminderItem>;
  notifications: Array<ResearchNotificationItem>;
  preferences: NotificationPreferences;
};

export type ReminderMutationResponse = {
  reminder: ResearchReminderItem;
};

export type NotificationMutationResponse = {
  notification: ResearchNotificationItem;
};

export type NotificationPreferencesResponse = {
  preferences: NotificationPreferences;
};

export type ResearchMethodExample = {
  id: string;
  revision: number;
  technique: string;
  engagement: "applied" | "evaluated" | "suggested_only" | "ambiguous";
  occurred_at: string;
  context_id: string;
  context_label: string;
  claim_id: string | null;
  source_kind: "conversation" | "note" | "decision" | "artifact";
  source_id: string;
  source_href: string;
  source_excerpt: string;
  summary: string;
  researcher_contribution: string;
  ai_contribution: string;
  outcome: string;
  outcome_supported: boolean;
  researcher_note: string;
  corrected: boolean;
  removed: boolean;
};

export type ResearchMethodSummary = {
  technique: string;
  status: "observed_strength" | "emerging" | "suggested_only" | "insufficient_evidence";
  total_examples: number;
  applied_count: number;
  evaluated_count: number;
  suggested_only_count: number;
  ambiguous_count: number;
  distinct_contexts: number;
  recent_uses: number;
  last_used_at: string;
  example_ids: Array<string>;
};

export type ResearchMethodStrength = {
  technique: string;
  applied_or_evaluated_count: number;
  distinct_contexts: number;
  recent_uses: number;
  example_ids: Array<string>;
};

export type ResearchMethodEvidenceLimit = {
  code: string;
  excluded_sources: Array<"conversation" | "note" | "decision" | "artifact">;
  count: number;
};

export type ResearchMethodPracticeOpportunity = {
  technique: string;
  basis: "ai_suggested_untested" | "underused_on_active_claim";
  target_label: string;
  target_href: string;
  supporting_example_ids: Array<string>;
};

export type ResearchMethodsReviewResponse = {
  workspace_id: string;
  period: "7d" | "30d" | "90d" | "all";
  included_sources: Array<"conversation" | "note" | "decision" | "artifact">;
  scanned_counts: ResearchMethodScannedCounts;
  removed_count: number;
  summaries: Array<ResearchMethodSummary>;
  strengths: Array<ResearchMethodStrength>;
  examples: Array<ResearchMethodExample>;
  evidence_limits: Array<ResearchMethodEvidenceLimit>;
  practice_opportunities: Array<ResearchMethodPracticeOpportunity>;
  privacy_notice: string;
};

export type ResearchMethodsScopeResponse = {
  workspace_id: string;
  period: "7d" | "30d" | "90d" | "all";
  included_sources: Array<"conversation" | "note" | "decision" | "artifact">;
  updated_at: string;
};

export type ResearchMethodOverride = {
  example_id: string;
  revision: number;
  technique: string | null;
  engagement: "applied" | "evaluated" | "suggested_only" | "ambiguous" | null;
  summary: string | null;
  researcher_contribution: string | null;
  ai_contribution: string | null;
  outcome: string | null;
  outcome_supported: boolean | null;
  researcher_note: string | null;
  removed: boolean;
  updated_at: string;
};

export type ResearchMethodOverrideResponse = {
  override: ResearchMethodOverride;
};

export type ResearchMethodScannedCounts = {
  conversation: number;
  note: number;
  decision: number;
  artifact: number;
};

export type TeamAgentInstructionVersion = {
  revision: number;
  instructions: string;
  saved_at: string;
};

export type TeamAgentInstructionHistoryResponse = {
  agent_id: string;
  versions: Array<TeamAgentInstructionVersion>;
};

export type TeamSkillAgentRef = {
  id: string;
  name: string;
};

export type TeamSkillItem = {
  id: string;
  slug: string;
  revision: number;
  name: string;
  description: string;
  body: string;
  source_type: "manual" | "folder" | "url";
  source_ref: string;
  sha256: string;
  created_at: string;
  updated_at: string;
  used_by_agents: Array<TeamSkillAgentRef>;
};

export type TeamSkillsResponse = {
  workspace_id: string;
  skills: Array<TeamSkillItem>;
};

export type TeamSkillPreview = {
  name: string;
  slug: string;
  description: string;
  body: string;
  source_type: "manual" | "folder" | "url";
  source_ref: string;
  sha256: string;
  warnings: Array<string>;
};

export type TeamSkillPreviewResponse = {
  preview: TeamSkillPreview;
};

export type TeamSkillMutationResponse = {
  skill: TeamSkillItem;
};

export type TeamSkillDeleteResponse = {
  deleted: boolean;
  id: string;
};

export type TeamRuntimePresenceItem = {
  id: string;
  name: string;
  provider: string;
  state: "online" | "offline" | "recently_lost";
  reason: string;
  last_seen_at: string | null;
  checked_at: string;
};

export type TeamRuntimePresenceResponse = {
  workspace_id: string;
  runtimes: Array<TeamRuntimePresenceItem>;
};

export type CoordinatorAppliedPreference = {
  id: string;
  title: string;
  scope: string;
  kind: string;
};

export type CoordinatorClarification = {
  id: string;
  question: string;
  resolved: boolean;
  answer: string;
};

export type CoordinatorStep = {
  id: string;
  order: number;
  title: string;
  role_hint: string;
  assigned_agent_id: string | null;
  assigned_agent_name: string;
  depends_on: Array<string>;
  status: string;
  waiting_reason: string;
  requires_approval: boolean;
  approved: boolean;
  result_summary: string;
  result_href: string;
  error_message: string;
  attempt_count: number;
  updated_at: string;
};

export type CoordinatorReport = {
  id: string;
  kind: string;
  message: string;
  href: string;
  created_at: string;
};

export type CoordinatorPlan = {
  id: string;
  revision: number;
  workspace_id: string;
  thread_id: string | null;
  origin_href: string;
  claim_id: string | null;
  claim_title: string;
  directive: string;
  status: string;
  next_action: string;
  applied_preferences: Array<CoordinatorAppliedPreference>;
  clarifications: Array<CoordinatorClarification>;
  steps: Array<CoordinatorStep>;
  reports: Array<CoordinatorReport>;
  linked_notification_ids: Array<string>;
  created_at: string;
  updated_at: string;
};

export type CoordinatorPlansResponse = {
  workspace_id: string;
  plans: Array<CoordinatorPlan>;
};

export type CoordinatorPlanMutationResponse = {
  plan: CoordinatorPlan;
};

export type ReleaseUpdateAvailable = {
  version: string;
  url: string;
  dismissed: boolean;
};

export type ReleaseUpdateStateResponse = {
  installed_version: string | null;
  automatic: boolean;
  last_checked_at: number | null;
  status: "not_checked" | "current" | "available" | "no_release" | "unavailable";
  available: ReleaseUpdateAvailable | null;
};

export type SourceObservationFile = {
  reference_id: string;
  status: string;
  path?: string;
  sha256?: string | null;
};

export type SourceObservationsResponse = {
  source_id: string | null;
  revision: string | null;
  status: string;
  files: Array<SourceObservationFile>;
  generation?: number;
};

export type ProjectIntakeModelsResponse = {
  models: Array<string>;
};

export type ProjectIntakeDraftItem = {
  id: string;
  kind: "definition" | "hypothesis" | "theorem";
  natural: string;
  formal?: Record<string, unknown> | null;
  question?: string;
  status: string;
};

export type ProjectIntakeDraft = {
  id: string;
  sha256: string;
  title: string;
  domain: string;
  objective: string;
  items: Array<ProjectIntakeDraftItem>;
  confirmed: boolean;
};

export type ProjectIntakeRecentResponse = {
  drafts: Array<ProjectIntakeDraft>;
};

export type RecentTheoremDraft = {
  id: string;
  sha256: string;
  title: string;
  wording: string;
  lean: string;
  source: string;
};

export type RecentTheoremsResponse = {
  drafts: Array<RecentTheoremDraft>;
  claim_codes?: boolean;
};

export type ResolvedClaimCodeResponse = {
  claim_id: string;
  node_id: string;
};

export type LibraryVersionResponse = {
  id: string;
  version: number;
  sha256: string;
  natural: string | null;
  lean: string | null;
  scope?: Record<string, unknown> | null;
  mode: "basis" | "goal" | "successor" | "unsupported";
  available: boolean;
};

export type ProofNotePinEntry = {
  claim_id: string;
  node_id: string;
  revision: string;
  claim_title: string;
  node_title: string | null;
  status: "current" | "stale";
};

export type ProofNotePinsResponse = {
  available: boolean;
  visible: boolean;
  pins: Array<ProofNotePinEntry>;
};

export type PinnedProofNoteDetail = {
  claim_id: string;
  node_id: string;
  revision: string;
  claim_title: string;
  node_title: string | null;
  text: string;
};

export type ProofNotePinDetailResponse = {
  note: PinnedProofNoteDetail;
};

export type LegacyWorkResultsPage = {
  available: boolean;
  items: Array<Record<string, unknown>>;
  counts: Record<string, unknown>;
  page: ResultsPageCursor;
};

export type LegacyWorkResultDetailResponse = {
  available: boolean;
  item: Record<string, unknown> | null;
  original_available?: boolean;
  awaiting_human_review?: boolean;
};

export type LegacyEvidencePage = {
  available: boolean;
  items: Array<Record<string, unknown>>;
  counts: Record<string, unknown>;
  page: ResultsPageCursor;
};

export type LegacyEvidenceDetailResponse = {
  available: boolean;
  receipt: Record<string, unknown> | null;
  frozen_scope?: Record<string, unknown> | null;
  check?: Record<string, unknown> | null;
  source_fidelity?: Record<string, unknown>;
  literature?: Record<string, unknown> | Array<Record<string, unknown>> | null;
};

export type ConversationThreadDetailResponse = {
  thread: Record<string, unknown>;
};

export type GoalReviewDetailResponse = {
  goal_id: string;
  title: string;
  domain: string;
  objective: string;
  sensitivity: string;
  frame_sha256: string;
  status: "selected" | "stale" | "blocked" | "ready";
  claim_id: string | null;
  selected_candidate_id: string | null;
  basis: Array<Record<string, unknown>>;
  discussion: Record<string, unknown>;
  candidates: Array<Record<string, unknown>>;
};

export type IntakeReviewDetailResponse = {
  id: string;
  sha256: string;
  title: string;
  domain: string;
  objective: string;
  sensitivity: string;
  recorded_at: string | null;
  status: "pending" | "stale" | "confirmed" | "superseded";
  confirmed: boolean;
  goal_id: string | null;
  claim_id: string | null;
  target: Record<string, unknown> | null;
  items: Array<Record<string, unknown>>;
  outstanding_count: number;
  reused_count: number;
  confirmation: Record<string, unknown> | null;
  source_fidelity?: Record<string, unknown>;
};

export type ProofDraftResponse = {
  draft: Record<string, unknown> | null;
};

export type SquadSourceModeResponse = {
  source_revision: string;
  source_mode: "direct" | "isolated" | null;
};

export type SquadAutoClaimsResponse = {
  authorizations: Array<Record<string, unknown>>;
};

export type SquadSourceSnapshotResponse = {
  source_snapshot: Record<string, unknown>;
  source_files: Array<Record<string, unknown>>;
};

export type SquadReviewedPatchResponse = {
  source_status: string;
  source_conflicts: Array<Record<string, unknown>>;
};

export type SquadWorkResultsResponse = {
  available: boolean;
  run: Record<string, unknown> | null;
  items: Array<Record<string, unknown>>;
  final_delivery: Record<string, unknown> | null;
  accepting_review: Record<string, unknown> | null;
};

export type DeliveryAttachmentsPageResponse = {
  available: boolean;
  items: Array<Record<string, unknown>>;
  page: ResultsPageCursor;
};

export type WorkResultPlacementPreviewResponse = {
  offer: Record<string, unknown>;
  evidence_id: string;
  receipt: Record<string, unknown> | null;
  placement: Record<string, unknown>;
  proposal: Record<string, unknown> | null;
};

export type DeliveryPlacementPreviewResponse = {
  available: boolean;
  placement: Record<string, unknown>;
  proposal: Record<string, unknown> | null;
};

export type ScopePremisePreviewResponse = {
  available: boolean;
  proposal: Record<string, unknown> | null;
  proposal_sha256: string | null;
  decision: Record<string, unknown> | null;
};

export type ResultsPageCursor = {
  limit: number;
  has_more: boolean;
  next_cursor: string | null;
};

export type TeamAgentDraftPreview = {
  connection_id: string;
  recipient: string;
  external: boolean;
  requires_approval: boolean;
  payload_sha256: string;
  payload_preview: string;
};

export type TeamAgentDraftPreviewResponse = {
  preview: TeamAgentDraftPreview;
};

export type TeamAgentSuggestedSkill = {
  id: string;
  name: string;
  availability: "installed" | "built_in" | "optional";
  description: string;
};

export type TeamAgentDraft = {
  name: string;
  description: string;
  avatar: string;
  instructions: string;
  starters: Array<string>;
  suggested_skills: Array<TeamAgentSuggestedSkill>;
  connection_id: string;
  external: boolean;
  payload_sha256: string;
};

export type TeamAgentDraftResponse = {
  draft: TeamAgentDraft;
};

export type ConversationRuntimeEvent = {
  id?: string;
  request_id?: string;
  stage: "starting" | "queued" | "running" | "waiting" | "blocked" | "completed" | "failed";
  message: string;
  at: string;
};

export type ConversationChildActivity = {
  id: string;
  thread_id: string;
  agent_id?: string | null;
  agent_name: string;
  assigned_work: string;
  status: "starting" | "queued" | "running" | "waiting" | "blocked" | "completed" | "failed";
  latest_event: string;
  events: Array<ConversationRuntimeEvent>;
  started_at: string;
  updated_at: string;
};

export type ConversationActivityResponse = {
  activity?: ConversationChildActivity;
  child_activities: Array<ConversationChildActivity>;
  activity_state?: "running" | "queued" | "blocked" | "failed" | "idle" | null;
};

export type ReadingSource = {
  id: string;
  name: string;
  source_type: "arxiv" | "crossref" | "local" | "manual";
  topics: Array<string>;
  digest_enabled: boolean;
  updated_at: string;
};

export type ReadingDuplicateSource = {
  source: string;
  source_id: string;
  version: string;
};

export type ReadingRemark = {
  id: string;
  paper_id: string;
  kind: "remark" | "highlight" | "discussion";
  anchor: string;
  text: string;
  created_at: string;
};

export type ReadingLinkedIdea = {
  idea_id: string;
  title: string;
  anchor_claim_id?: string | null;
  created_at: string;
};

export type ReadingPaper = {
  id: string;
  canonical_key: string;
  title: string;
  authors: string;
  source: string;
  source_id: string;
  version: string;
  published_at: string;
  landing_url: string;
  core_claim: string;
  method_summary: string;
  result_summary: string;
  duplicate_sources: Array<ReadingDuplicateSource>;
  relevance_score: number;
  relevant_claim_ids: Array<string>;
  relevance_reason: string;
  triage_state: "unread" | "deep_read" | "skipped" | "finished";
  progress_percent: number;
  last_position: string;
  position_version: string;
  linked_ideas: Array<ReadingLinkedIdea>;
  remarks: Array<ReadingRemark>;
  created_at: string;
  updated_at: string;
};

export type ReadingSuggestion = {
  id: string;
  kind: "read_next" | "revisit_passage" | "open_question";
  paper_id: string;
  paper_title: string;
  remark_id?: string;
  anchor: string;
  reason: string;
};

export type ReadingCounts = {
  unread: number;
  deep_read: number;
  skipped: number;
  finished: number;
};

export type PaperReadingSnapshot = {
  workspace_id: string;
  sources: Array<ReadingSource>;
  papers: Array<ReadingPaper>;
  counts: ReadingCounts;
  suggestions: Array<ReadingSuggestion>;
};

export type ReadingSourceResponse = {
  source: ReadingSource;
};

export type ReadingPaperResponse = {
  paper: ReadingPaper;
};

export type ReadingPaperIngestResponse = {
  paper: ReadingPaper;
  deduplicated: boolean;
};

export type ReadingRemarkResponse = {
  remark: ReadingRemark;
  paper: ReadingPaper;
};

export type ReadingPromotedIdea = {
  id: string;
  title: string;
  note: string;
  relation: string;
  anchor_claim_id?: string | null;
};

export type ReadingPromoteResponse = {
  idea: ReadingPromotedIdea;
  paper: ReadingPaper;
};

export type SquadRunIdRequest = {
  run_id: string;
};

export type SquadRunPreviewRequest = {
  run_id: string;
  squad_id: string;
  offer_id: string;
  output?: "patch" | "scope_premise_v1";
  source_mode?: "direct" | "isolated";
};

export type SquadRunApproveRequest = {
  run_id: string;
  squad_id: string;
  offer_id: string;
  token: string;
  confirm_external: boolean;
  output?: "patch" | "scope_premise_v1";
  source_mode?: "direct" | "isolated";
};

export type SquadRunReconcileRequest = {
  run_id: string;
  call_id: string;
  reason: string;
};

export type SquadRetireDirectoryConfirmRequest = {
  run_id: string;
  token: string;
  confirm_external: boolean;
};

export type SquadSourceModeRequest = {
  source_revision: string;
  source_mode: "direct" | "isolated" | null;
};

export type SquadAutoClaimPreviewRequest = {
  run_id: string;
  offer_id: string;
  squad_ids: Array<string>;
  required_tools?: Array<string>;
};

export type SquadAutoClaimAuthorizeRequest = {
  run_id: string;
  offer_id: string;
  squad_ids: Array<string>;
  token: string;
  confirm_external: boolean;
  required_tools?: Array<string>;
};

export type AgentWorkPreviewRequest = {
  task_id: string;
  agent_id: string;
  mode: "implement" | "review" | "draft";
  title: string;
  instructions: string;
  criteria: string;
  checkout?: string;
  revision?: string;
  files?: Array<string>;
  predecessor_id?: string | null;
};

export type AgentWorkStartRequest = {
  task_id: string;
  agent_id: string;
  mode: "implement" | "review" | "draft";
  title: string;
  instructions: string;
  criteria: string;
  token: string;
  confirm_external: boolean;
  checkout?: string;
  revision?: string;
  files?: Array<string>;
  predecessor_id?: string | null;
};

export type AgentWorkRetryPreviewRequest = {
  task_id: string;
  action_id: string;
};

export type AgentWorkRetryRequest = {
  task_id: string;
  action_id: string;
  generation: number;
  token: string;
  confirm_external: boolean;
};

export type AgentWorkReviewRequest = {
  task_id: string;
  action_id: string;
  delivery_sha256: string;
  decision: "accept" | "return";
  reason: string;
};

export type ConversationCreateRequest = {
  title: string;
  claim_id?: string | null;
  statement_id?: string | null;
  node_id?: string | null;
  agent_id?: string;
  request_id?: string;
};

export type ConversationArchiveRequest = {
  thread_id: string;
};

export type ConversationPreviewRequest = {
  thread_id: string;
  connection_id: string;
  request_id: string;
  text: string;
  include_history?: boolean;
  preference_ids?: Array<string> | null;
  use_preferences?: boolean;
};

export type ConversationSendRequest = {
  thread_id: string;
  connection_id: string;
  request_id: string;
  text: string;
  token: string;
  confirm_external: boolean;
  include_history?: boolean;
  preference_ids?: Array<string> | null;
  use_preferences?: boolean;
};

export type ProjectIntakeDraftRequest = {
  title: string;
  domain: string;
  objective: string;
  notes: string;
  model: string;
};

export type ProjectIntakePublicDraftRequest = {
  title: string;
  domain: string;
  objective: string;
  notes: string;
  connection_id: string;
};

export type ProjectIntakeConfirmRequest = {
  id: string;
  sha256: string;
  decisions: Record<string, unknown>;
  actor: string;
  reason: string;
};

export type ProjectIntakeGrantRequest = {
  connection_id: string;
};

export type ModelConnectionAddRequest = {
  provider: string;
  model: string;
  label?: string;
  binary?: string | null;
  api_key?: string | null;
  base_url?: string | null;
};

export type ModelConnectionNativeAddRequest = {
  provider: string;
  model?: string;
};

export type ModelConnectionIdRequest = {
  id: string;
};

export type TeamSquadRoleGuidance = {
  proposer?: string;
  executor?: string;
  reviewer?: string;
};

export type TeamSquadSaveRequest = {
  id: string;
  revision: number;
  name: string;
  template_id: string;
  template_version: number;
  executor_id: string;
  reviewer_id: string;
  proposer_id?: string | null;
  methodology_preset_id?: string | null;
  role_guidance?: TeamSquadRoleGuidance | null;
  advancement_policy?: "human_gate" | "ready_to_approve" | null;
  promotion_policy?: "report_only" | "promote_to_library" | "apply_to_folder" | null;
};

export type TeamSquadPresetSaveRequest = {
  id: string;
  revision: number;
  name: string;
  summary: string;
  proposer_rules: string;
  executor_rules: string;
  reviewer_rules: string;
};

export type TeamSquadPresetDeleteRequest = {
  id: string;
};

export type TeamSquadProposeRequest = {
  squad_id: string;
  prompt: string;
  claim_id?: string | null;
};

export type AutomationProposeRequest = {
  claim_id: string;
  template: string;
  packet_id?: string;
  priority?: number;
  lean_statement_id?: string;
  max_rounds?: number;
  proof_timeout_seconds?: number;
  proof_max_attempts?: number;
  budget_seconds?: number;
};

export type AutomationApproveRequest = {
  policy_id: string;
  fingerprint: string;
  reason: string;
};

export type AutomationStopRequest = {
  policy_id: string;
  reason: string;
};

export type GoalReviewRelatedRequest = {
  goal_id: string;
  query: string;
};

export type GoalReviewSelectRequest = {
  goal_id: string;
  frame_sha256: string;
  candidate_id: string;
  candidate_sha256: string;
  reason: string;
};

export type IntakeReviewConfirmRequest = {
  id: string;
  sha256: string;
  decisions: Record<string, unknown>;
  reason: string;
  actor?: string;
};

export type IntakeReviewFidelityRequest = {
  id: string;
  sha256: string;
  item_id: string;
  definition_ids: Array<string>;
  model?: string;
  connection_id?: string;
};

export type ClaimCodeRenameRequest = {
  claim_id: string;
  code: string;
};

export type ClaimGuidanceSubmitRequest = {
  claim_id: string;
  statement_id: string;
  request_id: string;
  node_id: string;
  text: string;
  audience?: string;
  confirm_release?: boolean;
  draft_revision?: string | null;
};

export type LeanSetupPrepareRequest = {
  fetch_mathlib?: boolean;
};

export type LemmaPlanUpdateRequest = {
  claim_id: string;
  statement_id: string;
  statement_sha256: string;
  plan: Record<string, unknown>;
};

export type LibraryRevisionPreviewRequest = {
  id: string;
  sha256: string;
  natural: string;
  lean: string;
};

export type LibraryRevisionConfirmRequest = {
  id: string;
  sha256: string;
  natural: string;
  lean: string;
  token: string;
  reason: string;
};

export type MonthlyModelBudgetRequest = {
  limit_usd?: number | null;
  unlimited?: boolean;
  reason?: string | null;
};

export type PremiseProposeRequest = {
  claim_id: string;
  frame_sha256: string;
  wording: string;
  lean: string;
  question: string;
  impact: string;
};

export type PremiseDecideRequest = {
  claim_id: string;
  frame_sha256: string;
  id: string;
  sha256: string;
  decision: "reject" | "revise";
  reason: string;
};

export type ProjectCanvasUpdateRequest = {
  action: "reset-layout" | "move" | "link" | "unlink";
  id?: string;
  x?: number;
  y?: number;
  source?: string;
  target?: string;
  directed?: boolean;
  relation?: string | null;
};

export type ProjectCanvasIdeaRequest = {
  action: string;
  id?: string;
  revision?: number;
  title?: string;
  note?: string;
  relation?: string;
  anchor_claim_id?: string | null;
  related_claim_ids?: Array<string>;
  proof_node_id?: string | null;
  offer_id?: string;
  x?: number;
  y?: number;
};

export type ProofDraftSaveRequest = {
  claim_id: string;
  node_id: string;
  expected_revision: string | null;
  text: string;
};

export type ProofDraftDiscardRequest = {
  claim_id: string;
  node_id: string;
  expected_revision: string;
};

export type ProofNotePinsUpdateRequest = {
  action: "visibility" | "pin" | "unpin";
  visible?: boolean;
  claim_id?: string;
  node_id?: string;
  revision?: string;
};

export type ProofTaskStartRequest = {
  claim_id: string;
  token: string;
  model_rounds: number;
  reason: string;
  public_model?: string;
  confirm_external?: boolean;
  route_parallelism?: number;
  route_stall_limit?: number;
};

export type ProofTaskStopRequest = {
  claim_id: string;
  policy_id: string;
  reason: string;
};

export type ReleaseUpdatesActionRequest = {
  action: "check" | "auto_check" | "automatic" | "dismiss";
  enabled?: boolean;
  version?: string;
};

export type ResearchIssueEligibilityRequest = {
  offer_id: string;
  required_tools?: Array<string>;
  allow_external?: boolean;
  require_scheduler?: boolean;
};

export type LegacyEvidenceReviewRequest = {
  evidence_id: string;
  action: "approve" | "return";
  reason: string;
  actor?: string;
};

export type RoleModelsAssignmentMap = {
  planning?: string | null;
  proving?: string | null;
  checking?: string | null;
};

export type RoleModelsSaveRequest = {
  revision: number;
  roles: RoleModelsAssignmentMap;
  confirm_external?: boolean;
};

export type SourceWritebackConsentRequest = {
  consented?: boolean;
  enabled?: boolean;
  allowed_prefixes?: Array<string>;
};

export type TeamAgentSaveRequest = {
  id: string;
  revision: number;
  connection_id: string;
  name: string;
  description: string;
  avatar: string;
  instructions: string;
  starters: Array<string>;
  capabilities?: Array<string>;
  tools?: Array<string>;
  skills?: Array<string>;
};

export type TheoremCreateRequest = {
  kind: "library" | "goal";
  title: string;
  wording: string;
  lean: string;
  domain?: "lean-core";
  source: string;
  confirmed?: boolean;
  actor?: string;
  reason?: string;
  code?: string;
};

export type TheoremConfirmRequest = {
  id: string;
  sha256: string;
  actor: string;
  reason: string;
};

export type DeliveryPlacementDecisionRequest = {
  run_id: string;
  action_id: string;
  decision: "attach" | "dismiss";
  proposal_sha256: string;
};

export type ScopePremiseDecisionRequest = {
  run_id: string;
  proposal_sha256: string;
  decision: "revise" | "reject";
  reason: string;
};

export type SquadRunDetailResponse = {
  run: Record<string, unknown>;
};

export type SquadRunPreviewResponse = {
  run_id: string;
  squad_id: string;
  offer_id: string;
  output?: "patch" | "scope_premise_v1";
  source_mode?: "direct" | "isolated";
  plan: Record<string, unknown>;
  scopes: Record<string, unknown>;
  token: string;
  external: boolean;
  outgoing: Record<string, unknown>;
  max_calls: number;
  max_rework: number;
};

export type SquadRetireDirectoryResponse = {
  run_id: string;
  state: "ready" | "retiring" | "retired_preserved";
  token?: string;
};

export type SquadApplyWritebackResponse = {
  run_id: string;
  status: "applied" | "already_applied" | "consent_required" | "conflict";
  receipt: Record<string, unknown> | null;
  conflicts: Array<Record<string, unknown>>;
  fallback: string | null;
};

export type SquadAutoClaimPreviewResponse = {
  run_id: string;
  offer_id: string;
  squad_ids: Array<string>;
  required_tools: Array<string>;
  token: string | null;
  candidates: Array<Record<string, unknown>>;
  excluded: Array<Record<string, unknown>>;
  max_calls: number;
  max_rework: number;
};

export type SquadAutoClaimAuthorizationResponse = {
  authorization: Record<string, unknown>;
};

export type AgentWorkTaskResponse = {
  task: Record<string, unknown>;
};

export type AgentWorkPreviewResponse = {
  token: string;
  workspace_id: string;
  agent_name: string;
  provider: string;
  model: string;
  external: boolean;
  limits: Record<string, unknown>;
  outgoing: string;
  tools: Array<string>;
  base_revision?: string | null;
  predecessor_sha256?: string | null;
};

export type AgentWorkRetryPreviewResponse = {
  token: string;
  workspace_id: string;
  agent_name: string;
  provider: string;
  model: string;
  external: boolean;
  limits: Record<string, unknown>;
  outgoing: string;
  tools: Array<string>;
  base_revision?: string | null;
  predecessor_sha256?: string | null;
  generation: number;
};

export type ProjectIntakeDraftResponse = {
  id: string;
  sha256: string;
  title: string;
  domain: string;
  objective: string;
  items: Array<Record<string, unknown>>;
  confirmed: boolean;
};

export type ProjectIntakeConfirmResponse = {
  id: string;
  goal_id: string;
  confirmed: boolean;
};

export type ProjectIntakeGrantResponse = {
  connection_id: string;
  provider: string;
  model: string;
  researcher_id: string;
  granted_at: string;
};

export type ProjectIntakeRevokeResponse = {
  connection_id: string;
  revoked: boolean;
};

export type ConversationArchiveResponse = {
  archived: boolean;
};

export type ConversationPreviewResponse = {
  token: string;
  provider: string;
  model: string;
  external: boolean;
  limits: Record<string, unknown>;
  outgoing: string;
  applied_preferences?: Array<Record<string, unknown>>;
};

export type ModelConnectionResponse = {
  id: string;
  provider: string;
  model: string;
  fingerprint: string | null;
  label: string;
  status: string;
  base_url?: string;
  reported_model?: string | null;
};

export type ModelConnectionRemoveResponse = {
  removed: boolean;
};

export type TeamSquadDetailResponse = {
  squad: Record<string, unknown>;
};

export type TeamSquadPresetDetailResponse = {
  preset: Record<string, unknown>;
};

export type TeamSquadPresetDeleteResponse = {
  deleted: string;
};

export type TeamSquadProposeResponse = {
  proposal: Record<string, unknown>;
};

export type AutomationPolicyResponse = {
  policy_id: string;
  claim_id: string;
  claim_title?: string;
  statement?: string;
  packet_id?: string;
  packet_sha256?: string;
  contract_sha256?: string;
  lean_statement_id?: string | null;
  lean_statement_sha256?: string | null;
  priority?: number;
  proof_timeout_seconds?: number | null;
  proof_max_attempts?: number | null;
  fingerprint: string;
  state: string;
  paused: boolean;
  pause_revision: number;
  approved: boolean;
  stopped: boolean;
  template: string;
  metric?: string | null;
  actions?: Array<string>;
  model_rounds: number;
  budget_seconds?: number | null;
  max_rounds?: number | null;
  requires_connection_review?: boolean;
};

export type GoalReviewRelatedResponse = {
  matches: Array<Record<string, unknown>>;
};

export type GoalReviewSelectResponse = {
  claim_id: string;
};

export type IntakeReviewConfirmResponse = {
  id: string;
  goal_id: string;
  claim_id: string | null;
  confirmed: boolean;
};

export type IntakeReviewFidelityResponse = {
  id: string;
  sha256: string;
  item_id: string;
  model?: string;
  connection_id?: string;
  definition_ids: Array<string>;
  kind: string;
  source_quote: string;
  read_back: Record<string, unknown>;
  comparison: Record<string, unknown>;
};

export type LibraryRevisionPreviewResponse = {
  base: Record<string, unknown>;
  after: Record<string, unknown>;
  affected: Record<string, unknown>;
  token: string;
};

export type LibraryRevisionConfirmResponse = {
  id: string;
  version: number;
};

export type PremiseProposeResponse = {
  id: string;
  sha256?: string;
};

export type PremiseDecideResponse = {
  id: string;
  revised_claim_id?: string;
};

export type ProjectCanvasSnapshotResponse = {
  positions: Record<string, unknown>;
  links: Array<Record<string, unknown>>;
};

export type ProjectCanvasIdeaMutationResponse = {
  ideas?: Array<Record<string, unknown>>;
  idea?: Record<string, unknown>;
  available?: boolean;
  visible?: boolean;
  hidden_ids?: Array<string>;
};

export type TheoremMutationResponse = {
  kind: "library" | "goal";
  status: string;
  id: string;
  sha256?: string;
  claim_id?: string;
  packet_id?: string;
  target_id?: string;
  code?: string;
};

export type TheoremConfirmResponse = {
  kind: "library";
  status: "confirmed";
  id: string;
  sha256: string;
};

export type WorkResultDecisionResponse = {
  decision: Record<string, unknown>;
};

export type ClaimCodeRenameResponse = {
  code: string;
};

export type ClaimGuidanceSubmitResponse = {
  id: string;
  node_id: string;
  text: string;
  created_at: string;
  audience: string;
  draft_consumed?: boolean;
};

export type LemmaPlanUpdateResponse = {
  verified: number;
};

export type MonthlyModelBudgetResponse = {
  policy: Record<string, unknown> | null;
  month: Record<string, unknown>;
  routes: Array<Record<string, unknown>>;
};

export type ProofTaskStopResponse = {
  policy_id: string;
};

export type ResearchIssueEligibilityResponse = {
  workspace_id: string;
  offer_id: string;
  offer_fingerprint: string;
  required_capabilities: Array<string>;
  required_tools: Array<string>;
  eligible: Array<Record<string, unknown>>;
  ineligible: Array<Record<string, unknown>>;
  open_reason_code: string | null;
  execution_authorized: boolean;
};

export type LegacyEvidenceReviewResponse = {
  id: string;
};

export type SourceWritebackConsentResponse = {
  format_version: number;
  consented: boolean;
  enabled: boolean;
  allowed_prefixes: Array<string>;
  updated_at: string | null;
};

export type TeamAgentSaveResponse = {
  agent: Record<string, unknown>;
};
