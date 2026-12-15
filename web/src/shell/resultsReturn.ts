export type ResultsView = "deliveries" | "canvas";

export type ResultsReturnState = {
  session: string;
  workspace?: string;
  view: ResultsView;
  selectedKey: string;
  filter: string;
  scrollTop: number;
};

export type ResultsTaskOrigin = {
  taskId: string;
  returnHref: string;
  snapshot: ResultsReturnState;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isResultsReturnState(value: unknown): value is ResultsReturnState {
  if (!isRecord(value)) return false;
  return (
    typeof value.session === "string" &&
    (value.workspace === undefined || typeof value.workspace === "string") &&
    (value.view === "deliveries" || value.view === "canvas") &&
    typeof value.selectedKey === "string" &&
    typeof value.filter === "string" &&
    typeof value.scrollTop === "number" &&
    Number.isFinite(value.scrollTop)
  );
}

function historyObject(): Record<string, unknown> {
  return isRecord(window.history.state) ? { ...window.history.state } : {};
}

export function openTaskFromResults(href: string, taskId: string, snapshot: ResultsReturnState) {
  const returnHref = window.location.hash || (snapshot.view === "canvas" ? "#workbench" : "#agent-work/results");
  window.history.replaceState({ ...historyObject(), workResultsReturn: snapshot }, "");
  window.location.hash = href;
  window.history.replaceState(
    { ...historyObject(), workResultsOrigin: { taskId, returnHref, snapshot } satisfies ResultsTaskOrigin },
    "",
  );
}

export function peekResultsReturn(view: ResultsView): ResultsReturnState | undefined {
  const state = window.history.state;
  if (!isRecord(state) || !isResultsReturnState(state.workResultsReturn)) return undefined;
  return state.workResultsReturn.view === view ? state.workResultsReturn : undefined;
}

export function clearResultsReturn(view?: ResultsView) {
  const state = window.history.state;
  if (!isRecord(state) || !isResultsReturnState(state.workResultsReturn)) return;
  if (view && state.workResultsReturn.view !== view) return;
  const next = { ...state };
  delete next.workResultsReturn;
  window.history.replaceState(next, "");
}

export function readResultsTaskOrigin(taskId: string, session: string): ResultsTaskOrigin | undefined {
  const state = window.history.state;
  if (!isRecord(state) || !isRecord(state.workResultsOrigin)) return undefined;
  const origin = state.workResultsOrigin;
  if (
    origin.taskId !== taskId ||
    typeof origin.returnHref !== "string" ||
    !isResultsReturnState(origin.snapshot) ||
    origin.snapshot.session !== session
  ) {
    return undefined;
  }
  return origin as ResultsTaskOrigin;
}

export function returnToResults(origin: ResultsTaskOrigin) {
  window.location.hash = origin.returnHref;
  window.history.replaceState({ ...historyObject(), workResultsReturn: origin.snapshot }, "");
}
