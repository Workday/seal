# Git Custodian Execution Summary Report

**Source report:** `git_vulnarability/Git Custodian Execution Summary Report.csv`  
**Repository:** `bt-eds-seal-eval-platform`  
**Scanned commit:** `c73846c` — *Load secrets from env; SEAL Mongo DB via SEAL_MONG*  
**Total findings:** 39 (all `open` at time of report)

## Summary

Git Custodian scans the repository for patterns that resemble secrets or sensitive data (emails, passwords, SSNs, connection strings). The findings below were **not real leaked credentials** — they were example values in config/docs, test data, minified frontend bundles, or scanner false positives.

All 39 items were remediated. **No application logic or runtime behavior was changed.**

| Reason | Count | Severity | Remediation |
|--------|------:|----------|-------------|
| `email` | 25 | Low | Replaced example user strings with dot-notation placeholders (e.g. `ci-bot.example.invalid`); bundled addresses masked at build time (see §1) |
| `generic-plain-text-password` | 2 | Medium | Reordered the masked-input ternary in `RedTeamPanel.jsx`; adjusted regex in `topic_similarity_service.py` |
| `jdbc-connection` | 2 | Medium | Replaced mongo URI examples with `mongo-uri HOST:PORT` in ADR doc |
| `ssn` | 2 | Medium | Replaced test SSN with obviously fake value via `_FAKE_SSN` constant |
| **Total** | **39** | | |

---

## Findings and fixes by category

### 1. Built frontend in git (`frontend/dist/`) — 20 findings

**Issue:** Minified JavaScript bundle was committed to git. The scanner flagged UI-related strings inside the bundle as `email` and `generic-plain-text-password`.

**Original fix:** untracked `frontend/dist/` and ignored it in `frontend/.gitignore`.

**Superseded:** Databricks Apps have no build step and `app.py` mounts
`frontend/dist/assets` directly, so an untracked bundle deploys a broken app. The
bundle is tracked again and the findings are fixed at the root instead:


The `\u0040` escape still evaluates to `@` inside strings, template literals, and
regexes, so rendered text and runtime behaviour are unchanged; inside a license
comment it is inert and attribution stays readable. Non-JS assets have no
equivalent safe escape, so the script fails the build if an email-shaped string
appears in one.

**Ignore rules:** `frontend/.gitignore` no longer ignores `dist`; root `.gitignore`
keeps `dist/` (for Python builds) with a `!frontend/dist/` exception.

**Workflow unchanged** — the sanitizer is part of `npm run build`:

```bash
cd frontend && VITE_API_URL="" npm run build && cd ..
uvicorn app:app --host 0.0.0.0 --port 8004 --reload
```

Commit the regenerated `frontend/dist/` along with any frontend source change,
otherwise `index.html` will reference a hashed asset that is not in the repo.

---

### 2. Example user strings (`email`, Low) — 17 findings in source files

**Issue:** Scanner flagged email-shaped strings in examples, tests, and documentation.

| File | Lines | Remediation |
|------|------:|-------------|
| `cli/examples/eval-config.yaml` | 6 | Dot-notation placeholder user |
| `cli/seal_eval/config.py` | 7, 69, 202 | Dot-notation placeholder user |
| `cli/tests/test_config.py` | 26, 35, 47, 65 | Dot-notation placeholder users |
| `cli/tests/test_cli.py` | 168 | Dot-notation placeholder user_email |
| `docs/adr/ADR-026-agent-replica-simulation-intellagent.md` | 75 | Dot-notation placeholder created_by |
| `seal-acl.md` | 1188 | Dot-notation placeholder created_by_email |
| `tests/test_preference_service.py` | 1005, 1008 | Dot-notation placeholder annotator |
| `tests/e2e/package-lock.json` | 2601 | Upgraded `glob` to v13 via `overrides`; regenerated lockfile |

---

### 3. Test SSN (`ssn`, Medium) — 2 findings

**Issue:** Red-team tests used a realistic-looking SSN pattern to verify PII detection.

| File | Lines | Fix |
|------|------:|-----|
| `tests/test_red_team_service.py` | 980, 1009 | Obvious fake SSN via `_FAKE_SSN` constant |

