import re
from types import SimpleNamespace

from scripts import compose_build


def test_application_versions_are_unique_docker_tags() -> None:
    versions = {
        compose_build.new_application_version(),
        compose_build.new_application_version(),
    }

    assert len(versions) == 2
    assert all(
        re.fullmatch(r"build-[0-9]{8}t[0-9]{6}z-[0-9a-f]{12}", version)
        for version in versions
    )


def test_compose_build_tags_all_active_services_with_one_version(
    monkeypatch,
) -> None:
    captured = {}
    monkeypatch.setattr(
        compose_build,
        "new_application_version",
        lambda: "build-test-version",
    )

    def capture_run(command, *, cwd, env, check):
        captured.update(command=command, cwd=cwd, env=env, check=check)
        return SimpleNamespace(returncode=17)

    monkeypatch.setattr(compose_build.subprocess, "run", capture_run)

    exit_code = compose_build.main(["--profile", "dcr", "--detach"])

    assert exit_code == 17
    assert captured["command"] == [
        "docker",
        "compose",
        "--profile",
        "dcr",
        "up",
        "--build",
        "--detach",
    ]
    assert captured["env"]["POESS_APPLICATION_VERSION"] == "build-test-version"
    assert captured["cwd"] == (
        compose_build.Path(compose_build.__file__).resolve().parents[1]
    )
    assert captured["check"] is False
