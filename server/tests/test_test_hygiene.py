"""Structural guards for server/tests so tests cannot be silently skipped."""
import ast
import glob
import os
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(TESTS_DIR, "..", ".."))


def _is_main_guard(node):
    if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
        return False
    cmp = node.test
    if len(cmp.ops) != 1 or not isinstance(cmp.ops[0], ast.Eq) or len(cmp.comparators) != 1:
        return False
    left, right = cmp.left, cmp.comparators[0]
    pair = (left, right)
    return any(
        isinstance(a, ast.Name) and a.id == "__name__" and isinstance(b, ast.Constant) and b.value == "__main__"
        for a, b in (pair, pair[::-1])
    )


def find_main_guard_violations(source, label):
    tree = ast.parse(source, filename=label)
    violations = []
    for idx, stmt in enumerate(tree.body):
        if _is_main_guard(stmt) and idx != len(tree.body) - 1:
            trailing = [
                getattr(s, "name", type(s).__name__)
                for s in tree.body[idx + 1:]
            ]
            violations.append(
                f"{label}:{stmt.lineno}: if __name__ == '__main__' must be the last top-level statement "
                f"(found trailing definitions: {', '.join(trailing)})"
            )
    return violations


def find_duplicate_test_methods(source, label):
    tree = ast.parse(source, filename=label)
    violations = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        seen = {}
        for item in node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test_"):
                if item.name in seen:
                    violations.append(
                        f"{label}:{item.lineno}: duplicate method {node.name}.{item.name} "
                        f"(first defined at line {seen[item.name]})"
                    )
                seen[item.name] = item.lineno
    return violations


class TestHygieneTest(unittest.TestCase):
    def test_main_guard_is_last_statement_in_all_test_files(self):
        violations = []
        for path in sorted(glob.glob(os.path.join(TESTS_DIR, "test_*.py"))):
            rel = os.path.relpath(path, REPO_ROOT)
            with open(path, encoding="utf-8") as handle:
                violations.extend(find_main_guard_violations(handle.read(), rel))
        self.assertEqual(
            violations,
            [],
            "Move `if __name__ == '__main__':` to the bottom of the test file so direct file runs execute all tests:\n  "
            + "\n  ".join(violations),
        )

    def test_no_duplicate_test_methods_in_same_class(self):
        violations = []
        for path in sorted(glob.glob(os.path.join(TESTS_DIR, "test_*.py"))):
            rel = os.path.relpath(path, REPO_ROOT)
            with open(path, encoding="utf-8") as handle:
                violations.extend(find_duplicate_test_methods(handle.read(), rel))
        self.assertEqual(
            violations,
            [],
            "Rename duplicate test methods so earlier tests are not silently overwritten:\n  "
            + "\n  ".join(violations),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
