# check_indent_depth.py
from __future__ import annotations

import ast
from pathlib import Path

ROOT_DIR = Path("System")
SPACES_PER_TAB = 4
MAX_REDUCIBLE_TABS = 2  # выводить строки, где лишних табов > этого значения
COUNT_NESTED_DEF_AS_MANDATORY = False


def line_indent_tabs(line: str) -> float:
    leading = line[: len(line) - len(line.lstrip(" \t"))]
    return leading.count("\t") + leading.count(" ") / SPACES_PER_TAB


def leading_bytes_count(line: str) -> int:
    return len(line[: len(line) - len(line.lstrip(" \t"))].encode("utf-8"))


class DepthVisitor(ast.NodeVisitor):
    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        self.class_depth = 0
        self.func_depth = 0
        self.findings: list[tuple[int, float, float, str]] = []

    def mandatory_tabs(self, is_header: bool = False) -> int:
        if is_header:
            if self.func_depth == 0:
                return self.class_depth
            if COUNT_NESTED_DEF_AS_MANDATORY:
                return self.class_depth + self.func_depth
            return self.class_depth + 1

        if self.func_depth == 0:
            return self.class_depth
        if COUNT_NESTED_DEF_AS_MANDATORY:
            return self.class_depth + self.func_depth
        return self.class_depth + 1

    def check_stmt(self, node: ast.stmt, is_header: bool = False) -> None:
        line_idx = node.lineno - 1
        if not (0 <= line_idx < len(self.lines)):
            return

        line = self.lines[line_idx]
        # Пропускаем inline-инструкции вида `if x: return` (где col_offset больше отступа строки)
        if node.col_offset != leading_bytes_count(line):
            return

        raw_tabs = line_indent_tabs(line)
        reducible = raw_tabs - self.mandatory_tabs(is_header=is_header)

        if reducible > MAX_REDUCIBLE_TABS:
            self.findings.append((node.lineno, reducible, raw_tabs, line.strip()))

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.check_stmt(node, is_header=True)
        self.class_depth += 1
        for stmt in node.body:
            self.visit(stmt)
        self.class_depth -= 1

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.check_stmt(node, is_header=True)
        self.func_depth += 1
        for stmt in node.body:
            self.visit(stmt)
        self.func_depth -= 1

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.check_stmt(node, is_header=True)
        self.func_depth += 1
        for stmt in node.body:
            self.visit(stmt)
        self.func_depth -= 1

    def generic_visit(self, node: ast.AST) -> None:
        if isinstance(node, ast.stmt):
            self.check_stmt(node)
        super().generic_visit(node)


def main() -> None:
    if not ROOT_DIR.exists():
        print(f"Directory not found: {ROOT_DIR}")
        return

    total_issues = 0

    for py_file in sorted(ROOT_DIR.rglob("*.py")):
        source = py_file.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(source, filename=str(py_file))
        except SyntaxError as exc:
            print(f"[SYNTAX ERROR] {py_file}:{exc.lineno}: {exc.msg}")
            continue

        visitor = DepthVisitor(source.splitlines())
        visitor.visit(tree)

        if not visitor.findings:
            continue

        print(f"\n{py_file} (max extra tabs: {max(f[1] for f in visitor.findings):g}):")
        for lineno, reducible, raw_tabs, preview in visitor.findings:
            total_issues += 1
            print(f"  L{lineno:<4} extra={reducible:g} (raw={raw_tabs:g}) | {preview}")

    print(f"\nDone. Lines exceeding {MAX_REDUCIBLE_TABS} extra tabs: {total_issues}")


if __name__ == "__main__":
    main()