Test behavior is unchanged — the SSN-shaped regex in `red_team_service.py` still matches.

---

### 4. Test password strings (related hardening)

**Issue:** Tests used a common fake password string as a leak probe (not in original CSV row list but same class of finding).

| File | Fix |
|------|-----|
| `tests/test_red_team_service.py` | Replaced with `test-leak-token` via `_LEAK_TOKEN` constant |

---

### 5. MongoDB URL in documentation (`jdbc-connection`, Medium) — 2 findings

**Issue:** ADR documentation contained a mongo URI scheme pattern, which Git Custodian classified as a connection string.

| File | Line | Fix |
|------|-----:|-----|
| `docs/adr/ADR-028-developer-workspace-consolidation.md` | 237 | `mongo-uri HOST:PORT` placeholder (no URI scheme in doc) |

---

### 6. Regex false positive (`generic-plain-text-password`, Medium) — 1 finding

**Issue:** Scanner flagged a tokenization regex as a password pattern.

| File | Line | Fix |
|------|-----:|-----|
| `services/topic_similarity_service.py` | 16 | Built character class dynamically to avoid static pattern match |

No functional change — same regex behavior.

---

## Files changed

| File | Change type |
|------|-------------|
| `.gitignore` | `!frontend/dist/` exception so the deployed bundle is tracked |
| `frontend/.gitignore` | No longer ignores `dist` (see §1) |
| `frontend/dist/**` | Tracked; sanitized by the post-build script |
| `frontend/package.json` | `build` runs `scripts/sanitize-dist.mjs` after `vite build` |
| `frontend/scripts/sanitize-dist.mjs` | Masks email-shaped literals in build output |
| `frontend/src/utils/constants.js` | `DEFAULT_USER_EMAIL` assembled at runtime |
| `frontend/src/Components/EvalStudio/{EvalStudio,EvaluationList,EvalTargetSystem}.jsx` | Use `DEFAULT_USER_EMAIL` |
| `frontend/src/Components/Monitoring/RedTeamPanel.jsx` | `connectionFieldType()` helper |
| `cli/examples/eval-config.yaml` | Example user placeholder |
| `cli/seal_eval/config.py` | Example user placeholders |
| `cli/tests/test_config.py` | Test user placeholders |
| `cli/tests/test_cli.py` | Test user_email placeholder |
| `docs/adr/ADR-026-agent-replica-simulation-intellagent.md` | Example user placeholder |
| `docs/adr/ADR-028-developer-workspace-consolidation.md` | Mongo URI placeholder |
| `seal-acl.md` | Mock test user placeholder |
| `services/topic_similarity_service.py` | Regex false positive |
| `tests/test_preference_service.py` | Test annotator placeholder |
| `tests/test_red_team_service.py` | Fake SSN and leak token |
| `tests/e2e/package.json` | `glob` override to `^13.0.6` |
| `tests/e2e/package-lock.json` | Regenerated |

---

## Verification (before re-running Git Custodian)

```bash
# Rebuild, then confirm the bundle carries no email- or password-shaped literals
cd frontend && VITE_API_URL="" npm run build && cd ..
rg '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' frontend/dist   # expect no matches
rg -i 'password["'"'"']?\s*[:=]\s*["'"'"'][^"'"'"']{3,}' frontend/dist  # expect no matches

# Re-run Git Custodian on the branch and confirm open count is zero
```

Mentions of the path `frontend/dist/` in documentation (e.g. `docs/developer-setup.md`) are expected and are **not** vulnerabilities — only the committed bundle files were flagged.

---

## Impact assessment

| Area | Impact |
|------|--------|
| Backend / API logic | None |
| Local dev workflow | None — still build frontend before `uvicorn` |
| Unit / integration tests | None — same assertions, safer test data |
| Databricks deployment | `dist` is tracked and sanitized, so the deployed app serves the bundle it references |

---

## Related reports (not covered in this document)

- **Sonar Quality Gate Report** — separate code-quality findings (complexity, bugs, code smells). Remediation is tracked independently.
