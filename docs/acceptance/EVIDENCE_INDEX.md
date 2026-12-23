# Historical acceptance evidence

[Current work](../../GOAL_CHECKPOINT.md) and [the October archive](CHECKPOINT-20261026.md) have separate scopes. The historical checkpoint retains its original directory, links and all 7,329 lines. Its SHA-256 is `7dc3086e55294a2eb04d4eb3c62ca1e79f37bebc644586b3571602060933dc35`.

## Where to look

- [Earlier blockers](BLOCKERS.md), [host measurements](MODEL_HOST.md) and [soak history](SOAK.md) explain the scope and limitations of older receipts.
- [Broker submission](BROKER_SUBMISSION_CONTRACT.md) and [operator recovery](RUNBOOK.md) retain links to account controls, restore results and approvals. Prior approvals are limited to their recorded actions.
- [The historical evidence directory](evidence/) keeps canonical fixtures, release summaries, negative results, provenance, approvals and unique recovery artifacts. Identical exit codes, empty logs and generic tool output can represent different runs. Their filenames and companions remain intact.
- Keep new raw logs, coverage, temporary archives and generated reports in ignored `.qa/`. Never copy private operator material into either evidence tree.

## Reconciliation

At `59ad14d` the directory contained 1,256 files (22,033,448 bytes). The four unused text duplicates below matched the retained files byte for byte. The remaining 1,252 originals retain their paths. To recover a removed path, copy the corresponding canonical bytes outside the checkout.

| Historical filename | Canonical copy |
|---|---|
| `clock-pairs-load-20261013.txt` | [Loaded clock samples](evidence/clock-pairs-load-20261013.json) |
| `clock-ntp-stopped-probe-20261013.txt` | [Stopped service samples](evidence/clock-pairs-ntp-stopped-20261013.json) |
| `clock-ntp-restored-probe-20261013.txt` | [Restored service samples](evidence/clock-pairs-ntp-restored-20261013.json) |
| `expense-retention-first.txt` | [Retention test output](evidence/expense-retention-metadata.txt) |

Run `python3 scripts/evidence_inventory.py` from the checkout. It reconstructs the original path and byte digest, checks the archived checkpoint, and writes the tracked reference map to `.qa/evidence-references.json`. The scan covers code, tests, recovery scripts, CI, docs and historical evidence, excluding this mapping and the checker itself. The initial scan found 767 evidence names used literally and zero references to the four removed names. Computed paths and compressed contents can evade a literal scan, so an absent reference alone never authorizes deletion.
