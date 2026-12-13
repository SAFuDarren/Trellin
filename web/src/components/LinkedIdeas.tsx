// SPDX-License-Identifier: Apache-2.0
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../api/client";
import { projectCanvasIdeasKey, type CanvasIdea } from "../api/projectCanvas";
import { workspaceId as isUuid } from "../api/workspaceEvents";
import { openMapIdea } from "../shell/route";
import { destinationHref } from "../shell/spaces";

export function LinkedIdeas({ session, workspace, offer }: { session: string; workspace: string; offer: string }) {
  const { t } = useTranslation();
  const query = useQuery({
    queryKey: [...projectCanvasIdeasKey(session), workspace, "linked", offer],
    enabled: isUuid(workspace) && isUuid(offer),
    gcTime: 0,
    retry: false,
    refetchOnMount: "always",
    queryFn: async ({ signal }) => {
      const { ideas } = await api<{ ideas: CanvasIdea[] }>(session, "/api/project-canvas/ideas?include_archived=1", {
        signal,
      });
      // Keep private notes and unrelated ideas out of the issue's cache.
      return ideas
        .filter(
          ({ id, linked_offer_ids }) =>
            isUuid(id) && Array.isArray(linked_offer_ids) && linked_offer_ids.includes(offer),
        )
        .map(({ id, title, archived }) => ({ id, title, archived }));
    },
  });
  if (!query.isSuccess || !query.isFetchedAfterMount || query.fetchStatus !== "idle" || !query.data.length) return null;
  const label = t("projectCanvas.ideas.fromWork");
  return (
    <section aria-label={label} className="agent-work-section squad-stack">
      <h3>{label}</h3>
      <ul>
        {query.data.map(({ id, title, archived }) => (
          <li key={id}>
            {archived ? (
              t("projectCanvas.ideas.archivedTitle", { title })
            ) : (
              <a
                href={destinationHref("workbench")}
                onClick={(event) => {
                  event.preventDefault();
                  openMapIdea(workspace, id, offer);
                }}
              >
                {title}
              </a>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
