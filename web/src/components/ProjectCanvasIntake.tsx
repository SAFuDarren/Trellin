import { Button } from "../ui/Button";
import { useId } from "react";
import { useTranslation } from "react-i18next";
import type { ProjectCanvasIntake, ProjectIntakeItem } from "../api/projectCanvas";
import type { Point } from "../workbench/graph";
import {
  CANVAS_CARD_HEIGHT,
  CANVAS_CARD_WIDTH,
  CANVAS_ROW_STEP,
  layoutProjectCanvasClaims,
} from "../workbench/projectCanvasLayout";
import { Popover } from "./FloatingControls";
import "../styles/project-canvas-intake.css";

type IntakeNode = ProjectIntakeItem | { id: "question"; kind: "question"; label: string; source?: undefined };

export function placeProjectCanvasIntake(
  intake: ProjectCanvasIntake | null | undefined,
  existing: readonly { point: Point }[],
) {
  if (!intake) return [];
  const nodes: IntakeNode[] = [{ id: "question", kind: "question", label: intake.question }, ...intake.items];
  const positioned = nodes.map((node) => ({
    id: node.id,
    uses: intake.links.filter((edge) => edge.dependent === node.id).map((edge) => edge.prerequisite),
  }));
  const points = layoutProjectCanvasClaims(positioned, {});
  const left = existing.length ? Math.min(...existing.map(({ point }) => point.x)) : 0;
  const top = existing.length ? Math.max(...existing.map(({ point }) => point.y)) + CANVAS_ROW_STEP : 0;
  return nodes.map((node) => {
    const point = points.get(node.id)!;
    return { id: node.id, node, point: { x: left + point.x, y: top + point.y } };
  });
}

export function ProjectCanvasIntakeCard({
  node,
  point,
  prerequisites,
  disabled,
  onKeyboardFocus,
}: {
  node: IntakeNode;
  point: Point;
  prerequisites: { id: string; label: string }[];
  disabled: boolean;
  onKeyboardFocus: () => void;
}) {
  const { t } = useTranslation();
  const panelId = useId();
  const kind = t(`projectCanvas.intake.${node.kind}`);
  const location = node.source?.page
    ? t("projectCanvas.intake.filePage", { file: node.source.file, page: node.source.page })
    : node.source?.file;
  return (
    <div
      className="project-canvas-intake"
      data-intake-id={node.id}
      data-kind={node.kind}
      style={{ left: point.x, top: point.y, width: CANVAS_CARD_WIDTH, height: CANVAS_CARD_HEIGHT }}
      onFocus={(event) => {
        if (event.currentTarget.contains(event.target) && event.target.matches(":focus-visible")) onKeyboardFocus();
      }}
    >
      <Popover
        label={node.label}
        triggerTitle={kind}
        triggerClassName="project-intake-card"
        className="project-intake-evidence"
        popup="dialog"
        panelId={panelId}
        disabled={disabled}
        trigger={
          <>
            <span className="project-intake-kind">{kind}</span>
            <span className="project-canvas-title">{node.label}</span>
          </>
        }
      >
        {(dismiss) => (
          <>
            <header>
              <p className="project-intake-kind">{kind}</p>
              <Button unstyled className="button" type="button" onClick={() => dismiss()}>
                {t("projectCanvas.intake.close")}
              </Button>
            </header>
            <h3>{node.label}</h3>
            {node.source && (
              <figure>
                <figcaption>{location}</figcaption>
                <blockquote>{node.source.quote}</blockquote>
              </figure>
            )}
            {prerequisites.length > 0 && (
              <section aria-label={t("projectCanvas.intake.prerequisites")}>
                <h4>{t("projectCanvas.intake.prerequisites")}</h4>
                <ul>
                  {prerequisites.map(({ label, id }) => (
                    <li key={id}>{label}</li>
                  ))}
                </ul>
              </section>
            )}
          </>
        )}
      </Popover>
    </div>
  );
}
