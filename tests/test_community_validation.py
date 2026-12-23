import copy
import io
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location(
    "run_community_validation", ROOT / "scripts" / "run_community_validation.py"
)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Unable to load the community validation harness")
HARNESS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HARNESS)
build_validation_result = HARNESS.build_validation_result
main = HARNESS.main


class CommunityValidationTests(unittest.TestCase):
    def test_harness_exercises_pass_finding_failure_and_local_boundary(self):
        result = build_validation_result(
            "example:community-validation:001",
            "4caed42",
            "2026-07-15T13:00:00Z",
        )

        self.assertEqual(result["status"], "passed")
        self.assertEqual(
            [check["checkId"] for check in result["checks"]],
            [
                "passing-fixture",
                "finding-fixture",
                "failure-fixture",
                "local-execution-boundary",
            ],
        )
        self.assertTrue(all(check["status"] == "pass" for check in result["checks"]))
        self.assertEqual(
            result["sharing"],
            {
                "reviewedForSensitiveData": False,
                "publicSubmissionApproved": False,
            },
        )
        self.assertNotIn(str(ROOT), json.dumps(result))

    def test_main_prints_only_json_and_returns_zero(self):
        stdout = io.StringIO()

        exit_code = main(
            [
                "--validation-id",
                "example:community-validation:002",
                "--revision",
                "4caed42",
                "--pretty",
            ],
            stdout=stdout,
            clock=lambda: "2026-07-15T13:05:00Z",
        )

        payload = json.loads(stdout.getvalue())
        self.assertEqual(exit_code, 0)
        self.assertEqual(payload["recordedAt"], "2026-07-15T13:05:00Z")
        self.assertTrue(stdout.getvalue().startswith("{\n"))

    def test_harness_rejects_incomplete_or_malformed_provider_receipts(self):
        request = json.loads(HARNESS.REQUEST_EXAMPLE.read_text(encoding="utf-8"))
        recorded_at = "2026-07-15T13:10:00Z"
        provider = HARNESS.run_local_evidence_job
        kwargs = {"clock": lambda: recorded_at, "monotonic": lambda: 100.0}
        passing = provider(request, **kwargs)
        mismatched = copy.deepcopy(request)
        mismatched["jobResult"]["provenance"]["manifestId"] = "example:community-mismatch"
        finding = provider(mismatched, **kwargs)

        def transient_failure(_candidate):
            raise HARNESS.TransientProviderError("synthetic detail must not be returned")

        failed = provider(request, verifier=transient_failure, max_attempts=2, **kwargs)

        def checks(receipt):
            return receipt["result"]["data"]["checks"]

        cases = {
            "missing-checks": lambda r: r["result"]["data"].pop("checks"),
            "empty-checks": lambda r: checks(r).clear(),
            "incomplete-checks": lambda r: checks(r).pop(),
            "duplicate-checks": lambda r: checks(r).__setitem__(3, copy.deepcopy(checks(r)[0])),
            "wrong-check-id": lambda r: checks(r)[3].update(checkId="unexpected"),
            "wrong-check-status": lambda r: checks(r)[3].update(status="fail"),
            "malformed-check": lambda r: checks(r).__setitem__(3, None),
            "schema-version": lambda r: r.update(schemaVersion="2.0"),
            "wrong-manifest": lambda r: r["provenance"].update(manifestId="example:unrelated"),
            "missing-source-id": lambda r: r["provenance"]["sourceIds"].pop(),
        }
        for receipt_name, index in (("passing", 0), ("finding", 1)):
            for name, mutate in cases.items():
                with self.subTest(receipt=receipt_name, mutation=name):
                    receipts = copy.deepcopy([passing, finding, failed])
                    mutate(receipts[index])
                    with patch.object(HARNESS, "run_local_evidence_job", side_effect=receipts):
                        stdout = io.StringIO()
                        exit_code = main(
                            ["--validation-id", "example:community-validation:005", "--revision", "4caed42"],
                            stdout=stdout,
                            clock=lambda: recorded_at,
                        )
                    result = json.loads(stdout.getvalue())
                    self.assertEqual(exit_code, 1)
                    self.assertEqual(result["status"], "failed")
                    self.assertTrue(result["errors"])
                    self.assertNotIn("example:unrelated", stdout.getvalue())

    def test_fixture_read_failure_is_sanitized(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing-request.json"
            result = build_validation_result(
                "example:community-validation:003",
                "4caed42",
                "2026-07-15T13:10:00Z",
                request_path=missing,
            )

        rendered = json.dumps(result)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["errors"][0]["code"], "HARNESS_ERROR")
        self.assertNotIn(str(missing), rendered)
        self.assertNotIn(directory, rendered)

    def test_public_identifiers_are_bounded(self):
        with self.assertRaises(ValueError):
            build_validation_result(
                "Contains Spaces",
                "4caed42",
                "2026-07-15T13:10:00Z",
            )
        with self.assertRaises(ValueError):
            build_validation_result(
                "example:community-validation:004",
                "revision with spaces",
                "2026-07-15T13:10:00Z",
            )


if __name__ == "__main__":
    unittest.main()
