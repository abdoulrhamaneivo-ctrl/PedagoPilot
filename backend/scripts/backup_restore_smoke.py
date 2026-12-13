"""Exercise a PostgreSQL dump/restore using a synthetic, isolated CI database."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

SOURCE_DATABASE = "pedago_ep11_backup_ci"


def _database_connection(database: str) -> psycopg.Connection[object]:
    return psycopg.connect(
        dbname=database,
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        host=os.environ["POSTGRES_HOST"],
        port=os.environ["POSTGRES_PORT"],
    )


def _run(command: list[str], *, environment: dict[str, str]) -> None:
    result = subprocess.run(command, env=environment, capture_output=True, check=False)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        message = detail[-1][-500:] if detail else "no diagnostic output"
        raise RuntimeError(
            f"{Path(command[0]).name} failed during the isolated restore drill: {message}"
        )


def _postgres_tool_major(binary: str) -> int:
    result = subprocess.run([binary, "--version"], capture_output=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"Could not read the version of {binary}.")
    version = result.stdout.decode("utf-8", errors="replace")
    match = re.search(r"PostgreSQL\)\s+(\d+)", version)
    if match is None:
        raise RuntimeError(
            f"Could not parse the PostgreSQL version from {binary}: {version.strip()}"
        )
    return int(match.group(1))


def _private_file_archive_drill(root: Path) -> None:
    source = root / "private-source"
    source_file = source / "reports" / "synthetic-marker.txt"
    source_file.parent.mkdir(parents=True, mode=0o700)
    marker = b"EP11 synthetic private-file restore check\n"
    source_file.write_bytes(marker)
    source_file.chmod(0o600)

    archive = root / "private-storage.tar.gz"
    with tarfile.open(archive, "w:gz") as stream:
        stream.add(source, arcname="private")
    archive.chmod(0o600)

    restored = root / "private-restored"
    restored.mkdir(mode=0o700)
    with tarfile.open(archive, "r:gz") as stream:
        stream.extractall(restored, filter="data")

    restored_file = restored / "private" / "reports" / "synthetic-marker.txt"
    if hashlib.sha256(restored_file.read_bytes()).digest() != hashlib.sha256(marker).digest():
        raise RuntimeError("Private-file archive verification failed.")


def main() -> None:
    if os.environ.get("EP11_BACKUP_DRILL") != "1":
        raise SystemExit("Set EP11_BACKUP_DRILL=1 to run this synthetic-only drill.")
    if os.environ.get("POSTGRES_DB") != SOURCE_DATABASE:
        raise SystemExit(f"This drill only accepts the isolated {SOURCE_DATABASE} database.")
    if shutil.which("pg_dump") is None or shutil.which("pg_restore") is None:
        raise SystemExit("Install PostgreSQL client tools before running this drill.")

    with _database_connection(SOURCE_DATABASE) as source:
        server_version = source.execute(
            "SELECT current_setting('server_version_num')::int"
        ).fetchone()
    if server_version is None:
        raise RuntimeError("Could not read the isolated PostgreSQL server version.")
    server_major = server_version[0] // 10_000
    client_majors = {_postgres_tool_major("pg_dump"), _postgres_tool_major("pg_restore")}
    if client_majors != {server_major}:
        client_versions = ", ".join(map(str, sorted(client_majors)))
        raise SystemExit(
            f"Use pg_dump and pg_restore {server_major} with this PostgreSQL {server_major} "
            f"drill database; found client major version(s): {client_versions}."
        )

    target_database = f"pedago_ep11_restore_{uuid.uuid4().hex[:12]}"
    pg_environment = os.environ.copy()
    pg_environment["PGPASSWORD"] = os.environ["POSTGRES_PASSWORD"]

    with tempfile.TemporaryDirectory(prefix="pedago-ep11-backup-") as temporary:
        root = Path(temporary)
        dump_path = root / "synthetic.dump"
        dump_path.touch(mode=0o600)

        session_key = f"ep11{uuid.uuid4().hex[:36]}"
        with _database_connection(SOURCE_DATABASE) as source:
            source.execute(
                "INSERT INTO django_session (session_key, session_data, expire_date) "
                "VALUES (%s, %s, NOW() + INTERVAL '5 minutes')",
                (session_key, "synthetic:EP11-backup-restore"),
            )
            source_migrations = source.execute("SELECT count(*) FROM django_migrations").fetchone()
        if source_migrations is None:
            raise RuntimeError("The isolated source database has no migration ledger.")

        connection_args = [
            "--host",
            os.environ["POSTGRES_HOST"],
            "--port",
            os.environ["POSTGRES_PORT"],
            "--username",
            os.environ["POSTGRES_USER"],
        ]
        _run(
            [
                "pg_dump",
                "--format=custom",
                "--no-owner",
                "--no-acl",
                *connection_args,
                "--dbname",
                SOURCE_DATABASE,
                "--file",
                str(dump_path),
            ],
            environment=pg_environment,
        )

        with _database_connection("postgres") as admin:
            admin.autocommit = True
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target_database)))
        try:
            _run(
                [
                    "pg_restore",
                    "--exit-on-error",
                    "--no-owner",
                    "--no-acl",
                    *connection_args,
                    "--dbname",
                    target_database,
                    str(dump_path),
                ],
                environment=pg_environment,
            )
            with _database_connection(target_database) as restored:
                restored_migrations = restored.execute(
                    "SELECT count(*) FROM django_migrations"
                ).fetchone()
                restored_marker = restored.execute(
                    "SELECT session_data FROM django_session WHERE session_key = %s",
                    (session_key,),
                ).fetchone()
            if restored_migrations != source_migrations or restored_marker != (
                "synthetic:EP11-backup-restore",
            ):
                raise RuntimeError("The restored database did not match its synthetic source.")
        finally:
            with _database_connection("postgres") as admin:
                admin.autocommit = True
                admin.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(target_database))
                )

        _private_file_archive_drill(root)

    print("EP-11 synthetic PostgreSQL and private-file restore drills passed.")


if __name__ == "__main__":
    main()
