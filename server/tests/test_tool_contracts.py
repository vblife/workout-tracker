"""Contract tests enforcing alignment between MCP TOOLS schemas, call_tool dispatch, and domain functions."""
import ast
import importlib.util
import inspect
import os
import sys
import tempfile
import unittest

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, SERVER_DIR)

import coach
import core
import goals
import nutrition
import profile
import reports
import routines
import workouts

_spec = importlib.util.spec_from_file_location("workout_mcp_server_contracts", os.path.join(SERVER_DIR, "server.py"))
mcp_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mcp_server)

DOMAIN_MODULES = {
    "core": core,
    "coach": coach,
    "reports": reports,
    "workouts": workouts,
    "routines": routines,
    "goals": goals,
    "profile": profile,
    "nutrition": nutrition,
}


def _call_tool_branches():
    with open(os.path.join(SERVER_DIR, "server.py"), encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "call_tool")
    branches = {}
    for stmt in fn.body:
        if isinstance(stmt, ast.If) and isinstance(stmt.test, ast.Compare):
            if isinstance(stmt.test.left, ast.Name) and stmt.test.left.id == "name":
                tool_name = stmt.test.comparators[0].value
                branches[tool_name] = stmt
    return fn, branches


class ToolContractTest(unittest.TestCase):
    def test_tools_list_and_call_tool_are_one_to_one(self):
        schema_names = [tool["name"] for tool in mcp_server.TOOLS]
        self.assertEqual(len(schema_names), len(set(schema_names)), "duplicate tool name in server.TOOLS")
        _, branches = _call_tool_branches()
        self.assertEqual(
            set(schema_names),
            set(branches),
            "server.TOOLS and server.call_tool() must define the exact same tool set",
        )

    def test_schema_properties_are_forwarded_and_accepted_by_domain_functions(self):
        _, branches = _call_tool_branches()
        for tool in mcp_server.TOOLS:
            name = tool["name"]
            schema = tool["inputSchema"]
            props = set(schema.get("properties", {}).keys())
            required = set(schema.get("required", []))
            self.assertFalse(schema.get("additionalProperties", True), f"{name}: set additionalProperties=False")
            self.assertTrue(
                required.issubset(props),
                f"{name}: required keys {sorted(required - props)} missing from inputSchema.properties",
            )

            stmt = branches[name]
            ret = next(node for node in stmt.body if isinstance(node, ast.Return))
            call = ret.value
            self.assertIsInstance(call, ast.Call, f"{name}: call_tool branch must return a domain call")
            mod_name = call.func.value.id
            fn_name = call.func.attr
            fn = getattr(DOMAIN_MODULES[mod_name], fn_name)
            sig = inspect.signature(fn)
            params = [p for p in sig.parameters.values() if p.name != "c"]
            param_names = {p.name for p in params}
            has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
            uses_star_a = any(kw.arg is None for kw in call.keywords)

            keys_used = set()
            for node in ast.walk(stmt):
                if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "a":
                    if isinstance(node.slice, ast.Constant):
                        keys_used.add(node.slice.value)
                elif (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "a"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                ):
                    keys_used.add(node.args[0].value)

            if not uses_star_a:
                dropped = sorted(props - keys_used)
                self.assertEqual(
                    dropped,
                    [],
                    f"server/server.py:call_tool drops inputSchema properties for '{name}': {dropped}. "
                    f"Forward all schema properties to {mod_name}.{fn_name}() (prefer **a).",
                )
            elif not has_var_kw:
                extra = sorted(props - param_names)
                self.assertEqual(
                    extra,
                    [],
                    f"server/server.py:TOOLS declares properties for '{name}' not accepted by "
                    f"{mod_name}.{fn_name}{sig}: {extra}",
                )

    def test_call_tool_does_not_mutate_arguments_dict(self):
        fn, _ = _call_tool_branches()
        mutating_methods = {"pop", "popitem", "clear", "update", "setdefault"}
        violations = []
        for node in ast.walk(fn):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "a"
                and node.func.attr in mutating_methods
            ):
                violations.append(f"line {node.lineno}: a.{node.func.attr}(...)")
            elif isinstance(node, ast.Delete):
                for target in node.targets:
                    if isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name) and target.value.id == "a":
                        violations.append(f"line {node.lineno}: del a[...]")
        self.assertEqual(
            violations,
            [],
            f"server/server.py:call_tool must not mutate caller arguments dict: {violations}. "
            "Pass **a or copy instead of mutating a.",
        )

    def test_log_sets_forwards_session_weight_and_planned_duration_over_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = mcp_server.Server(os.path.join(tmp, "workout.db"))
            self.addCleanup(server.c.close)
            res = server.handle({
                "method": "tools/call",
                "params": {
                    "name": "log_sets",
                    "arguments": {
                        "sets": [{"exercise": "squat", "reps": 5, "weight": 100, "unit": "lb"}],
                        "performed_at": "2026-10-01T08:00:00Z",
                        "session_weight": 200,
                        "weight_unit": "lb",
                        "planned_duration_min": 45,
                    },
                },
            })
            self.assertFalse(res.get("isError", False), res)
            sc = res["structuredContent"]
            estimate = sc["calorie_estimate"]
            self.assertAlmostEqual(estimate["weight_kg"], 90.72, places=2)
            self.assertEqual(estimate["duration_min"], 45)
            self.assertNotIn("fallback body weight", " ".join(estimate["assumptions"]))

    def test_update_goal_does_not_mutate_caller_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = mcp_server.Server(os.path.join(tmp, "workout.db"))
            self.addCleanup(server.c.close)
            created = mcp_server.call_tool(server.c, "create_goal", {
                "domain": "nutrition",
                "period": "day",
                "metric": "protein_g",
                "semantics": "minimum",
                "target_value": 140,
                "unit": "g",
                "effective_start_date": "2026-10-01",
            })
            args = {"goal_id": created["goal_id"], "target_value": 150}
            mcp_server.call_tool(server.c, "update_goal", args)
            self.assertEqual(args, {"goal_id": created["goal_id"], "target_value": 150})
            second = mcp_server.call_tool(server.c, "update_goal", args)
            self.assertEqual(second["target_value"], 150)


if __name__ == "__main__":
    unittest.main(verbosity=2)
