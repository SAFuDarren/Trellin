import { describe, expect, it } from "vitest";
import { atlasBoxHeight, atlasOpening, atlasOpeningFit, atlasReservedFit } from "./AtlasMap";

const card = (x: number, y: number) => ({ x, y, w: 192, h: 80 });

describe("atlasOpening (#154)", () => {
  it("opens in the top left when no card is there", () => {
    expect(atlasOpening(900, 600, [card(400, 300)])).toMatchObject({ x: 18, y: 14 });
  });

  it("moves to the top right when cards occupy the top left", () => {
    expect(atlasOpening(900, 600, [card(60, 40), card(60, 160)])).toMatchObject({ x: 900 - 186 - 18, y: 14 });
  });

  it("uses the bottom left when both top corners hold cards", () => {
    const box = atlasOpening(900, 600, [card(20, 20), card(700, 20)]);
    expect(box.x).toBe(18);
    expect(box.y).toBeGreaterThan(300);
  });

  it("keeps the first corner when every corner overlaps equally", () => {
    expect(atlasOpening(900, 600, [])).toMatchObject({ x: 18, y: 14, w: 186 });
  });

  it("uses the full interactive height and reports overlap when no corner fits", () => {
    const cards = [{ ...card(20, 75), selected: true }, card(369, 75), card(20, 168), card(194, 168)];
    const result = atlasOpeningFit(528, 321, cards);
    expect(result.box.w).toBe(124);
    expect(atlasBoxHeight(124, true)).toBe(169);
    expect(result.overlaps).toBe(true);
  });

  it("reserves a non-overlapping strip for the overview on compact maps", () => {
    const cards = [card(0, 0), card(220, 0), card(0, 100), card(220, 100)];
    const { area, box } = atlasReservedFit(528, 321, cards);
    const height = atlasBoxHeight(box.w, true);
    const overlapsArea =
      area.x < box.x + box.w && box.x < area.x + area.w && area.y < box.y + height && box.y < area.y + area.h;
    expect(overlapsArea).toBe(false);
    expect(box.w).toBe(124);
  });
});
