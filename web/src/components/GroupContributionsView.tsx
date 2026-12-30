// SPDX-License-Identifier: Apache-2.0
import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import {
  CONTRIBUTION_GROUP_BY,
  CONTRIBUTION_KINDS,
  GroupApiError,
  clearGroupConnection,
  fetchGroupWorkspaces,
  loadGroupConnection,
  normalizeGroupBaseUrl,
  saveGroupConnection,
  useGroupContributionDetail,
  useGroupContributions,
  type ContributionDetailResponse,
  type ContributionFilters,
  type ContributionGroupBy,
  type ContributionItem,
  type ContributionKind,
  type ContributionState,
  type GroupConnection,
  type GroupWorkspaceSummary,
} from "../api/groupContributions";
import { Badge, type BadgeTone } from "../ui/Badge";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { Field } from "../ui/Field";
import { LoadError, LoadingRegion, PlaceholderBar } from "../ui/LoadingState";
import { Picker } from "../ui/Picker";
import { Tabs } from "../ui/Tabs";
import { timeText } from "../workbench/text";
import { TechnicalDetails } from "./TechnicalDetails";
import "../styles/group-contributions.css";

function kindTone(kind: ContributionKind): BadgeTone {
  switch (kind) {
    case "proof_verification":
      return "ok";
    case "acceptance":
      return "accent";
    case "review":
      return "review";
    default:
      return "neutral";
  }
}

function stateTone(state: ContributionState): BadgeTone {
  switch (state) {
    case "active":
      return "ok";
    case "superseded":
      return "review";
    case "archived":
      return "neutral";
  }
}

function memberLabel(t: TFunction, item: ContributionItem): string {
  if (!item.member) return t("groupContributions.unattributedMember");
  return item.member.display_name || item.member.email || item.member.user_id;
}

function agentLabel(t: TFunction, item: ContributionItem): string | null {
  if (!item.agent) return null;
  return item.agent.label || item.agent.runtime_id || t("groupContributions.unnamedAgent");
}

function workLabel(item: ContributionItem): string | null {
  if (item.work_item?.title) return item.work_item.title;
  if (item.claim?.title) return item.claim.title;
  return item.work_item?.id ?? item.claim?.id ?? null;
}

function formatBytes(t: TFunction, bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return t("groupContributions.unknown");
  if (bytes < 1024) return t("groupContributions.sizeBytes", { count: bytes });
  const kb = bytes / 1024;
  if (kb < 1024) return t("groupContributions.sizeKb", { count: Number(kb.toFixed(1)) });
  return t("groupContributions.sizeMb", { count: Number((kb / 1024).toFixed(2)) });
}

function capabilityTags(capabilities: Record<string, unknown> | undefined): string[] {
  if (!capabilities || typeof capabilities !== "object") return [];
  return Object.entries(capabilities)
    .filter(([, value]) => Boolean(value))
    .map(([key, value]) => (value === true ? key : `${key}: ${String(value)}`));
}

