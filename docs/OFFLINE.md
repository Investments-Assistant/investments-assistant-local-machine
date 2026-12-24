# Local deployment without WAN access

## Prepare once on the build computer

Use an x86-64 Linux Docker daemon with the containerd image store, a current Compose v2 plugin supporting `!override` (or later), Python 3.12+, OpenSSL, and the locked Poetry development environment. The app normally runs as one process. Its deployed runtime uses the three bundled images, without Poetry on the target.

The source computer needs the cached digest-pinned PostgreSQL and Nginx images in `docker-compose.yml`, the existing trusted local runtime `ia-acceptance:prepared`, and the reviewed [Qwen2.5 1.5B Q4_K_M GGUF](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF) at `models/qwen2.5-1.5b-instruct-q4_k_m.gguf`. The model card lists Apache-2.0. The packer ships the model source and a copy of that license from `/usr/share/common-licenses/Apache-2.0`. Keep the project license and third-party notices with the bundle.

On a host without the cached runtime, build that image once while connected using `docker build -t ia-acceptance:prepared .` and stage the two pinned service images. The packer reuses the installed native dependencies. Its cached development tooling can differ. The main package names, versions, optional flags and distribution hashes must agree with the checkout lock. Installed non-optional versions are checked against the current platform markers. Source and migration bytes must also match. The packer neither installs packages nor downloads models.

To stage the deployable files alone run `python3 scripts/offline_bundle.py stage .qa/portable` from the repository. Use a fresh directory name. Record the printed manifest SHA-256 separately. Files include the built images, model, notices, Compose and Nginx configuration. They exclude credentials, TLS keys, personal data and database volumes.

## Prove the deployment locally

Run `poetry run python scripts/verify_offline.py` from the checkout with Playwright's Chromium headless shell and libraries installed. This single command stages and reloads the images, creates new local credentials and a disposable project, marks the new test database, upgrades it, and exercises the real model and simulator through Chromium. On the first start it imports a fictional event and quote, checks the sourced in-app alert and simulator purchase, imports a stale quote and asks the assistant for stored news. It restarts the app and PostgreSQL, checks the retained position, cached alert and stale state, then imports the second event, verifies the simulated sale and checks both headlines in saved chat evidence. The report times the app stop, database restart and app readiness separately. To rerun an already staged candidate pass the bundle directory as an argument. Evidence, screenshots and logs are under the printed `.qa/iaoffline…` directory. Only a terminal `PASS` in `result.json` counts.

The app and database use an internal Docker bridge. On this Docker version internal-only networks suppress publishing. Nginx alone has a second bridge for the loopback ports. Its startup uses container-scoped NET_ADMIN to remove the default route before listening, and its workers run unprivileged. A host that disallows this capability needs its own validated isolation method. Loopback DNS upstreams stop Docker from forwarding external lookups. Each run checks local PostgreSQL name resolution, external DNS denial and the absence of a default IPv4 route in all three containers. A separate local proxy setting denies Chromium external traffic during the test. The browser check measures page requests and WebSockets, and the server check uses Python audit hooks plus Linux IPv4 failed-route counters, with a separate blocked probe as positive control. This scope excludes other host processes and phone delivery. The dump round trip uses only synthetic data and compares all public table row counts and sorted row digests plus sequence values. Retain private backups separately using the existing recovery procedure.

The verifier also runs the packaged replay on both starts, checks the simulated trade counts and costs, and compares the two reports byte for byte. It saves the first output as `replay.json` alongside the run results.

## Transfer to a new offline host

Copy only the staged bundle, preserving file names. Verify the manifest against the separately recorded hash and check the loader hash in the manifest before running it. On a matching trusted computer with Python, Docker, Compose and OpenSSL, from the bundle root run `python3 scripts/offline_bundle.py load .`. It validates each file, loads the local image archive, then checks the image IDs.

For a **fresh** instance in an empty private directory, use unused subnets and loopback ports. The examples below assume the default bridges and a local Docker daemon. Review existing services and secrets first. Keep the environment file, vault key and certificate key private. Never reuse this initial setup to upgrade an existing volume.

```sh
set -eu
umask 077
test ! -e .env
test -z "$(docker volume ls -q --filter name=^iaofflineowner_)"
test -z "$(docker ps -aq --filter label=com.docker.compose.project=iaofflineowner)"
chmod 755 models
chmod 444 models/qwen2.5-1.5b-instruct-q4_k_m.gguf
mkdir config/nginx/certs
openssl req -new -newkey rsa:2048 -nodes -x509 -days 365 \
  -keyout config/nginx/certs/selfsigned.key -out config/nginx/certs/selfsigned.crt \
  -subj /CN=localhost -addext subjectAltName=IP:127.0.0.1,DNS:localhost
printf '%s\n' 'allow 172.30.81.1/32;' 'deny all;' > config/nginx/lan-allow.conf
cat > .env <<EOF
POSTGRES_PASSWORD=$(openssl rand -hex 24)
AUTH_SESSION_SECRET=$(openssl rand -hex 32)
AUTH_PASSWORD_HASH=cli-provisioned
AUTH_ALLOW_SIGNUP=false
BROKER_CREDENTIALS_KEY=$(python3 -c 'import base64,secrets;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')
ALLOWED_IPS=172.30.81.1/32
LOCAL_PROXY_IP=172.30.80.20
OFFLINE=true
LIVE_TRADING_ENABLED=false
EOF
offline_compose() {
  docker compose -p iaofflineowner --env-file .env -f docker-compose.yml -f docker-compose.offline.yml "$@"
}
offline_compose up --no-build --wait postgres
offline_compose run --rm --no-deps app alembic upgrade head
offline_compose run --rm --no-deps app python scripts/create_user.py
offline_compose up --no-build --wait
```

The password field in the file is a disabled bootstrap placeholder. The user creation command prompts for the actual login and stores its password hash in PostgreSQL. Check the certificate fingerprint locally before trusting it. Use [the loopback login](https://127.0.0.1:8443/login). Confirm the monitor shows offline mode, model readiness and disabled external writes. Use the same Compose files and project name for subsequent starts. Stop with `offline_compose stop`. Preserve the volumes and matching credentials. The procedure never enables live trading.

## Replay offline

With the app running, use the function defined above from the bundle root.

```sh
offline_compose exec -T app python scripts/replay_events.py > replay.json
```

The image includes the frozen `docs/acceptance/event-fixture-plan.json`. Its 48 synthetic comparisons cover two symbols, three price regimes, training and holdout periods, and four strategies. The replay uses fixed labels, records simulated costs and sends no orders. Its verdict is `INSUFFICIENT EVIDENCE` for real returns.
