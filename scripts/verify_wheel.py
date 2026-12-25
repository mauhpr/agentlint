"""Run the pack and adapter contracts against a built wheel on Python 3.14."""

from __future__ import annotations

import argparse
import os
import subprocess
import tempfile
import tomllib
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
                "-m",
                "pytest",
                "-q",
                "-o",
                "pythonpath=",
                "tests/packs/test_contracts.py",
                "tests/test_reliable_evaluation.py",
                "tests/test_semantic_packs.py",
            ],
            cwd=ROOT,
            env=env,
            check=True,
        )


if __name__ == "__main__":
    main()
