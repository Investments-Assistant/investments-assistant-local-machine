"""Rebuild the local source layer on a compatible cached runtime, then export or load offline."""

import os
import re
import sys
import json
import shutil
import hashlib
from pathlib import Path
import secrets
import tomllib
import subprocess

ROOT = Path(__file__).resolve().parents[1]
MODEL = "models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
MODEL_SHA = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
BASE = "ia-acceptance:prepared"
REQUIRED = (
    "docker-compose.yml",
    "docker-compose.offline.yml",
    "docker-compose.lan.yml",
    "src/web/network.py",
    "scripts/configure_windows_firewall.ps1",
    "config/nginx/local.conf",
    "config/nginx/rate-limit.conf",
    "poetry.lock",
    "pyproject.toml",
    "LICENSE",
    "scripts/offline_bundle.py",
    "docs/OFFLINE.md",
    MODEL,
)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def docker(*command, **kwargs):
    return subprocess.check_output(["docker", *command], text=True, cwd=ROOT, timeout=300, **kwargs).strip()


def require_local_engine():
    endpoint = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if not endpoint.startswith("unix://") or not os.getenv("DOCKER_HOST", endpoint).startswith("unix://"):
        raise RuntimeError("The offline bundle requires a local Docker socket")


def runtime(lock):
    return {
        pkg["name"]: (pkg["version"], pkg["files"], pkg["optional"])
        for pkg in tomllib.loads(lock)["package"]
        if "main" in pkg["groups"]
    }


def layer(tag):
    lock = docker("run", "--pull", "never", "--network", "none", "--rm", BASE, "cat", "poetry.lock")
    if runtime(lock) != runtime((ROOT / "poetry.lock").read_text()):
        raise RuntimeError("Cached runtime differs from locked package versions or archive hashes")
    # The cached lock predates development tools. Validate installed Linux/CPython packages too.
    check = """
import importlib.metadata as m,tomllib
from packaging.markers import Marker
for pkg in tomllib.load(open("poetry.lock","rb"))["package"]:
    marker=pkg.get("markers", "")
    if isinstance(marker,dict):
        marker=marker.get("main","")
    if "main" in pkg["groups"] and not pkg["optional"] and (not marker or Marker(marker).evaluate()):
        if m.version(pkg["name"])!=pkg["version"]:
            raise RuntimeError("Runtime mismatch: "+pkg["name"])
"""
    recipe = f"""FROM {BASE}
USER root
RUN rm -rf /app/src /app/migrations /app/scripts /app/docs
COPY --chown=appuser:appuser src/ ./src/
COPY --chown=appuser:appuser migrations/ ./migrations/
COPY --chown=appuser:appuser scripts/create_user.py scripts/create_broker_key.py scripts/replay_events.py ./scripts/
COPY --chown=appuser:appuser docs/acceptance/event-fixture-plan.json ./docs/acceptance/
COPY --chown=appuser:appuser alembic.ini .env.example pyproject.toml poetry.lock ./
USER appuser
{next(line for line in (ROOT / "Dockerfile").read_text().splitlines() if line.startswith("CMD ["))}
"""
    docker("build", "--network=none", "--pull=false", "-t", tag, "-f", "-", ".", input=recipe)
    check += """
from pathlib import Path
import hashlib,json
print(json.dumps({str(p): hashlib.sha256(p.read_bytes()).hexdigest()
    for base in ["src", "migrations", "scripts", "docs"] for p in Path(base).rglob("*") if p.is_file()}))
"""
    actual = json.loads(docker("run", "--pull", "never", "--network", "none", "--rm", tag, "python", "-c", check))
    expected = {
        str(p.relative_to(ROOT)): digest(p)
        for base in ("src", "migrations")
        for p in (ROOT / base).rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix not in {".pyc", ".pyo"}
    }
    for name in (
        "scripts/create_broker_key.py",
        "scripts/create_user.py",
        "scripts/replay_events.py",
        "docs/acceptance/event-fixture-plan.json",
    ):
        expected[name] = digest(ROOT / name)
    if actual != expected:
        raise RuntimeError("Image source bytes differ from checkout")
    return hashlib.sha256(json.dumps(actual, sort_keys=True).encode()).hexdigest()


def stage(dest):
    require_local_engine()
    if digest(ROOT / MODEL) != MODEL_SHA:
        raise RuntimeError("Expected the approved Qwen2.5 1.5B Q4_K_M model")
    dest.mkdir(mode=0o700, parents=True)
    for name in REQUIRED:
        (dest / name).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / name, dest / name)
    shutil.copyfile("/usr/share/common-licenses/Apache-2.0", dest / "MODEL-LICENSE")
    (dest / "MODEL-SOURCE").write_text("Qwen, https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF\n")
    tag = f"ia-offline:{dest.name}-{secrets.token_hex(4)}"
    application = layer(tag)
    compose = (dest / "docker-compose.yml").read_text()
    services = re.findall(r"^    image: (\S+@sha256:[0-9a-f]{64})$", compose, re.M)
    if len(services) != 2:
        raise RuntimeError("Expected pinned PostgreSQL and Nginx")
    compose = compose.replace("investment-assistant:local", tag)
    # Digest-only pulls can lose their repository names on a clean docker load.
    # Preserve portable local tags and separately verify each actual image ID.
    targets = [tag]
    for ref in services:
        local = "ia-offline-" + ref.split(":")[0] + ":" + ref[-16:]
        docker("image", "tag", ref, local)
        targets.append(local)
        compose = compose.replace(ref, local)
    (dest / "docker-compose.yml").write_text(compose)
    images = {name: docker("image", "inspect", "--format", "{{.Id}}", name) for name in targets}
    docker("image", "save", "-o", str(dest / "images.tar"), *images)
    manifest = {
        "images": images,
        "application_sha256": application,
        "base_services": services,
        "files": {str(p.relative_to(dest)): digest(p) for p in sorted(dest.rglob("*")) if p.is_file()},
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print("Manifest SHA-256", digest(dest / "manifest.json"))


def load(dest):
    require_local_engine()
    manifest = json.loads((dest / "manifest.json").read_text())
    if set(manifest["files"]) != {*REQUIRED, "MODEL-LICENSE", "MODEL-SOURCE", "images.tar"}:
        raise RuntimeError("Unexpected bundle inventory")
    if manifest["files"][MODEL] != MODEL_SHA:
        raise RuntimeError("Wrong model digest")
    for name, expected in manifest["files"].items():
        if (dest / name).resolve() != dest / name or digest(dest / name) != expected:
            raise RuntimeError(f"Modified bundle file {name}")
    docker("image", "load", "-i", str(dest / "images.tar"))
    for name, expected in manifest["images"].items():
        if docker("image", "inspect", "--format", "{{.Id}}", name) != expected:
            raise RuntimeError("Image mismatch")
    return manifest


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in {"stage", "load"}:
        raise SystemExit("Usage: python3 scripts/offline_bundle.py stage|load .qa/NAME")
    directory = Path(sys.argv[2]).resolve()
    if sys.argv[1] == "stage":
        if directory.parent != ROOT / ".qa" or not re.fullmatch(r"[a-z0-9-]{1,63}", directory.name):
            raise SystemExit("Use a new lowercase directory immediately under .qa")
        stage(directory)
    else:
        load(directory)
