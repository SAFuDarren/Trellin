import { useTranslation } from "react-i18next";
import type { ProjectFoundation } from "../api/projectCanvas";
import { destinationHref } from "../shell/spaces";
import { statusSpec } from "../ui/status";
import { StatusMark } from "../ui/StatusMark";
import type { Point } from "../workbench/graph";
import { CANVAS_CARD_HEIGHT, CANVAS_CARD_WIDTH } from "../workbench/projectCanvasLayout";
import "./project-canvas-foundations.css";

export function ProjectFoundationState({ status }: { status: ProjectFoundation["status"] }) {
  const { t } = useTranslation();
  const label = t(statusSpec("foundation", status).key);
  return (
    <span className="project-canvas-foundation-state">
      <StatusMark kind="foundation" value={status} label={label} />
      <span>{label}</span>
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
  const label = t(statusSpec("foundation", node.status).key);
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
