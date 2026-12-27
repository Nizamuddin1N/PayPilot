"""Local deployment and disposable integration checks. Requires Docker Compose v2."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

ROOT = Path(__file__).resolve().parent
STATE = ROOT / ".trustrail-state"
PASSWORDS = ("TR_DB_PASSWORD", "TR_INDEX_PASSWORD", "TR_ADMIN_PASSWORD")


def compose(*args, **kwargs):
    return subprocess.run([*command, *args], cwd=ROOT, env=env, check=True, **kwargs)


def fetch(path, status=200):
    try:
        response = urlopen(url + path, timeout=12)
    except HTTPError as error:
        response = error
    with response:
        if response.status != status:
            raise RuntimeError(f"{path} returned {response.status}, expected {status}")
        return response.read(), response.headers


def smoke():
    for path in ("/health", "/ready", "/", "/test/checkout.html", "/test/agent-chat.html", "/docs"):
        if not fetch(path)[0]:
            raise RuntimeError(f"Empty response at {path}")
    for path in ("/api/analytics", "/api/analytics/stream", "/api/cart"):
        fetch(path, 401)
    if not json.loads(fetch("/api/catalog")[0]):
        raise RuntimeError("Empty catalog")
    print("Gateway checks passed at", url, flush=True)


def start(*flags):
    compose("up", "-d", "--wait", "--wait-timeout", "200", *flags)
    smoke()


def backup(path):
    with path.open("xb") as archive:
        compose("exec", "-T", "db", "pg_dump", "-Fc", "-U", "trustrail", "trustrail", stdout=archive)
    print("Saved", path)


def checks():
    import tempfile
    compose("--profile", "check", "build")
    start("--no-build")
    data, headers = fetch("/api/catalog?q=charge+my+phone+while+travelling&max_price=1000")
    mode = headers.get("X-Search-Mode")
    if mode != "pgvector" or json.loads(data)[0]["id"] != "ele-004":
        raise RuntimeError(f"Unexpected search result {mode} {data[:120]}")
    if args.action == "check":
        compose("run", "--rm", "--no-deps", "tests")
    compose("exec", "-T", "api", "python", "-c",
            "from app.auth import Credentials, create_user\n"
            "from app.database import SessionLocal\n"
            "with SessionLocal.begin() as db:\n"
            "    create_user(db, Credentials(email='stream@example.com', password='isolated-test-123'), 'merchant')")
    buyer = build_opener(HTTPCookieProcessor())

    def post(path, body, client=buyer):
        request = Request(url + path, json.dumps(body).encode(),
                          {"Content-Type": "application/json", "Origin": url})
        with client.open(request, timeout=12) as response:
            return json.load(response)

    merchant = build_opener(HTTPCookieProcessor())
    post("/api/auth/staff/login", {"email": "stream@example.com", "password": "isolated-test-123"}, merchant)
    account = {"email": "restart@example.com", "password": secrets.token_urlsafe(24)}
    post("/api/auth/register", account)
    item = {"product_id": "ele-004", "quantity": 1}
    with merchant.open(url + "/api/analytics/stream", timeout=15) as stream:
        if b"data: ready" not in b"".join(stream.readline() for _ in range(4)):
            raise RuntimeError("Missing initial analytics event")
        fetch("/api/catalog?q=charger")
        if b"data: changed" not in b"".join(stream.readline() for _ in range(3)):
            raise RuntimeError("Missing live analytics update")
    post("/api/cart/items", item)
    compose("stop", "redis")
    fetch("/health")
    fetch("/ready", 503)
    compose("start", "redis")
    compose("restart", "db", "api")
    start("--no-build")
    post("/api/auth/login", account)
    with buyer.open(url + "/api/cart", timeout=12) as response:
        items = json.load(response)["items"]
        if len(items) != 1 or any(items[0][key] != value for key, value in item.items()):
            raise RuntimeError("Cart changed after restart")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "test.dump"
        backup(path)
        compose("exec", "-T", "db", "createdb", "-U", "postgres", "-O", "trustrail", "restore_test")
        with path.open("rb") as archive:
            compose("exec", "-T", "db", "pg_restore", "--exit-on-error", "--no-owner",
                    "-U", "trustrail", "-d", "restore_test", stdin=archive)
        rows = compose("exec", "-T", "db", "psql", "-U", "trustrail", "-d", "restore_test",
                       "-Atc", "SELECT count(*) FROM products", capture_output=True)
        if int(rows.stdout) != len(json.loads(fetch("/api/catalog")[0])):
            raise RuntimeError("Restored catalog count differs")
    print("Integration checks passed")


def release(tag):
    env["TR_RELEASE"] = tag
    start("--no-build", "--pull", "never")


def deploy():
    current = STATE / "current"
    previous = STATE / "previous"
    old = current.read_text().strip() if current.exists() else None
    if old:
        env["TR_RELEASE"] = old
    if args.action == "up":
        tag = secrets.token_hex(6)
        env["TR_RELEASE"] = tag
        compose("build")
    elif args.action == "rollback":
        if not previous.exists():
            raise SystemExit("No earlier application release saved.")
        tag = previous.read_text().strip()
    elif args.action == "staff":
        if not args.email:
            raise SystemExit("Use python deploy.py staff YOUR_EMAIL")
        compose("exec", "api", "python", "-m", "app.create_staff", "merchant", args.email)
        return
    elif args.action == "backup":
        folder = ROOT / "backups"
        folder.mkdir(exist_ok=True)
        backup(folder / time.strftime("trustrail-%Y%m%d-%H%M%S.dump"))
        return
    else:
        compose("ps" if args.action == "status" else "stop")
        return
    try:
        if args.action == "up":
            start("--no-build")
        else:
            release(tag)
    except Exception:
        if old:
            print("Restoring previous application images", flush=True)
            release(old)
        raise
    if old:
        previous.write_text(old)
    current.write_text(tag)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["up", "status", "stop", "check", "recovery", "staff", "backup", "rollback"])
    parser.add_argument("email", nargs="?")
    args = parser.parse_args()
    env = os.environ.copy()
    command = ["docker", "compose", "-f", "compose.yaml", "-p"]
    if args.action in ("check", "recovery"):
        project = "trustrail-check-" + secrets.token_hex(6)
        command += [project]
        env["COMPOSE_DISABLE_ENV_FILE"] = "1"
        env.update(TR_PORT="18081" if args.action == "check" else "18082", TR_RELEASE=args.action, GEMINI_MODEL="fixture",
                   GEMINI_API_KEY="fixture", RAZORPAY_KEY_ID="rzp_test_fixture",
                   RAZORPAY_KEY_SECRET="fixture", RAZORPAY_WEBHOOK_SECRET="fixture")
        env.update({key: secrets.token_urlsafe(32) for key in PASSWORDS})
        url = "http://127.0.0.1:" + env["TR_PORT"]
        try:
            checks()
        finally:
            compose("--profile", "check", "down", "--volumes")
    else:
        STATE.mkdir(exist_ok=True, mode=0o700)
        credentials = STATE / ".env.trustrail"
        if not credentials.exists():
            if args.action != "up" or (STATE / "current").exists():
                raise SystemExit("Missing deployment credentials. Restore .trustrail-state or initialize with up.")
            with os.fdopen(os.open(credentials, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
                for key in PASSWORDS:
                    print(f"{key}={secrets.token_urlsafe(32)}", file=f)
        command += ["trustrail-deploy"]
        if (ROOT / "backend/.env").exists():
            command += ["--env-file", "backend/.env"]
        command += ["--env-file", str(credentials)]
        for key in PASSWORDS:
            env.pop(key, None)
        env.setdefault("TR_PORT", "18080")
        url = "http://127.0.0.1:" + env["TR_PORT"]
        deploy()