function ConnectionPanel({
  initial,
  onConnect,
  onCancel,
}: {
  initial: GroupConnection | null;
  onConnect: (connection: GroupConnection) => void;
  onCancel?: () => void;
}) {
  const { t } = useTranslation();
  const [baseUrl, setBaseUrl] = useState(initial?.baseUrl ?? "");
  const [sessionToken, setSessionToken] = useState(initial?.sessionToken ?? "");
  const [workspaceId, setWorkspaceId] = useState(initial?.workspaceId ?? "");
  const [workspaceTitle, setWorkspaceTitle] = useState(initial?.workspaceTitle ?? "");
  const [workspaces, setWorkspaces] = useState<GroupWorkspaceSummary[]>([]);
  const [loadingWorkspaces, setLoadingWorkspaces] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleDiscoverWorkspaces() {
    const token = sessionToken.trim();
    if (!token) {
      setError(t("groupContributions.connect.tokenRequired"));
      return;
    }
    setError(null);
    setLoadingWorkspaces(true);
    try {
      const found = await fetchGroupWorkspaces(baseUrl, token);
      setWorkspaces(found);
      if (found.length === 0) {
        setError(t("groupContributions.connect.noWorkspaces"));
      } else if (!workspaceId.trim() && found[0]) {
        setWorkspaceId(found[0].id);
        setWorkspaceTitle(found[0].title);
      }
    } catch (err) {
      if (err instanceof GroupApiError && err.status === 401) {
        setError(t("groupContributions.errors.unauthorized"));
      } else {
        setError(t("groupContributions.connect.loadFailed"));
      }
    } finally {
      setLoadingWorkspaces(false);
    }
  }

  function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    const token = sessionToken.trim();
    const wsId = workspaceId.trim();
    if (!token) {
      setError(t("groupContributions.connect.tokenRequired"));
      return;
    }
    if (!wsId) {
      setError(t("groupContributions.connect.workspaceRequired"));
      return;
    }
    setError(null);
    const matched = workspaces.find((ws) => ws.id === wsId);
    const next: GroupConnection = {
      baseUrl: normalizeGroupBaseUrl(baseUrl),
      sessionToken: token,
      workspaceId: wsId,
      workspaceTitle: matched?.title || workspaceTitle.trim() || undefined,
    };
    saveGroupConnection(next);
    onConnect(next);
  }

  return (
    <form className="contrib-connect-card" onSubmit={handleSubmit} aria-label={t("groupContributions.connect.title")}>
      <div className="contrib-connect-head">
        <h3>{t("groupContributions.connect.title")}</h3>
        <p>{t("groupContributions.connect.subtitle")}</p>
      </div>
      <div className="contrib-connect-grid">
        <Field label={t("groupContributions.connect.hostLabel")} hint={t("groupContributions.connect.hostHint")}>
          {(props) => (
            <input
              {...props}
              type="url"
              placeholder={t("groupContributions.connect.hostPlaceholder")}
              value={baseUrl}
              onChange={(event) => setBaseUrl(event.target.value)}
            />
          )}
        </Field>
        <Field label={t("groupContributions.connect.tokenLabel")} hint={t("groupContributions.connect.tokenHint")}>
          {(props) => (
            <input
              {...props}
              type="password"
              autoComplete="off"
              placeholder={t("groupContributions.connect.tokenPlaceholder")}
              value={sessionToken}
              onChange={(event) => {
                setSessionToken(event.target.value);
                setError(null);
              }}
            />
          )}
        </Field>
      </div>
      <Field
        label={t("groupContributions.connect.workspaceLabel")}
        hint={t("groupContributions.connect.workspaceHint")}
      >
        {(props) => (
          <input
            {...props}
            type="text"
            autoComplete="off"
            placeholder={t("groupContributions.connect.workspacePlaceholder")}
            value={workspaceId}
            onChange={(event) => {
              setWorkspaceId(event.target.value);
              setWorkspaceTitle("");
              setError(null);
            }}
          />
        )}
      </Field>
      {workspaces.length > 0 && (
        <div
          className="contrib-workspace-choices"
          role="group"
          aria-label={t("groupContributions.connect.chooseWorkspace")}
        >
          {workspaces.map((ws) => (
            <Button
              key={ws.id}
              size="compact"
              aria-pressed={workspaceId === ws.id}
              onClick={() => {
                setWorkspaceId(ws.id);
                setWorkspaceTitle(ws.title);
                setError(null);
              }}
            >
              {ws.title}
            </Button>
          ))}
        </div>
      )}
      {error && (
        <p className="contrib-error" role="alert">
          {error}
        </p>
      )}
      <div className="contrib-connect-actions">
        <Button type="submit" variant="primary">
          {t("groupContributions.connect.open")}
        </Button>
        <Button loading={loadingWorkspaces} onClick={() => void handleDiscoverWorkspaces()}>
          {t("groupContributions.connect.loadWorkspaces")}
        </Button>
        {onCancel && (
          <Button variant="ghost" onClick={onCancel}>
            {t("common.cancel")}
          </Button>
        )}
      </div>
    </form>
  );
}

