import { Button } from "../ui/Button";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { useLibrary, type LibraryItem } from "../api/sections";
import { LeanStatementBlock } from "../components/LeanStatementBlock";
import { LibraryRevisionDialog } from "../components/library/LibraryRevisionDialog";
import { ProjectFoundationInspector } from "../components/library/ProjectFoundationInspector";
import { PaperReadingView } from "../components/PaperReadingView";
import { Empty, PageHead, SectionLayout } from "../components/SectionLayout";
import { destinationHref } from "../shell/spaces";
import { LoadError, LoadingRegion, PlaceholderBar } from "../ui/LoadingState";
import { statusSpec } from "../ui/status";
import { StatusMark } from "../ui/StatusMark";
import { errorText } from "../workbench/errorText";
import { formatLeanStatement } from "../workbench/leanStatement";
import { itemName } from "../workbench/libraryText";
import { summarize, timeText } from "../workbench/text";

export { itemName };

function LibraryItemState({ t, item }: { t: TFunction; item: LibraryItem }) {
  const state = item.retired
    ? "withdrawn"
    : item.needs_recheck
      ? "needsRecheck"
      : item.admitted
        ? "admitted"
        : "notAdmitted";
  const label = t(statusSpec("library", state).key);

  return (
    <span className="library-item-state">
      <StatusMark kind="library" value={state} label={label} />
      <span>{label}</span>
    </span>
  );
}

