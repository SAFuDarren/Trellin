import i18next from "i18next";
import { describe, expect, it, vi } from "vitest";
import en from "../i18n/en.json";
import { SHORTCUTS } from "../shortcuts";
import { graphAction, graphActionLabel, graphActionShortcut, graphCopyActions, graphDialogTitle } from "./actions";

const t = i18next.createInstance();
void t.init({ lng: "en", resources: { en: { translation: en } }, initAsync: false });

describe("shared graph action definitions", () => {
  it("keeps labels and shortcuts identical across consumers", () => {
    const link = graphAction(t.t, "link-claim", vi.fn());
    expect(link.label).toBe(graphActionLabel(t.t, "link-claim"));
    expect(link.shortcut).toBe(SHORTCUTS.linkClaim);
    expect(graphActionShortcut("link-claim")).toBe(SHORTCUTS.linkClaim);

    const proofTask = graphAction(t.t, "proof-task", vi.fn());
    expect(proofTask.label).toBe("Proof task");
    expect(proofTask.shortcut).toBe("Alt+T");
    expect(graphDialogTitle(t.t, "add-theorem")).toBe(en.projectEntry.addTheoremTitle);
  });

  it("drops shortcuts and preserves reasons when an action is disabled", () => {
    const disabled = graphAction(t.t, "proof-task", undefined, "Unavailable");
    expect(disabled.disabled).toBe(true);
    expect(disabled.shortcut).toBeUndefined();
    expect(disabled.detail).toBe("Unavailable");

    const copy = vi.fn();
    const [refAction, leanAction] = graphCopyActions(t.t, { reference: "REF-01", lean: "  " }, copy);
    expect(refAction).toBeDefined();
    expect(leanAction).toBeDefined();
    expect(refAction?.disabled).toBe(false);
    expect(refAction?.shortcut).toBe("Alt+C");
    refAction?.onSelect?.();
    expect(copy).toHaveBeenCalledWith("REF-01");
    expect(leanAction?.disabled).toBe(true);
    expect(leanAction?.shortcut).toBeUndefined();
    expect(leanAction?.detail).toBe(en.graphActions.noLean);
  });
});
