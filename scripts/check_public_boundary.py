#!/usr/bin/env python3
"""Conservative public-boundary scanner for repository files."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

SKIP_DIRS = {
    ".git", ".idea", ".venv", ".vscode", "venv", "node_modules",
    "__pycache__", ".pytest_cache",
}
FORBIDDEN_FILENAMES = {
    ".env", "auth.json", "cookies.sqlite", "session.db", "sessions.db",
    "id_rsa", "id_ed25519", "seed.txt", "wallet.json",
}
FORBIDDEN_PATH_PARTS = {"reports", "logs"}
ALLOWED_HIDDEN_DIRS = {".github"}
TEXT_SUFFIXES = {
    "", ".md", ".txt", ".py", ".js", ".ts", ".tsx", ".jsx", ".json",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".sh", ".csv", ".xml",
}
PATTERNS = {
    "private local path": re.compile(r"(?:/Users|/home)/[^/\s]+/"),
    "named non-public system reference": re.compile(
        r"\b(?:private|non-public)\s+"
        r"[a-z0-9][a-z0-9_-]*"
        r"(?:\s+[a-z0-9][a-z0-9_-]*){0,2}\s+"
        r"(?:repository|repo|monorepo|runtime|system|fleet)\b",
        re.IGNORECASE,
    ),
    "private key block": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "probable EVM private key assignment": re.compile(
        r"(?:PRIVATE_KEY|SECRET_KEY)\s*[:=]\s*[\"']?0x[a-fA-F0-9]{64}\b"
    ),
    "probable bearer token": re.compile(r"Authorization\s*:\s*Bearer\s+[A-Za-z0-9._~-]{20,}"),
}
ALLOWLIST_FILES = {"scripts/check_public_boundary.py", "tests/test_public_boundary.py"}


RULES_ENV = "PUBLIC_BOUNDARY_PRIVATE_TERMS"
MAX_RULE_BYTES = 65536


def private_patterns(value: str | None) -> tuple[re.Pattern[str], ...]:
    """Parse a required literal list. Never put rule data in an exception."""
    if not value or len(value) > MAX_RULE_BYTES or not value.isprintable():
        raise RuntimeError("invalid rule set")
    terms = [term.strip() for term in value.split(",")]
    if (len(value.encode("utf-8")) > MAX_RULE_BYTES or len(terms) > 256
            or any(not term or len(term) > 512 for term in terms)):
        raise RuntimeError("invalid rule set")
    return tuple(re.compile(re.escape(term), re.IGNORECASE) for term in terms)


def configured_private_patterns() -> tuple[re.Pattern[str], ...]:
    if RULES_ENV not in os.environ:
        return ()
    return private_patterns(os.environ[RULES_ENV])


def iter_files(root: Path, *, all_files: bool = False):
    # Only a checkout root may exempt local tooling directories. Exports and
    # subdirectory scans have no authoritative index and scan everything.
    tracked: set[Path] = set()
    checkout = (root / ".git").exists()
    if checkout and not all_files:
        environment = {key: value for key, value in os.environ.items()
                       if not key.startswith("GIT_") and key != RULES_ENV}
        try:
            result = subprocess.run(
                ["git", "--no-optional-locks", "-C", str(root),
                 "ls-files", "--cached", "-z", "--", "."],
                env=environment, capture_output=True, check=True, timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError("cannot enumerate tracked files; use --all-files") from exc
        tracked = {root / os.fsdecode(name) for name in result.stdout.split(b"\0") if name}
    skipped = SKIP_DIRS if checkout and not all_files else {".git"}
    candidates = set(tracked)
    for directory, directories, filenames in os.walk(root, followlinks=False):
        directories[:] = [name for name in directories if name not in skipped]
        candidates.update(Path(directory) / name for name in filenames if name != ".git")
    for path in sorted(candidates):
        if ".git" not in path.relative_to(root).parts and path.is_file():
            yield path


def path_findings(rel: PurePosixPath):
    if rel.name in FORBIDDEN_FILENAMES or rel.name.startswith(".env."):
        if rel.name != ".env.example":
            yield "forbidden filename"
    if any(part in FORBIDDEN_PATH_PARTS or (part.startswith(".") and part not in ALLOWED_HIDDEN_DIRS)
           for part in rel.parts[:-1]):
        yield "forbidden hidden or private directory"


def clean_snapshot(files: dict[str, bytes], rules: str) -> bool:
    """Scan verified regular blobs in memory. No Git, candidate paths or reports."""
    patterns = private_patterns(rules)
    if not files:
        return False
    for name, data in files.items():
        rel = PurePosixPath(name)
        if any(path_findings(rel)) or rel.suffix.lower() not in TEXT_SUFFIXES | {".in"}:
            return False
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return False
        if "\x00" in text or any(p.search(name) or p.search(text) for p in patterns):
            return False
        if name not in ALLOWLIST_FILES and any(p.search(text) for p in PATTERNS.values()):
            return False
    return True


def scan(root: Path, *, all_files: bool = False) -> list[str]:
    findings: list[str] = []
    private_patterns = configured_private_patterns()
    for path in iter_files(root, all_files=all_files):
        rel = path.relative_to(root)
        findings.extend(f"{rel}: {label}" for label in path_findings(rel))
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            findings.append(f"{rel}: non-text file requires manual review")
            continue
        if rel.as_posix() not in ALLOWLIST_FILES:
            for label, pattern in PATTERNS.items():
                for match in pattern.finditer(text):
                    line = text.count("\n", 0, match.start()) + 1
                    findings.append(f"{rel}:{line}: {label}")
        for pattern in private_patterns:
            for match in pattern.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                findings.append(f"{rel}:{line}: configured private identifier")
    return sorted(set(findings))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument(
        "--all-files", action="store_true",
        help="scan exports/candidates without local tooling exclusions or Git commands",
    )
    args = parser.parse_args()
    configured = RULES_ENV in os.environ
    try:
        root = Path(args.root).resolve()
        findings = scan(root, all_files=args.all_files)
    except (OSError, RuntimeError, ValueError):
        print("Private boundary HOLD" if configured else "Public-boundary check FAILED",
              file=sys.stderr)
        return 1
    if configured:
        if findings:
            print("Private boundary HOLD", file=sys.stderr)
            return 1
        print("Private boundary passed")
        return 0
    if findings:
        print("Public-boundary check FAILED:")
        for finding in findings:
            print(f"- {finding}")
        return 1
    print(f"Public-boundary check passed: {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
