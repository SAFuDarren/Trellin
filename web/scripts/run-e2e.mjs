// SPDX-License-Identifier: Apache-2.0
/* global AbortSignal */
import { spawn } from "node:child_process";
import console from "node:console";
import { once } from "node:events";
import { createRequire } from "node:module";
import process from "node:process";
import { createInterface } from "node:readline";
import { fileURLToPath, URL } from "node:url";

const require = createRequire(import.meta.url);
const cwd = fileURLToPath(new URL("../", import.meta.url));
const children = new Set();
let interrupted = false;

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.once(signal, () => {
    interrupted = true;
    process.exitCode = signal === "SIGINT" ? 130 : 143;
    for (const child of children) child.kill();
  });
}

function start(command, args, options = {}) {
  const child = spawn(command, args, { cwd, stdio: "inherit", ...options });
  children.add(child);
  child.once("close", () => children.delete(child));
  const done = once(child, "close").then(([status, signal]) => {
    if (signal) throw new Error(`Process stopped by ${signal}.`);
    return status;
  });
  return { child, done };
}

async function fixtureOrigin(fixture) {
  const lines = createInterface({ input: fixture.child.stdout });
  try {
    const [line] = await Promise.race([
      once(lines, "line", { signal: AbortSignal.timeout(30_000) }),
      fixture.done.then((code) => {
        throw new Error(`Workbench fixture exited before it was ready (status ${code}).`);
      }),
    ]);
    const origin = /^Workbench fixture: (http:\/\/127\.0\.0\.1:[1-9]\d*)\/#session=fixture$/.exec(line)?.[1];
    if (!origin) throw new Error("The Workbench fixture did not report its bound loopback port.");
    return origin;
  } finally {
    lines.close();
    fixture.child.stdout.resume();
  }
}

async function main() {
  if (!process.env.CI) {
    const vite = fileURLToPath(new URL("../node_modules/vite/bin/vite.js", import.meta.url));
    const code = await start(process.execPath, [vite, "build"]).done;
    if (code !== 0 || interrupted) return code;
  }
  const env = { ...process.env };
  if (env.PW_VISUAL === "1") env.WORKBENCH_FIXTURE_TIME = "2026-11-20T12:00:00+00:00";
  const python = process.platform === "win32" ? "python" : "python3";
  const fixture = start(python, ["../tests/fixtures/workbench_fixture.py", "--port", "0"], {
    env,
    stdio: ["ignore", "pipe", "inherit"],
  });

  try {
    const origin = await fixtureOrigin(fixture);
    if (interrupted) return;
    const playwright = require.resolve("@playwright/test/cli");
    return await start(process.execPath, [playwright, "test", ...process.argv.slice(2)], {
      env: { ...process.env, PW_FIXTURE_ORIGIN: origin },
    }).done;
  } finally {
    fixture.child.kill();
    await fixture.done.catch(() => {});
  }
}

try {
  const status = await main();
  if (!interrupted) process.exitCode = status;
} catch (error) {
  if (!interrupted) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
