# Household deployment and acceptance handoff

## Target on 25 December 2026

Use this Windows computer with WSL2. The [home Goal](../../Home_Investment_Assistant_Goal.md)
supersedes the October decision to move to another computer. Keep previous failed,
interrupted and successful runs with their original scope. Check the
[home verification record](HOME_VERIFICATION.md) and [operating guide](HOME_RUNBOOK.md)
before deployment. The candidate uses migration `0022_quote_expiry`. No personal
database migration, firewall change, broker action or connected trial is authorized.

After the owner confirms the window, use `scripts/local_check.sh home-soak` on
the verified frozen copy. It creates its own marked database and output directory.
Confirm the WSL boot ID, Docker availability, model and source hashes, disk headroom,
sleep and clock behavior first. Record host CPU, memory, thermal sensor mapping,
throttling and the actual ingress and certificate configuration separately.
Run the terminal review below before accepting any result. A short
`scripts/local_check.sh home-smoke` rehearsal cannot qualify.

## Historical evidence from October 2026

Earlier L04/L15 lifecycle, provenance, reconciliation and authority requirements
remain open. L14 needs representative time-aware news and forward observations.
Private price-only results provide no external execution authority.

The October portable build used `08cdba5`, migration `0020`. [image146d8bac](evidence/ibkr-read-scope-image-20261026.json)
reconciles all187context/184copied files to that commit. It is an amd64 build and
isolated smoke result, with prior actualGGUF/startup/restart proof reused only for
unchanged surfaces. [Exact currentCI/Sonar40259671081](evidence/account-scope-ci-20261026.json)
passes allfourjobs,961unit/459PG/1424overlappingcombined and24browser/8TLS-WSS.
None of this proves
final-host compatibility or hardware acceptance.

The owner-approved [local private backup/rehearsal/update](evidence/private-upgrade-result-20261026.json)
now verifies this laptop's operator database at0020 while preserving its prior
data, sequences and matching settings/keys. Encrypted0019backup, separately
protected recovery key and private rehearsal copy remain local. This is not an
off-host backup, migration to the final computer, or permission to transfer/start
anything there. Retain the protected material; never use the rehearsal copy as
the normal app database or copy the ignored tree blindly.

Retain the chosen source revision, dirty application diff if any, dependency lock
hash, migration head, build-input hashes, image ID/architecture and GGUF licence,
hash and runtime profile. Reconcile the actual deployed bytes with that candidate.
The published e154a0a proof covers 860 unit/392 PostgreSQL cases, configured CI/Sonar
and an amd64 image for its recorded inputs; its migration0019 and CPU4/context4096/
GPU0 measurements are historical provenance, not the required future schema or a
universal hardware profile. Resolve the checked-out head with `alembic heads`;
inspect the corresponding startup and acceptance guards before migration.

Use already-permitted software/model artifacts when available. Installation,
downloads, driver/service, firewall, power or clock changes require their own
concrete scope and applicable approval. `scripts/setup.sh` modifies OS/VPN/firewall
state and is not generic final-host bootstrap. `scripts/start_acceptance_postgres.sh`
hardcodes extracted x86_64 PostgreSQL16 paths and old fixture locations/port; it is
not a portable final-host preparation command.

## Deploy only to the reviewed target

Prepare private final-host secrets and an existing permitted GGUF with the locked
toolchain. Keep authentication enabled, production checks on, live trading OFF,
broker read flags OFF unless a separately approved scoped action requires them,
and both Yahoo permissions OFF unless each has its own rights review. A global
broker credential variable is not an account-selection or read authorization.
Never put credentials, reusable cookies, account identifiers or secret values in
the handoff/evidence. Do not blindly copy this laptop's `.env`, private database,
keys, raw PostgreSQL directory, model binaries or ignored `.qa` tree.

Default Compose ingress is loopback. Review actual port/subnet conflicts, TLS
hostname/SANs, certificate trust and effective proxy identity on the target. LAN
or remote exposure, DNS and firewall setup remain separate decisions. Existing
laptop loopback/Windows-forwarding results cannot establish final-host ingress.

The following example is conditional on an **explicitly approved new empty database**, a
reviewed configuration/model and available compatible Docker/Compose. Run from
the checkout root only after target preparation; these examples grant no deployment
permission:

```sh
make local-build
docker compose up -d postgres
# Wait until this new PostgreSQL service is healthy.
docker compose run --rm --no-deps app alembic heads
docker compose run --rm --no-deps app alembic upgrade head
docker compose run --rm --no-deps app alembic current
docker compose run --rm --no-deps app python scripts/create_user.py
make local-up
make local-wait
make local-ready
```

`create_user.py` prompts for the login ID/password; a nonempty `--username` is
optional. `make local-deploy` does not perform migrations. Startup checks the
required revision and must not be used to initialize/upgrade an unknown database.
For existing application data, first follow the [runbook](RUNBOOK.md): separately
authorized encrypted backup, restore to a new disposable target, verify schema,
ownership, counts, encrypted records and compatible keys, then review the actual
migration and rollback. Preserve original data/keys and never stamp an unknown
schema or automatically migrate an existing production volume.

## Validate the actual final-host profile

After the candidate is reviewed and frozen, retain final-host model load and
structured-answer results, representative in-process inference/control contention,
real database/model readiness, application/database restart halt persistence,
TLS/loopback login/CSRF/WebSocket behaviour and a disposable backup/restore check.
Use new output names and separately owned synthetic fixtures; source-dependent
historical passes can be reused only where the relevant bytes and scope still
match. Record limitations separately from failures and unavailable results.

