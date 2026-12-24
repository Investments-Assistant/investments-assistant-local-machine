"""Reconcile historical acceptance bytes and scan tracked references without writing to the archive."""

import re
import json
import hashlib
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE = Path("docs/acceptance")
ARCHIVE = ACCEPTANCE / "evidence"
# SHA-256 over sorted (basename, NUL, binary SHA-256) records at 59ad14d.
TREE = "c21152464018686d1c3eb2042d74603aede6c226a87e3b0c645be9d6ef7d58e8"
CHECKPOINT = "7dc3086e55294a2eb04d4eb3c62ca1e79f37bebc644586b3571602060933dc35"
ALIASES = {
    "clock-pairs-load-20261013.txt": "clock-pairs-load-20261013.json",
    "clock-ntp-stopped-probe-20261013.txt": "clock-pairs-ntp-stopped-20261013.json",
    "clock-ntp-restored-probe-20261013.txt": "clock-pairs-ntp-restored-20261013.json",
    "expense-retention-first.txt": "expense-retention-metadata.txt",
}


def reconcile(files):
    hashes = {path.name: hashlib.sha256(path.read_bytes()).digest() for path in files}
    for alias, original in ALIASES.items():
        if alias in hashes or original not in hashes:
            raise ValueError(f"Invalid evidence mapping for {alias}")
        hashes[alias] = hashes[original]
    tree = hashlib.sha256()
    for name in sorted(hashes):
        tree.update(name.encode() + b"\0" + hashes[name])
    if tree.hexdigest() != TREE:
        raise ValueError("Historical evidence bytes or paths changed")
    return len(hashes)


def references(paths, names):
    # Literal basenames also cover Python paths assembled with the / operator.
    refs = {name: [] for name in names}
    pattern = re.compile(rb"[A-Za-z0-9._-]+\.(?:json|txt|xml|md|exit|gz|patch|csv)")
    for path in paths:
        if path in {Path("scripts/evidence_inventory.py"), ACCEPTANCE / "EVIDENCE_INDEX.md"}:
            continue
        data = (ROOT / path).read_bytes()
        for name in ALIASES:
            if name.encode() in data:
                raise ValueError(f"Removed reference {name} in {path}")
        for token in set(pattern.findall(data)):
            name = token.decode()
            if name in refs and path != ARCHIVE / name:
                refs[name].append(str(path))
    return refs


def main():
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    paths = [Path(path) for path in tracked if path]
    files = [ROOT / path for path in paths if path.parent == ARCHIVE]
    checkpoint = ROOT / ACCEPTANCE / "CHECKPOINT-20261026.md"
    if hashlib.sha256(checkpoint.read_bytes()).hexdigest() != CHECKPOINT:
        raise ValueError("Historical checkpoint changed")
    count = reconcile(files)
    refs = references(paths, [file.name for file in files])
    output = ROOT / ".qa/evidence-references.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(refs, indent=2, sort_keys=True) + "\n")
    print(f"{count} original files reconciled, {len(files)} retained, {sum(map(bool, refs.values()))} referenced")


if __name__ == "__main__":
    main()
