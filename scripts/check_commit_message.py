"""Check a Git commit subject or a pull request title against the release policy."""

import re
import sys
from pathlib import Path
import tomllib


def main() -> None:
    config = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    types = config["tool"]["semantic_release"]["commit_parser_options"]["allowed_tags"]
    if len(sys.argv) > 1:
        with Path(sys.argv[1]).open(encoding="utf-8") as message:
            subject = message.readline().rstrip("\r\n")
    else:
        subject = sys.stdin.read().rstrip("\r\n")

    match = re.fullmatch(r"([a-z]+)(?:\([^()\s]+\))?!?: \S.*", subject)
    if not match or match[1] not in types:
        sys.exit(
            "Expected 'type(scope): description', e.g. 'fix(api): handle missing quotes'.\n"
            "Scope is optional. Add ! before the colon for a breaking change.\n"
            f"Allowed types: {', '.join(types)}"
        )


if __name__ == "__main__":
    main()
