from __future__ import annotations

import json
import os
import shlex
import shutil
import tempfile
import zipfile
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

from authored_pack import __version__
from authored_pack.pack import assemble_pack, verify_pack


ROOT = Path(__file__).resolve().parents[1]


class TestPublicReleaseContract(unittest.TestCase):
    def test_runtime_and_package_version_match(self) -> None:
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["version"], __version__)
        self.assertEqual(data["project"]["license"], "Apache-2.0")
        setuptools_requirement = next(
            requirement
            for requirement in data["build-system"]["requires"]
            if requirement.startswith("setuptools>=")
        )
        floor = tuple(int(part) for part in setuptools_requirement.removeprefix("setuptools>=").split("."))
        self.assertGreaterEqual(floor, (77, 0, 0))

    def test_cli_reports_runtime_and_package_version(self) -> None:
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        proc = subprocess.run(
            [sys.executable, "-m", "authored_pack", "--version"],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertEqual(proc.stdout.strip(), f"authored-pack {data['project']['version']}")

    def test_readme_keeps_durable_public_contract(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"Current release: [`v{__version__}`]", readme)
        self.assertIn("git clone https://github.com/aaronday-systems/authored-pack.git", readme)
        self.assertIn("bash scripts/demo_v1.sh", readme)
        self.assertIn("python3 -m authored_pack assemble --input ./my_case --out ./out --zip", readme)
        self.assertIn("deterministic pack that another person or process can verify later", readme)
        for artifact in ("`payload/`", "`manifest.json`", "`receipt.json`", "`pack_root_sha256.txt`"):
            self.assertIn(artifact, readme)
        self.assertIn("`payload_root_sha256` identifies the payload bytes", readme)
        self.assertIn("`pack_root_sha256` identifies the canonical manifest contract", readme)
        self.assertIn("It does not directly hash `receipt.json`, ZIP-container bytes", readme)
        self.assertIn("Verification checks the presented pack against its manifest", readme)
        self.assertIn("It does not establish authorship, timestamp truth, secrecy, or signed provenance", readme)
        self.assertIn("`assemble` does not apply these receiver-side limits", readme)
        self.assertIn("inspect --json --roots-only", readme)
        self.assertIn("It randomly selects files and moves them into the completed pack", readme)
        self.assertIn("public verbs are `assemble` and `consume-bin`", readme)
        self.assertIn("The name was wrong.", readme)
        self.assertIn("Not an entropy source. Not a proof system. Not an attestation engine.", readme)
        self.assertIn("open source under the [Apache License 2.0](LICENSE)", readme)

        for cruft in (
            "Keep this list narrow",
            "## Suggested Use Cases",
            "Concrete example:",
            "Expected result:",
            "Advanced note:",
            "`verification_errors`",
        ):
            self.assertNotIn(cruft, readme)

        for false_claim in (
            "`pack_root_sha256` identifies the whole packet",
            "fresh, unpredictable bits",
            "source-available under the Aaron Day license",
            "signed provenance and attestation",
        ):
            self.assertNotIn(false_claim, readme)

    def test_readme_receiver_commands_on_valid_and_damaged_zip(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        verify_section = readme.split("\n## Verify a received ZIP\n", 1)[1].split("\n## ", 1)[0]
        examples = verify_section.split("```bash\n", 1)[1].split("```", 1)[0]
        commands = [shlex.split(line) for line in examples.strip().splitlines()]
        verbs = ("verify", "inspect", "inspect")
        self.assertEqual([cmd[:4] for cmd in commands],
                         [["python3", "-m", "authored_pack", verb] for verb in verbs])
        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            pack = assemble_pack(
                input_dir=ROOT / "tests/fixtures/stable_root_v1/payload",
                out_dir=directory / "out", zip_pack=True,
            )
            received = directory / "authored_pack.zip"
            shutil.copyfile(pack.zip_path, received)
            for valid in (True, False):
                if not valid:
                    with zipfile.ZipFile(received, "a") as archive:
                        archive.writestr("payload/unexpected.txt", "extra")
                for index, cmd in enumerate(commands):
                    with self.subTest(valid=valid, command=cmd):
                        proc = subprocess.run(
                            [sys.executable, *cmd[1:]], cwd=directory,
                            env={**os.environ, "PYTHONPATH": str(ROOT)},
                            capture_output=True, text=True, timeout=10,
                        )
                        expected_status = 0 if valid else 1
                        self.assertEqual(proc.returncode, expected_status, proc.stderr or proc.stdout)
                        if index:
                            envelope = json.loads(proc.stdout)
                            self.assertEqual(envelope["ok"], valid)
                            if not valid:
                                self.assertEqual(envelope["error"]["type"], "VerificationError")
                                errors = envelope["error"]["details"]["errors"]
                                self.assertTrue(any("unexpected payload" in err for err in errors), errors)
                                continue
                            result = envelope["result"]
                            self.assertEqual(result["pack_root_sha256"], pack.pack_root_sha256)
                            self.assertEqual(result["verification_ok"], valid)
                            self.assertEqual(bool(result["verification_errors"]), not valid)
                            self.assertEqual("limits" in result, index == 1)

    def test_verification_accepts_conflicting_caller_supplied_authorship_claims(self) -> None:
        fixture = ROOT / "tests/fixtures/stable_root_v1/payload"
        with tempfile.TemporaryDirectory() as scratch:
            results = []
            for name in ("Alice", "Bob"):
                pack = assemble_pack(
                    input_dir=fixture, out_dir=Path(scratch),
                    notes=f"The sole author was {name}.", created_at_utc="2026-01-01T00:00:00Z",
                )
                result = verify_pack(pack.pack_dir)
                self.assertTrue(result.ok, result.errors)
                results.append(result)
            self.assertEqual(results[0].payload_root_sha256, results[1].payload_root_sha256)
            self.assertNotEqual(results[0].root_sha256, results[1].root_sha256)

    def test_demo_verifies_and_inspects_the_zip_returned_by_assemble(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            # Redirect just the producer. A consumer that guesses from --out
            # sees an empty directory, while the returned ZIP is valid.
            launcher = directory / "python-for-demo"
            launcher.write_text(
                "#!/bin/sh\n"
                'if [ "$3" = assemble ]; then\n'
                '  exec "$DEMO_PYTHON" "$@" --out "$DEMO_DEST"\n'
                "fi\n"
                'exec "$DEMO_PYTHON" "$@"\n',
                encoding="utf-8",
            )
            launcher.chmod(0o700)
            result = subprocess.run(
                ["bash", "scripts/demo_v1.sh"],
                cwd=ROOT,
                env={
                    **os.environ,
                    "PYTHON_BIN": str(launcher),
                    "DEMO_PYTHON": sys.executable,
                    "DEMO_DEST": str(directory / "returned location"),
                    "TMPDIR": scratch,
                },
                text=True,
                capture_output=True,
                timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            self.assertIn("pack_type: zip", result.stdout)
            self.assertIn("payload/note.txt", result.stdout)

    def test_security_policy_uses_current_product_identity(self) -> None:
        text = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
        self.assertIn("Authored Pack is a deterministic packaging and verification tool.", text)
        self.assertIn("The current supported public line is:\n- `v0.2.x`", text)
        self.assertIn("Older pre-`v0.2.4` states are historical development milestones", text)
        self.assertIn("## What Authored Pack Does And Does Not Promise", text)
        self.assertNotIn("EPS is a deterministic packaging and verification tool.", text)
        self.assertNotIn("## What EPS Does And Does Not Promise", text)

    def test_changelog_reflects_current_authored_pack_release(self) -> None:
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("All notable public-release changes to Authored Pack will be documented here.", text)
        self.assertLess(text.index(f"## [{__version__}]"), text.index("## [0.2.6] - 2026-10-18"))
        self.assertIn("## [0.2.4] - 2026-04-15", text)
        self.assertIn("packet mental model", text)
        self.assertLess(text.index("## [0.2.6] - 2026-10-18"), text.index("## [0.2.4] - 2026-04-15"))
        self.assertLess(text.index("## [0.2.4] - 2026-04-15"), text.index("## [0.2.3] - 2026-04-14"))
        self.assertNotIn("pending public release", text)
        self.assertNotIn("changes to EPS", text)

    def test_ci_workflow_calls_canonical_release_check(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("bash scripts/release_check.sh", workflow)
        self.assertIn("permissions:\n  contents: read", workflow)
        for version in ("3.11", "3.12", "3.13"):
            self.assertIn(f"'{version}'", workflow)

    def test_release_check_has_contributor_and_release_clean_modes(self) -> None:
        text = (ROOT / "scripts" / "release_check.sh").read_text(encoding="utf-8")
        self.assertIn("git diff --quiet --ignore-submodules --", text)
        self.assertIn("git diff --cached --quiet --ignore-submodules --", text)
        self.assertIn("--release-clean", text)
        self.assertIn("release mode requires a fully clean worktree", text)
        self.assertIn("checks changed tracked files", text)
        self.assertIn('-m build --sdist --wheel', text)
        self.assertIn('-m build --wheel', text)
        self.assertIn("authored-pack --help", text)
        self.assertIn("authored-pack assemble", text)
        self.assertIn("authored-pack inspect", text)
        self.assertIn("authored-pack verify", text)

    def test_sdist_manifest_is_runtime_only(self) -> None:
        manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        for excluded in ("tests", "scripts", "docs", ".github", "bin", "assets"):
            self.assertIn(f"prune {excluded}", manifest)
        self.assertIn("recursive-include authored_pack *.py", manifest)
        self.assertIn("global-exclude *.egg-info", manifest)

    def test_gitignore_ignores_local_state(self) -> None:
        text = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".claude/", text)
        self.assertIn(".control/", text)
        self.assertIn(".local_scratch/", text)
        self.assertIn("docs/goals/", text)
        self.assertIn("*.egg-info/", text)

    def test_readme_does_not_reference_internal_contract_paths(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("ssot/ui/", readme)
        self.assertNotIn("fresh, unpredictable bits", readme)

    def test_public_demo_and_release_assets_exist(self) -> None:
        for rel in (
            "docs/CANONICAL_DEMO.md",
            f"docs/RELEASE_NOTES_v{__version__}.md",
            "scripts/demo_v1.sh",
            "scripts/release_check.sh",
            "scripts/smoke_tui_pty.py",
            "scripts/smoke_install.sh",
            "setup.py",
        ):
            self.assertTrue((ROOT / rel).is_file(), msg=rel)
        self.assertFalse((ROOT / "docs" / "RELEASE_NOTES_v1.0.0.md").exists())

    def test_contributing_points_to_release_check(self) -> None:
        text = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertIn("bash scripts/release_check.sh", text)
        self.assertIn("bash scripts/release_check.sh --release-clean", text)
        self.assertIn("(.github/workflows/ci.yml)", text)

    def test_tui_pty_smoke_completes_all_operator_flows(self) -> None:
        proc = subprocess.run(
            [sys.executable, "scripts/smoke_tui_pty.py"],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        for case in (
            "calm-start-quit",
            "calm-start-path-cancel-quit",
            "calm-sources-dropzone-quit",
            "calm-assemble-review-open-close-quit",
            "calm-folder-review-assemble-verify-quit",
            "noisy-start-quit",
        ):
            self.assertIn(f"ok: {case}", proc.stdout)

    def test_public_demo_assets_lead_with_assemble(self) -> None:
        demo_script = (ROOT / "scripts" / "demo_v1.sh").read_text(encoding="utf-8")
        install_smoke = (ROOT / "scripts" / "smoke_install.sh").read_text(encoding="utf-8")
        demo_doc = (ROOT / "docs" / "CANONICAL_DEMO.md").read_text(encoding="utf-8")
        self.assertIn('python_bin="${PYTHON_BIN:-python3}"', demo_script)
        self.assertIn('"$python_bin" -m authored_pack assemble', demo_script)
        self.assertIn('"$python_bin" -m authored_pack inspect --pack "$zip_path" --json', demo_script)
        self.assertIn('INSPECT_JSON="$inspect_json"', demo_script)
        self.assertIn('"$python_bin" -m authored_pack verify --pack "$zip_path"', demo_script)
        self.assertIn("Next on your own folder:", demo_script)
        self.assertNotIn('"$python_bin" -m authored_pack stamp --input', demo_script)
        self.assertNotIn('"$python_bin" -m authored_pack verify --pack "$pack_dir"', demo_script)
        self.assertNotIn("inspect=%s", demo_script)
        self.assertIn("hello from Authored Pack", demo_script)
        self.assertNotIn("hello from EPS", demo_script)
        self.assertIn('repo_cli assemble --input "$input_dir" --out "$out_dir" --zip --json', install_smoke)
        self.assertIn('assert payload["command"] == "assemble"', install_smoke)
        self.assertIn('assert result["pack_type"] == "zip"', install_smoke)
        self.assertIn('repo_cli_smoke_consumer=', install_smoke)
        self.assertNotIn('pip install "$ROOT"', install_smoke)
        self.assertIn("bash scripts/demo_v1.sh", demo_doc)

    def test_release_notes_do_not_reintroduce_operator_input_positioning(self) -> None:
        text = (ROOT / "docs" / "RELEASE_NOTES_v0.2.6.md").read_text(encoding="utf-8")
        self.assertNotIn("operator-supplied inputs", text)

    def test_v026_release_notes_match_the_recorded_release(self) -> None:
        text = (ROOT / "docs" / "RELEASE_NOTES_v0.2.6.md").read_text(encoding="utf-8")
        self.assertIn("Date: 2026-10-18", text)
        self.assertIn("Status: released", text)
        self.assertIn("- `assemble`", text)
        self.assertIn("- `inspect`", text)
        self.assertIn("- `consume-bin`", text)
        self.assertIn("Apache License 2.0", text)
        self.assertIn("compatibility aliases remain available for `stamp` and `stamp-bin`", text)
        self.assertIn("Release verification used for `v0.2.6`", text)
        self.assertIn("clean tracked worktree", text)
        self.assertIn("bash scripts/release_check.sh", text)
        self.assertNotIn("Status: public release target", text)
        self.assertNotIn("Before tagging `v0.2.6`, confirm:", text)
        self.assertNotIn("- `stamp`\n- `verify`\n- `stamp-bin`", text)

    def test_private_legacy_and_rights_unclear_material_is_absent(self) -> None:
        for rel in (
            ".control",
            ".local_scratch",
            "assets/godel_words.txt",
            "docs/PUBLIC_COPY_ASSETS.md",
            "docs/RELEASE_NOTES_v0.2.0.md",
            "docs/goals",
            "IP_OWNERSHIP_NOTICE.md",
            "ssot/ui/TUI_CONTRACT_v0.0.4.md",
            "ssot/ui/TUI_STANDARD_v0.1.0.md",
        ):
            self.assertFalse((ROOT / rel).exists(), msg=rel)

    def test_tui_public_strings_do_not_reintroduce_entropy_positioning(self) -> None:
        text = (ROOT / "bin" / "authored_pack.py").read_text(encoding="utf-8")
        self.assertNotIn("auditable operator-provided entropy", text)
        self.assertNotIn("write entropy source audit into pack", text)
        self.assertNotIn("operator-supplied inputs", text)

    def test_tui_help_hides_legacy_insane_alias_but_parser_still_accepts_it(self) -> None:
        help_proc = subprocess.run(
            [sys.executable, "-B", "bin/authored_pack.py", "--help"],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(help_proc.returncode, 0, msg=help_proc.stderr)
        help_text = " ".join(help_proc.stdout.split())
        self.assertIn("Authored Pack", help_proc.stdout)
        self.assertIn("--noisy", help_proc.stdout)
        self.assertIn("without a text source, header words stay empty", help_text)
        self.assertNotIn("bundled words", help_proc.stdout)
        self.assertNotIn("--insane", help_proc.stdout)
        self.assertNotIn("operator-provided entropy", help_proc.stdout)

        insane_proc = subprocess.run(
            [sys.executable, "-B", "bin/authored_pack.py", "--insane"],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertNotIn("unrecognized arguments", insane_proc.stderr.lower())
        self.assertIn("no tty detected", insane_proc.stderr.lower())


if __name__ == "__main__":
    unittest.main()
