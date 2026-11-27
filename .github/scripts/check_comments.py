# check_russian_comments.py
from __future__ import annotations

import re
import tokenize
from pathlib import Path

ROOT_DIR = Path("System")
CYRILLIC_RE = re.compile(r"[а-яА-ЯёЁ]")


def check_file(py_file: Path) -> list[tuple[int, str]]:
    matches: list[tuple[int, str]] = []
    seen_lines: set[int] = set()

    with py_file.open("rb") as handle:
        lines = handle.read().decode("utf-8", errors="replace").splitlines()

    with py_file.open("rb") as handle:
        try:
            for token in tokenize.tokenize(handle.readline):
                if token.type != tokenize.COMMENT:
                    continue
                if not CYRILLIC_RE.search(token.string):
                    continue

                lineno = token.start[0]
                if lineno in seen_lines:
                    continue
                seen_lines.add(lineno)

                line_text = lines[lineno - 1] if 0 <= lineno - 1 < len(lines) else token.string
                matches.append((lineno, line_text))
        except tokenize.TokenError as exc:
            print(f"[TOKEN ERROR] {py_file}: {exc}")

    return matches


def main() -> None:
    if not ROOT_DIR.exists():
        print(f"Directory not found: {ROOT_DIR}")
        return

    total_found = 0

    for py_file in sorted(ROOT_DIR.rglob("*.py")):
        hits = check_file(py_file)
        if not hits:
            continue

        print(f"\n{py_file}:")
        for lineno, line_text in hits:
            total_found += 1
            print(f"  {lineno}: {line_text}")

    print(f"\nDone. Russian comments found: {total_found}")


if __name__ == "__main__":
    main()