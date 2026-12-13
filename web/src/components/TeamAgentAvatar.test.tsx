import { render } from "@testing-library/react";
import { expect, it } from "vitest";
import { AGENT_AVATARS } from "../api/teamAgents";
import { TeamAgentAvatar } from "./TeamAgentAvatar";

it.each(AGENT_AVATARS)("uses a decorative local mark for %s", (avatar) => {
  const { container } = render(<TeamAgentAvatar name="研究助手" avatar={avatar} />);
  const tile = container.firstElementChild!;
  expect(tile.getAttribute("aria-hidden")).toBe("true");
  expect(tile.getAttribute("data-avatar")).toBe(avatar);
  expect(tile.querySelector("img, image, use")).toBeNull();
  if (avatar === "initials") expect(tile.textContent).toBe("研究");
  else expect(tile.querySelector("svg path")).toBeTruthy();
});

it("falls back to readable initials when a newer profile uses an unknown symbol", () => {
  const profile = JSON.parse('{"name":"  Ada","avatar":"unknown"}');
  const { container } = render(<TeamAgentAvatar {...profile} />);
  expect(container.textContent).toBe("AD");
});
