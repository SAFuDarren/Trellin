import { useId, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../api/client";
import { useIntakeGrantChange, useIntakeGrants } from "../api/intakeGrants";
import {
  API_MODEL_PROVIDERS,
  CUSTOM_URL_MODEL_PROVIDERS,
  connectionLabel,
  connectionModelLabel,
  modelConnectionsKey,
  NATIVE_DEFAULT_MODEL,
  useModelConnections,
  type DiscoveredModelProvider,
  type ModelConnection,
  type NativeModelProvider,
} from "../api/modelConnections";
import { TechnicalDetails } from "./TechnicalDetails";
import "../styles/project-entry.css";
import { Button } from "../ui/Button";

const LOGIN_COMMANDS: Record<NativeModelProvider, string> = {
  "codex-cli": "codex login",
  "claude-code": "claude auth login",
};

const CUSTOM_MODEL = "_custom";

function NativeModelChoice({
  discovery,
  list,
  disabled,
  connect,
}: {
  discovery: DiscoveredModelProvider;
  list: ModelConnection[];
  disabled: boolean;
  connect: (provider: NativeModelProvider, model: string) => void;
}) {
  const { t } = useTranslation();
  const [choice, setChoice] = useState(NATIVE_DEFAULT_MODEL);
  const [customModel, setCustomModel] = useState("");
  const { provider, status, models = [] } = discovery;
  const name = t(`team.providers.${provider}`);
  const signedIn = status === "signed_in";
  const model = choice === CUSTOM_MODEL ? customModel.trim() : choice;
  const added = list.some((item) => item.provider === provider && item.model === model);
  const message = signedIn
    ? t("modelConnections.signedIn")
    : status === "connection.authentication"
      ? t("modelConnections.signIn", { name })
      : t(`errors.${status}`, { defaultValue: t("modelConnections.failed") });
  return (
    <li className="project-entry-item">
      <strong>{name}</strong>
      <p>{message}</p>
      {status === "connection.authentication" && (
        <TechnicalDetails summary={t("modelConnections.signInHelp")}>
          <code>{LOGIN_COMMANDS[provider]}</code>
        </TechnicalDetails>
      )}
      {signedIn && (
        <>
          <label>
            {t("modelConnections.nativeModel", { name })}
            {/* trellin-native: Native model selector with keyboard type-ahead inside the connection card. */}
            <select value={choice} onChange={(event) => setChoice(event.target.value)} disabled={disabled}>
              <option value={NATIVE_DEFAULT_MODEL}>{t("modelConnections.defaultModel")}</option>
              {models.map(({ id, label }) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
              {choice !== NATIVE_DEFAULT_MODEL &&
                choice !== CUSTOM_MODEL &&
                !models.some(({ id }) => id === choice) && <option value={choice}>{choice}</option>}
              <option value={CUSTOM_MODEL}>{t("modelConnections.customModel")}</option>
            </select>
          </label>
          {choice === CUSTOM_MODEL && (
            <label>
              {t("modelConnections.model")}
              <input
                value={customModel}
                onChange={(event) => setCustomModel(event.target.value)}
                maxLength={255}
                disabled={disabled}
                spellCheck={false}
                autoComplete="off"
              />
            </label>
          )}
          {provider === "codex-cli" && !models.length && <p>{t("modelConnections.catalogUnavailable")}</p>}
          {provider === "claude-code" && <p>{t("modelConnections.aliasAvailability")}</p>}
        </>
      )}
      <div className="choices">
        <Button
          unstyled
          type="button"
          className="button"
          disabled={disabled || !signedIn || !model || added}
          onClick={() => connect(provider, model)}
        >
          {t(added ? "modelConnections.nativeAdded" : "modelConnections.nativeConnect", { name })}
        </Button>
      </div>
    </li>
  );
}

export function ModelConnections({ session, onClose }: { session: string; onClose?: () => void }) {
  const { t } = useTranslation();
  const queries = useQueryClient();
  const inDialog = Boolean(onClose);
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const connections = useModelConnections(session);
  const grants = useIntakeGrants(session);
  const grantChange = useIntakeGrantChange(session);
  const [adding, setAdding] = useState<"native" | "api" | null>(inDialog ? "native" : null);
  const [apiProvider, setApiProvider] = useState("");
  const [apiBaseUrl, setApiBaseUrl] = useState("");
  const [pending, setPending] = useState(false);
  const [removing, setRemoving] = useState("");
  const [status, setStatus] = useState("");
  const [failure, setFailure] = useState("");
  const native = useQuery({
    queryKey: ["model-connections-native", session],
    queryFn: ({ signal }) =>
      api<{ providers: DiscoveredModelProvider[] }>(session, "/api/model-connections/native", { signal }),
    enabled: adding === "native",
    retry: false,
  });

  useLayoutEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }, [inDialog]);

  function errorMessage(code: string) {
    return t(`errors.${code}`, { defaultValue: t("modelConnections.failed") });
  }

  async function change(action: "add" | "add-native" | "remove" | "test", data: Record<string, string>) {
    setFailure("");
    setStatus("");
    setPending(true);
    try {
      const result = await api<{ status?: string; reported_model?: string | null }>(
        session,
        `/api/model-connections/${action}`,
        { data },
      );
      if (action === "test") {
        if (result.status === "connected") {
          const model = result.reported_model;
          setStatus(
            model
              ? t("modelConnections.testReported", { model })
              : t(model === null ? "modelConnections.testUnreported" : "modelConnections.status.connected"),
          );
        } else {
          setFailure(errorMessage(result.status ?? ""));
        }
      } else {
        setAdding(null);
        setApiProvider("");
        setApiBaseUrl("");
        setRemoving("");
      }
      await queries.invalidateQueries({ queryKey: modelConnectionsKey(session) });
    } catch (error) {
      setFailure(errorMessage(error instanceof Error ? error.message : ""));
    } finally {
      setPending(false);
    }
  }

  function cancel() {
    setAdding(null);
    setApiProvider("");
    setApiBaseUrl("");
    setFailure("");
  }

  const needsBaseUrl = CUSTOM_URL_MODEL_PROVIDERS.has(apiProvider);
  const isLoopbackUrl = /^http:\/\/(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(?:\/|$)/i.test(apiBaseUrl.trim());

  function addApi(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const provider = String(fields.get("provider"));
    const label = String(fields.get("label") ?? "").trim();
    const baseUrl = String(fields.get("base_url") ?? "").trim();
    const apiKey = String(fields.get("api_key") ?? "");
    const data: Record<string, string> = {
      provider,
      model: String(fields.get("model")).trim(),
      ...(apiKey && { api_key: apiKey }),
      ...(CUSTOM_URL_MODEL_PROVIDERS.has(provider) && baseUrl && { base_url: baseUrl }),
      ...(label && { label }),
    };
    const key = form.elements.namedItem("api_key");
    if (key instanceof HTMLInputElement) key.value = "";
    void change("add", data);
  }

  const list = connections.data?.connections ?? [];
  const grantedIds = new Set((grants.data?.grants ?? []).map((grant) => grant.connection_id));
  const discovered = native.data?.providers ?? [];
  const Container = inDialog ? "div" : "section";
  const FormHeading = inDialog ? "h3" : "h4";
  const content = (
    <Container
      id={inDialog ? undefined : "model-connections"}
      className="team-connections"
      aria-labelledby={inDialog ? undefined : title}
    >
      {(!inDialog || !adding) && (
        <div className="team-heading">
          {!inDialog && <h3 id={title}>{t("modelConnections.title")}</h3>}
          {!adding && (
            <Button unstyled className="button" type="button" disabled={pending} onClick={() => setAdding("native")}>
              {t("modelConnections.add")}
            </Button>
          )}
        </div>
      )}
      {connections.isPending && <p role="status">{t("common.loading")}</p>}
      {connections.isError && <p role="alert">{t("modelConnections.failed")}</p>}
      {!connections.isPending && !connections.isError && !list.length && <p>{t("modelConnections.empty")}</p>}
      {list.length > 0 && (
        <div className="table-wrap">
          <table className="table team-table">
            <thead>
              <tr>
                <th scope="col">{t("team.name")}</th>
                <th scope="col">{t("modelConnections.model")}</th>
                <th scope="col">{t("team.connectionStatus")}</th>
                <th scope="col">{t("team.actions")}</th>
              </tr>
            </thead>
            <tbody>
              {list.map((connection) => {
                const provider = t(`team.providers.${connection.provider}`, { defaultValue: connection.provider });
                const label = connectionLabel(connection);
                return (
                  <tr key={connection.id}>
                    <th scope="row">
                      {label}
                      {label !== provider && <span className="team-secondary">{provider}</span>}
                      {connection.base_url && <span className="team-secondary">{connection.base_url}</span>}
                    </th>
                    <td>{connectionModelLabel(t, connection)}</td>
                    <td>
                      {t(`modelConnections.status.${connection.status}`, {
                        defaultValue: errorMessage(connection.status),
                      })}
                      {grantedIds.has(connection.id) && (
                        <span className="team-secondary model-connection-grant">
                          {t("modelConnections.allowed")}
                          <Button
                            unstyled
                            type="button"
                            className="conversation-text-action"
                            aria-label={t("modelConnections.withdrawLabel", { model: label })}
                            disabled={grantChange.isPending}
                            onClick={() => grantChange.mutate({ action: "revoke", connectionId: connection.id })}
                          >
                            {t("modelConnections.withdraw")}
                          </Button>
                        </span>
                      )}
                    </td>
                    <td>
                      <div className="choices team-model-actions">
                        <Button
                          unstyled
                          type="button"
                          className="button"
                          disabled={pending}
                          onClick={() => void change("test", { id: connection.id })}
                        >
                          {t("modelConnections.test")}
                        </Button>
                        <Button
                          unstyled
                          type="button"
                          className="button"
                          disabled={pending}
                          onClick={() => {
                            setRemoving(connection.id);
                            setStatus("");
                            setFailure("");
                          }}
                        >
                          {t("modelConnections.remove")}
                        </Button>
                      </div>
                      {removing === connection.id && (
                        <div className="choices team-model-actions">
                          <p>{t("modelConnections.removeHint")}</p>
                          <Button
                            unstyled
                            type="button"
                            className="button"
                            disabled={pending}
                            onClick={() => void change("remove", { id: connection.id })}
                          >
                            {t("modelConnections.removeConfirm")}
                          </Button>
                          <Button
                            unstyled
                            type="button"
                            className="button"
                            disabled={pending}
                            onClick={() => setRemoving("")}
                          >
                            {t("modelConnections.cancel")}
                          </Button>
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {adding === "native" && (
        <div className="project-entry-form">
          <FormHeading>{t("modelConnections.nativeTitle")}</FormHeading>
          {native.isFetching && <p role="status">{t("modelConnections.discovering")}</p>}
          {native.isError && <p role="alert">{t("modelConnections.discoveryFailed")}</p>}
          {!native.isFetching && !native.isError && !discovered.length && <p>{t("modelConnections.nativeEmpty")}</p>}
          {discovered.length > 0 && (
            <ul className="project-entry-items">
              {discovered.map((discovery) => (
                <NativeModelChoice
                  key={discovery.provider}
                  discovery={discovery}
                  list={list}
                  disabled={pending || native.isFetching}
                  connect={(provider, model) =>
                    void change("add-native", model === NATIVE_DEFAULT_MODEL ? { provider } : { provider, model })
                  }
                />
              ))}
            </ul>
          )}
          <div className="choices">
            <Button
              unstyled
              type="button"
              className="button"
              disabled={pending || native.isFetching}
              onClick={() => void native.refetch()}
            >
              {t("modelConnections.refreshNative")}
            </Button>
            <Button unstyled type="button" className="button" disabled={pending} onClick={() => setAdding("api")}>
              {t("modelConnections.addApi")}
            </Button>
            <Button unstyled type="button" className="button" disabled={pending} onClick={cancel}>
              {t("modelConnections.cancel")}
            </Button>
          </div>
        </div>
      )}
      {adding === "api" && (
        <form className="project-entry-form" onSubmit={addApi} autoComplete="off">
          <FormHeading>{t("modelConnections.addApi")}</FormHeading>
          <label>
            {t("modelConnections.provider")}
            {/* trellin-native: Form field with required validation and FormData submission; avoid nested floating popovers. */}
            <select
              name="provider"
              required
              value={apiProvider}
              onChange={(event) => {
                setApiProvider(event.target.value);
                if (!CUSTOM_URL_MODEL_PROVIDERS.has(event.target.value)) setApiBaseUrl("");
              }}
              disabled={pending}
            >
              <option value="">{t("modelConnections.chooseProvider")}</option>
              {API_MODEL_PROVIDERS.map((provider) => (
                <option key={provider} value={provider}>
                  {t(`team.providers.${provider}`)}
                </option>
              ))}
            </select>
          </label>
          {needsBaseUrl && (
            <label>
              {t("modelConnections.baseUrl")}
              <input
                name="base_url"
                type="url"
                required
                value={apiBaseUrl}
                onChange={(event) => setApiBaseUrl(event.target.value)}
                placeholder={t("modelConnections.baseUrlPlaceholder")}
                maxLength={2048}
                disabled={pending}
                spellCheck={false}
                autoComplete="off"
              />
            </label>
          )}
          <label>
            {t("modelConnections.model")}
            <input name="model" required maxLength={160} disabled={pending} />
          </label>
          <label>
            {t("modelConnections.label")}
            <input name="label" maxLength={100} disabled={pending} />
          </label>
          <label>
            {t(needsBaseUrl && isLoopbackUrl ? "modelConnections.apiKeyOptionalLocal" : "modelConnections.apiKey")}
            <input
              name="api_key"
              type="password"
              autoComplete="new-password"
              required={!(needsBaseUrl && isLoopbackUrl)}
              maxLength={4096}
              disabled={pending}
            />
          </label>
          <div className="choices">
            <Button unstyled className="button primary" type="submit" disabled={pending}>
              {t("modelConnections.save")}
            </Button>
            <Button unstyled className="button" type="button" disabled={pending} onClick={cancel}>
              {t("modelConnections.cancel")}
            </Button>
          </div>
        </form>
      )}
      {status && <p role="status">{status}</p>}
      {pending && <p role="status">{t("common.loading")}</p>}
      {failure && <p role="alert">{failure}</p>}
    </Container>
  );

  if (!inDialog) return content;
  return (
    <dialog
      ref={dialog}
      className="project-entry"
      aria-labelledby={title}
      onClose={onClose}
      onCancel={(event) => {
        if (pending) event.preventDefault();
      }}
    >
      <header className="project-entry-head">
        <h2 id={title}>{t("modelConnections.title")}</h2>
        <Button unstyled className="button" type="button" disabled={pending} onClick={() => dialog.current?.close()}>
          {t("projectEntry.close")}
        </Button>
      </header>
      <div className="project-entry-body">{content}</div>
    </dialog>
  );
}
