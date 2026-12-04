import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

export function TechnicalDetails({
  summary,
  className,
  children,
}: {
  summary?: string;
  className?: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <details className={className ? `technical-details ${className}` : "technical-details"}>
      <summary>{summary ?? t("common.technicalDetails")}</summary>
      <div className="technical-details-body">{children}</div>
    </details>
  );
}
