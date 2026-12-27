"""Connection settings, read from the same variables as docker-compose.yml."""

import os
from dataclasses import dataclass

from psycopg.conninfo import make_conninfo

# Benchmark config the sandbox must run with (docs/decisions.md, "Sandbox configuration").
# Keep in sync with the sandbox-db command in docker-compose.yml.
SANDBOX_SETTINGS = {
    "jit": "off",
    "max_parallel_workers_per_gather": "0",
    "max_parallel_maintenance_workers": "0",
    "autovacuum": "off",
    "shared_buffers": "1GB",
    "work_mem": "64MB",
    "io_method": "worker",
}


@dataclass(frozen=True)
class Settings:
    app_dsn: str
    sandbox_admin_dsn: str
    sandbox_ddl_dsn: str
    sandbox_runner_dsn: str

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ.get
        host = env("QP_DB_HOST", "127.0.0.1")
        app_port = env("APP_DB_PORT", "5433")
        sandbox_port = env("SANDBOX_DB_PORT", "5434")

        def sandbox(user: str, password_var: str) -> str:
            password = env(password_var, "querydatabase")
            return make_conninfo(
                host=host, port=sandbox_port, dbname="sandbox", user=user, password=password
            )

        return cls(
            app_dsn=make_conninfo(
                host=host,
                port=app_port,
                dbname="querydatabase",
                user="querydatabase",
                password=env("APP_DB_PASSWORD", "querydatabase"),
            ),
            sandbox_admin_dsn=sandbox("sandbox_admin", "SANDBOX_ADMIN_PASSWORD"),
            sandbox_ddl_dsn=sandbox("qp_ddl", "QP_DDL_PASSWORD"),
            sandbox_runner_dsn=sandbox("qp_runner", "QP_RUNNER_PASSWORD"),
        )