function ContributionRow({
  item,
  selected,
  onSelect,
}: {
  item: ContributionItem;
  selected: boolean;
  onSelect: (item: ContributionItem) => void;
}) {
  const { t, i18n } = useTranslation();
  const member = memberLabel(t, item);
  const agent = agentLabel(t, item);
  const work = workLabel(item);
  const occurred = timeText(i18n.language, item.occurred_at, true);

  return (
    <li>
      <Button
        unstyled
        type="button"
        className="contrib-row-btn"
        data-kind={item.kind}
        data-state={item.state}
        aria-current={selected ? "true" : undefined}
        onClick={() => onSelect(item)}
      >
        <div className="contrib-row-top">
          <div className="contrib-row-badges">
            <Badge tone={kindTone(item.kind)}>{t(`groupContributions.kinds.${item.kind}`)}</Badge>
            {item.state !== "active" && (
              <Badge tone={stateTone(item.state)}>{t(`groupContributions.states.${item.state}`)}</Badge>
            )}
            {item.imported && <Badge tone="accent">{t("groupContributions.badges.imported")}</Badge>}
            {item.retry_count > 0 && (
              <Badge tone="neutral">{t("groupContributions.badges.retries", { count: item.retry_count })}</Badge>
            )}
            {item.repeat_count > 1 && (
              <Badge tone="neutral">{t("groupContributions.badges.repeats", { count: item.repeat_count })}</Badge>
            )}
          </div>
          {occurred && <span className="contrib-row-time">{occurred}</span>}
        </div>
        <p className="contrib-row-summary">{item.summary}</p>
        <div className="contrib-row-meta">
          <span>{t("groupContributions.row.member", { name: member })}</span>
          {agent && <span>{t("groupContributions.row.agent", { name: agent })}</span>}
          {work && <span>{t("groupContributions.row.work", { title: work })}</span>}
        </div>
      </Button>
    </li>
  );
}

