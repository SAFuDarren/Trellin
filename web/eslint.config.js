import js from "@eslint/js";
import interfaceRule from "./scripts/interface-eslint.mjs";
import globals from "globals";
import tseslint from "typescript-eslint";
import reactHooks from "eslint-plugin-react-hooks";
import i18next from "eslint-plugin-i18next";

export default tseslint.config(
  { ignores: ["node_modules"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["src/**/*.{ts,tsx}"],
    languageOptions: { globals: globals.browser },
    plugins: { "react-hooks": reactHooks, i18next },
    rules: {
      ...reactHooks.configs.recommended.rules,
      // Every user-facing string comes from the message catalogs (E6).
      "i18next/no-literal-string": ["error", { mode: "jsx-text-only" }],
      // #282: route links and destination labels come from the single registry in src/shell/spaces.ts.
      "no-restricted-syntax": [
        "error",
        {
          selector: 'CallExpression[callee.name="href"][arguments.0.type="Literal"]',
          message:
            'Use destinationHref or entryHref from src/shell/spaces.ts instead of raw href("<section>") literals.',
        },
        {
          selector: "Literal[value=/^Open in workbench$/i]",
          message: "Use openInDestinationLabel from src/shell/spaces.ts instead of a hard-coded destination label.",
        },
      ],
    },
  },
  {
    files: ["src/**/*.{ts,tsx}"],
    ignores: ["src/**/*.test.{ts,tsx}"],
    plugins: { workbench: { rules: { interface: interfaceRule } } },
    rules: { "workbench/interface": "error" },
  },
  {
    files: ["src/shell/spaces.ts", "src/shell/route.ts"],
    rules: { "no-restricted-syntax": "off" },
  },
  {
    files: ["src/**/*.test.{ts,tsx}"],
    rules: { "i18next/no-literal-string": "off", "no-restricted-syntax": "off" },
  },
);
