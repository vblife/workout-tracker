"""Lint + behavior tests preventing Python booleans from passing as int/float inputs."""
import ast
import glob
import os
import sys
import tempfile
import unittest

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, SERVER_DIR)

import core
import db as dbm
import goals
import workouts


def _type_names(node):
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, ast.Tuple):
        names = set()
        for elt in node.elts:
            names.update(_type_names(elt))
        return names
    return set()


class NumericValidationTest(unittest.TestCase):
    def test_no_raw_isinstance_int_checks_in_server(self):
        """Enforce validate.is_int / validate.is_num so isinstance(True, int) bugs cannot recur."""
        violations = []
        for path in sorted(glob.glob(os.path.join(SERVER_DIR, "*.py"))):
            if os.path.basename(path) == "validate.py":
                continue
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), filename=path)
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "isinstance"
                    and len(node.args) == 2
                    and "int" in _type_names(node.args[1])
                ):
                    rel = os.path.relpath(path, os.path.dirname(SERVER_DIR))
                    violations.append(f"{rel}:{node.lineno}: {ast.unparse(node)}")
        self.assertEqual(
            violations,
            [],
            "Use validate.is_int(x) or validate.is_num(x) instead of isinstance(x, int/(int, float)) "
            "so Python booleans cannot slip through as numbers:\n  " + "\n  ".join(violations),
        )

    def test_booleans_rejected_across_numeric_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = dbm.connect(os.path.join(tmp, "workout.db"))
            self.addCleanup(c.close)

            with self.assertRaises(core.UserError):
                core.update_settings(c, {"bodyweight": True})
            with self.assertRaises(core.UserError):
                core.update_settings(c, {"maintenance_kcal": True})
            with self.assertRaises(core.UserError):
                core.update_settings(c, {"hiit_defaults": {
                    "work_duration_s": True, "rest_duration_s": 20, "rounds": 10, "warmup_s": 0, "cooldown_s": 0,
                }})
            with self.assertRaises(core.UserError):
                core._lookup_exercise(c, True)
            with self.assertRaises(core.UserError):
                core.log_sets(c, [{"exercise": "squat", "reps": 5}], planned_duration_min=True)

            bad_reps = core.log_sets(c, [{"exercise": "squat", "reps": True}])
            self.assertEqual(bad_reps["status"], "needs_confirmation")
            bad_weight = core.log_sets(c, [{"exercise": "squat", "reps": 5, "weight": True}])
            self.assertEqual(bad_weight["status"], "needs_confirmation")

            logged = core.log_sets(c, [{"exercise": "squat", "reps": 5, "weight": 100}])
            set_id = logged["logged"][0]["set_id"]
            with self.assertRaises(core.UserError):
                core.update_set(c, set_id, reps=True)

            with self.assertRaises(core.UserError):
                core.hiit_config(rounds=True)
            with self.assertRaises(core.UserError):
                core.hiit_config(rounds=5, segments=[{"kind": "work", "seconds": True}])
            with self.assertRaises(core.UserError):
                core.hiit_config(rounds=5, warmup_s=True)

            with self.assertRaises(core.UserError):
                core.log_activity(c, "run", True)
            act = core.log_activity(c, "run", 20)
            with self.assertRaises(core.UserError):
                core.update_activity(c, act["session_id"], True)

            workouts.finish_workout(c)
            with self.assertRaises(core.UserError):
                workouts.start_workout(c, mode="conversational_plan", planned_duration_min=True)

            g = goals.create_goal(
                c, domain="nutrition", period="day", metric="protein_g",
                semantics="minimum", target_value=140, unit="g", effective_start_date="2026-10-01",
            )
            with self.assertRaises(core.UserError):
                goals.update_goal(c, g["goal_id"], display_precision=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
