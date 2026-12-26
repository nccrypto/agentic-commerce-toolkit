"""Trusted PR data verifier. Only prepare and finish access public metadata."""

from __future__ import annotations

import hashlib
import http.client
import importlib.util
import io
import json
import os
import re
import stat
import sys
import unicodedata
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve()
SCANNER = HERE.with_name("check_public_boundary.py")
spec = importlib.util.spec_from_file_location("trusted_boundary", SCANNER)
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)

REPOSITORY = "nccrypto/agentic-commerce-toolkit"
REPOSITORY_ID = 1297680469
MAX_DOWNLOAD = 8 * 1024 * 1024
MAX_EXPANDED = 16 * 1024 * 1024
MAX_BLOB = 2 * 1024 * 1024
MAX_FILES = 1024


def require(condition):
    if not condition:
        raise ValueError("unverified input")


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def invalid_number(_):
    raise ValueError("invalid JSON number")


def decode(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_number)


def object_id(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value)
            and value != "0" * 40)
    return value


def project(data):
    require(data["full_name"] == REPOSITORY and type(data["id"]) is int
            and data["id"] == REPOSITORY_ID)


def identity(pr):
    project(pr["base"]["repo"])
    project(pr["head"]["repo"])
    require(type(pr["number"]) is int and pr["number"] > 0 and pr["state"] == "open"
            and pr["draft"] is False and pr["merged"] is False and pr["base"]["ref"] == "main")
    return {"number": pr["number"], "base": object_id(pr["base"]["sha"]),
            "head": object_id(pr["head"]["sha"])}


def event_context(args):
    path, event, repo, repo_id, base, workflow, checkout, run, attempt = args
    require(event == "pull_request_target" and repo == REPOSITORY
            and repo_id == str(REPOSITORY_ID) and base == workflow == checkout)
    require(all(re.fullmatch("[1-9][0-9]{0,19}", n) for n in (run, attempt)))
    with open(path, "rb") as source:
        raw = source.read(MAX_BLOB + 1)
    require(len(raw) <= MAX_BLOB)
    data = decode(raw)
    project(data["repository"])
    require(data["action"] in ("opened", "synchronize", "reopened", "ready_for_review"))
    target = identity(data["pull_request"])
    require(target["base"] == base and type(data["number"]) is int
            and target["number"] == data["number"])
    return {**target, "repository": repo, "repository_id": repo_id, "run": run, "attempt": attempt}


def fetch(host, path):
    """Public HTTPS only. No tokens, proxies, redirects or retries."""
    connection = http.client.HTTPSConnection(host, timeout=15)
    try:
        connection.request("GET", path, headers={"User-Agent": "toolkit-boundary/1"})
        response = connection.getresponse()
        require(response.status == 200)
        size = response.getheader("Content-Length")
        require(size is None or 0 < int(size) <= MAX_DOWNLOAD)
        body = response.read(MAX_DOWNLOAD + 1)
        require(0 < len(body) <= MAX_DOWNLOAD and (size is None or len(body) == int(size)))
        return body
    finally:
        connection.close()


def native_tree(target):
    def get(path):
        return decode(fetch("api.github.com", f"/repos/{REPOSITORY}/{path}"))

    commit = get("git/commits/" + target["head"])
    require(commit["sha"] == target["head"])
    ref = get("git/ref/heads/main")
    require(ref["ref"] == "refs/heads/main" and ref["object"]["type"] == "commit"
            and ref["object"]["sha"] == target["base"])
    current = identity(get(f"pulls/{target['number']}"))
    require(current == {k: target[k] for k in ("base", "number", "head")})
    return object_id(commit["tree"]["sha"])


def git_id(kind, data):
    """Git object names for comparison with GitHub's existing tree."""
    return hashlib.sha1(f"{kind} {len(data)}\0".encode() + data).digest()


def tree_id(nodes):
    entries = []
    for name, node in nodes.items():
        if isinstance(node, dict):
            mode, oid = b"40000", tree_id(node)
        else:
            mode, oid = node
        key = name.encode("utf-8")
        entries.append((key + (b"/" if mode == b"40000" else b""),
                        mode + b" " + key + b"\0" + oid))
    return git_id("tree", b"".join(entry for _, entry in sorted(entries)))


