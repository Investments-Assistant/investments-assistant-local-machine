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

It checks an unapproved client with and without forged headers, then restarts the proxy and app with the disposable GGUF removed. Chromium verifies login, the separate controller credential, a new factual alert, abstention and a persisted halt. No personal data or model is moved. Household client identity and Windows filtering still need a physical check.

## Load the offline bundle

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
cat > .env <<EOF
POSTGRES_PASSWORD=$(openssl rand -hex 24)
AUTH_SESSION_SECRET=$(openssl rand -hex 32)
AUTH_PASSWORD_HASH=cli-provisioned
AUTH_ALLOW_SIGNUP=false
BROKER_CREDENTIALS_KEY=$(python3 -c 'import base64,secrets;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')
LOCAL_PROXY_IP=172.30.80.20
OFFLINE=true
LIVE_TRADING_ENABLED=false
EOF
offline_compose() {
  docker compose -p iaofflineowner --env-file .env -f docker-compose.yml -f docker-compose.offline.yml "$@"
}
offline_compose config --no-env-resolution --format json | python3 src/web/network.py config/nginx/lan-allow.conf
offline_compose up --no-build --wait postgres
offline_compose run --rm --no-deps app alembic upgrade head
offline_compose run --rm --no-deps app python scripts/create_user.py
offline_compose up --no-build --wait
```

The password field in the file is a disabled bootstrap placeholder. The user creation command prompts for the actual login and stores its password hash in PostgreSQL. Check the certificate fingerprint locally before trusting it. Use [the loopback login](https://127.0.0.1:8443/login). Confirm the monitor shows offline mode, model readiness and disabled external writes. Use the same Compose files and project name for subsequent starts. Stop with `offline_compose stop`. Preserve the volumes and matching credentials. The procedure never enables live trading.

## Restricted home LAN

Stay on loopback until the owner schedules the physical checks. The LAN option leaves WAN denial in place when used after the offline override. Only Nginx publishes TCP 8443 on one private IPv4 address. A different LAN address in the base configuration alone has no effect.

1. Choose a reserved private address for this computer and stable addresses for trusted devices. Example settings are `LOCAL_BIND_ADDRESS=192.168.50.10` and `HOME_CLIENTS=192.168.50.12,192.168.50.14` in the private `.env`. A wholly trusted private subnet of /24 or smaller is also accepted. Use individual addresses if guest or IoT devices share the network. Keep Docker subnets separate. If the defaults conflict, change the subnet, dynamic pool (`LOCAL_DOCKER_IP_RANGE`), gateway and proxy address together. Keep the gateway and Nginx outside the pool.
2. Use a private DNS name such as `investmentsassistant.home.arpa`. Place an unexpired server certificate with that name in its SAN and its matching private key in `config/nginx/certs/selfsigned.crt` and `selfsigned.key`. Keep the signing key offline. Verify trust on each approved device before login. The loopback certificate above covers only localhost. Do not ignore a certificate warning.
3. Generate and review the Nginx rules with the same resolved client list as the application. The following commands only render local configuration. Keep the existing project name.

```sh
offline_lan() {
  offline_compose -f docker-compose.lan.yml "$@"
}
offline_lan config --no-env-resolution --format json | python3 src/web/network.py config/nginx/lan-allow.conf
cat config/nginx/lan-allow.conf
```

4. On Windows, preview the one application rule from the same directory. Check the exact local address, allowed remote addresses and the effective Private profile. Review any existing broad Docker, IPv6 or legacy ingress rules separately. The helper leaves those and global defaults intact.

```powershell
.\scripts\configure_windows_firewall.ps1 -LocalAddress 192.168.50.10
```

5. Only after owner approval, an administrator can use the same command with `-Mode Apply`. Restore the prior firewall state with `.\scripts\configure_windows_firewall.ps1 -Mode Rollback` if this helper installed the rule. Use `-WhatIf` to preview either operation. Keep other rules and services unchanged.
6. During the agreed test window, with PostgreSQL already healthy, use `offline_lan up --wait --no-build --no-deps --force-recreate app nginx`. Recreate Nginx each time rules change so it reads the new file. Verify distinct client addresses in Nginx logs. Confirm trusted HTTPS login, rejection from unapproved IPv4, IPv6, guest and ordinary IoT devices, and no router forwards or UPnP. If clients appear as one Docker address, keep loopback until verified host filtering can enforce identities before translation. Never add a shared Docker gateway as a LAN client.

To return to loopback, stop the LAN proxy, regenerate the file with the original `offline_compose config` pipeline, restore the loopback certificate, and run `offline_compose up --wait --no-build --no-deps --force-recreate app nginx`. Roll back the dedicated firewall rule if installed. Keep all data volumes.

## Read-only controller health

Leave `HOME_HEALTH_TOKEN` empty to disable the endpoint. To opt in, use a dedicated secret generated locally with `openssl rand -hex 32`. Store it privately on the server and the approved controller. Give the controller no login cookie, MCP credentials or broker access. Send `GET /api/home/health` over trusted HTTPS with `Authorization: Bearer <secret>`. The token works only for this endpoint. Never send it in a URL.

The response contains the most recent successful monitoring heartbeat, seconds since the latest successful public feed poll (including an unchanged response), model availability and a degraded flag. Missing observations are null. A disconnected installation will eventually have stale feed evidence. Missing or overdue observations and unavailable inference count as degraded. Treat silence and HTTP 503 as failures. Monitor from a separate trusted controller so a powered-off PC is detectable. The browser remains available without the GGUF when the database revision is correct. Restore the reviewed model and restart the app to recover inference.

## Replay offline

With the app running, use the function defined above from the bundle root.

```sh
offline_compose exec -T app python scripts/replay_events.py > replay.json
```

The image includes the frozen `docs/acceptance/event-fixture-plan.json`. Its 48 synthetic comparisons cover two symbols, three price regimes, training and holdout periods, and four strategies. The replay uses fixed labels, records simulated costs and sends no orders. Its verdict is `INSUFFICIENT EVIDENCE` for real returns.
