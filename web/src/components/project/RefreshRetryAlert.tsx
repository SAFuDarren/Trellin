import { useTranslation } from "react-i18next";
import { Button } from "../../ui/Button";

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
    <Button unstyled className={buttonClassName} disabled={retrying} onClick={onRetry}>
      {t(retrying ? "common.loading" : "common.retryRefresh")}
    </Button>
  );
  return (
    <div className={className} role="alert">
      <span>{t("common.refreshFailed")}</span> {retryButton}
    </div>
  );
}
