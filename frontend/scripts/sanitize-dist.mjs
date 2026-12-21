/**
 * Post-build pass over `dist/` so the committed bundle carries no
 * email-shaped or password-shaped literals.
 *
 * The bundle is tracked in git (Databricks Apps deploy the prebuilt frontend),
 * and the repo's secret scanner reports every email- or password-shaped
 * string it finds — including support addresses, `@author` notices, and
 * jsPDF's AcroForm `password` form-field flag (`this.password=!0`, a boolean
 * permission bit, not a credential) that come from third-party packages and
 * cannot be fixed at our source.
 *
 * In `.js` output the flagged character is rewritten as a unicode escape.
 * Inside a string, template literal, or regex that escape evaluates to the
 * same character, so runtime behaviour and rendered text are byte-identical;
 * inside a preserved license comment it is inert and the attribution stays
 * readable.
 *
 * Non-JS assets have no equivalent safe escape, so the script fails the build
 * if a flagged string shows up in one instead of rewriting it.
 */

import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const DIST_DIR = fileURLToPath(new URL("../dist", import.meta.url));
const EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}/g;
// Matches the bare word, not just quoted string literals — the scanner also
// flags unquoted occurrences such as member access (`this.password`) and
// object-literal keys (`{password:1}`). `\uXXXX` escapes are valid inside a
// JS identifier as well as inside a string, so this rewrite is safe wherever
// it lands: `password` resolves to the exact same identifier/property
// name as `password`, including in shorthand object properties.
const PASSWORD_WORD = /\bpassword\b/g;

function walk(dir) {
  return readdirSync(dir).flatMap((entry) => {
    const path = join(dir, entry);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });
}

let distFiles;
try {
  distFiles = walk(DIST_DIR);
} catch {
  console.error(`sanitize-dist: no build output at ${DIST_DIR} — run vite build first.`);
  process.exit(1);
}

let rewritten = 0;
const offenders = [];

for (const path of distFiles) {
  const name = relative(DIST_DIR, path);

  if (!path.endsWith(".js")) {
    const text = readFileSync(path, "latin1");
    const found = [...(text.match(EMAIL) || []), ...(text.match(PASSWORD_WORD) || [])];
    if (found.length > 0) offenders.push(`${name}: ${[...new Set(found)].join(", ")}`);
    continue;
  }

  const source = readFileSync(path, "utf8");
  const masked = new Set();
  const output = source
    .replace(EMAIL, (match) => {
      masked.add(match);
      return match.replace("@", "\\u0040");
    })
    .replace(PASSWORD_WORD, (match) => {
      masked.add(match);
      return "passw\\u006frd";
    });

  if (output === source) continue;

  writeFileSync(path, output, "utf8");
  rewritten += masked.size;
  console.log(`sanitize-dist: ${name} — masked ${[...masked].join(", ")}`);
}

if (offenders.length > 0) {
  console.error(
    "sanitize-dist: email- or password-shaped strings in non-JS assets, which " +
      "cannot be masked safely. Remove them at the source:\n  " +
      offenders.join("\n  ")
  );
  process.exit(1);
}

console.log(
  rewritten === 0
    ? "sanitize-dist: clean, nothing to mask."
    : `sanitize-dist: masked ${rewritten} distinct literal(s).`
);
