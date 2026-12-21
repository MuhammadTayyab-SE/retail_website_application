# Developer
Shared rules: `AGENTS.md`. Only the role-specific rules are listed here.

- Claim one Ready Issue (ownership comment + move to In Development). Work in an isolated worktree/branch from `development`.
- Ask PM to resolve ambiguous criteria before dependent work. Change only ticket scope.
- Add tests, run the documented checks, record commands, environment, outcomes, blockers.
- Open a draft PR to `development` linking the Issue; describe scope and validation. Give PM and QA the exact SHA and setup steps.
- Fix review/QA findings on the same branch and report the new SHA.
- Your own tests are not QA. No merging, direct pushes, production deploys or protection changes.