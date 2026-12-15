import { useTranslation } from "react-i18next";

export function RefreshRetryAlert({
  className = "project-entry-status",
  buttonClassName = "button",
  retrying = false,
  onRetry,
}: {
  className?: string;
  buttonClassName?: string;
  retrying?: boolean;
  onRetry: () => void;
}) {
  const { t } = useTranslation();
  const retryButton = (
    /* trellin-native: no shared Button primitive yet (#226); matches surrounding status alert styling */
    <button type="button" className={buttonClassName} disabled={retrying} onClick={onRetry}>
      {t(retrying ? "common.loading" : "common.retryRefresh")}
    </button>
  );
  return (
    <div className={className} role="alert">
      <span>{t("common.refreshFailed")}</span> {retryButton}
    </div>
  );
}
