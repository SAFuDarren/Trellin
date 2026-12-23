// SPDX-License-Identifier: Apache-2.0
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  AgentAvatar,
  Badge,
  Button,
  EmptyState,
  Field,
  formatElapsedTime,
  formatRelativeTime,
  IconButton,
  ListRow,
  Menu,
  Popover,
  RelativeTime,
  Tabs,
  Toast,
} from "./index";

describe("web/src/ui primitives (#226)", () => {
  it("renders Button as button by default and as non-underlined link when given href", () => {
    const onClick = vi.fn();
    render(
      <>
        <Button variant="primary" onClick={onClick}>
          Save
        </Button>
        <Button href="#claims" variant="primary">
          Review
        </Button>
        <Button href="#claims" disabled onClick={onClick}>
          Blocked link
        </Button>
      </>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(onClick).toHaveBeenCalledTimes(1);

    const link = screen.getByRole("link", { name: "Review" });
    expect(link.getAttribute("href")).toBe("#claims");
    expect(link.className).toContain("ui-button-primary");

    const blocked = screen.getByText("Blocked link");
    expect(blocked.getAttribute("aria-disabled")).toBe("true");
    expect(blocked.getAttribute("href")).toBeNull();
    fireEvent.click(blocked);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("exposes IconButton label, pressed state, and shortcut metadata", () => {
    render(
      <IconButton label="Search" pressed shortcut="K">
        <span aria-hidden="true">?</span>
      </IconButton>,
    );
    const button = screen.getByRole("button", { name: "Search" });
    expect(button.getAttribute("aria-pressed")).toBe("true");
    expect(button.getAttribute("aria-keyshortcuts")).toBe("K");
    expect(button.getAttribute("title")).toBe("Search (K)");
  });

  it("wires Field label, hint, error, aria-describedby, and role=alert", () => {
    render(
      <Field label="Claim code" hint="Optional code" error="Invalid format">
        {(props) => <input {...props} type="text" />}
      </Field>,
    );
    const input = screen.getByLabelText("Claim code");
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(input.getAttribute("aria-describedby")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toBe("Invalid format");
  });

  it("supports keyboard roving selection in Tabs and skips disabled items", () => {
    const onChange = vi.fn();
    render(
      <Tabs
        label="Sections"
        value="a"
        onChange={onChange}
        items={[
          { id: "a", label: "First" },
          { id: "b", label: "Disabled", disabled: true },
          { id: "c", label: "Last" },
        ]}
      >
        <p>Panel</p>
      </Tabs>,
    );
    const first = screen.getByRole("tab", { name: "First" });
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(onChange).toHaveBeenCalledWith("c");
    expect(screen.getByRole("tabpanel").textContent).toBe("Panel");
  });

  it("renders Badge, EmptyState, and RelativeTime / elapsed formatting", () => {
    const now = Date.parse("2026-12-23T00:10:00Z");
    const at = "2026-12-23T00:05:00Z";
    render(
      <>
        <Badge tone="ok">Verified</Badge>
        <EmptyState title="Empty" reason="Nothing here" action={{ label: "Go", href: "#claims" }} />
        <RelativeTime at={at} now={now} />
      </>,
    );
    expect(screen.getByText("Verified").className).toContain("ui-badge-ok");
    expect(screen.getByRole("status").textContent).toBe("Empty");
    expect(screen.getByRole("link", { name: "Go" }).getAttribute("href")).toBe("#claims");
    expect(formatElapsedTime("2026-12-23T00:06:15Z", now)).toBe("3:45");
    expect(formatRelativeTime("en", at, now)).toContain("5");
  });

  it("renders ListRow with AgentAvatar and Button unstyled preserving caller classes", () => {
    const now = Date.parse("2026-12-23T00:10:00Z");
    const at = "2026-12-23T00:08:00Z";
    render(
      <Button unstyled className="custom-row">
        <ListRow
          statusKind="task"
          statusValue="delivered"
          title="Check lemma"
          detail="Ready for review"
          avatar={<AgentAvatar avatar="spark" name="Reviewer" />}
          at={at}
          now={now}
        />
      </Button>,
    );
    const button = screen.getByRole("button", { name: /Check lemma/ });
    expect(button.className).toBe("custom-row");
    expect(button.textContent).toContain("Ready for review");
    expect(button.querySelector(".ui-list-row-time")?.getAttribute("dateTime")).toBe(at);
  });

  it("renders Toast tones, action, and dismiss controls", () => {
    const onAction = vi.fn();
    const onDismiss = vi.fn();
    render(
      <Toast
        tone="error"
        message="Save failed."
        action={{ label: "Retry", onAction }}
        dismissLabel="Dismiss"
        onDismiss={onDismiss}
      />,
    );
    const toast = screen.getByRole("status");
    expect(toast.getAttribute("data-tone")).toBe("error");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onAction).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it("opens Menu and Popover from web/src/ui and selects a menu item", () => {
    const onSelect = vi.fn();
    render(
      <>
        <Menu label="Actions" onSelect={onSelect} groups={[{ options: [{ id: "dup", label: "Duplicate" }] }]} />
        <Popover label="Details" panelId="test-pop" popup="dialog">
          {() => <p>Popover body</p>}
        </Popover>
      </>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Duplicate" }));
    expect(onSelect).toHaveBeenCalledWith("dup");

    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(screen.getByRole("dialog", { name: "Details" }).textContent).toBe("Popover body");
  });
});
