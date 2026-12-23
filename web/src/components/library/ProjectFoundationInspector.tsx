import { Button } from "../../ui/Button";
import { useTranslation } from "react-i18next";
import { useProjectCanvasClaims, useProjectCanvasFoundations } from "../../api/projectCanvas";
import { useLibraryVersion } from "../../api/sections";
import { LeanStatementBlock } from "../LeanStatementBlock";
import { ProjectFoundationState } from "../ProjectCanvasFoundationCard";
import { TechnicalDetails } from "../TechnicalDetails";
import { LoadError, LoadingRegion, PlaceholderBar } from "../../ui/LoadingState";

export function ProjectFoundationInspector({
  session,
  id,
  onOpen,
}: {
  session: string;
  id: string;
  onOpen: (claimId: string) => void;
}) {
  const { t } = useTranslation();
  const foundations = useProjectCanvasFoundations(session, true);
  const claims = useProjectCanvasClaims(session, true);
  const node = foundations.data?.nodes.find(({ reference }) => reference.basis_version_id === id);
  const version = useLibraryVersion(session, id, Boolean(node));
  const item = version.data;
  if (
    foundations.isError ||
    (foundations.isSuccess && !node) ||
    version.isError ||
    (item && node && (item.id !== id || item.sha256 !== node.reference.sha256))
  ) {
    return (
      <aside className="aside" aria-label={t("projectCanvas.foundations.label")}>
        <LoadError
          message={t("projectCanvas.foundations.itemUnavailable")}
          onRetry={() => {
            void foundations.refetch();
            if (node) void version.refetch();
          }}
          retrying={foundations.isFetching || version.isFetching}
        />
      </aside>
    );
  }
  if (!node || !item) {
    return (
      <aside className="aside" aria-label={t("projectCanvas.foundations.label")}>
        <LoadingRegion className="library-aside-loading" label={t("common.loading")}>
          <PlaceholderBar width="42%" />
          <PlaceholderBar variant="title" width="76%" />
          <PlaceholderBar width="94%" />
          <PlaceholderBar variant="code" width="100%" />
        </LoadingRegion>
      </aside>
    );
  }

  const usedBy = [
    ...new Set(foundations.data?.edges.filter(({ source }) => source === node.id).map(({ target }) => target)),
  ];
  const titles = new Map(claims.data?.claims.map((claim) => [claim.id, claim.title]));
  return (
    <aside className="aside" aria-label={node.title}>
      <span className="field-label">{t(`library.kinds.${node.kind}`)}</span>
      <h3>{node.title}</h3>
      {item.natural && item.natural.trim() !== node.title && <p>{item.natural}</p>}
      {item.lean && <LeanStatementBlock text={item.lean} />}
      <dl className="facts">
        <dt>{t("library.version")}</dt>
        <dd>{t("projectCanvas.foundations.version", { version: node.reference.version })}</dd>
        <dt>{t("library.state")}</dt>
        <dd>
          <ProjectFoundationState status={node.status} />
        </dd>
        <dt>{t("library.usedBy")}</dt>
        <dd>
          {usedBy.map((target) => (
            <Button unstyled type="button" className="relation" key={target} onClick={() => onOpen(target)}>
              {titles.get(target) || t("sidebar.untitled")}
            </Button>
          ))}
        </dd>
      </dl>
      <TechnicalDetails>
        <dl className="facts">
          <dt>{t("reference.sha256")}</dt>
          <dd className="mono">{node.reference.sha256}</dd>
        </dl>
      </TechnicalDetails>
    </aside>
  );
}
