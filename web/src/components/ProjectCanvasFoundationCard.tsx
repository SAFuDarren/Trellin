import { useTranslation } from "react-i18next";
import type { ProjectFoundation } from "../api/projectCanvas";
import { destinationHref } from "../shell/spaces";
import type { Point } from "../workbench/graph";
import { CANVAS_CARD_HEIGHT, CANVAS_CARD_WIDTH } from "../workbench/projectCanvasLayout";
import "./project-canvas-foundations.css";

const STATUS = {
  current: { label: "projectCanvas.foundations.current", tone: "ok" },
  stale: { label: "library.needsRecheck", tone: "warn" },
  retired: { label: "projectCanvas.foundations.retired", tone: "bad" },
} as const;

export function ProjectFoundationState({ status }: { status: ProjectFoundation["status"] }) {
  const { t } = useTranslation();
  return (
    <span className="project-canvas-foundation-state">
      <span className="status-dot" data-tone={STATUS[status].tone} aria-hidden="true" />
      <span>{t(STATUS[status].label)}</span>
    </span>
  );
}

export function ProjectCanvasFoundationCard({
  node,
  point,
  targets,
  disabled,
  onFocus,
}: {
  node: ProjectFoundation;
  point: Point;
  targets: string[];
  disabled: boolean;
  onFocus: () => void;
}) {
  const { t } = useTranslation();
  const kind = t(`library.kinds.${node.kind}`);
  const status = STATUS[node.status];
  const label = t(status.label);
  const version = t("projectCanvas.foundations.version", { version: node.reference.version });
  const description = t("projectCanvas.foundations.usedBy", {
    claims: targets.join(t("projectCanvas.foundations.separator")),
  });
  return (
    <a
      className="project-canvas-foundation"
      data-foundation-id={node.id}
      data-kind={node.kind}
      data-status={node.status}
      href={disabled ? undefined : destinationHref("library", `foundation~${node.reference.basis_version_id}`)}
      aria-label={node.title}
      aria-description={[kind, label, version, description].join(" · ")}
      title={`${node.title} · ${description}`}
      draggable={false}
      style={{ left: point.x, top: point.y, width: CANVAS_CARD_WIDTH, height: CANVAS_CARD_HEIGHT }}
      onFocus={(event) => {
        if (event.currentTarget.matches(":focus-visible")) onFocus();
      }}
    >
      <span className="project-canvas-foundation-meta">
        <span>{kind}</span>
        <span>{version}</span>
      </span>
      <span className="project-canvas-title">{node.title}</span>
      <ProjectFoundationState status={node.status} />
    </a>
  );
}
