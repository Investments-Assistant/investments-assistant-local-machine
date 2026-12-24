"""Fresh disposable Compose with a real model, local TLS and Chromium, never the owner's .env."""

import os
import sys
import json
import time
import shutil
import socket
from pathlib import Path
import secrets
import tempfile
import subprocess
from urllib.parse import urlsplit

from playwright.sync_api import Error, expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.offline_bundle import ROOT, MODEL, load, stage, digest, docker  # noqa: E402
from scripts.monitor_browser import offline_flow  # noqa: E402

AUDIT = """import sys

def observe(event, args):
    if event not in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.sendto"}:
        return
    address = args[0] if event.startswith("socket.get") else args[-1]
    if isinstance(address,tuple):
        address = address[0]
    if address in {None, 'localhost','127.0.0.1','::1','postgres'} or str(address).startswith("INTERNAL_PREFIX."):
        print("IA_LOCAL_SOCKET",flush=True)
    else:
        print("IA_EXTERNAL_ATTEMPT",flush=True)

sys.addaudithook(observe)
print("IA_AUDIT_ACTIVE",flush=True)
"""

# pg_dump and the verifier both run in the newly created local cluster.
ROW_HASHES = r"""
SELECT format(
    'SELECT %L, count(*), encode(sha256(convert_to(coalesce(string_agg(to_jsonb(t)::text,chr(10)
    ORDER BY to_jsonb(t)::text),''''),''UTF8'')),''hex'') FROM public.%I t',
    tablename, tablename
) FROM pg_tables WHERE schemaname='public' ORDER BY tablename
\gexec
SELECT sequencename, last_value FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename;
"""


def require(value, message):
    if not value:
        raise RuntimeError(message)


def setup(work, bundle):
    (work / "config/nginx").mkdir(parents=True)
    for name in (
        "docker-compose.yml",
        "docker-compose.offline.yml",
        "config/nginx/local.conf",
        "config/nginx/rate-limit.conf",
    ):
        shutil.copyfile(bundle / name, work / name)
    (work / "models").mkdir()
    shutil.copyfile(bundle / MODEL, work / MODEL)
    (work / MODEL).chmod(0o444)
    (work / "models").chmod(0o755)
    certs = work / "config/nginx/certs"
    certs.mkdir()
    subprocess.run(
        [
            "openssl",
            "req",
            "-new",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-x509",
            "-days",
            "1",
            "-keyout",
            "selfsigned.key",
            "-out",
            "selfsigned.crt",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
        ],
        check=True,
        cwd=certs,
        stderr=subprocess.DEVNULL,
    )
    private = f"172.30.{secrets.randbelow(120)}"
    ingress = f"172.30.{128 + secrets.randbelow(120)}"
    allowed = f"{ingress}.1/32"
    (work / "config/nginx/lan-allow.conf").write_text(f"allow {allowed};\ndeny all;\n")
    (work / "sitecustomize.py").write_text(AUDIT.replace("INTERNAL_PREFIX", private))
    (work / "sitecustomize.py").chmod(0o444)
    (work / "proof.yml").write_text("""services:
  app:
    environment:
      PYTHONPATH: /audit
    volumes:
      - ./sitecustomize.py:/audit/sitecustomize.py:ro
    healthcheck:
      interval: 2s
  postgres:
    healthcheck:
      interval: 2s
""")
    (work / ".env").write_text(f"""POSTGRES_DB=test_offline
POSTGRES_USER=fixture
POSTGRES_PASSWORD={secrets.token_hex(24)}
ENVIRONMENT=production
AUTH_USERNAME=fixture
AUTH_SESSION_SECRET={secrets.token_hex(32)}
AUTH_PASSWORD_HASH=unusable
AUTH_ALLOW_SIGNUP=false
ALLOWED_IPS={allowed}
AUTONOMOUS_SCANS_ENABLED=false
LOCAL_PROXY_IP={private}.20
LOCAL_DOCKER_SUBNET={private}.0/24
OFFLINE_INGRESS_SUBNET={ingress}.0/24
OFFLINE_HTTP_PORT=0
OFFLINE_HTTPS_PORT=0
""")