function DetailInspector({
  selectedItem,
  detail,
  isPending,
  error,
  onRetry,
  onReconnect,
}: {
  selectedItem: ContributionItem | null;
  detail: ContributionDetailResponse | undefined;
  isPending: boolean;
  error: unknown;
  onRetry: () => void;
  onReconnect: () => void;
}) {
  const { t, i18n } = useTranslation();

  if (!selectedItem) {
    return (
      <aside className="contrib-detail-pane" aria-label={t("groupContributions.detail.heading")}>
        <EmptyState
          title={t("groupContributions.detail.emptyTitle")}
          reason={t("groupContributions.detail.emptyReason")}
        />
      </aside>
    );
  }

  if (isPending) {
    return (
      <aside className="contrib-detail-pane" aria-label={t("groupContributions.detail.heading")}>
        <LoadingRegion className="contrib-loading-stack" label={t("groupContributions.detail.loading")}>
          <PlaceholderBar variant="title" width="75%" />
          <PlaceholderBar variant="line" width="90%" />
          <PlaceholderBar variant="block" height="96px" />
        </LoadingRegion>
      </aside>
    );
  }

  if (error) {
    const apiErr = error instanceof GroupApiError ? error : null;
    if (apiErr && (apiErr.status === 403 || apiErr.status === 404)) {
      return (
        <aside className="contrib-detail-pane" aria-label={t("groupContributions.detail.heading")}>
          <div className="contrib-detail-head">
            <h3>{t("groupContributions.detail.withheldTitle")}</h3>
          </div>
          <p className="contrib-notice" role="status">
            {t("groupContributions.detail.withheldBody")}
          </p>
        </aside>
      );
    }
    if (apiErr && apiErr.status === 401) {
      return (
        <aside className="contrib-detail-pane" aria-label={t("groupContributions.detail.heading")}>
          <p className="contrib-error" role="alert">
            {t("groupContributions.errors.unauthorized")}
          </p>
          <div>
            <Button onClick={onReconnect}>{t("groupContributions.connect.change")}</Button>
          </div>
        </aside>
      );
    }
    return (
      <aside className="contrib-detail-pane" aria-label={t("groupContributions.detail.heading")}>
        <LoadError message={t("groupContributions.detail.loadFailed")} onRetry={onRetry} />
      </aside>
    );
  }

  const item = detail?.contribution ?? selectedItem;
  const evidence = detail?.evidence ?? {};
  const member = memberLabel(t, item);
  const agent = agentLabel(t, item);
  const capabilities = capabilityTags(item.agent?.capabilities);
  const occurred = timeText(i18n.language, item.occurred_at, true) || t("groupContributions.unknown");

  return (
    <aside className="contrib-detail-pane" aria-label={t("groupContributions.detail.heading")}>
      <div className="contrib-detail-head">
        <div className="contrib-row-badges">
          <Badge tone={kindTone(item.kind)}>{t(`groupContributions.kinds.${item.kind}`)}</Badge>
          <Badge tone={stateTone(item.state)}>{t(`groupContributions.states.${item.state}`)}</Badge>
          <Badge tone="neutral">{t(`groupContributions.audiences.${item.audience}`)}</Badge>
          {item.imported && <Badge tone="accent">{t("groupContributions.badges.imported")}</Badge>}
        </div>
        <h3>{item.summary}</h3>
      </div>

      <section className="contrib-detail-section">
        <h4>{t("groupContributions.detail.attribution")}</h4>
        <dl className="contrib-kv">
          <dt>{t("groupContributions.detail.member")}</dt>
          <dd>{member}</dd>
          {item.member?.email && item.member.display_name && (
            <>
              <dt>{t("groupContributions.detail.email")}</dt>
              <dd>{item.member.email}</dd>
            </>
          )}
          {agent && (
            <>
              <dt>{t("groupContributions.detail.agent")}</dt>
              <dd>{agent}</dd>
            </>
          )}
          {capabilities.length > 0 && (
            <>
              <dt>{t("groupContributions.detail.capabilities")}</dt>
              <dd>
                <div className="contrib-row-badges">
                  {capabilities.map((cap) => (
                    <Badge key={cap} tone="neutral">
                      {cap}
                    </Badge>
                  ))}
                </div>
              </dd>
            </>
          )}
          {item.work_item && (
            <>
              <dt>{t("groupContributions.detail.workItem")}</dt>
              <dd>{item.work_item.title || item.work_item.id}</dd>
            </>
          )}
          {item.claim && (
            <>
              <dt>{t("groupContributions.detail.claim")}</dt>
              <dd>{item.claim.title || item.claim.id}</dd>
            </>
          )}
          <dt>{t("groupContributions.detail.recordedAt")}</dt>
          <dd>{occurred}</dd>
          {item.retry_count > 0 && (
            <>
              <dt>{t("groupContributions.detail.retries")}</dt>
              <dd>{t("groupContributions.detail.retriesNote", { count: item.retry_count })}</dd>
            </>
          )}
          {item.repeat_count > 1 && (
            <>
              <dt>{t("groupContributions.detail.repeats")}</dt>
              <dd>{t("groupContributions.detail.repeatsNote", { count: item.repeat_count })}</dd>
            </>
          )}
        </dl>
      </section>

      {evidence.attempt && (
        <section className="contrib-detail-section">
          <h4>{t("groupContributions.detail.attemptEvidence")}</h4>
          <div className="contrib-evidence-box">
            <dl className="contrib-kv">
              <dt>{t("groupContributions.detail.status")}</dt>
              <dd>{evidence.attempt.status}</dd>
              <dt>{t("groupContributions.detail.verification")}</dt>
              <dd>
                <Badge tone={evidence.attempt.verified ? "ok" : "neutral"}>
                  {evidence.attempt.verified
                    ? t("groupContributions.detail.verified")
                    : t("groupContributions.detail.unverified")}
                </Badge>
              </dd>
              {evidence.attempt.lean_version && (
                <>
                  <dt>{t("groupContributions.detail.leanVersion")}</dt>
                  <dd className="contrib-mono">{evidence.attempt.lean_version}</dd>
                </>
              )}
              {evidence.attempt.completed_at && (
                <>
                  <dt>{t("groupContributions.detail.completedAt")}</dt>
                  <dd>{timeText(i18n.language, evidence.attempt.completed_at, true)}</dd>
                </>
              )}
            </dl>
          </div>
        </section>
      )}

      {evidence.attachment && (
        <section className="contrib-detail-section">
          <h4>{t("groupContributions.detail.attachmentEvidence")}</h4>
          <div className="contrib-evidence-box">
            <dl className="contrib-kv">
              <dt>{t("groupContributions.detail.filename")}</dt>
              <dd className="contrib-mono">{evidence.attachment.filename}</dd>
              {evidence.attachment.content_type && (
                <>
                  <dt>{t("groupContributions.detail.contentType")}</dt>
                  <dd>{evidence.attachment.content_type}</dd>
                </>
              )}
              <dt>{t("groupContributions.detail.byteSize")}</dt>
              <dd>{formatBytes(t, evidence.attachment.byte_size)}</dd>
            </dl>
          </div>
        </section>
      )}

      {evidence.review && (
        <section className="contrib-detail-section">
          <h4>{t("groupContributions.detail.reviewEvidence")}</h4>
          <div className="contrib-evidence-box">
            <dl className="contrib-kv">
              <dt>{t("groupContributions.detail.decision")}</dt>
              <dd>
                <Badge tone={evidence.review.decision === "approve" ? "ok" : "review"}>
                  {t(`groupContributions.decisions.${evidence.review.decision}`, {
                    defaultValue: evidence.review.decision,
                  })}
                </Badge>
              </dd>
              {evidence.review.reason && (
                <>
                  <dt>{t("groupContributions.detail.reason")}</dt>
                  <dd>{evidence.review.reason}</dd>
                </>
              )}
              {evidence.review.created_at && (
                <>
                  <dt>{t("groupContributions.detail.reviewedAt")}</dt>
                  <dd>{timeText(i18n.language, evidence.review.created_at, true)}</dd>
                </>
              )}
            </dl>
          </div>
        </section>
      )}

      {evidence.import && (
        <section className="contrib-detail-section">
          <h4>{t("groupContributions.detail.importEvidence")}</h4>
          <div className="contrib-evidence-box">
            <dl className="contrib-kv">
              {evidence.import.source_workspace_title && (
                <>
                  <dt>{t("groupContributions.detail.sourceTitle")}</dt>
                  <dd>{evidence.import.source_workspace_title}</dd>
                </>
              )}
              <dt>{t("groupContributions.detail.importedScope")}</dt>
              <dd>
                {t("groupContributions.detail.importedCounts", {
                  claims: evidence.import.claim_count,
                  dependencies: evidence.import.dependency_count,
                  attachments: evidence.import.attachment_count,
                  reviews: evidence.import.review_count,
                })}
              </dd>
              {evidence.import.created_at && (
                <>
                  <dt>{t("groupContributions.detail.importedAt")}</dt>
                  <dd>{timeText(i18n.language, evidence.import.created_at, true)}</dd>
                </>
              )}
            </dl>
          </div>
        </section>
      )}

      <TechnicalDetails summary={t("groupContributions.detail.versionDetails")}>
        <dl className="contrib-kv">
          <dt>{t("groupContributions.detail.target")}</dt>
          <dd className="contrib-mono">{item.target.href}</dd>
          {item.target.version_digest && (
            <>
              <dt>{t("groupContributions.detail.versionDigest")}</dt>
              <dd className="contrib-mono">{item.target.version_digest}</dd>
            </>
          )}
          {item.version.attempt_id && (
            <>
              <dt>{t("groupContributions.detail.attemptId")}</dt>
              <dd className="contrib-mono">{item.version.attempt_id}</dd>
            </>
          )}
          {item.version.lease_generation !== null && (
            <>
              <dt>{t("groupContributions.detail.leaseGeneration")}</dt>
              <dd className="contrib-mono">{item.version.lease_generation}</dd>
            </>
          )}
          {item.version.input_sha256 && (
            <>
              <dt>{t("groupContributions.detail.inputDigest")}</dt>
              <dd className="contrib-mono">{item.version.input_sha256}</dd>
            </>
          )}
          {item.version.result_sha256 && (
            <>
              <dt>{t("groupContributions.detail.resultDigest")}</dt>
              <dd className="contrib-mono">{item.version.result_sha256}</dd>
            </>
          )}
          {item.version.receipt_sha256 && (
            <>
              <dt>{t("groupContributions.detail.receiptDigest")}</dt>
              <dd className="contrib-mono">{item.version.receipt_sha256}</dd>
            </>
          )}
          {item.version.evidence_sha256 && (
            <>
              <dt>{t("groupContributions.detail.evidenceDigest")}</dt>
              <dd className="contrib-mono">{item.version.evidence_sha256}</dd>
            </>
          )}
          {item.version.manifest_sha256 && (
            <>
              <dt>{t("groupContributions.detail.manifestDigest")}</dt>
              <dd className="contrib-mono">{item.version.manifest_sha256}</dd>
            </>
          )}
          {evidence.attachment?.content_sha256 && (
            <>
              <dt>{t("groupContributions.detail.attachmentDigest")}</dt>
              <dd className="contrib-mono">{evidence.attachment.content_sha256}</dd>
            </>
          )}
          {item.version.source_database_id && (
            <>
              <dt>{t("groupContributions.detail.sourceRecordId")}</dt>
              <dd className="contrib-mono">{item.version.source_database_id}</dd>
            </>
          )}
        </dl>
      </TechnicalDetails>
    </aside>
  );
}

