import { Button } from "../ui/Button";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { fetchLeanSetup, prepareLeanSetup, type LeanErrorTranslation, type LeanSetupStatus } from "../api/leanSetup";
import { LeanErrorBanner } from "./LeanErrorBanner";
import { TechnicalDetails } from "./TechnicalDetails";

export function LeanSetupCard({ session }: { session?: string }) {
  const { t } = useTranslation();
  const [status, setStatus] = useState<LeanSetupStatus | null>(null);
  const [diagnostic, setDiagnostic] = useState<LeanErrorTranslation | null>(null);
  const [requestError, setRequestError] = useState<string | null>(null);
  const [pending, setPending] = useState<"check" | "prepare" | null>(null);

  async function runCheck() {
    if (!session || pending) return;
    setPending("check");
    setRequestError(null);
    setDiagnostic(null);
    try {
      setStatus(await fetchLeanSetup(session));
    } catch (err) {
      setRequestError(err instanceof Error ? err.message : "lean_setup.unavailable");
    } finally {
      setPending(null);
    }
  }

  async function runPrepare(fetchMathlib: boolean) {
    if (!session || pending) return;
    setPending("prepare");
    setRequestError(null);
    setDiagnostic(null);
    try {
      const next = await prepareLeanSetup(session, { fetch_mathlib: fetchMathlib });
      setStatus(next);
      setDiagnostic(next.error ?? null);
    } catch (err) {
      setRequestError(err instanceof Error ? err.message : "lean_setup.unavailable");
    } finally {
      setPending(null);
    }
  }

  const busy = pending !== null;

  return (
    <div className="lean-setup-card">
      <div className="choices">
        <Button unstyled type="button" className="button" disabled={busy || !session} onClick={() => void runCheck()}>
          {pending === "check" ? t("leanSetup.checking") : status ? t("leanSetup.recheck") : t("leanSetup.check")}
        </Button>
        {status?.can_prepare && (
          <Button
            unstyled
            type="button"
            className="button"
            disabled={busy || !session}
            onClick={() => void runPrepare(false)}
          >
            {pending === "prepare" ? t("leanSetup.preparing") : t("leanSetup.prepare")}
          </Button>
        )}
        {status?.can_fetch_mathlib && (
          <Button
            unstyled
            type="button"
            className="button"
            disabled={busy || !session}
            onClick={() => void runPrepare(true)}
          >
            {pending === "prepare" ? t("leanSetup.preparing") : t("leanSetup.fetchMathlib")}
          </Button>
        )}
      </div>

      {!status && !requestError && <p className="lean-setup-hint">{t("leanSetup.idleHint")}</p>}

      {status && (
        <div className="lean-setup-status" role="status">
          <p>
            <strong>{t(`leanSetup.states.${status.state}.title`)}</strong>
          </p>
          <p>{t(`leanSetup.states.${status.state}.detail`, { toolchain: status.toolchain })}</p>
          {status.state === "missing_toolchain" && (
            <TechnicalDetails summary={t("leanSetup.installHelp")}>
              <p>{t("leanSetup.installSteps")}</p>
              <p className="lean-setup-command">
                <code>{`elan toolchain install ${status.toolchain}`}</code>
              </p>
            </TechnicalDetails>
          )}
        </div>
      )}

      {requestError && (
        <p role="alert">{t(`errors.${requestError}`, { defaultValue: t("errors.lean_setup.unavailable") })}</p>
      )}

      {diagnostic && <LeanErrorBanner error={diagnostic} />}
    </div>
  );
}