def cached_chat(page, base, restarted):
    # A headline-only source may cause an honest chat abstention. The saved
    # tool evidence must still contain the owner's exact local observations.
    page.get_by_role("button", name="Assistant", exact=True).click()
    notes = page.locator(".chat-evidence-note")
    previous = int(restarted)
    expect(notes).to_have_count(previous)
    page.locator("#user-input").fill("Review my stored news.")
    page.locator("#send-btn").click()
    expect(notes).to_have_count(previous + 1, timeout=30000)
    expect(notes.last).to_contain_text("Saved answer")
    evidence = page.context.request.get(base + notes.last.locator("a").get_attribute("href")).json()
    require(evidence["state"] == "complete", "Incomplete offline chat")
    observations = [
        item["payload"]
        for item in evidence["evidence"]
        if item["type"] == "tool_result" and item["name"] == "get_latest_news"
    ]
    expected = {"NVIDIA raises guidance for Q4"}
    if restarted:
        expected.add("NVIDIA cuts guidance for Q4")
    require(
        len(observations) == 1 and {item["title"] for item in observations[0]["articles"]} == expected,
        "Missing cached headline in saved chat evidence",
    )
    return len(expected)


def replay_check(output, work, restarted):
    # The only expected audit entry is hook startup. Replay uses local files.
    prefix = "IA_AUDIT_ACTIVE\n"
    require(output.startswith(prefix) and "IA_EXTERNAL_ATTEMPT" not in output, "Unexpected replay network activity")
    report = output.removeprefix(prefix) + "\n"
    data = json.loads(report)
    rows = data["results"]
    news = [row for row in rows if row["strategy"] == "news" and row["split"] == "holdout"]
    require(
        data["verdict"] == "INSUFFICIENT EVIDENCE"
        and len(rows) == 48
        and len(news) == 6
        and all(row["closed_trades"] == 3 and float(row["costs"]) > 0 for row in news),
        "Offline synthetic replay failed",
    )
    saved = work / "replay.json"
    if restarted:
        require(report == saved.read_text(), "Replay changed after restart")
    else:
        saved.write_text(report)
    return {"comparisons": len(rows), "plan_sha256": data["plan_sha256"], "report_sha256": digest(saved)}


def browser_check(work, base, password, restarted):
    # A bound non-listening loopback proxy makes external browser requests fail locally.
    with sync_playwright() as driver, socket.socket() as proxy:
        proxy.bind(("127.0.0.1", 0))
        browser = driver.chromium.launch(
            proxy={"server": f"http://127.0.0.1:{proxy.getsockname()[1]}", "bypass": "127.0.0.1"}
        )
        context = browser.new_context(
            ignore_https_errors=True, service_workers="block", viewport={"width": 1440, "height": 1000}
        )
        probe = context.new_page()
        try:
            probe.goto("https://1.1.1.1/", timeout=5000)
        except Error as error:
            require("ERR_PROXY_CONNECTION_FAILED" in str(error), "Unexpected browser probe failure")
        else:
            raise RuntimeError("Browser escaped the offline proxy")
        probe.close()
        attempts = []

        def check(url):
            if urlsplit(url).netloc != urlsplit(base).netloc:
                attempts.append("external")

        context.on("request", lambda request: check(request.url))
        page = context.new_page()
        page.on("websocket", lambda ws: check(ws.url))
        page.goto(base + "/login")
        page.locator("#username").fill("fixture")
        page.locator("#password").fill(password)
        page.get_by_role("button", name="Sign in", exact=True).click()
        page.wait_for_url(base + "/")
        status = context.request.get(base + "/api/monitor").json()
        require(
            status["offline"] and status["model"]["loaded"] and not status["live"] and not status["broker_writes"],
            "Incorrect effective state",
        )
        record = offline_flow(page, base, restarted)
        page.screenshot(path=str(work / ("restart.png" if restarted else "first.png")))
        record["cached_chat_articles"] = cached_chat(page, base, restarted)
        context.close()
        browser.close()
        require(not attempts, "Browser attempted external traffic")
        return {"chromium": browser.version, "wan_probe": "denied", "external_attempts": len(attempts), "flow": record}