For an already-permitted local GGUF and a compatible Python/runtime environment,
the direct benchmark command shape is:

```sh
poetry run python scripts/benchmark_model.py \
  --model "$APPROVED_EXISTING_GGUF" --threads "$REVIEWED_CPU_THREADS" \
  --structured --repetitions 3 --output "$NEW_MODEL_EVIDENCE_JSON"
```

Select supported thread counts from the checked-out CLI; record the actual context,
CPU/GPU mode, hash and native-library build. Current benchmark code is CPU-only and
imports POSIX `resource`. The soak currently fixes CPU4/context4096/GPU0; the current
container runtime verifier requires amd64 and fixes4CPU/6GiB. Check compatibility
before invoking them. A needed platform/profile adaptation requires code review
and affected verification; do not claim ARM/GPU/native-Windows acceptance or tune
budgets after seeing results.

Use a component-mapped CPU package/core source appropriate to the final host. Keep
raw labels, units, timestamps/time zone, load/effective clocks and available thermal
throttling fields through baseline, representative sustained load and recovery.
Report missing fields. A GPU reading, unmapped ACPI zone or temperature screenshot
does not establish CPU cooling. Sensor software/privileged access is not preapproved.
Clock observation is read-only; no laptop clock experiment or OS change is carried
forward as an automatic fix. A short stable probe cannot prove future stability.

## Prepare a fresh disposable continuous observation

Provision a new PostgreSQL16 test fixture appropriate to the final platform: new
owned cluster/resources, a new `test_[a-z0-9_]+` database, fresh random token in
`public.ia_disposable_marker` and explicit migrations to the reviewed checked-out
head. Verify actual database name, marker, revision and exact local transport before
fixture writes. The current runner accepts loopback TCP or an absolute Unix-socket
directory below this checkout's `.qa`; it rejects remote hosts. Its fixed revision
guard must agree with the reviewed migration head before launch.

Do not resume old clusters or copy old launcher/auditor/observer scripts: those
helpers are bound to historical source, boot IDs, PIDs, paths and run identities.
Prepare a new reviewed launch/terminal-audit plan with final-host boot/process
identity, unique owned paths, a new output below `.qa`, recorded source/model hashes
and exactly one runner/verifier. Capture launch receipt, log and tool/process exit
result durably so interruption cannot be mistaken for success. Preserve existing
fixtures; there is no blanket cleanup permission.

The launcher handles the following low-level runner arguments. Do not start a second runner.

```sh
TEST_DATABASE_URL="$FINAL_HOST_DISPOSABLE_URL" \
TEST_DATABASE_DISPOSABLE_TOKEN="$FINAL_HOST_RANDOM_MARKER" \
poetry run python scripts/soak_acceptance.py \
  --hours 24 --interval 30 --restart-every 900 \
  --model "$APPROVED_EXISTING_GGUF" --output "$NEW_UNIQUE_QA_DIRECTORY"
```

All variables are newly reviewed final-host values, not old usernames, database
names, markers or ports. Never add `--resume` to continue a historical observation.
Keep source/dependencies unchanged for the full window. A suspend, reboot, source
change, observation gap or clock discontinuity invalidates continuity; preserve
the failed/partial evidence and require a new window rather than lowering guards.

Require 86,400 continuous seconds, 30-second samples, gaps ≤60 s, wall versus
monotonic divergence ≤250 ms, halt HTTP p95 ≤250 ms, every restart ≤15 s and
each model benchmark ≤180 s. Require 24 runs with 72 correct fixed-task answers,
zero unapproved orders and persistent halts. Do not substitute this synthetic HTTP/PostgreSQL plus
separate CPU-model tier for production in-process inference, physical sleep,
external broker recovery, Paper lifecycle or economic research acceptance.

## Independent terminal review and retention

While still on the same WSL boot, run this from the same frozen checkout.
Supply the specific directory printed by the launcher.

```sh
poetry run python scripts/review_home_observation.py .qa/home-observation.RUN_ID
```

The reviewer checks the checkpoint and raw samples and parses all 72 model
responses independently. Verify there is no duplicate live runner separately.
The script relies on the runner for the model timeout, clock checks and
observed order state. It cannot certify hardware behavior or actual LAN access.

Before accepting the window, the independent audit must verify exit code 0 and
terminal `PASS_24H`, one continuous window of at least 86,400 seconds, zero failures,
matching source/model/profile, cleared owned child fields and no duplicate live
runner. Recompute p95/sample count/gaps and restart limits from retained raw data;
independently parse all required model answers, not only recorded PASS booleans.
Exit code 0 alone can mean `SMOKE_PASS`; missing, interrupted or stale RUNNING records
are not acceptance. Clock checks rely on the fingerprinted runner where raw paired
timestamps are unavailable; retain that limitation.

Retain checkpoints, samples, model JSONs, logs, launch/exit/audit receipts, source
and image provenance with an explicit bounded path allowlist, per-file hashes and
byte-for-byte archive roundtrip verification. Exclude private data/secrets/PG dumps
and preserve originals. Review owned database/cluster identity, marker, active
clients and retained evidence before separately scoped cleanup; never signal or
drop an old/private instance by PID, port or name alone. Acceptance remains pending
until actual final-host evidence passes and the Goal's other open gates are resolved.
