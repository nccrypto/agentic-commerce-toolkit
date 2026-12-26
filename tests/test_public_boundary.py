import importlib.util
import io
import json
import zipfile
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).parents[1] / "scripts" / "check_public_boundary.py"
SPEC = importlib.util.spec_from_file_location("boundary", MODULE_PATH)
boundary = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(boundary)


class PublicBoundaryTests(unittest.TestCase):
    def init_repository(self, root):
        subprocess.run(["git", "init", "-q", str(root)], check=True)

    def test_tracked_files_in_skipped_directories_are_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.init_repository(root)
            directories = sorted(boundary.SKIP_DIRS - {".git"})
            (root / ".gitignore").write_text("\n".join(directories) + "\n")
            for directory in directories:
                target = root / directory / "auth.json"
                target.parent.mkdir()
                target.write_text("internal-example\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(root), "add", "-f", "--", str(target)], check=True)
            with patch.dict("os.environ", {"PUBLIC_BOUNDARY_PRIVATE_TERMS": "internal-example"}):
                findings = boundary.scan(root)
            for directory in directories:
                self.assertIn(f"{directory}/auth.json: forbidden filename", findings)
                self.assertIn(f"{directory}/auth.json:1: configured private identifier", findings)
                if directory.startswith("."):
                    self.assertIn(f"{directory}/auth.json: forbidden hidden or private directory", findings)

    def test_all_files_mode_does_not_invoke_git(self):
        # Git metadata must not be needed in strict candidate mode.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            target = root / "node_modules" / "auth.json"
            target.parent.mkdir()
            target.write_text("{}\n")
            with patch.object(boundary.subprocess, "run", side_effect=AssertionError("unexpected Git")):
                self.assertIn("node_modules/auth.json: forbidden filename", boundary.scan(root, all_files=True))

    def test_git_enumeration_failure_does_not_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            with patch.object(boundary.subprocess, "run", side_effect=FileNotFoundError):
                with self.assertRaisesRegex(RuntimeError, "cannot enumerate tracked files"):
                    boundary.scan(root)

    def test_untracked_local_venv_is_skipped_in_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.init_repository(root)
            target = root / ".venv" / "auth.json"
            target.parent.mkdir()
            target.write_text("{}\n")
            self.assertEqual(boundary.scan(root), [])

    def test_export_without_git_scans_skipped_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for directory in boundary.SKIP_DIRS - {".git"}:
                target = root / directory / "auth.json"
                target.parent.mkdir()
                target.write_text("{}\n")
                self.assertIn(f"{directory}/auth.json: forbidden filename", boundary.scan(root))

    def test_scan_root_under_skipped_ancestor_is_not_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "node_modules" / "export"
            root.mkdir(parents=True)
            (root / "auth.json").write_text("{}\n")
            self.assertIn("auth.json: forbidden filename", boundary.scan(root))

    def test_all_files_cli_scans_untracked_candidate_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.init_repository(root)
            target = root / "node_modules" / "auth.json"
            target.parent.mkdir()
            target.write_text("{}\n")
            result = subprocess.run(
                [sys.executable, "-B", str(MODULE_PATH), "--all-files", str(root)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("node_modules/auth.json: forbidden filename", result.stdout)

    def test_clean_tree_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("public example\n", encoding="utf-8")
            self.assertEqual(boundary.scan(root), [])

    def test_public_documentation_is_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text(
                "Authorization: Bearer " + "x" * 24 + "\n",
                encoding="utf-8",
            )
            self.assertTrue(
                any("probable bearer token" in item for item in boundary.scan(root))
            )

    def test_env_file_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text("TOKEN=placeholder\n", encoding="utf-8")
            self.assertTrue(any("forbidden filename" in item for item in boundary.scan(root)))

    def test_private_path_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "notes.txt").write_text(
                "/Users/example/Documents/private-repo/file.md\n", encoding="utf-8"
            )
            self.assertTrue(any("private local path" in item for item in boundary.scan(root)))

    def test_hidden_runtime_directory_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hidden_state = root / ".local-agent" / "config.json"
            hidden_state.parent.mkdir()
            hidden_state.write_text("{}\n", encoding="utf-8")
            self.assertTrue(
                any("hidden or private directory" in item for item in boundary.scan(root))
            )

    def test_named_non_public_system_reference_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text(
                "This was copied from the private Example monorepo.\n",
                encoding="utf-8",
            )
            self.assertTrue(
                any(
                    "named non-public system reference" in item
                    for item in boundary.scan(root)
                )
            )

    def test_lowercase_repository_slug_reference_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text(
                "This was copied from the private example-tool repo.\n",
                encoding="utf-8",
            )
            self.assertTrue(
                any(
                    "named non-public system reference" in item
                    for item in boundary.scan(root)
                )
            )

    def test_lowercase_single_word_private_reference_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text(
                "This was copied from the private atlas repository.\n",
                encoding="utf-8",
            )
            self.assertTrue(
                any(
                    "named non-public system reference" in item
                    for item in boundary.scan(root)
                )
            )

    def test_configured_private_identifier_is_blocked_without_echoing_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            private_identifier = "internal-example"
            (root / "README.md").write_text(
                f"Uses {private_identifier} for local state.\n",
                encoding="utf-8",
            )
            with patch.dict(
                "os.environ",
                {"PUBLIC_BOUNDARY_PRIVATE_TERMS": private_identifier},
                clear=False,
            ):
                findings = boundary.scan(root)
            self.assertTrue(
                any("configured private identifier" in item for item in findings)
            )
            self.assertNotIn(private_identifier, "\n".join(findings))

    def test_configured_private_identifier_scans_builtin_allowlist_files(self):
        private_identifier = "internal-example"
        for relative_path in (
            Path("scripts/check_public_boundary.py"),
            Path("tests/test_public_boundary.py"),
        ):
            with self.subTest(path=relative_path), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                target = root / relative_path
                target.parent.mkdir(parents=True)
                target.write_text(private_identifier + "\n", encoding="utf-8")
                with patch.dict(
                    "os.environ",
                    {"PUBLIC_BOUNDARY_PRIVATE_TERMS": private_identifier},
                    clear=False,
                ):
                    findings = boundary.scan(root)
                self.assertTrue(
                    any("configured private identifier" in item for item in findings)
                )

    def test_standard_user_agent_terms_are_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "client.py").write_text(
                'USER_AGENT = "example/1.0"\nheader = "User-Agent"\n',
                encoding="utf-8",
            )
            self.assertEqual(boundary.scan(root), [])

    def test_common_editor_directories_are_skipped(self):
        for directory in (".idea", ".vscode"):
            with self.subTest(directory=directory), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                editor_file = root / directory / "settings.json"
                self.init_repository(root)
                editor_file.parent.mkdir()
                editor_file.write_text("{}\n", encoding="utf-8")
                self.assertEqual(boundary.scan(root), [])

    def test_example_env_is_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env.example").write_text("TOKEN=replace-me\n", encoding="utf-8")
            self.assertEqual(boundary.scan(root), [])


class ConfiguredRuleTests(unittest.TestCase):
    def test_configured_list_requires_every_entry(self):
        for value in ("", "   ", ",", " , , ", ",one", "one,,two", "two,",
                      "one,\nother", "one\x00two", "\u200b", "x" * 513):
            with self.subTest(size=len(value)), self.assertRaises(RuntimeError):
                boundary.private_patterns(value)

    def test_absent_rules_are_optional_only_for_public_mode(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(boundary.configured_private_patterns(), ())
            with self.assertRaises(RuntimeError):
                boundary.private_patterns(None)

    def test_configured_scanner_rejects_separators(self):
        with patch.dict("os.environ", {"PUBLIC_BOUNDARY_PRIVATE_TERMS": " , , "}):
            with self.assertRaises(RuntimeError):
                boundary.configured_private_patterns()

    def test_configured_cli_discloses_neither_term_nor_location(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "inert-marker.md"
            path.write_text("INERT-MARKER\n")
            for rules in (" , , ", "inert-marker", "inert-marker,,extra"):
                with self.subTest(config=bool(rules)):
                    result = subprocess.run(
                        [sys.executable, "-IBS", str(MODULE_PATH), "--all-files", tmp],
                        env={"PUBLIC_BOUNDARY_PRIVATE_TERMS": rules}, capture_output=True,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, b"")
                    self.assertEqual(result.stderr, b"Private boundary HOLD\n")

    def test_configured_rules_remain_case_insensitive_literals(self):
        with patch.dict("os.environ", {"PUBLIC_BOUNDARY_PRIVATE_TERMS": "a.b , TWO"}):
            first, second = boundary.configured_private_patterns()
            self.assertTrue(first.search("A.B"))
            self.assertFalse(first.search("axb"))
            self.assertTrue(second.search("two"))


class TrustedBoundaryTests(unittest.TestCase):
    """Only the two public HTTP endpoints are replaced with inert responses."""

    def setUp(self):
        helper = MODULE_PATH.with_name("verify_private_boundary.py")
        spec = importlib.util.spec_from_file_location("private_guard", helper)
        self.guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.guard)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage = Path(tmp.name) / "snapshot"
        self.event_path = Path(tmp.name) / "event.json"
        self.base, self.head = "1" * 40, "2" * 40
        self.tree = "602e0c8579aad4235ac59a1da42d1244a6e6dae1"
        self.repo = {"full_name": "nccrypto/agentic-commerce-toolkit", "id": 1297680469}
        self.pr = {
            "number": 7, "state": "open", "merged": False, "draft": False,
            "base": {"repo": self.repo.copy(), "ref": "main", "sha": self.base},
            "head": {"repo": self.repo.copy(), "sha": self.head},
        }
        self.event = {
            "repository": self.repo, "action": "synchronize", "number": 7,
            "pull_request": self.pr,
        }
        self.event_path.write_text(json.dumps(self.event))
        self.context = [
            str(self.event_path), "pull_request_target", self.repo["full_name"],
            str(self.repo["id"]), self.base, self.base, self.base, "123", "1",
        ]
        self.ref = {"ref": "refs/heads/main", "object": {"type": "commit", "sha": self.base}}
        self.commit = {"sha": self.head, "tree": {"sha": self.tree}}
        self.data = self.archive()
        self.io = patch.object(self.guard, "fetch", side_effect=self.fetch)
        self.io.start()
        self.addCleanup(self.io.stop)

    def archive(self, name="README.md", content=b"Inert sample line.\n", mode=0o100644):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            item = zipfile.ZipInfo("agentic-commerce-toolkit-" + self.head + "/" + name)
            item.create_system = 3
            item.external_attr = mode << 16
            archive.writestr(item, content)
        return buffer.getvalue()

    def fetch(self, host, path):
        repo = self.repo["full_name"]
        if host == "codeload.github.com":
            self.assertEqual(path, f"/{repo}/zip/{self.head}")
            return self.data
        self.assertEqual(host, "api.github.com")
        docs = {
            f"/repos/{repo}/pulls/7": self.pr,
            f"/repos/{repo}/git/ref/heads/main": self.ref,
            f"/repos/{repo}/git/commits/{self.head}": self.commit,
        }
        return json.dumps(docs[path]).encode()

    def prepare(self):
        return self.guard.prepare(self.stage, self.context)

    def scan(self, binding, rules=b"absent-literal"):
        return self.guard.scan_stage(self.stage, binding, rules)

    def worker(self, binding, rules):
        return subprocess.run(
            [sys.executable, "-IBS", str(MODULE_PATH.with_name("verify_private_boundary.py")),
             "scan", str(self.stage), binding],
            input=rules, capture_output=True, env={}, timeout=10,
        )

    def test_end_to_end_exact_candidate(self):
        binding = self.prepare()
        self.assertRegex(binding, r"^[a-f0-9]{64}$")
        self.assertEqual(self.stage.stat().st_mode & 0o222, 0)
        original = self.stage.read_bytes()
        clean = self.worker(binding, b"absent-literal")
        self.assertEqual(clean.returncode, 0)
        self.assertEqual(clean.stderr, b"")
        self.assertEqual(clean.stdout, f"clean-{binding}\n".encode())
        self.guard.finish(self.stage, self.context, binding, clean.stdout.decode().strip(), "success")
        self.assertEqual(self.stage.read_bytes(), original)

    def test_missing_invalid_or_flagged_rules_have_one_opaque_failure(self):
        binding = self.prepare()
        for i, rules in enumerate((b"", b" ", b",,", b"a,,b", b"bad\nline",
                                   b"\xff", b"sample", b"ReAdMe.MD", b"x" * 65537)):
            with self.subTest(index=i):
                result = self.worker(binding, rules)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (1, b"", b"Private boundary HOLD\n"))

    def test_requires_trusted_source_and_run_context(self):
        for index, value in ((1, "pull_request"), (2, "foreign/name"), (3, "0"),
                             (4, self.head), (5, self.head), (6, self.head),
                             (7, "0"), (8, "")):
            with self.subTest(index=index):
                bad = self.context.copy()
                bad[index] = value
                with self.assertRaises(ValueError):
                    self.guard.prepare(self.stage, bad)

    def test_untrusted_event_or_foreign_source(self):
        for key, bad in (("number", 8), ("number", True), ("action", "closed"),
                         ("repository", {"full_name": "outside/name", "id": 1297680469})):
            self.event_path.write_text(json.dumps({**self.event, key: bad}))
            with self.assertRaises(ValueError):
                self.prepare()
        for side in ("base", "head"):
            value = json.loads(json.dumps(self.event))
            value["pull_request"][side]["repo"]["id"] += 1
            self.event_path.write_text(json.dumps(value))
            with self.assertRaises(ValueError):
                self.prepare()

    def test_reject_wrong_tree_incomplete_or_nonregular_snapshots(self):
        data = self.data
        for bad in (self.archive(content=b"Different.\n"), data[:-12],
                    self.archive("../README.md"), self.archive(".git/config"),
                    self.archive(mode=0o120777), self.archive(mode=0o160000)):
            self.data = bad
            with self.assertRaises((ValueError, zipfile.BadZipFile)):
                self.prepare()
            self.assertFalse(self.stage.exists())

    def test_stale_native_metadata_holds_before_and_after_scan(self):
        tests = (
            (self.pr, "number", 8), (self.pr, "state", "closed"),
            (self.pr, "draft", True), (self.pr, "merged", True),
            (self.pr["head"], "sha", "3" * 40), (self.pr["base"], "ref", "other"),
            (self.pr["base"], "sha", "4" * 40), (self.ref["object"], "sha", "5" * 40),
            (self.pr["head"]["repo"], "full_name", "different/name"),
            (self.pr["head"]["repo"], "id", 1), (self.commit["tree"], "sha", "6" * 40),
            (self.commit, "sha", "7" * 40),
        )
        for obj, key, value in tests:
            with self.subTest(key=key), patch.dict(obj, {key: value}):
                with self.assertRaises(ValueError):
                    self.prepare()
        binding = self.prepare()
        verdict = self.scan(binding)
        for obj, key, value in tests:
            with self.subTest(key=key), patch.dict(obj, {key: value}):
                with self.assertRaises(ValueError):
                    self.guard.finish(self.stage, self.context, binding, verdict, "success")

    def test_missing_or_unbound_verdict_and_attempt_rejected(self):
        binding = self.prepare()
        verdict = self.scan(binding)
        for wrong in ("", "passed", "clean-" + "a" * 64, verdict + "\n"):
            with self.assertRaises(ValueError):
                self.guard.finish(self.stage, self.context, binding, wrong, "success")
        for index in (7, 8):
            changed = self.context.copy()
            changed[index] = "99"
            with self.assertRaises(ValueError):
                self.guard.finish(self.stage, changed, binding, verdict, "success")
        with self.assertRaises(ValueError):
            self.scan("a" * 64)

    def test_partial_read_changed_data_and_missing_result_hold(self):
        binding = self.prepare()
        raw = self.stage.read_bytes()
        for reads in ([raw[:-1]], [raw, raw[:-1]], [raw, raw + b"x"]):
            with patch.object(self.guard, "read_stage", side_effect=reads):
                with self.assertRaises(ValueError):
                    self.scan(binding)
        with patch.object(self.guard.scanner, "clean_snapshot", return_value=None):
            with self.assertRaises(ValueError):
                self.scan(binding)
        with patch.object(self.guard.scanner, "clean_snapshot", return_value=1):
            with self.assertRaises(ValueError):
                self.scan(binding)

    def test_stage_cannot_be_writable_replaced_or_reused(self):
        binding = self.prepare()
        with self.assertRaises(FileExistsError):
            self.prepare()
        self.stage.chmod(0o600)
        with self.assertRaises(ValueError):
            self.scan(binding)
        self.stage.write_bytes(b"truncated")
        self.stage.chmod(0o400)
        self.assertEqual(self.worker(binding, b"safe").returncode, 1)
        self.stage.unlink()
        self.stage.symlink_to(self.event_path)
        self.assertEqual(self.worker(binding, b"safe").returncode, 1)

    def test_private_mode_cannot_skip_unknown_bytes_or_allowlisted_files(self):
        for name, raw in (("ok.txt", b"\xff"), ("ok.txt", b"x\x00y"),
                          ("README.bin", b"other"), ("logs/file.md", b"other"),
                          ("node_modules/auth.json", b"{}"), ("README.md", b"sample"),
                          ("scripts/check_public_boundary.py", b"Sample")):
            with self.subTest(name=name):
                self.assertFalse(self.guard.scanner.clean_snapshot({name: raw}, "sample"))
        self.assertTrue(self.guard.scanner.clean_snapshot(
            {"scripts/inert.py": b"raise AssertionError()\n", "MANIFEST.in": b"include README.md\n"},
            "absent",
        ))

    def test_rejects_special_permission_bits_even_with_matching_blob(self):
        for mode in (0o104644, 0o102644, 0o100600):
            with self.subTest(mode=mode):
                with self.assertRaises(ValueError):
                    self.guard.verified_files(self.archive(mode=mode), self.head, self.tree)

    def test_strict_metadata_and_partial_download_hold(self):
        for raw in (b'{"head":1,"head":1}', b'{"id":NaN}', b'{"id":Infinity}'):
            with self.assertRaises(ValueError):
                self.guard.decode(raw)
        self.io.stop()
        with patch.object(self.guard.http.client, "HTTPSConnection") as connection:
            response = connection.return_value.getresponse.return_value
            for status, length, value in ((302, "2", b"{}"), (200, "10", b"{}"), (200, "0", b"")):
                response.status = status
                response.getheader.return_value = length
                response.read.return_value = value
                with self.assertRaises(ValueError):
                    self.guard.fetch("api.github.com", "/fixture")

    def test_missing_or_changed_execution_outcome_holds(self):
        binding = self.prepare()
        verdict = self.scan(binding)
        for outcome in ("", "skipped", "failure", "cancelled"):
            with self.subTest(outcome=outcome), self.assertRaises(ValueError):
                self.guard.finish(self.stage, self.context, binding, verdict, outcome)

    def test_unknown_artifact_must_not_report_success(self):
        binding = self.prepare()
        self.stage.chmod(0o600)
        self.stage.write_bytes(self.stage.read_bytes() + b"changed")
        self.stage.chmod(0o400)
        with self.assertRaises(ValueError):
            self.scan(binding)
        with self.assertRaises(ValueError):
            self.guard.finish(self.stage, self.context, binding, "clean-" + binding, "success")


if __name__ == "__main__":
    unittest.main()
