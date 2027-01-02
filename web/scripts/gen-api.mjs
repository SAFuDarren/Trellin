import { execFileSync } from "node:child_process";
import { readFile, writeFile } from "node:fs/promises";
import process from "node:process";
import { fileURLToPath, URL } from "node:url";

const source = new URL("../../research_multiplier/schemas/workbench.openapi.json", import.meta.url);
const destination = new URL("../src/api/claims.generated.ts", import.meta.url);
const schemas = JSON.parse(await readFile(source, "utf8")).components.schemas;

function scalar(type) {
  if (type === "integer" || type === "number") return "number";
  if (["string", "boolean", "null"].includes(type)) return type;
  throw new Error(`Unsupported API field type: ${type}`);
}

function fieldType(field) {
  if (field.enum) return field.enum.map((value) => JSON.stringify(value)).join(" | ");
  if (field.anyOf) return field.anyOf.map(fieldType).join(" | ");
  if (field.$ref) {
    const match = /^#\/components\/schemas\/([A-Za-z]+)$/.exec(field.$ref);
    if (match && Object.hasOwn(schemas, match[1])) return match[1];
    throw new Error(`Unsupported API type reference: ${field.$ref}`);
  }
  if (field.type === "array") return `Array<${fieldType(field.items)}>`;
  if (field.type === "object" && !field.properties) return "Record<string, unknown>";
  if (Array.isArray(field.type)) return field.type.map(scalar).join(" | ");
  return scalar(field.type);
}

function declaration(name, schema) {
  if (schema.type !== "object") throw new Error(`Unsupported API type: ${name}`);
  const fields = Object.entries(schema.properties).map(([key, field]) => {
    const optional = schema.required.includes(key) ? "" : "?";
    return `  ${key}${optional}: ${fieldType(field)};`;
  });
  return [`export type ${name} = {`, ...fields, "};"].join("\n");
}

const generated =
  [
    "// Generated from workbench.openapi.json by pnpm gen:api.",
    ...Object.entries(schemas).map(([name, schema]) => declaration(name, schema)),
  ].join("\n\n") + "\n";

if (process.argv[2] === "--check") {
  const python = process.platform === "win32" ? "python" : "python3";
  execFileSync(python, ["-B", fileURLToPath(new URL("./check_api_routes.py", import.meta.url))], { stdio: "inherit" });
  const current = await readFile(destination, "utf8").catch((error) => {
    if (error.code !== "ENOENT") throw error;
    return null;
  });
  if (current !== generated) {
    process.stderr.write("Workbench API types have changed. Run pnpm gen:api.\n");
    process.exitCode = 1;
  }
} else {
  await writeFile(destination, generated);
}
