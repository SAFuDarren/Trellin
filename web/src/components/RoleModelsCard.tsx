import { useEffect, useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ApiError } from "../api/client";
import { connectionChoiceLabel, useModelConnections, type ModelConnection } from "../api/modelConnections";
import { saveRoleModels, useRoleModels, type ModelRoleId, type RoleModelsMap } from "../api/roleModels";
import { Button } from "../ui/Button";

const ROLES: readonly ModelRoleId[] = ["planning", "proving", "checking"];

function isUsableConnection(connection: ModelConnection): boolean {
  return Boolean(connection.fingerprint) && (connection.status === "connected" || connection.status === "untested");
}

function isCloudConnection(connection: ModelConnection): boolean {
  return String(connection.provider) !== "ollama-native";
}

export function RoleModelsCard({ session }: { session: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const roleModels = useRoleModels(session);
  const connections = useModelConnections(session, true);

  const [draft, setDraft] = useState<RoleModelsMap>({ planning: null, proving: null, checking: null });
  const [confirmExternal, setConfirmExternal] = useState(false);
  const [statusMessage, setStatusMessage] = useState("");
  const [errorMessage, setErrorMessage] = useState("");

  useEffect(() => {
    if (!roleModels.data) return;
    setDraft(roleModels.data.roles);
    setConfirmExternal(false);
  }, [roleModels.data]);

  const usableConnections = (connections.data?.connections ?? []).filter(isUsableConnection);
  const authorizedSet = new Set(roleModels.data?.authorized_connections ?? []);

  const needsExternalConfirm = ROLES.some((role) => {
    const selectedId = draft[role];
    if (!selectedId || authorizedSet.has(selectedId)) return false;
    const conn = usableConnections.find((item) => item.id === selectedId);
    return Boolean(conn && isCloudConnection(conn));
  });

  const mutation = useMutation({
    mutationFn: () =>
      saveRoleModels(session, {
        revision: roleModels.data?.revision ?? 0,
        roles: draft,
        ...(needsExternalConfirm ? { confirm_external: confirmExternal } : {}),
      }),
    onSuccess: (saved) => {
      queryClient.setQueryData(["role-models", session], saved);
      setErrorMessage("");
      setStatusMessage(t("roleModels.saved"));
    },
    onError: (error) => {
      setStatusMessage("");
      const code = error instanceof ApiError ? (error.code ?? error.message) : "role_models.unavailable";
      setErrorMessage(
        t(`roleModels.errors.${code.replace(/^role_models\./, "")}`, {
          defaultValue: t("roleModels.errors.unavailable"),
        }),
      );
    },
  });

  if (roleModels.isError) return null;

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (mutation.isPending || (needsExternalConfirm && !confirmExternal)) return;
    mutation.mutate();
  }

  return (
    <section className="role-models-card" aria-labelledby="role-models-heading">
      <div className="policy-head">
        <div>
          <h2 id="role-models-heading">{t("roleModels.title")}</h2>
          <p className="policy-meta">{t("roleModels.note")}</p>
        </div>
      </div>
      <form className="project-entry-form" onSubmit={onSubmit}>
        {ROLES.map((role) => (
          <label key={role} htmlFor={`role-model-${role}`}>
            <span>{t(`roleModels.roles.${role}.label`)}</span>
            <small className="policy-meta">{t(`roleModels.roles.${role}.hint`)}</small>
            {/* trellin-native: Form field with htmlFor label association and native keyboard selection. */}
            <select
              id={`role-model-${role}`}
              value={draft[role] ?? ""}
              disabled={mutation.isPending || roleModels.isPending}
              onChange={(event) => {
                const value = event.target.value || null;
                setDraft((prev) => ({ ...prev, [role]: value }));
                setStatusMessage("");
                setErrorMessage("");
              }}
            >
              <option value="">{t("roleModels.defaultOption")}</option>
              {usableConnections.map((connection) => (
                <option key={connection.id} value={connection.id}>
                  {connectionChoiceLabel(t, connection)}
                </option>
              ))}
            </select>
          </label>
        ))}
        {needsExternalConfirm && (
          <label className="project-entry-checkbox">
            <input
              type="checkbox"
              checked={confirmExternal}
              onChange={(event) => setConfirmExternal(event.target.checked)}
            />
            <span>{t("roleModels.confirmExternal")}</span>
          </label>
        )}
        {statusMessage && (
          <p className="automation-notice" role="status">
            {statusMessage}
          </p>
        )}
        {errorMessage && (
          <p className="project-entry-status" role="alert">
            {errorMessage}
          </p>
        )}
        <div className="project-entry-buttons">
          <Button
            unstyled
            type="submit"
            className="button primary"
            disabled={mutation.isPending || roleModels.isPending || (needsExternalConfirm && !confirmExternal)}
          >
            {t("roleModels.save")}
          </Button>
        </div>
      </form>
    </section>
  );
}