def run(bundle):
    os.umask(0o077)
    libs = ROOT / ".qa/browser-libs/usr/lib/x86_64-linux-gnu"
    if libs.is_dir():
        os.environ["LD_LIBRARY_PATH"] = str(libs) + ":" + os.environ.get("LD_LIBRARY_PATH", "")
    manifest = load(bundle)
    (ROOT / ".qa").mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="iaoffline", dir=ROOT / ".qa"))
    print("Working directory", work, flush=True)
    setup(work, bundle)
    cmd = [
        "docker",
        "compose",
        "--env-file",
        ".env",
        "-p",
        work.name,
        "-f",
        "docker-compose.yml",
        "-f",
        "docker-compose.offline.yml",
        "-f",
        "proof.yml",
    ]
    env = {
        k: os.environ[k]
        for k in ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONTEXT", "XDG_RUNTIME_DIR")
        if k in os.environ
    }

    def compose(*args, stdin=None):
        completed = subprocess.run(
            [*cmd, *args], text=True, capture_output=True, input=stdin, env=env, cwd=work, timeout=120
        )
        if completed.returncode:
            (work / "error.log").write_text(completed.stderr)
            raise RuntimeError(f"Compose {args[0]} failed, inspect {work}/error.log")
        return completed.stdout.strip()

    def sql(statement, db="test_offline"):
        return compose(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-X",
            "-qAt",
            "-U",
            "fixture",
            "-d",
            db,
            "-v",
            "ON_ERROR_STOP=1",
            stdin=statement,
        )

    def kernel_counters():
        # uvloop can open connections below Python audit hooks. Network namespaces
        # count failed routing attempts from native code as well as Python.
        fields, values = compose("exec", "-T", "app", "cat", "/proc/net/snmp").splitlines()[:2]
        counters = dict(zip(fields.split(), values.split(), strict=True))
        return int(counters["OutRequests"]), int(counters["OutNoRoutes"])

    token = secrets.token_hex(24)
    password = secrets.token_hex(24)
    result = {
        "status": "FAIL",
        "images": manifest["images"],
        "model": manifest["files"][MODEL],
        "application_sha256": manifest["application_sha256"],
        "lock_sha256": manifest["files"]["poetry.lock"],
        "manifest": digest(bundle / "manifest.json"),
        "runs": [],
    }

    def identity(db="test_offline"):
        actual = sql("SELECT current_database(),token FROM public.ia_disposable_marker;", db)
        require(actual == f"{db}|{token}", "Wrong disposable database identity or marker")

    # Never run cleanup on a pre-existing project.
    require(not compose("ps", "-aq"), "Refusing existing project")
    require(not docker("volume", "ls", "-q", "--filter", f"name=^{work.name}_"), "Refusing existing volumes")
    try:
        compose("up", "--no-build", "--wait", "postgres")
        require(sql("SELECT current_database(),current_user;") == "test_offline|fixture", "Wrong fixture")
        sql(
            "CREATE TABLE ia_disposable_marker(token text NOT NULL);"
            f"INSERT INTO ia_disposable_marker VALUES ('{token}');"
        )
        identity()
        compose("run", "--rm", "--no-deps", "-T", "app", "alembic", "upgrade", "head")
        identity()
        revision = sql("SELECT version_num FROM alembic_version;")
        require(revision == "0021_event_monitor", "Wrong migration")
        result["migration"] = revision
        result["postgres"] = sql("SHOW server_version;")
        compose(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "app",
            "python",
            "scripts/create_user.py",
            "--username",
            "fixture",
            stdin=f"{password}\n{password}\n",
        )
        compose("up", "--no-build", "--wait")
        result["runtime"] = compose(
            "exec",
            "-T",
            "app",
            "python",
            "-c",
            "import sys,importlib.metadata as m;print(sys.version.split()[0],m.version('llama-cpp-python'))",
        ).splitlines()[-1]
        base = "https://" + compose("port", "nginx", "443")
        require(base.startswith("https://127.0.0.1:"), "Loopback required")
        for restarted in (False, True):
            if restarted:
                started = time.monotonic()
                compose("stop", "app")
                stopped = time.monotonic()
                compose("restart", "postgres")
                compose("up", "--wait", "--no-build", "postgres")
                db_ready = time.monotonic()
                compose("up", "--wait", "--no-build")
                restarted_at = time.monotonic()
                result["restart_seconds"] = dict(
                    app_stop=round(stopped - started, 3),
                    database=round(db_ready - stopped, 3),
                    app_ready=round(restarted_at - db_ready, 3),
                    combined=round(restarted_at - started, 3),
                )
            identity()
            for service in ("app", "nginx", "postgres"):
                routes = compose("exec", "-T", service, "cat", "/proc/net/route")
                require(not any(row.split()[1] == "00000000" for row in routes.splitlines()[1:]), "WAN route available")
            # Run this probe outside the ASGI process, after verifying the route table.
            dns = compose(
                "exec",
                "-T",
                "-e",
                "RES_OPTIONS=timeout:1 attempts:1",
                "app",
                "python",
                "-c",
                "import socket; socket.getaddrinfo('postgres',5432)\n"
                "try: socket.getaddrinfo('www.example.com',443)\n"
                "except socket.gaierror: print('BLOCKED')",
            )
            require(dns.endswith("BLOCKED"), "External DNS resolved in offline app")
            prior_requests, prior_failures = kernel_counters()
            require(prior_failures == 0, "WAN attempt during app startup")
            probe = compose(
                "exec",
                "-T",
                "app",
                "python",
                "-c",
                "import socket; s=socket.socket(); s.settimeout(2);print(s.connect_ex(('1.1.1.1',443)))",
            )
            require(probe.splitlines()[-1] == "101", "Expected ENETUNREACH")
            require(
                kernel_counters()[1] == prior_failures + 1 and "IA_EXTERNAL_ATTEMPT" in probe,
                "WAN probe did not register in both monitors",
            )
            replay = compose("exec", "-T", "app", "python", "scripts/replay_events.py")
            comparison = replay_check(replay, work, restarted)
            check = browser_check(work, base, password, restarted)
            requests, failures = kernel_counters()
            require(requests > prior_requests and failures == prior_failures + 1, "Unexpected app egress counters")
            check.update(
                replay=comparison,
                app_wan_probe="ENETUNREACH",
                app_external_attempts=failures - 1,
                ip_requests=requests - prior_requests,
                routes="internal only",
                external_dns="denied",
            )
            result["runs"].append(check)
        compose("stop", "app")
        identity()
        compose("exec", "-T", "postgres", "pg_dump", "-U", "fixture", "-Fc", "-f", "/tmp/owned.dump", "test_offline")
        sql("CREATE DATABASE test_restore;")
        compose(
            "exec",
            "-T",
            "postgres",
            "pg_restore",
            "-U",
            "fixture",
            "--exit-on-error",
            "-d",
            "test_restore",
            "/tmp/owned.dump",
        )
        identity("test_restore")
        original = sql(ROW_HASHES)
        require(original and original == sql(ROW_HASHES, "test_restore"), "Restore did not reconcile")
        result["restored_tables_and_sequences"] = len(original.splitlines())
        log = compose("logs", "app")
        result["external_attempts"] = log.count("IA_EXTERNAL_ATTEMPT")
        require(
            log.count("IA_AUDIT_ACTIVE") >= 2 and not result["external_attempts"],
            "App egress observation failed",
        )
        result["status"] = "PASS"
    finally:
        try:
            (work / "runtime.log").write_text(compose("logs", "--tail", "200"))
        finally:
            compose("down", "--volumes", "--timeout", "5")
            (work / ".env").unlink()
            (work / "config/nginx/certs/selfsigned.key").unlink()
            (work / MODEL).unlink()
        (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    directory = ROOT / ".qa" / ("offline-" + secrets.token_hex(6))
    if len(sys.argv) > 1:
        directory = Path(sys.argv[1]).resolve()
    else:
        stage(directory)
    run(directory)
