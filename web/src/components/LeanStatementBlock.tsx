import { useEffect, useRef, useState, type ClipboardEvent } from "react";
import { useTranslation } from "react-i18next";
import { formatLeanStatement } from "../workbench/leanStatement";

/**
 * Render a Lean statement readably when wrapped by the checker, while keeping the
 * byte-exact stored text one click away and copyable. When no wrapper was removed,
 * renders the plain `<pre>` unchanged.
 */
export function LeanStatementBlock({ text, className = "code-block" }: { text: string; className?: string }) {
  const { t } = useTranslation();
  const formatted = formatLeanStatement(text);
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<number | null>(null);

  useEffect(() => {
    setCopyState("idle");
    return () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
    };
  }, [text]);

  if (formatted === text) {
    return <pre className={className}>{text}</pre>;
  }

  function handleCopy(event: ClipboardEvent<HTMLPreElement>) {
    const selected = window.getSelection()?.toString();
    if (selected && selected.replace(/\r\n/g, "\n") === formatted.replace(/\r\n/g, "\n")) {
      event.clipboardData.setData("text/plain", text);
      event.preventDefault();
    }
  }

  async function copyExact() {
    if (timer.current !== null) window.clearTimeout(timer.current);
    try {
      await navigator.clipboard.writeText(text);
      setCopyState("copied");
    } catch {
      setCopyState("failed");
    }
    timer.current = window.setTimeout(() => setCopyState("idle"), 2000);
  }

  const copyLabel =
    copyState === "copied"
      ? t("detail.copiedExactText")
      : copyState === "failed"
        ? t("detail.copyExactFailed")
        : t("detail.copyExactText");

  const copyButton = (
    /* trellin-native: no shared Button primitive yet (#226); inline copy action for byte-exact Lean statement text */
    <button type="button" className="lean-statement-copy" onClick={() => void copyExact()}>
      {copyLabel}
    </button>
  );

  return (
    <div className="lean-statement-block">
      <pre className={className} onCopy={handleCopy}>
        {formatted}
      </pre>
      <div className="lean-statement-tools">{copyButton}</div>
      <details className="lean-statement-exact">
        <summary>{t("detail.showExactText")}</summary>
        <pre className={className}>{text}</pre>
      </details>
    </div>
  );
}
