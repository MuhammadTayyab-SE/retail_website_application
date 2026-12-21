# Project rules (all roles)

Grocery ecommerce: one reusable Django + PostgreSQL codebase. Each retailer has its own deployment, domain, server, DB, credentials, image storage. No shared-DB tenancy.
Docs: `docs/requirements.md`, `architecture.md`, `decisions.md`, `backlog.md`, `catalog-inventory-plan.md`, `docs/roles/<role>.md`.

## Constraints
- Requirements, architecture decisions, ticket acceptance criteria and existing behavior are binding. Don't invent requirements, workflows, APIs, designs, data models or dependencies.
- Conflicts or ambiguity: ask PM; PM escalates business decisions to the user.
- A design reference applies only to the page/component in its ticket.
- Missing reference or criteria: report the gap; never guess.
- Preserve existing work; never overwrite another role's changes.

## Data policy (user update 2026-11-04)
- Dev/test catalog and transactional data is disposable. Prefer clean variant-owned SKU/pricing/images/inventory over legacy backfills or compat layers. Reuse CINV-01/02.
- Keep migrations reproducible (forward only).
- No reset/purge/flush/sequence restart/destructive schema change without: confirmed isolated environment, stated scope, preserved unrelated records, and explicit user approval.
- Never reset shared, staging or production DBs.
- Check `docs/catalog-inventory-plan.md` and CINV-D8..D11 before claiming remaining work.

## Workflow
Backlog -> Ready -> In Development -> In QA -> Awaiting My Review -> Done (Done = merged).
Changes Required / Blocked: record reason, owner, next action.
- One active implementation ticket; only PM-approved Ready tickets.
- GitHub Issues when authenticated. AI ownership via role labels/comments, never fake accounts.
- Developer: claim ticket (comment + move to In Development), use isolated worktree + feature branch from `development`, open draft PR to `development` linking the Issue.
- PM reviews the actual diff. QA tests the exact PR SHA in a separate checkout and disposable DB with synthetic data.
- Bugs: link Issue/PR, use `docs/backlog.md` template, route via PM.
- Fixes go on the same branch. Every new commit needs renewed PM review and affected QA/regression checks.
- Awaiting My Review only with evidence and stated limitations.

## Before coding
1. Read the Issue, acceptance criteria, relevant docs, existing code and tests.
2. `git status`, check diffs and branch/worktree. Don't touch unrelated files.
3. Write a short plan: files, reuse, dependencies, risks, tests. Visual work: name the reference and sections. Backend: name models, contracts, permissions, data flows.
4. Reuse existing models, templates, services, styles, dependencies. Don't rebuild working features.

## Engineering
- Simplest maintainable solution. Readable over clever. Shallow call paths.
- No new service/helper/base class/factory/interface unless it removes real duplication or isolates real complexity.
- Comments explain *why* only. Avoid repeated queries and needless loops/recursion.
- Business rules (price, discount, availability, auth) live in backend only; templates render; JS handles interaction. Never duplicate rules across layers.
- Don't rename fields, endpoints, routes, permissions or template blocks without ticket authorization.
- No hardcoded business data (prices, inventory, categories, banners, retailer settings, roles) in production UI. Mock content only in labeled previews/tests.
- No new dependencies, speculative refactors, unrelated formatting or redesigns.
- Handle validation, errors, accessibility. No empty `except`, hidden failures or fake success states.
- Tests assert real outcomes (not just HTTP 200) for changed behavior and bug regressions.

## Frontend (customer and admin)
- Follow [design.md](design.md) for shared storefront and Retail Admin visuals.
- Use the approved reference named in the ticket. If several exist, document which one governs.
- Inspect the actual reference; make a section/component checklist first. If it can't be inspected, say so. Don't claim fidelity.
- Build one section at a time with existing conventions. No invented sections, colors, icons, copy or interactions. Use licensed assets only.
- Verify in a real browser at ~1440, ~768, ~390px. Fix mismatches and overflow. Screenshots don't replace interaction testing.
- Every in-scope control works, is disabled with explanation, or is documented out of scope.
- Wire to existing Django data and admin-managed models. No tenant-specific branding in shared code.

## Backend
- Map request -> view/service -> model/query -> response before changing behavior.
- Follow Django conventions; plain ORM queries over generic repositories.
- Server-side authorization and validation always. Least privilege. Never trust client price, discount, role, inventory or totals.
- Use constraints and transactions for integrity. Watch query counts, indexes, pagination, N+1; optimize measured bottlenecks only.
- Schema changes: justified migration, safe defaults, migration tests. No data deletion/rewrite without approval.
- Secure uploads, URLs, secrets, PII: validate type/size/path, don't log sensitive data.
- Test responses, invalid input, permissions, persistence, edges, regressions against a disposable DB.

## Definition of done (developer evidence summary)
- Issue, scope, key files, behavior.
- Commands run with pass/fail; exact SHA; migrations/dependencies.
- Tests and manual scenarios.
- Frontend: URLs, viewports, interaction results, comparison to reference, a11y notes, unresolved differences.
- Backend: data flow, validation/authz, schema/API compatibility, integration checks.
- Limitations, blocked checks, risks, follow-ups.

PM checks scope, maintainability, security, performance, existing behavior, visual fidelity. QA reproduces critical, negative, permission and edge flows.
Never report an unrun check as passed. Record blockers instead.

## Local setup
- Use `python manage.py` (loads `.env`). No `manage_local.py`.
- New worktree: copy the dev checkout's `.env` (don't overwrite). Keep it git-ignored; never commit or print it. Install the worktree's Python env.
- QA uses its own DB and config.

## Safety
- Never merge, deploy production, or change branch protections without explicit user approval.
- Never push directly to `master`/`main`/`development`.
- No secrets in commits, logs or commands. No production customer data. Use env config and synthetic fixtures.

## Commands (see `Readme.md` for env and test DB setup)
```
uv sync --frozen --python 3.13
uv run --frozen python manage.py check
uv run --frozen python manage.py migrate --noinput
uv run --frozen python manage.py makemigrations --check --dry-run
uv run --frozen python manage.py test --verbosity 2
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen python manage.py runserver 127.0.0.1:8000 --noreload   # browser checks
git diff --check
```
PostgreSQL required; no SQLite fallback. Record real execution evidence and the exact commit. Production checks are out of scope.