export function GroupContributionsView() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [connection, setConnection] = useState<GroupConnection | null>(() => loadGroupConnection());
  const [editingConnection, setEditingConnection] = useState(false);
  const [filters, setFilters] = useState<ContributionFilters>({
    groupBy: "member",
    includeArchived: false,
    includeSuperseded: false,
  });
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const listQuery = useGroupContributions(connection, filters);
  const items = useMemo(() => listQuery.data?.items ?? [], [listQuery.data?.items]);
  const itemsById = useMemo(() => new Map(items.map((item) => [item.id, item])), [items]);

  const selectedItem = useMemo(() => {
    if (!items.length) return null;
    if (selectedId && itemsById.has(selectedId)) return itemsById.get(selectedId) ?? null;
    return items[0] ?? null;
  }, [items, itemsById, selectedId]);

  const detailSelection = useMemo(
    () => (selectedItem ? { kind: selectedItem.kind, sourceId: selectedItem.source_id } : null),
    [selectedItem],
  );
  const detailQuery = useGroupContributionDetail(connection, detailSelection);

  const memberOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const item of items) {
      if (item.member?.user_id) {
        map.set(item.member.user_id, memberLabel(t, item));
      }
    }
    return [...map.entries()].map(([id, label]) => ({ id, label }));
  }, [items, t]);

  const agentOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const item of items) {
      if (item.agent?.runtime_id) {
        map.set(item.agent.runtime_id, agentLabel(t, item) ?? item.agent.runtime_id);
      }
    }
    return [...map.entries()].map(([id, label]) => ({ id, label }));
  }, [items, t]);

  const workOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const item of items) {
      if (item.work_item?.id) {
        map.set(item.work_item.id, item.work_item.title || item.work_item.id);
      }
    }
    return [...map.entries()].map(([id, label]) => ({ id, label }));
  }, [items]);

  function handleDisconnect() {
    clearGroupConnection();
    setConnection(null);
    setEditingConnection(false);
    setSelectedId(null);
    queryClient.removeQueries({ queryKey: ["group-contributions"] });
    queryClient.removeQueries({ queryKey: ["group-contribution-detail"] });
  }

  function clearFacetFilters() {
    setFilters((prev) => ({
      ...prev,
      kind: undefined,
      memberId: undefined,
      runtimeId: undefined,
      workItemId: undefined,
      claimId: undefined,
    }));
  }

  if (!connection || editingConnection) {
    return (
      <div className="page-body contrib-shell">
        <ConnectionPanel
          initial={connection}
          onConnect={(next) => {
            setConnection(next);
            setEditingConnection(false);
            setSelectedId(null);
          }}
          onCancel={connection ? () => setEditingConnection(false) : undefined}
        />
      </div>
    );
  }

  const counts = listQuery.data?.counts;
  const groups = listQuery.data?.groups ?? [];
  const hasFacetFilter = Boolean(
    filters.kind || filters.memberId || filters.runtimeId || filters.workItemId || filters.claimId,
  );
  const groupTabs = CONTRIBUTION_GROUP_BY.map((id) => ({
    id,
    label: t(`groupContributions.groupBy.${id}`),
  }));

  return (
    <div className="page-body contrib-shell">
      <div className="contrib-workspace-bar">
        <div className="contrib-workspace-meta">
          <span className="contrib-workspace-name">
            {connection.workspaceTitle || t("groupContributions.connectedWorkspace")}
          </span>
          <Badge tone="neutral">{connection.workspaceId}</Badge>
          {counts && <Badge tone="accent">{t("groupContributions.counts.total", { count: counts.total })}</Badge>}
        </div>
        <div className="contrib-workspace-actions">
          <Button size="compact" onClick={() => void listQuery.refetch()} loading={listQuery.isFetching}>
            {t("groupContributions.actions.refresh")}
          </Button>
          <Button size="compact" onClick={() => setEditingConnection(true)}>
            {t("groupContributions.connect.change")}
          </Button>
          <Button size="compact" variant="ghost" onClick={handleDisconnect}>
            {t("groupContributions.connect.disconnect")}
          </Button>
        </div>
      </div>

      {counts && (
        <div className="contrib-summary-grid" role="group" aria-label={t("groupContributions.filters.kindSummary")}>
          {CONTRIBUTION_KINDS.map((kind) => (
            <Button
              key={kind}
              unstyled
              type="button"
              className="contrib-kind-card"
              data-kind={kind}
              aria-pressed={filters.kind === kind}
              onClick={() =>
                setFilters((prev) => ({
                  ...prev,
                  kind: prev.kind === kind ? undefined : kind,
                }))
              }
            >
              <span className="contrib-kind-card-label">{t(`groupContributions.kinds.${kind}`)}</span>
              <span className="contrib-kind-card-count">{counts[kind]}</span>
            </Button>
          ))}
        </div>
      )}

      <div className="contrib-toolbar">
        <Tabs
          label={t("groupContributions.groupBy.label")}
          items={groupTabs}
          value={filters.groupBy}
          onChange={(id) =>
            setFilters((prev) => ({
              ...prev,
              groupBy: id as ContributionGroupBy,
            }))
          }
        />

        <div className="contrib-toolbar-group">
          {memberOptions.length > 0 && (
            <Picker
              label={
                filters.memberId
                  ? (memberOptions.find((option) => option.id === filters.memberId)?.label ??
                    t("groupContributions.filters.member"))
                  : t("groupContributions.filters.allMembers")
              }
              searchLabel={t("groupContributions.filters.searchMember")}
              emptyLabel={t("groupContributions.filters.noMatch")}
              value={filters.memberId ?? ""}
              groups={[
                {
                  label: t("groupContributions.filters.member"),
                  options: [{ id: "", label: t("groupContributions.filters.allMembers") }, ...memberOptions],
                },
              ]}
              onSelect={(id) =>
                setFilters((prev) => ({
                  ...prev,
                  memberId: id || undefined,
                }))
              }
            />
          )}
          {agentOptions.length > 0 && (
            <Picker
              label={
                filters.runtimeId
                  ? (agentOptions.find((option) => option.id === filters.runtimeId)?.label ??
                    t("groupContributions.filters.agent"))
                  : t("groupContributions.filters.allAgents")
              }
              searchLabel={t("groupContributions.filters.searchAgent")}
              emptyLabel={t("groupContributions.filters.noMatch")}
              value={filters.runtimeId ?? ""}
              groups={[
                {
                  label: t("groupContributions.filters.agent"),
                  options: [{ id: "", label: t("groupContributions.filters.allAgents") }, ...agentOptions],
                },
              ]}
              onSelect={(id) =>
                setFilters((prev) => ({
                  ...prev,
                  runtimeId: id || undefined,
                }))
              }
            />
          )}
          {workOptions.length > 0 && (
            <Picker
              label={
                filters.workItemId
                  ? (workOptions.find((option) => option.id === filters.workItemId)?.label ??
                    t("groupContributions.filters.work"))
                  : t("groupContributions.filters.allWork")
              }
              searchLabel={t("groupContributions.filters.searchWork")}
              emptyLabel={t("groupContributions.filters.noMatch")}
              value={filters.workItemId ?? ""}
              groups={[
                {
                  label: t("groupContributions.filters.work"),
                  options: [{ id: "", label: t("groupContributions.filters.allWork") }, ...workOptions],
                },
              ]}
              onSelect={(id) =>
                setFilters((prev) => ({
                  ...prev,
                  workItemId: id || undefined,
                }))
              }
            />
          )}
          <Button
            size="compact"
            aria-pressed={filters.includeSuperseded}
            onClick={() =>
              setFilters((prev) => ({
                ...prev,
                includeSuperseded: !prev.includeSuperseded,
              }))
            }
          >
            {t("groupContributions.filters.includeSuperseded")}
          </Button>
          <Button
            size="compact"
            aria-pressed={filters.includeArchived}
            onClick={() =>
              setFilters((prev) => ({
                ...prev,
                includeArchived: !prev.includeArchived,
              }))
            }
          >
            {t("groupContributions.filters.includeArchived")}
          </Button>
          {hasFacetFilter && (
            <Button size="compact" variant="ghost" onClick={clearFacetFilters}>
              {t("groupContributions.filters.clear")}
            </Button>
          )}
        </div>
      </div>

      {listQuery.isPending ? (
        <LoadingRegion className="contrib-loading-stack" label={t("groupContributions.loading")}>
          <PlaceholderBar variant="block" height="72px" />
          <PlaceholderBar variant="block" height="72px" />
          <PlaceholderBar variant="block" height="72px" />
        </LoadingRegion>
      ) : listQuery.isError ? (
        listQuery.error instanceof GroupApiError && listQuery.error.status === 401 ? (
          <EmptyState
            title={t("groupContributions.errors.unauthorized")}
            reason={t("groupContributions.errors.reconnectHint")}
            action={{ label: t("groupContributions.connect.change"), onClick: () => setEditingConnection(true) }}
          />
        ) : listQuery.error instanceof GroupApiError && listQuery.error.status === 403 ? (
          <EmptyState
            title={t("groupContributions.errors.forbidden")}
            reason={t("groupContributions.errors.forbiddenHint")}
            action={{ label: t("groupContributions.connect.change"), onClick: () => setEditingConnection(true) }}
          />
        ) : (
          <LoadError
            message={t("groupContributions.errors.loadFailed")}
            onRetry={() => void listQuery.refetch()}
            retrying={listQuery.isFetching}
          />
        )
      ) : items.length === 0 ? (
        <EmptyState
          title={t(hasFacetFilter ? "groupContributions.empty.filteredTitle" : "groupContributions.empty.title")}
          reason={t(hasFacetFilter ? "groupContributions.empty.filteredReason" : "groupContributions.empty.reason")}
          action={
            hasFacetFilter ? { label: t("groupContributions.filters.clear"), onClick: clearFacetFilters } : undefined
          }
        />
      ) : (
        <div className="contrib-layout">
          <div className="contrib-list-pane" aria-label={t("groupContributions.listHeading")}>
            {filters.groupBy === "none" ? (
              <ul className="contrib-rows">
                {items.map((item) => (
                  <ContributionRow
                    key={item.id}
                    item={item}
                    selected={selectedItem?.id === item.id}
                    onSelect={(chosen) => setSelectedId(chosen.id)}
                  />
                ))}
              </ul>
            ) : (
              groups.map((group) => {
                const groupItems = group.item_ids
                  .map((id) => itemsById.get(id))
                  .filter((entry): entry is ContributionItem => Boolean(entry));
                return (
                  <section key={group.key} className="contrib-group-card" aria-label={group.label}>
                    <header className="contrib-group-head">
                      <h3 className="contrib-group-title">{group.label}</h3>
                      <div className="contrib-group-counts">
                        <Badge tone="accent">
                          {t("groupContributions.counts.total", { count: group.counts.total })}
                        </Badge>
                        {CONTRIBUTION_KINDS.filter((kind) => group.counts[kind] > 0).map((kind) => (
                          <Badge key={kind} tone={kindTone(kind)}>
                            {t("groupContributions.counts.kindShort", {
                              kind: t(`groupContributions.kinds.${kind}`),
                              count: group.counts[kind],
                            })}
                          </Badge>
                        ))}
                      </div>
                    </header>
                    <ul className="contrib-rows">
                      {groupItems.map((item) => (
                        <ContributionRow
                          key={item.id}
                          item={item}
                          selected={selectedItem?.id === item.id}
                          onSelect={(chosen) => setSelectedId(chosen.id)}
                        />
                      ))}
                    </ul>
                  </section>
                );
              })
            )}
          </div>

          <DetailInspector
            selectedItem={selectedItem}
            detail={detailQuery.data}
            isPending={detailQuery.isPending}
            error={detailQuery.error}
            onRetry={() => void detailQuery.refetch()}
            onReconnect={() => setEditingConnection(true)}
          />
        </div>
      )}
    </div>
  );
}
