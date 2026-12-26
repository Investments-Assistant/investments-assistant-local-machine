# First login on your computer

Use this guide to set up the assistant on one computer with Docker Desktop and WSL2. If the stack is already running, skip to [signing in](#6-start-and-sign-in).

Use a WSL terminal in the folder containing `Makefile` and `docker-compose.yml`. Start Docker Desktop first. Adjust the path if you cloned elsewhere. **Stop at the first error.** Commands joined with `&&` stop automatically.

```bash
cd ~/investments-assistant/investments-assistant-local-machine
docker compose version && make local-docker-check
docker volume ls --filter label=com.docker.compose.volume=postgres_data
```

You need Docker Compose with `--wait`, Make, Python 3.11 or newer, OpenSSL and curl in this terminal. If `docker compose version` fails, check Docker Desktop's WSL integration for your distribution. The app and its Python dependencies run inside Docker.

| What you have | Where to start |
|---|---|
| No database volume yet | [New installation](#1-create-your-private-settings-file) |
| The app and PostgreSQL are healthy but Nginx failed with `Address already in use` | [Recover Nginx](#recover-nginx) |
| An existing database already at the current revision | [Everyday commands](#everyday-commands) |
| An unknown or older database | [Backup and migration guide](docs/acceptance/RUNBOOK.md) |

The default volume is `investments-assistant-local-machine_postgres_data`. If you used another folder, project name or Docker context, check that first. An empty list in a different context can be misleading.

## Recover Nginx

If you already migrated the database and created your account, **keep your existing `.env`, account and volumes**. From the updated checkout, run this once. It briefly stops this project and recreates its Docker network.

```bash
make local-build && make local-down && make local-up && make local-status
```

The old network could give the app Nginx's fixed address, `172.30.80.3`. The updated network [assigns dynamic addresses](https://docs.docker.com/reference/compose-file/networks/#ipam) to the app and PostgreSQL from `172.30.80.128/25`. An ordinary container restart keeps the old network. Never add `-v` to `docker compose down` here. It deletes the named volumes.

If all three services are running, [verify the login](#6-start-and-sign-in). If Docker names a **host port** such as `127.0.0.1:8443`, check the [troubleshooting table](#troubleshooting) first.

## Who uses each password?

You choose **one browser login** for yourself. Generate a different, random password for the database. You do not need a PostgreSQL website account or a separate PostgreSQL installation.

```text
You → browser → Nginx (HTTPS) → assistant → PostgreSQL (local storage)
                 port 8443      local AI    accounts, chats, alerts, history
```

Docker Compose starts these three services together. The assistant uses the database account `ia_user` automatically. PostgreSQL keeps your data in a Docker volume across restarts. Household members each use their own browser login. They never need the database password.

| Setting in `.env` | Who uses it | Where it comes from |
|---|---|---|
| `POSTGRES_PASSWORD` | PostgreSQL sets the database account password on first initialization. The app and migration tool use it to connect. | Generate once in step 2. |
| `AUTH_USERNAME_BASE64` and `AUTH_PASSWORD_HASH` | The application's login configuration and setup checks. The username is encoded and the password is hashed. | The login helper prints both in step 3. It does not create an account. |
| `AUTH_SESSION_SECRET` | The app signs browser sessions. Changing it invalidates existing sessions. | The same login helper generates it. |
| `BROKER_CREDENTIALS_KEY` | The app encrypts saved broker credentials. The setup check requires this key even when no broker is configured. | The key helper generates it locally. It grants no broker access. |

[PostgreSQL](https://github.com/docker-library/docs/blob/master/postgres/README.md#environment-variables) sets the password when it creates the database. Editing `POSTGRES_PASSWORD` later won't reset that password.

## 1. Create your private settings file

`.env` is the private settings file. `.env.example` is the template. The following creates a copy **only if your file is missing**. Keep the original file if you already generated secrets.

```bash
umask 077
test -e .env || cp .env.example .env
chmod 600 .env
```

Open the file with `code .env` or select it in VS Code's Explorer. Keep your terminal open. Replace existing lines instead of appending duplicate settings. Keep the file and generated values out of Git, chats and screenshots. Store a secure backup with your recovery materials.

## 2. Generate the database password

For a fresh database, run this once in your terminal.

```bash
openssl rand -hex 32
```

It prints 64 random characters. Find `POSTGRES_PASSWORD=change_me_strong_password` in `.env`. Replace only the text after the equals sign with the output. Paste the output itself, not the command. Do not reuse your Windows, GitHub or browser password.

Leave these defaults alone. The name `postgres` reaches the database inside Docker.

```dotenv
POSTGRES_HOST=postgres
POSTGRES_PORT=5432
POSTGRES_DB=investment_assistant
POSTGRES_USER=ia_user
```

Leave `DATABASE_URL` unset for this setup. It overrides the individual database settings.

## 3. Prepare login settings and the encryption key

Both helpers use standard Python. You can run them before installing any app packages. Neither helper edits the file for you.

```bash
python3 scripts/create_auth_hash.py
```

Enter the login ID you want to use, then your browser password twice. The password stays invisible while you type. Save the original ID and password in your password manager.

Copy the **three complete lines** from the output into `.env` as follows.

1. Replace `AUTH_USERNAME=admin` with the printed `AUTH_USERNAME_BASE64=...` line. The encoded value is for the app. Type your original ID in the browser.
2. Replace `AUTH_PASSWORD_HASH=` with the printed line. Keep the single quotes around the hash so Compose preserves every `$`.
3. Replace `AUTH_SESSION_SECRET=` with its printed line.

This prepares the configuration. **Step 5 creates the actual login in PostgreSQL.** Repeating the helper will not reset a database user's password.

```bash
python3 scripts/create_broker_key.py
```

Replace the entire `BROKER_CREDENTIALS_KEY=` line with the output, including the final `=`. Keep this key stable. Losing it can make previously encrypted credentials unreadable.

## 4. Save and check the settings

Start with these settings to check the model and login without external accounts. For a connected test use `OFFLINE=false` instead. Keep login required and leave broker access off for setup. Add a line if an older template lacks it.

```dotenv
ENVIRONMENT=production
LOCAL_BIND_ADDRESS=127.0.0.1
AUTH_REQUIRE_LOGIN=true
AUTH_COOKIE_SECURE=true
AUTH_ALLOW_SIGNUP=false
OFFLINE=true
TRADING_MODE=recommend
LIVE_TRADING_ENABLED=false
IBKR_ENABLED=false
LLM_MODEL_PATH=/app/models/qwen2.5-1.5b-instruct-q4_k_m.gguf
```

`OFFLINE=true` disables the app's external integrations. The initial Docker build can still need internet to fetch dependencies and images. For enforced network isolation, use the [offline deployment guide](docs/OFFLINE.md) before starting services. The ordinary Compose setup below publishes only on this computer.

Save `.env` and run both checks.

```bash
make local-env-check && make local-model-check
```

Look for `Environment and Compose configuration valid.` and `Model available`. If the model check passes, skip downloading anything. The file lives in `models/` on your computer. Docker exposes that folder to the app as `/app/models/`.

If the model is missing, place a compatible GGUF in `models/` and set the matching `/app/models/...` path. To download the default model from Hugging Face instead, run the following with internet access.

```bash
python3 scripts/download_model.py qwen2.5-1.5b --output-dir ./models && make local-model-check
```

## 5. Build and initialize a new database once

`make local-deploy` checks settings, builds and starts services, but skips database initialization. On a new installation use this sequence instead.

**Build the app and start PostgreSQL.** The build prepares the local HTTPS certificate and access rules. The first build can take several minutes.

```bash
make local-build && docker compose up -d --wait postgres
```

**Create the tables.** Alembic is the tool that creates and updates the database structure. The first command shows the version the code expects, the second creates the tables and the third shows the installed version.

```bash
docker compose run --rm --no-deps app alembic heads &&
docker compose run --rm --no-deps app alembic upgrade head &&
docker compose run --rm --no-deps app alembic current
```

The first and last commands should show the same revision, currently `0022_quote_expiry`. Stop if they differ. Each `run --rm` starts a temporary app container for one command. The database and its volume stay in place.

**Create your browser account.**

```bash
docker compose run --rm --no-deps app python scripts/create_user.py
```

Enter the original login ID and browser password you chose in step 3. Leave the Base64 value, password hash and database password in `.env`. Look for `Created local user.`

## 6. Start and sign in

Skip this command if the stack is already running.

```bash
make local-up && make local-status
```

Wait for `Login: https://127.0.0.1:8443/login`. Startup checks the actual HTTPS endpoint through Nginx. Look for three running services (`postgres`, `app`, `nginx`) and a response like this, plus a timestamp.

```json
{"status":"ready","checks":{"database":true,"model":true}}
```

Open [https://127.0.0.1:8443/login](https://127.0.0.1:8443/login). This local certificate is self-signed. If the browser warns you, check the exact address and compare the **certificate SHA-256 fingerprint** in the browser with the output below. Stop if they differ.

```bash
openssl x509 -in config/nginx/certs/selfsigned.crt -noout -fingerprint -sha256
```

Sign in with the original ID and password from step 5. Look for **Connected** and **Profile loaded**. Open **Assistant** and ask `Is the local model online?` Wait for a reply and **Saved answer**. The wording can vary. This check needs no broker credentials.

## Everyday commands

| Task | Command |
|---|---|
| Check HTTPS again | `make local-ready` or `make local-wait` |
| See all containers, including failed starts | `make local-status` |
| Stop and keep saved data | `make local-down` |
| Start again or apply changed `.env` settings | `make local-up` |
| Rebuild and start with an up-to-date database | `make local-deploy` |
| Give another person an account while the app runs | `docker compose exec app python scripts/create_user.py` |

For connected testing, set `OFFLINE=false` and run `make local-up`. To test registration on this computer you can also set `AUTH_ALLOW_SIGNUP=true`. Anyone who can reach that page can then register. The LAN profile disables signup. News sources, Discord and broker access each have their own permissions. See the [household runbook](docs/acceptance/HOME_RUNBOOK.md) before enabling them.

## Troubleshooting

| Symptom | What to check |
|---|---|
| Compose and `.env` disagree even with quotes | Run `unset AUTH_PASSWORD_HASH POSTGRES_PASSWORD POSTGRES_USER POSTGRES_DB` in this terminal. Keep one line per setting in `.env`, save, and run `make local-env-check`. Never post the output of `docker compose config` or your secrets. |
| Build fails with a `libc6-dev` version conflict | Use the updated Dockerfile and matching `config/build/debian.sources` together. Retry `make local-build` before starting PostgreSQL. |
| Docker reports a port is already allocated | Check `docker ps --format 'table {{.Names}}\t{{.Ports}}'` and `ss -ltnp` for 8080 and 8443. In PowerShell, run `Get-NetTCPConnection -State Listen -LocalPort 8080,8443`. Identify the owner before stopping anything. |
| Subnet overlaps another network | Pick a free private subnet. Change `LOCAL_DOCKER_SUBNET`, `LOCAL_DOCKER_IP_RANGE`, `LOCAL_DOCKER_GATEWAY` and `LOCAL_PROXY_IP` together using the pattern in `.env.example`. Recreate the network as above. |
| Nginx is missing, stopped or HTTPS fails | Run `make local-status` and `docker compose logs --tail=60 nginx app`. If Nginx is stuck at `Created`, look at the first error from `make local-up`. Docker can fail before Nginx writes logs. |
| Status is `degraded` with `model: false` | Login still works. Check **Alerts**, `make local-model-check` and `docker compose logs --tail=60 app`. Check the model path, file permissions and available memory. |
| Login ID already exists | Try signing in with that account. Generating new `.env` values will not reset a database account. Keep the existing volume and keys. |
