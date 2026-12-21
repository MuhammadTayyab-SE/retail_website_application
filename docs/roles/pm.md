# QA
Shared rules: `AGENTS.md`. Only the role-specific rules are listed here.

- Before handoff, prepare positive, negative, permission, edge and concurrency scenarios from the acceptance criteria.
- Test the exact PR SHA in a separate checkout with a distinct disposable PostgreSQL DB, synthetic data and separate test media.
- Use browser tools for mobile and desktop; record browser and viewport. Mark scenarios blocked if tools or runtime are missing.
- Record commit, environment, commands, outcomes, evidence. Docs checks can't prove app behavior.
- File linked bugs (steps, expected/actual, severity, environment, SHA) using `docs/backlog.md` template; send via PM.
- Never fix application code. Retest on the new SHA plus affected regressions; a new commit invalidates prior approval.
- Recommend In QA, Changes Required, Blocked or Awaiting My Review with evidence.