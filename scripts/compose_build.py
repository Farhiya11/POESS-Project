"""Build and start the complete Compose application, including the DCR service."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4


def new_application_version() -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ").lower()
    return f"build-{timestamp}-{uuid4().hex[:12]}"


def compose_command(profiles: list[str], detach: bool) -> list[str]:
    command = ["docker", "compose", "--profile", "dcr"]
    for profile in profiles:
        command.extend(["--profile", profile])
    command.extend(["up", "--build"])
    if detach:
        command.append("--detach")
    return command


def run_compose_build(profiles: list[str], detach: bool) -> int:
    application_version = new_application_version()
    environment = os.environ.copy()
    environment["POESS_APPLICATION_VERSION"] = application_version
    print(f"POESS application version: {application_version}", flush=True)
    result = subprocess.run(
        compose_command(profiles, detach),
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        check=False,
    )
    return result.returncode


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Build and start all POESS Compose services, including the DCR "
            "microservice, under one unique application version."
        )
    )
    parser.add_argument(
        "--profile",
        action="append",
        default=[],
        help="Enable an additional Compose profile (may be repeated).",
    )
    parser.add_argument(
        "-d",
        "--detach",
        action="store_true",
        help="Run containers in the background.",
    )
    options = parser.parse_args(arguments)
    return run_compose_build(options.profile, options.detach)


if __name__ == "__main__":
    sys.exit(main())
