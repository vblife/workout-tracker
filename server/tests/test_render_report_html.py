import ast
import glob
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import render_report_html as r
import render_timer_html as rt


class RenderReportHtmlTest(unittest.TestCase):
    def test_injects_before_first_script_and_escapes(self):
        tpl = "<html><body><p>x</p><script>app()</script></body></html>"
        data = {"note": "</script><!-- 练 & <b>", "n": 3}
        out = r.render(data, tpl)
        inject_end = out.index("<script>app()")
        head = out[:inject_end]
        self.assertTrue(head.startswith("<html><body><p>x</p><script>window.openai={toolOutput:"))
        payload = head[len("<html><body><p>x</p><script>window.openai={toolOutput:"):-len("};</script>")]
        self.assertNotIn("<", payload)
        self.assertNotIn(">", payload)
        self.assertIn("练", payload)
        self.assertEqual(json.loads(payload), data)
        self.assertEqual(out.count("</script>"), 2)

    def test_real_template_renders(self):
        with open(r.DEFAULT_TEMPLATE, encoding="utf-8") as f:
            out = r.render({"period": "week"}, f.read())
        self.assertIn("window.openai={toolOutput:", out)

    def test_template_without_script_raises(self):
        with self.assertRaises(ValueError):
            r.render({}, "<html></html>")

    def test_inject_markers_have_single_source_of_truth(self):
        self.assertIs(rt.INJECT_PREFIX, r.INJECT_PREFIX)
        self.assertIs(rt.INJECT_SUFFIX, r.INJECT_SUFFIX)
        server_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        duplicates = []
        for path in sorted(glob.glob(os.path.join(server_dir, "*.py"))):
            if os.path.basename(path) == "render_report_html.py":
                continue
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), filename=path)
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Assign)
                    and any(
                        isinstance(val, ast.Constant)
                        and isinstance(val.value, str)
                        and "window.openai={toolOutput:" in val.value
                        for val in ast.walk(node.value)
                    )
                ):
                    duplicates.append(f"{os.path.basename(path)}:{node.lineno}")
        self.assertEqual(
            duplicates,
            [],
            "Import INJECT_PREFIX / INJECT_SUFFIX from render_report_html instead of duplicating the marker literal:\n  "
            + "\n  ".join(duplicates),
        )

    def test_server_modules_have_no_unused_top_level_imports(self):
        server_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        unused = []
        for path in sorted(glob.glob(os.path.join(server_dir, "*.py"))):
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), filename=path)
            imported = {}
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imported[alias.asname or alias.name.split(".")[0]] = node.lineno
                elif isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if alias.name != "*":
                            imported[alias.asname or alias.name] = node.lineno
            used = {
                node.id
                for node in ast.walk(tree)
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
            }
            for name, lineno in sorted(imported.items(), key=lambda x: x[1]):
                if name not in used:
                    unused.append(f"server/{os.path.basename(path)}:{lineno}: unused import '{name}'")
        self.assertEqual(
            unused,
            [],
            "Remove unused top-level imports in server/*.py:\n  " + "\n  ".join(unused),
        )


if __name__ == "__main__":
    unittest.main()
