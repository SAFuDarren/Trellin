import type { TeamAgent } from "../api/teamAgents";
import "../styles/team-agent-avatar.css";

const glyphs = {
  book: (
    <>
      <path d="M3 5.5q4-1.5 9 1.7 5-3.2 9-1.7v13q-4-1.5-9 1.5-5-3-9-1.5Z" />
      <path d="M12 7.2V20M6 9l3 1m-3 2.5 3 1M18 9l-3 1" />
    </>
  ),
  compass: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="m17 7-3.1 6.9L7 17l3.1-6.9Z" />
      <path d="m10.1 10.1 6.9-3.1-3.1 6.9Z" fill="currentColor" />
    </>
  ),
  spark: (
    <>
      <path d="M10 4q1.2 7 8 8.5-6.8 1.3-8 8.5-1.2-7.2-8-8.5Q8.8 11 10 4Z" fill="currentColor" />
      <path d="M18.5 2.5v5m-2.5-2.5h5m-2 12v3m-1.5-1.5h3" />
    </>
  ),
};

export function TeamAgentAvatar({ avatar, name }: Pick<TeamAgent, "avatar" | "name">) {
  const symbol = avatar === "book" || avatar === "compass" || avatar === "spark" ? avatar : "initials";
  return (
    <span className="team-agent-avatar" data-avatar={symbol} aria-hidden="true">
      {symbol === "initials" ? (
        [...name.trim().toUpperCase()].slice(0, 2).join("") || "?"
      ) : (
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.7"
          strokeLinecap="round"
          strokeLinejoin="round"
          focusable="false"
        >
          {glyphs[symbol]}
        </svg>
      )}
    </span>
  );
}