def verified_files(raw, head, expected_tree):
    """No extraction. Bind every regular byte, pathname and Git mode to the native tree."""
    prefix = f"{REPOSITORY.split('/')[1]}-{object_id(head)}/"
    files, nodes = {}, {}
    seen, folders, parents = set(), set(), {""}
    total = 0
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        require(len(archive.infolist()) <= MAX_FILES * 2)
        for entry in archive.infolist():
            name = entry.filename
            require(entry.orig_filename == name and name.startswith(prefix)
                    and name.isprintable() and "\\" not in name
                    and unicodedata.normalize("NFC", name) == name
                    and not entry.flag_bits & 1)
            rel = name[len(prefix):].removesuffix("/")
            require(rel.casefold() not in seen)
            seen.add(rel.casefold())
            parts = rel.split("/") if rel else []
            require(len(parts) <= 32 and all(p.casefold() not in ("", ".", "..", ".git")
                                             for p in parts))
            mode = entry.external_attr >> 16
            if entry.is_dir():
                require(entry.file_size == 0 and (stat.S_ISDIR(mode) or mode == 0))
                folders.add(rel)
                continue
            require(parts and len(files) < MAX_FILES and entry.file_size <= MAX_BLOB)
            total += entry.file_size
            require(total <= MAX_EXPANDED and entry.compress_type in
                    (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
            # Git archives can encode an ordinary non-executable as a DOS file.
            require(mode in (0o100644, 0o100755) or
                    (entry.create_system == 0 and entry.external_attr == 0))
            with archive.open(entry) as stream:
                data = stream.read(entry.file_size + 1)
            require(len(data) == entry.file_size)
            node = nodes
            for i, part in enumerate(parts[:-1], 1):
                parents.add("/".join(parts[:i]))
                node = node.setdefault(part, {})
                require(isinstance(node, dict))
            require(parts[-1] not in node)
            node[parts[-1]] = (b"100755" if mode & 0o111 else b"100644", git_id("blob", data))
            files[rel] = data
    require(files and folders <= parents and tree_id(nodes).hex() == object_id(expected_tree))
    return files


def read_stage(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_mode & 0o222)
        require(0 < info.st_size <= MAX_DOWNLOAD + 4096)
        data = source.read(info.st_size + 1)
        require(len(data) == info.st_size and os.fstat(fd).st_size == info.st_size)
        return data


def binding(data):
    # Only trusted step outputs carry this identifier. A digest is not an issuer.
    digest = hashlib.sha256(b"toolkit-boundary-v1\0")
    for source in (HERE.read_bytes(), SCANNER.read_bytes(), data):
        digest.update(hashlib.sha256(source).digest())
    return digest.hexdigest()


def prepare(path, context):
    target = event_context(context)
    tree = native_tree(target)
    raw = fetch("codeload.github.com", f"/{REPOSITORY}/zip/{target['head']}")
    verified_files(raw, target["head"], tree)
    header = json.dumps([target, tree], sort_keys=True).encode("ascii")
    data = header + b"\n" + raw
    with path.open("xb") as output:
        os.fchmod(output.fileno(), 0o400)
        require(output.write(data) == len(data))
        output.flush()
        os.fsync(output.fileno())
    require(read_stage(path) == data)
    return binding(data)


def read_verified(path, expected):
    data = read_stage(path)
    require(binding(data) == expected)
    header, _, raw = data.partition(b"\n")
    target, tree = decode(header)
    files = verified_files(raw, target["head"], tree)
    return data, target, tree, files


def scan_stage(path, expected, rules):
    """The offline worker gets only immutable data, trusted code and stdin."""
    require(0 < len(rules) <= scanner.MAX_RULE_BYTES)
    data, _, _, files = read_verified(path, expected)
    require(scanner.clean_snapshot(files, rules.decode("utf-8")) is True)
    require(read_stage(path) == data and binding(data) == expected)
    return "clean-" + expected


def finish(path, context, expected, verdict, outcome):
    require(outcome == "success" and verdict == "clean-" + expected)
    _, target, tree, _ = read_verified(path, expected)
    require(target == event_context(context))
    require(native_tree(target) == tree)


def main():
    try:
        mode, name, *args = sys.argv[1:]
        path = Path(name)
        if mode == "prepare":
            print(prepare(path, args))
        elif mode == "scan" and len(args) == 1:
            print(scan_stage(path, args[0], sys.stdin.buffer.read(scanner.MAX_RULE_BYTES + 1)))
        elif mode == "finish" and len(args) == 12:
            finish(path, args[3:], args[0], args[1], args[2])
            print("Private boundary passed")
        else:
            raise ValueError
    except Exception:
        # Never echo untrusted text, paths, parser diagnostics or rule details.
        print("Private boundary HOLD", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
