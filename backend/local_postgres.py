"""Windows development cluster, separate from any installed PostgreSQL service."""
import os
from pathlib import Path
import secrets
import subprocess
import sys

import psycopg
from psycopg import sql

root = Path(os.environ["LOCALAPPDATA"]) / "TrustRail" / "pg16"
bin_dir = Path(os.environ["ProgramFiles"]) / "PostgreSQL" / "16" / "bin"
data = root / "data"
port = 55439


def run(name, *args, check=True):
    return subprocess.run([bin_dir / (name + ".exe"), *args], check=check,
                          creationflags=subprocess.CREATE_NO_WINDOW).returncode


def start():
    root.mkdir(parents=True, exist_ok=True)
    secret = root / "owner.key"
    if not data.exists():
        if not secret.exists():
            secret.write_text(secrets.token_urlsafe(32), encoding="ascii")
        run("initdb", "-D", data, "-U", "trustrail_owner", "-A", "scram-sha-256",
            "--pwfile", secret, "--encoding=UTF8", "--locale=C")
    if run("pg_ctl", "-D", data, "status", check=False):
        run("pg_ctl", "-D", data, "-l", root / "server.log", "-o", f"-h 127.0.0.1 -p {port}", "-w", "start")
    with psycopg.connect(host="127.0.0.1", port=port, dbname="postgres",
                         user="trustrail_owner", password=secret.read_text(), autocommit=True) as con:
        if Path(con.execute("SHOW data_directory").fetchone()[0]).resolve() != data.resolve():
            raise RuntimeError("Unexpected cluster")
        key = root / "app.key"
        if not key.exists():
            key.write_text(secrets.token_urlsafe(32), encoding="ascii")
        if not con.execute("SELECT 1 FROM pg_roles WHERE rolname='trustrail'").fetchone():
            con.execute(sql.SQL("CREATE ROLE trustrail LOGIN PASSWORD {}").format(sql.Literal(key.read_text())))
        if not con.execute("SELECT 1 FROM pg_database WHERE datname='trustrail'").fetchone():
            con.execute("CREATE DATABASE trustrail OWNER trustrail")


def url():
    return f"postgresql+psycopg://trustrail:{(root / 'app.key').read_text()}@127.0.0.1:{port}/trustrail"


if __name__ == "__main__":
    if sys.argv[1:] == ["stop"]:
        run("pg_ctl", "-D", data, "-m", "fast", "-w", "stop")
    else:
        start()