export function LibraryPage({
  session,
  sub,
  onOpen,
}: {
  session: string;
  sub: string;
  onOpen: (claimId: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const library = useLibrary(session);
  const queries = useQueryClient();
  const [editing, setEditing] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const items = library.data?.items ?? [];
  const [scope = "", selectedId = ""] = sub.split("~");
  const isReading = scope === "reading";
  const isFoundation = scope === "foundation" && Boolean(selectedId);
  const filterKey = isFoundation || isReading ? "" : scope;
  const kinds = [...new Set(items.map((item) => item.kind ?? "item"))].sort();
  const origins = [...new Set(items.map((item) => item.origin))].sort();
  const matchesFilter = (item: LibraryItem) => {
    if (!filterKey) return true;
    const [type, value] = filterKey.split(":");
    if (type === "kind") return (item.kind ?? "item") === value;
    if (type === "origin") return item.origin === value;
    if (type === "claim") return item.used_by.some(({ id }) => id === value);
    if (type === "state") return value === "recheck" ? item.needs_recheck : item.retired;
    return true;
  };
  const needle = query.trim().toLowerCase();
  const shown = items.filter(
    (item) =>
      matchesFilter(item) &&
      (!needle ||
        [item.declaration, item.natural, item.lean, item.formula, item.logical_key].some((value) =>
          value?.toLowerCase().includes(needle),
        )),
  );
  const selected =
    items.find((item) => item.id === selectedId && matchesFilter(item)) ?? (isFoundation ? undefined : shown[0]);
  const selectedName = selected && itemName(t, selected);
  const link = (filter: string) => destinationHref("library", filter);
  const choose = (id: string) => (window.location.hash = link(filterKey + "~" + id));
  const edit = (id: string) => {
    choose(id);
    setEditing(id);
  };
  const entry = (filter: string, label: string, count: number) => ({
    key: filter,
    label,
    href: link(filter),
    current: filterKey === filter,
    count,
  });
  return (
    <SectionLayout
      space="work"
      title={t("rail.library")}
      groups={[
        {
          entries: [
            entry("", t("library.all"), items.length),
            ...(filterKey.startsWith("claim:")
              ? [entry(filterKey, t("graphActions.librarySources"), shown.length)]
              : []),
          ],
        },
        {
          name: t("library.byKind"),
          entries: kinds.map((kind) =>
            entry(
              "kind:" + kind,
              t(`library.kinds.${kind}`, { defaultValue: kind }),
              items.filter((item) => (item.kind ?? "item") === kind).length,
            ),
          ),
        },
        {
          name: t("library.bySource"),
          entries: origins.map((origin) =>
            entry(
              "origin:" + origin,
              t(`library.origins.${origin}`, { defaultValue: origin }),
              items.filter((item) => item.origin === origin).length,
            ),
          ),
        },
        {
          name: t("library.attention"),
          entries: [
            entry("state:recheck", t("library.needsRecheck"), items.filter((item) => item.needs_recheck).length),
            entry("state:retired", t("library.withdrawn"), items.filter((item) => item.retired).length),
          ],
        },
        {
          name: t("reading.navGroup"),
          entries: [
            {
              key: "reading",
              label: t("reading.navEntry"),
              href: link("reading"),
              current: isReading,
            },
          ],
        },
      ]}
    >
      {isReading ? (
        <>
          <PageHead title={t("reading.pageTitle")} note={t("reading.pageSubtitle")} />
          <div className="page-body">
            <PaperReadingView session={session} initialPaperId={selectedId} onOpenClaim={onOpen} />
          </div>
        </>
      ) : (
        <>
          <PageHead
            title={t("rail.library")}
            note={library.isSuccess ? t("library.count", { count: shown.length }) : undefined}
          />
          <div className="page-body split library-page">
            <div className="primary">
              <label className="search-field">
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <circle cx="11" cy="11" r="6.5" />
                  <path d="m20 20-4.2-4.2" />
                </svg>
                <input
                  type="search"
                  placeholder={t("library.search")}
                  aria-label={t("library.search")}
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                />
              </label>
              {library.isError ? (
                <LoadError
                  fill
                  message={errorText(t, library.error, "graphActions.libraryUnavailable")}
                  onRetry={() => void library.refetch()}
                  retrying={library.isFetching}
                />
              ) : library.isPending ? (
                <LoadingRegion className="library-loading" label={t("common.loading")}>
                  <div className="table-wrap" aria-hidden="true">
                    <table className="table library-table">
                      <thead>
                        <tr>
                          <th scope="col">{t("library.name")}</th>
                          <th scope="col">{t("library.statement")}</th>
                          <th scope="col">{t("library.version")}</th>
                          <th scope="col" className="num">
                            {t("library.usedBy")}
                          </th>
                          <th scope="col">{t("library.source")}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {[
                          ["74%", "88%", "28px", "18px", "64px"],
                          ["62%", "76%", "28px", "18px", "72px"],
                          ["80%", "92%", "28px", "18px", "58px"],
                          ["68%", "80%", "28px", "18px", "66px"],
                          ["72%", "84%", "28px", "18px", "60px"],
                        ].map(([nameW, stmtW, verW, usedW, srcW], index) => (
                          <tr key={index}>
                            <td>
                              <div className="library-placeholder-cell">
                                <PlaceholderBar width={nameW} />
                                <PlaceholderBar variant="pill" width="76px" height="14px" />
                              </div>
                            </td>
                            <td>
                              <PlaceholderBar width={stmtW} />
                            </td>
                            <td>
                              <PlaceholderBar width={verW} />
                            </td>
                            <td className="num">
                              <PlaceholderBar width={usedW} />
                            </td>
                            <td>
                              <PlaceholderBar width={srcW} />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </LoadingRegion>
              ) : shown.length === 0 ? (
                <Empty>{t("library.none")}</Empty>
              ) : (
                <div className="table-wrap">
                  <table className="table library-table">
                    <thead>
                      <tr>
                        <th scope="col">{t("library.name")}</th>
                        <th scope="col">{t("library.statement")}</th>
                        <th scope="col">{t("library.version")}</th>
                        <th scope="col" className="num">
                          {t("library.usedBy")}
                        </th>
                        <th scope="col">{t("library.source")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shown.map((item) => {
                        const name = itemName(t, item);
                        return (
                          <tr
                            key={item.id}
                            data-row="true"
                            aria-selected={item === selected}
                            tabIndex={0}
                            onClick={() => choose(item.id)}
                            onKeyDown={(event) => {
                              if (event.target === event.currentTarget && event.key === "Enter") choose(item.id);
                            }}
                          >
                            <td>
                              <div className="library-name-cell">
                                <div className="stack">
                                  <span
                                    className={item.declaration ? "library-name mono" : "library-name"}
                                    title={name}
                                  >
                                    {name}
                                  </span>
                                  <LibraryItemState t={t} item={item} />
                                </div>
                                <Button
                                  unstyled
                                  type="button"
                                  className="icon-button library-row-edit"
                                  aria-label={t("libraryEdit.editItem", { name })}
                                  title={t("libraryEdit.edit")}
                                  onClick={(event) => {
                                    event.stopPropagation();
                                    edit(item.id);
                                  }}
                                >
                                  <svg viewBox="0 0 16 16" aria-hidden="true">
                                    <path d="M10.7 3.1 12.9 5.3M3 13l.6-3.2 7.1-7.1a1.6 1.6 0 0 1 2.3 2.3l-7.1 7.1L3 13Z" />
                                  </svg>
                                </Button>
                              </div>
                            </td>
                            <td className="math">
                              {summarize(item.lean ? formatLeanStatement(item.lean) : (item.formula ?? ""), 60)}
                            </td>
                            <td className="muted">{"v" + (item.statement_revision ?? item.version)}</td>
                            <td className="num">{item.used_by.length}</td>
                            <td className="muted">
                              {t(`library.origins.${item.origin}`, { defaultValue: item.origin })}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
            {isFoundation ? (
              <ProjectFoundationInspector session={session} id={selectedId} onOpen={onOpen} />
            ) : library.isPending ? (
              <aside className="aside library-aside-loading" aria-hidden="true">
                <PlaceholderBar width="42%" />
                <PlaceholderBar variant="title" width="78%" />
                <PlaceholderBar width="96%" />
                <PlaceholderBar width="84%" />
                <PlaceholderBar variant="code" width="100%" />
                <div className="inspector-placeholder-facts">
                  <PlaceholderBar width="58px" />
                  <PlaceholderBar width="74%" />
                  <PlaceholderBar width="52px" />
                  <PlaceholderBar width="60%" />
                  <PlaceholderBar width="64px" />
                  <PlaceholderBar width="68%" />
                </div>
              </aside>
            ) : (
              selected && (
                <aside className="aside" aria-label={selectedName}>
                  <span className="field-label">
                    {[
                      t(`library.kinds.${selected.kind ?? "item"}`, { defaultValue: selected.kind ?? "" }),
                      t(`library.origins.${selected.origin}`, { defaultValue: selected.origin }),
                    ].join(" · ")}
                  </span>
                  <div className="title-row">
                    <h3 className={selected.declaration ? "mono" : undefined}>{selectedName}</h3>
                    <Button unstyled className="button" type="button" onClick={() => edit(selected.id)}>
                      {t("libraryEdit.edit")}
                    </Button>
                  </div>
                  {selected.natural && selected.natural.trim() !== selectedName && <p>{selected.natural}</p>}
                  {selected.formula && <p className="formula">{selected.formula}</p>}
                  {selected.lean && <LeanStatementBlock text={selected.lean} />}
                  <dl className="facts">
                    <dt>{t("library.version")}</dt>
                    <dd>
                      {"v" +
                        (selected.statement_revision ?? selected.version) +
                        " · " +
                        timeText(i18n.language, selected.created_at, true)}
                    </dd>
                    <dt>{t("library.state")}</dt>
                    <dd>
                      <LibraryItemState t={t} item={selected} />
                    </dd>
                    <dt>{t("library.usedBy")}</dt>
                    <dd>
                      {selected.used_by.length === 0
                        ? t("library.unused")
                        : selected.used_by.map((use) => (
                            <Button
                              unstyled
                              type="button"
                              className="relation"
                              key={use.id}
                              onClick={() => onOpen(use.id)}
                            >
                              {use.title || t("sidebar.untitled")}
                            </Button>
                          ))}
                    </dd>
                  </dl>
                </aside>
              )
            )}
          </div>
          {editing && (
            <LibraryRevisionDialog
              key={editing}
              session={session}
              id={editing}
              onCancel={() => setEditing(null)}
              onSaved={async ({ id }) => {
                await queries.invalidateQueries({ queryKey: ["library"] });
                setQuery("");
                window.location.hash = link("~" + id);
                setEditing(null);
              }}
            />
          )}
        </>
      )}
    </SectionLayout>
  );
}
