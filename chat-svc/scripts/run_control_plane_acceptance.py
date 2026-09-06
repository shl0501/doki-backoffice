"""Run the nine-stage authoring acceptance against a disposable PostgreSQL container."""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

PASSWORD = "acceptance-only-password"
ROLES = ("rqc_migration", "rqc_runtime", "rqc_content", "rqc_admin")


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime-repo", required=True, type=Path)
    parser.add_argument("--api-svc-dir", type=Path, default=Path(__file__).parents[2] / "api-svc")
    parser.add_argument(
        "--product-api-dir",
        type=Path,
        default=Path.home() / "projects/api-svc/.worktrees/chat-authoring-audit",
    )
    parser.add_argument("--postgres-image", default="postgres:16-alpine")
    return parser.parse_args()


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _run(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> None:
    subprocess.run(command, cwd=cwd, env=env, check=True)


def _wait_for_postgres(container: str) -> None:
    deadline = time.monotonic() + 45
    consecutive_ready = 0
    while time.monotonic() < deadline:
        result = subprocess.run(
            ["docker", "exec", container, "pg_isready", "-U", "postgres"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if result.returncode == 0:
            consecutive_ready += 1
            if consecutive_ready == 4:
                return
        else:
            consecutive_ready = 0
        time.sleep(0.25)
    raise RuntimeError("disposable PostgreSQL did not become ready")


def _url(driver: str, role: str, port: int, database: str) -> str:
    return f"postgresql+{driver}://{role}:{PASSWORD}@127.0.0.1:{port}/{database}"


def main() -> int:
    args = _arguments()
    chat_svc_dir = Path(__file__).parents[1].resolve()
    runtime_repo = args.runtime_repo.resolve()
    api_svc_dir = args.api_svc_dir.resolve()
    product_api_dir = args.product_api_dir.resolve()
    for directory in (runtime_repo, api_svc_dir, product_api_dir):
        if not (directory / ".venv" / "bin" / "python").is_file():
            raise SystemExit(f"missing synchronized virtual environment: {directory}")

    port = _free_port()
    resource_id = uuid.uuid4().hex[:16]
    database = f"rqc_test_{resource_id}"
    container = f"rqc-authoring-acceptance-{resource_id}"
    try:
        _run(
            [
                "docker",
                "run",
                "--rm",
                "--detach",
                "--name",
                container,
                "--publish",
                f"127.0.0.1:{port}:5432",
                "--env",
                f"POSTGRES_PASSWORD={PASSWORD}",
                args.postgres_image,
            ],
            cwd=chat_svc_dir,
        )
        _wait_for_postgres(container)
        for role in ROLES:
            _run(
                [
                    "docker",
                    "exec",
                    container,
                    "psql",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-U",
                    "postgres",
                    "-c",
                    f"CREATE ROLE {role} LOGIN PASSWORD '{PASSWORD}' NOSUPERUSER NOCREATEDB "
                    "NOCREATEROLE NOINHERIT;",
                ],
                cwd=chat_svc_dir,
            )
        _run(
            [
                "docker",
                "exec",
                container,
                "psql",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "postgres",
                "-c",
                f"CREATE DATABASE {database} OWNER rqc_migration;",
            ],
            cwd=chat_svc_dir,
        )

        environment = os.environ.copy()
        environment.update(
            {
                "RQC_ENV": "test",
                "RQC_DATABASE_URL": _url("psycopg", "rqc_runtime", port, database),
                "RQC_MIGRATION_DATABASE_URL": _url(
                    "psycopg", "rqc_migration", port, database
                ),
                "RQC_CONTENT_DATABASE_URL": _url("psycopg", "rqc_content", port, database),
                "RQC_ADMIN_DATABASE_URL": _url("psycopg", "rqc_admin", port, database),
            }
        )
        _run(
            [str(runtime_repo / ".venv" / "bin" / "alembic"), "upgrade", "head"],
            cwd=runtime_repo,
            env=environment,
        )
        _run(
            [
                str(runtime_repo / ".venv" / "bin" / "python"),
                "-m",
                "scripts.db_ops.role_grants",
            ],
            cwd=runtime_repo,
            env=environment,
        )

        test_environment = os.environ.copy()
        test_environment.update(
            {
                "RQC_ACCEPTANCE_ADMIN_DATABASE_URL": _url(
                    "asyncpg", "rqc_admin", port, database
                ),
                "RQC_ACCEPTANCE_API_SVC_DIR": str(api_svc_dir),
                "RQC_ACCEPTANCE_CONTENT_DATABASE_URL": _url(
                    "asyncpg", "rqc_content", port, database
                ),
                "RQC_ACCEPTANCE_PRODUCT_API_DIR": str(product_api_dir),
                "RQC_ACCEPTANCE_RUNTIME_DATABASE_URL": _url(
                    "psycopg", "rqc_runtime", port, database
                ),
                "RQC_ACCEPTANCE_RUNTIME_REPO": str(runtime_repo),
                "RQC_ALLOW_DESTRUCTIVE_TEST_DB": "1",
                "RQC_TEST_DATABASE_URL": _url(
                    "asyncpg", "rqc_migration", port, database
                ),
            }
        )
        _run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-m",
                "pg",
                "tests/test_control_plane_acceptance_pg.py",
                "-q",
                "-s",
            ],
            cwd=chat_svc_dir,
            env=test_environment,
        )
        return 0
    finally:
        subprocess.run(
            ["docker", "rm", "--force", container],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


if __name__ == "__main__":
    raise SystemExit(main())
