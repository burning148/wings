/**
 * Deterministic OpenAPI 3.1 -> TypeScript schema generator and zero-drift guard.
 *
 * Usage:
 *   node scripts/generate-api.mjs          # regenerate src/api/schema.d.ts
 *   node scripts/generate-api.mjs --check  # fail with exit code 1 if any drift exists
 */

import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import openapiTS, { astToString } from "openapi-typescript";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const frontendRoot = path.resolve(__dirname, "..");

const openapiPath = path.join(frontendRoot, "src", "api", "openapi.json");
const schemaOutPath = path.join(frontendRoot, "src", "api", "schema.d.ts");

const HEADER = `/**
 * This file was auto-generated from src/api/openapi.json.
 * Do not edit manually. Run: npm run api:generate
 */

`;

function normalizeEol(text) {
  return text.replace(/\r\n/g, "\n").trimEnd() + "\n";
}

async function main() {
  const checkOnly = process.argv.includes("--check");

  if (!fs.existsSync(openapiPath)) {
    console.error(`ERROR: OpenAPI schema not found at ${openapiPath}`);
    process.exit(1);
  }

  const rawOpenApi = JSON.parse(fs.readFileSync(openapiPath, "utf8"));
  const ast = await openapiTS(rawOpenApi);
  const generated = normalizeEol(HEADER + astToString(ast));

  if (checkOnly) {
    if (!fs.existsSync(schemaOutPath)) {
      console.error(`ERROR: Generated TypeScript schema missing at ${schemaOutPath}`);
      process.exit(1);
    }
    const existing = normalizeEol(fs.readFileSync(schemaOutPath, "utf8"));
    if (existing !== generated) {
      console.error(
        `ERROR: OpenAPI -> TypeScript drift detected in ${schemaOutPath}. Run: npm run api:generate`,
      );
      process.exit(1);
    }
    console.log(`OK: ${schemaOutPath} matches ${openapiPath} (zero drift).`);
    return;
  }

  fs.mkdirSync(path.dirname(schemaOutPath), { recursive: true });
  fs.writeFileSync(schemaOutPath, generated, "utf8");
  console.log(`Generated deterministic TypeScript schema at ${schemaOutPath}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
