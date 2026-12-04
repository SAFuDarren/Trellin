import { useTranslation } from "react-i18next";
import type { LeanErrorTranslation } from "../api/leanSetup";
import { translateLeanError } from "../workbench/leanErrors";
import { TechnicalDetails } from "./TechnicalDetails";

export function LeanErrorBanner({ error, rawLog }: { error?: LeanErrorTranslation; rawLog?: string }) {
  const { t } = useTranslation();
  const translated = error ?? (rawLog ? translateLeanError(rawLog) : null);
  if (!translated) return null;

  const summary = t(`leanSetup.errors.${translated.code}.summary`, {
    detail: translated.detail ?? "",
    defaultValue: t("leanSetup.errors.unknown.summary"),
  });
  const hint = t(`leanSetup.errors.${translated.code}.hint`, {
    defaultValue: t("leanSetup.errors.unknown.hint"),
  });

  return (
    <div className="lean-error-banner" role="alert">
      <p>
        <strong>{summary}</strong>
      </p>
      {translated.detail && <p className="lean-error-detail">{translated.detail}</p>}
      <p>{hint}</p>
      {translated.raw_log && (
        <TechnicalDetails summary={t("leanSetup.rawLog")}>
          <pre>{translated.raw_log}</pre>
        </TechnicalDetails>
      )}
    </div>
  );
}
