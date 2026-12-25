// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import {
  clampColumnWidth,
  createSavedView,
  deleteSavedView,
  moveSavedView,
  renameSavedView,
  togglePinSavedView,
} from "./savedViews";

describe("savedViews (#247)", () => {
  it("creates, renames, pins, reorders, and deletes views without mutating inputs", () => {
    const first = createSavedView("  Ready review  ", { layout: "list" });
    const second = createSavedView("Blocked only", { layout: "table" });
    expect(first.name).toBe("Ready review");
    expect(first.pinned).toBe(false);

    const list = [first, second];
    const renamed = renameSavedView(list, first.id, "Active review");
    expect(renamed[0]?.name).toBe("Active review");
    expect(list[0]?.name).toBe("Ready review");

    const pinned = togglePinSavedView(renamed, first.id);
    expect(pinned[0]?.pinned).toBe(true);
    expect(pinned[1]?.pinned).toBe(false);

    const moved = moveSavedView(pinned, second.id, -1);
    expect(moved.map((view) => view.id)).toEqual([second.id, first.id]);
    expect(moveSavedView(moved, second.id, -1).map((view) => view.id)).toEqual([second.id, first.id]);

    const removed = deleteSavedView(moved, first.id);
    expect(removed.map((view) => view.id)).toEqual([second.id]);
  });

  it("clamps table column widths to safe bounds", () => {
    expect(clampColumnWidth(20)).toBe(80);
    expect(clampColumnWidth(240.6)).toBe(241);
    expect(clampColumnWidth(900)).toBe(640);
  });
});
