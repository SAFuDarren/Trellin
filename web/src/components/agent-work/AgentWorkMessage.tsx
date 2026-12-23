// SPDX-License-Identifier: Apache-2.0
import { useTranslation } from "react-i18next";
import type { AgentWorkTask } from "../../api/agentWork";
import { TechnicalDetails } from "../TechnicalDetails";

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

// Read the server's exact snapshot for both an initial approval and a retry.
function readOutgoing(outgoing: string) {
  let message: unknown;
  try {
    message = JSON.parse(outgoing);
  } catch {
    return "text";
  }
  if (!isRecord(message) || !isRecord(message.user) || typeof message.system !== "string") return null;
  const { title, instructions, criteria, role_instructions: role, inputs } = message.user;
  if (
    typeof title !== "string" ||
    typeof instructions !== "string" ||
    typeof criteria !== "string" ||
    typeof role !== "string" ||
    !isRecord(inputs)
  )
    return null;

  const files: [string, string][] = [];
  let previous = null;
  let extra = Object.keys(message).length > 2 || Object.keys(message.user).length > 5;
  if (isRecord(inputs.files) && typeof inputs.revision === "string") {
    for (const [name, content] of Object.entries(inputs.files)) {
      if (typeof content !== "string") return null;
      files.push([name, content]);
    }
    extra ||= Object.keys(inputs).length > 2;
  } else if (isRecord(inputs.predecessor)) {
    const { title, delivery, ...metadata } = inputs.predecessor;
    if (typeof title !== "string" || !isRecord(delivery)) return null;
    const { summary, body, checks, kind, ...fields } = delivery;
    if (
      typeof summary !== "string" ||
      typeof body !== "string" ||
      !Array.isArray(checks) ||
      !checks.every((check) => typeof check === "string")
    )
      return null;
    previous = { title, summary, body, checks };
    extra ||=
      Object.keys(inputs).length > 1 ||
      Object.keys(fields).length > 0 ||
      Object.keys(metadata).some((key) => !["revision", "sha256", "id"].includes(key)) ||
      typeof kind !== "string" ||
      !["patch", "review", "draft"].includes(kind);
  } else {
    extra ||= Object.keys(inputs).length > 0;
  }
  return { title, instructions, criteria, role, system: message.system, files, previous, extra };
}

export function DeliveryContent({
  delivery,
}: {
  delivery: Pick<NonNullable<AgentWorkTask["delivery"]>, "summary" | "body" | "checks">;
}) {
  const { t } = useTranslation();
  return (
    <>
      {delivery.summary && <p>{delivery.summary}</p>}
      {delivery.body && (
        <pre tabIndex={0} aria-label={t("agentWork.delivery")} className="code-block agent-work-payload">
          {delivery.body}
        </pre>
      )}
      {delivery.checks.length > 0 && (
        <>
          <h4>{t("agentWork.checks")}</h4>
          <ul className="agent-work-checks">
            {delivery.checks.map((check, index) => (
              <li key={index}>{t(`agentWork.check.${check}`, { defaultValue: check })}</li>
            ))}
          </ul>
        </>
      )}
    </>
  );
}

export function OutgoingMessage({ outgoing }: { outgoing: string }) {
  const { t } = useTranslation();
  const message = readOutgoing(outgoing);
  if (message === "text") {
    return (
      <pre tabIndex={0} aria-label={t("agentWork.outgoing")} className="code-block agent-work-payload">
        {outgoing}
      </pre>
    );
  }
  const previous = message?.previous;
  return (
    <section className="agent-work-section">
      {message && (
        <>
          <h4>{message.title}</h4>
          <div className="stack">
            <p className="field-label">{t("agentWork.instructions")}</p>
            <p>{message.instructions}</p>
          </div>
          <div className="stack">
            <p className="field-label">{t("agentWork.criteria")}</p>
            <p>{message.criteria}</p>
          </div>
          {message.role && (
            <div className="stack">
              <p className="field-label">{t("reviewContent.role")}</p>
              <p>{message.role}</p>
            </div>
          )}
          {message.files.length > 0 && <h4>{t("agentWork.files")}</h4>}
          {message.files.map(([name, content]) => (
            <div key={name} className="stack">
              <strong>{name}</strong>
              <pre tabIndex={0} aria-label={name} className="code-block agent-work-payload">
                {content}
              </pre>
            </div>
          ))}
          {previous && (
            <>
              <p className="field-label">{t("agentWork.inputDelivery")}</p>
              <strong>{previous.title}</strong>
              <DeliveryContent delivery={previous} />
            </>
          )}
          <TechnicalDetails summary={t("reviewContent.system")}>
            <p>{message.system}</p>
          </TechnicalDetails>
        </>
      )}
      {(!message || message.extra) && (
        <p className="project-entry-status">{t(message ? "reviewContent.extra" : "reviewContent.unknown")}</p>
      )}
      <TechnicalDetails summary={t("reviewContent.original")}>
        <pre tabIndex={0} aria-label={t("reviewContent.original")} className="code-block agent-work-payload">
          {outgoing}
        </pre>
      </TechnicalDetails>
    </section>
  );
}
