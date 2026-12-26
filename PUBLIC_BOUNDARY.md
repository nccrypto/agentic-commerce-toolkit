# Public Repository Boundary

## Rule

Everything committed here must be suitable for permanent public distribution.

The repository is intentionally separated from private research, runtime, investment, content, and wallet projects. “Useful internally” does not mean “safe to copy from an internal repository.” Public artifacts must be recreated from public sources or deliberately authored for this project.

## Allowed

- Public protocol documentation and API behavior, with attribution
- Public open-source code used under compatible licenses
- Synthetic or sanitized fixtures
- Generic operational safety patterns
- Reproducible benchmarks that contain no private account data
- Public issue discussions and intentionally submitted contributions

## Prohibited

- `.env`, auth stores, private keys, seed phrases, API tokens, cookies, session files
- Private account, wallet, transaction, budget, or strategy data unless intentionally disclosed
- Local runtime state, including memories, sessions, profile configuration, schedules, or generated reports
- Non-public research, local databases, watchlists, content queues, drafts, analytics, or unpublished interpretations
- Private DMs, partner communications, grant terms, or contact details
- Absolute local paths that expose private project structure
- Trading positions, proprietary signals, or investment recommendations
- Copied code or documents without license review and attribution

## Transfer process

When an internal need inspires a public contribution:

1. Write a clean public requirement without copying private source material.
2. Re-derive facts from public primary sources.
3. Implement in this repository using public fixtures.
4. Review the diff for private names, paths, credentials, strategy, and metadata.
5. Run `python3 scripts/check_public_boundary.py .`.
6. Obtain human review before publishing high-risk integrations.

## Enforcement

At a Git checkout root, local tooling directories such as `.venv`, `node_modules`, `.idea`, and `.vscode` are skipped only for untracked files. Indexed files in those directories still receive filename, directory, and content checks. Failure to enumerate the index fails the scan rather than silently excluding tracked files. The checker reads working-tree contents, not historical commits or staged blob contents.

Trees without Git metadata (including extracted source distributions) are scanned without tooling exclusions. Use `--all-files` for candidate trees or exports even if they contain Git metadata: this mode performs no Git commands and exempts only `.git` metadata.

The public checker looks for forbidden filenames and directories, known key and token patterns, named non-public systems and local paths. Public mode works with no configured terms. When `PUBLIC_BOUNDARY_PRIVATE_TERMS` is set, the list must contain 1–256 nonempty, printable, comma-separated literals of at most 512 characters each and at most 64 KiB in total. Matching ignores case. Each item is trimmed. Empty fields and control characters stop the check. Configured CLI runs emit a generic result and keep terms, filenames and diagnostics out of the log. The push check is separate from pre-merge verification.

## Trusted pre-merge review

The protected workflow keeps the existing event and read-only permissions. Only the trusted base is checked out. A ready, open PR from this repository must target current main. Missing rules, foreign repositories, inconsistent metadata and unavailable isolation all stop the check.

1. The trusted helper reads public PR, main and commit metadata from GitHub over HTTPS without credentials. It downloads the exact head archive from GitHub without extracting or running it. It reconstructs the Git tree from the regular blobs, paths and modes. The read-only snapshot binds those bytes to the repository, PR number, base, head, tree, workflow run and attempt. A digest also covers both trusted scripts.
2. The worker gets only the trusted scripts, read-only snapshot and system runtime inside a Bubblewrap sandbox with no network. Rule input arrives over standard input. The worker rechecks the snapshot before and after scanning. It checks configured terms in names and content, including the two paths exempt from built-in content patterns. The worker refuses unsupported suffixes, non-UTF-8 content and NUL bytes. Supported files are those in the public text suffix list plus `.in`.
3. The final step requires a successful worker outcome and the exact matching result from that trusted step. It verifies the snapshot and refreshes the native PR, main and commit identities before success. The digest binds a result to one input. Only trusted job execution establishes who produced it. Never accept a status supplied by PR files or a downloaded report.

The archive limit is 8 MiB compressed, 16 MiB expanded, 2 MiB per file and 1,024 regular files. Unsupported modes, ambiguous paths, incomplete reads, redirects, rate limits or unavailable metadata require review. There is no less restrictive fallback. Reproduce the synthetic controls locally with `python3 -B -m unittest discover -s tests -p test_public_boundary.py -v`.

A local pass cannot supply a required hosted status. Keep strict checks and their expected issuer intact. GitHub must allow the exact trusted workflow, the runner must support unprivileged Bubblewrap isolation and the correct rules must be available for the event actor. Verify these prerequisites and the protected path for the first update separately. A PR cannot update the trusted base that evaluates itself. Leave the check blocked if these conditions cannot be met. Human review remains mandatory.
