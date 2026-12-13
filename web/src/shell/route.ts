// Section routing on the URL hash (#review, #team/runtimes, …). The session token never stays in the hash.
import { useCallback, useEffect, useState } from "react";

export const SECTIONS = [
  "workbench",
  "review",
  "claims",
  "agent-work",
  "library",
  "learning",
  "chat",
  "team",
  "progress",
  "settings",
  "help",
] as const;
export type Section = (typeof SECTIONS)[number];
export type Route = { section: Section; sub: string };

export const EMPLOYEE_CHAT_PATH = "employee/";
export const EVIDENCE_RESULTS_PATH = "results/evidence";
const EVIDENCE_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const validEvidenceId = (id: string) => id.length === 36 && EVIDENCE_ID.test(id);

export function parseRoute(hash: string): Route {
  const [head = "", ...rest] = hash.replace(/^#/, "").split("/");
  const section = (SECTIONS as readonly string[]).includes(head) ? (head as Section) : "workbench";
  const raw = rest.join("/");
  let sub: string;
  try {
    sub = decodeURIComponent(raw);
  } catch {
    // Preserve the route prefix so its page can reject the malformed address.
    sub = raw.replace(/%2f/gi, "/");
  }
  if (section === "claims" && (sub === "agent-work" || sub.startsWith("agent-work/"))) {
    return { section: "agent-work", sub: sub.slice("agent-work/".length) };
  }
  return { section, sub };
}

export function href(section: Section, sub = ""): string {
  return "#" + section + (sub ? "/" + encodeURIComponent(sub) : "");
}

export const RESEARCH_ISSUES_HREF = "#agent-work/research-issues";

export function researchIssueHref(id: string) {
  return `${RESEARCH_ISSUES_HREF}/offer/${encodeURIComponent(id)}`;
}

export function newResearchIssueHref(claim?: string) {
  return `${RESEARCH_ISSUES_HREF}/new${claim ? "/" + encodeURIComponent(claim) : ""}`;
}

// A conversion and an ordinary draft can have the same URL. Hand the origin
// to this navigation entry only, then consume it when the draft mounts.
export function openIdeaIssue(hash: string, workspace: string, idea: string) {
  window.location.hash = hash;
  window.history.replaceState({ ...window.history.state, ideaDraft: { workspace, idea } }, "");
}

export function useIssueIdea(workspace: string): string | undefined {
  const [origin] = useState(() => window.history.state?.ideaDraft);
  useEffect(() => {
    if (!origin) return;
    const state = { ...window.history.state };
    delete state.ideaDraft;
    window.history.replaceState(state, "");
  }, [origin]);
  return origin?.workspace === workspace && typeof origin.idea === "string" ? origin.idea : undefined;
}

// Pass identifiers only. Recheck the offer link against the current map after navigation.
export function openMapIdea(workspace: string, idea: string, offer: string) {
  window.location.hash = workbenchHref(null);
  window.history.replaceState({ ...window.history.state, mapIdea: { workspace, idea, offer } }, "");
}

export function useMapIdea() {
  const [target] = useState(() => window.history.state?.mapIdea);
  useEffect(() => {
    if (!target) return;
    const state = { ...window.history.state };
    delete state.mapIdea;
    window.history.replaceState(state, "");
  }, [target]);
  return typeof target?.workspace === "string" && typeof target.idea === "string" && typeof target.offer === "string"
    ? (target as { workspace: string; idea: string; offer: string })
    : undefined;
}

export function squadRunHref(id: string): string {
  return `#agent-work/research-issues/run/${encodeURIComponent(id)}`;
}

export function parseEvidenceResultId(sub: string): string | null {
  const prefix = `${EVIDENCE_RESULTS_PATH}/`;
  if (!sub.startsWith(prefix)) return null;
  const id = sub.slice(prefix.length);
  return validEvidenceId(id) ? id.toLowerCase() : null;
}

export function evidenceResultHref(id: string | undefined): string | undefined {
  return id && validEvidenceId(id) ? href("agent-work", `${EVIDENCE_RESULTS_PATH}/${id.toLowerCase()}`) : undefined;
}

/** #274: the workbench address names the open proof, as claim/<id> or claim/<id>/node/<node-id>. */
export type WorkbenchAddress = { claimId: string; nodeId?: string };

export function parseWorkbenchAddress(sub: string): WorkbenchAddress | null {
  const [kind, claimId, nodeKind, ...node] = sub.split("/");
  if (kind !== "claim" || !claimId) return null;
  const nodeId = nodeKind === "node" && node.length ? node.join("/") : undefined;
  return nodeId ? { claimId, nodeId } : { claimId };
}

export function workbenchSub(address: WorkbenchAddress | null): string {
  if (!address) return "";
  return "claim/" + address.claimId + (address.nodeId ? "/node/" + address.nodeId : "");
}

/** A readable workbench link: each part is encoded on its own so the slashes stay visible. */
export function workbenchHref(address: WorkbenchAddress | null): string {
  const sub = workbenchSub(address);
  return "#workbench" + (sub ? "/" + sub.split("/").map(encodeURIComponent).join("/") : "");
}

export function learningHref(address: WorkbenchAddress): string {
  return href("learning", workbenchSub(address));
}

export type AddressMode = "push" | "replace";
type SetWorkbenchAddress = (address: WorkbenchAddress | null, mode: AddressMode) => void;

export function useRoute(): [Route, (section: Section, sub?: string) => void, SetWorkbenchAddress] {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  useEffect(() => {
    const onChange = () => {
      const hash = window.location.hash;
      const next = parseRoute(hash);
      if (hash.startsWith("#claims/") && next.section === "agent-work") {
        window.history.replaceState(window.history.state, "", href(next.section, next.sub));
      }
      setRoute(next);
    };
    onChange();
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  const go = (section: Section, sub = "") => {
    window.location.hash = section === "workbench" ? workbenchHref(parseWorkbenchAddress(sub)) : href(section, sub);
  };
  // History entries written here do not fire hashchange, so the route follows them directly.
  const setWorkbenchAddress = useCallback<SetWorkbenchAddress>((address, mode) => {
    const next = workbenchHref(address);
    if (window.location.hash === next || (!window.location.hash && !address)) return;
    if (mode === "push") window.history.pushState(window.history.state, "", next);
    else window.history.replaceState(window.history.state, "", next);
    setRoute(parseRoute(next));
  }, []);
  return [route, go, setWorkbenchAddress];
}
