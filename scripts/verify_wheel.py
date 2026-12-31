"""Run the pack and adapter contracts against a built wheel on Python 3.14."""

from __future__ import annotations

import argparse
import os
import subprocess
import tempfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    """Use locked test dependencies and keep the source checkout off the import path."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    wheel = parser.parse_args().wheel.resolve()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    if not wheel.is_file() or wheel.name != f"agentlint-{version}-py3-none-any.whl":
        parser.error(f"Expected the AgentLint {version} wheel")

    with zipfile.ZipFile(wheel) as package:
        for name in package.namelist():
            if name.startswith("integrations/") or name in {
                "agentlint/agentchute/client.py",
                "agentlint/agentchute/sync.py",
            }:
                raise SystemExit(f"Unexpected connected integration in wheel: {name}")
        metadata = BytesParser().parsebytes(package.read(f"agentlint-{version}.dist-info/METADATA"))
        for requirement in metadata.get_all("Requires-Dist", []):
            if requirement.startswith(("requests", "httpx")) and "extra ==" not in requirement:
                raise SystemExit("Unexpected mandatory HTTP client in wheel")

    with tempfile.TemporaryDirectory(prefix="agentlint-wheel-") as directory:
        environment = Path(directory) / "venv"
        env = dict(os.environ, UV_PROJECT_ENVIRONMENT=str(environment))
        env.pop("PYTHONPATH", None)
        env.pop("VIRTUAL_ENV", None)
        subprocess.run(
            [
                "uv",
                "sync",
                "--python",
                "3.14",
                "--extra",
                "dev",
                "--frozen",
                "--no-install-project",
            ],
            cwd=ROOT,
            env=env,
            check=True,
        )
        scripts = environment / ("Scripts" if os.name == "nt" else "bin")
        python = str(scripts / "python")
        subprocess.run(
            ["uv", "pip", "install", "--python", python, "--no-deps", str(wheel)],
            cwd=ROOT,
            env=env,
            check=True,
        )
        env["PATH"] = os.pathsep.join([str(scripts), env["PATH"]])
        actual = subprocess.check_output(["agentlint", "--version"], cwd=ROOT, env=env, text=True)
        if actual.strip() != f"agentlint {version}":
            raise SystemExit("Installed engine does not match release metadata")
        print(f"Testing {actual.strip()} on Python 3.14", flush=True)
        subprocess.run(
            [
                python,
                "scripts/benchmark_hooks.py",
                "--engine",
                scripts / "agentlint",
                "--samples",
                "1",
            ],
            cwd=ROOT,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                python,
                "-m",
                "pytest",
                "-q",
                "-o",
                "pythonpath=",
                "tests/packs/test_contracts.py",
                "tests/packs/test_async_protocols.py",
                "tests/packs/test_empty_rendering.py",
                "tests/packs/test_form_label_association.py",
                "tests/packs/test_heading_visibility.py",
                "tests/test_policy_integrity.py",
                "tests/test_local_retirement.py",
                "tests/test_local_snapshots.py",
                "tests/test_agentchute_client.py",
                "tests/test_agentchute_feeds.py",
                "tests/test_agentchute_policy_queue_sync.py",
                "tests/test_session_review.py",
                "tests/test_session_storage.py",
                "tests/test_grouped_evidence.py",
                "tests/test_filename_context.py",
                "tests/test_url_credentials.py",
                "tests/test_stdin_segments.py",
                "tests/test_observed_results.py",
                "tests/test_runner_outcomes.py",
                "tests/test_native_evidence.py",
                "tests/test_wrapped_checks.py",
                "tests/test_reliable_evaluation.py",
                "tests/test_external_inputs.py",
                "tests/test_patch_transitions.py",
                "tests/test_creation_windows.py",
                "tests/test_python_guidance.py",
                "tests/test_semantic_packs.py",
                "tests/test_project_evidence.py",
                "tests/test_proof.py",
                "tests/test_receipt_sources.py",
                "tests/test_history.py",
                "tests/test_impact.py",
                "tests/test_trial.py",
                "tests/test_saved_status.py",
                "tests/test_review_context.py",
                "tests/test_review_scope.py",
                "tests/test_review_origins.py",
                "tests/test_module_rules.py",
                "tests/test_suffix_coverage.py",
                "tests/test_stack_sizes.py",
                "tests/test_guarded_calls.py",
                "tests/test_guard_candidates.py",
                "tests/test_empty_guards.py",
                "tests/test_native_handlers.py",
                "tests/test_js_handlers.py",
                "tests/test_script_relocations.py",
                "tests/test_activity.py",
                "tests/test_activity_adapters.py",
                "tests/test_awk_writes.py",
                "tests/test_dynamic_values.py",
                "tests/test_grouped_writes.py",
                "tests/test_shell_descriptors.py",
                "tests/test_shell_writes.py",
                "tests/packs/test_archive_reads.py",
                "tests/test_python_receivers.py",
                "tests/test_analysis_facts.py",
                "tests/test_adapter_parity.py",
                "tests/test_embedded_calls.py",
                "tests/test_scope_regressions.py",
                "tests/test_decision_contract.py",
                "tests/test_decision_boundaries.py",
                "tests/test_performance.py",
                "tests/rendering",
                "tests/test_offline.py",
                "tests/test_offline_hooks.py",
                "tests/test_extension_runtime.py",
                "tests/test_local_git.py",
                "tests/test_patch_sizes.py",
                "tests/test_mcp_server.py",
                "tests/test_mcp_adapter.py",
                "tests/test_openai_adapter.py",
                "tests/test_detector.py",
                "tests/test_shell_inputs.py",
                "tests/test_diagnostic_samples.py",
            ],
            cwd=ROOT,
            env=env,
            check=True,
        )


if __name__ == "__main__":
    main()
