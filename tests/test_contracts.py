from copy import deepcopy
from dataclasses import fields, replace
import json
from pathlib import Path

from _support import IsolatedRepositoryTest

from codex_flow.config import load_config
from codex_flow.contracts import ApprovalInputs, parse_plan, plan_hash


def sample_plan():
    return {
        "version": 1,
        "requirements": [{"id": "R1", "description": "Deliver the module"}],
        "groups": [{"id": "G1"}],
        "tasks": [{
            "id": "T1", "parent_group": "G1", "description": "Add the module",
            "write_scopes": ["src\\Module.py"], "interface_contracts": ["export main()"],
            "criterion_ids": ["C1"], "check_ids": ["K1"], "skills": ["tdd"],
            "resources": ["fixture"], "priority": 2, "risk": "medium",
        }],
        "criteria": [{"id": "C1", "requirement_id": "R1", "description": "Test passes"}],
        "checks": [{
            "id": "K1", "argv": ["python", "-m", "unittest", ""], "cwd": "src",
            "criterion_ids": ["C1"], "resources": ["test-port"], "timeout_seconds": 20,
            "replay_safe": True, "environment": ["TEST_MODE"], "provisioning": "test fixtures",
        }],
    }


class PlanTests(IsolatedRepositoryTest):
    def setUp(self):
        super().setUp()
        self.config = load_config(self.repo, {})
        self.payload = sample_plan()

    def test_parse_plan_produces_typed_normalized_contracts(self):
        plan = parse_plan(self.payload, self.config)
        task, = plan.tasks
        group, = plan.groups
        check, = plan.checks
        self.assertEqual(task.parent_group, group.id)
        self.assertEqual(task.write_scopes, (Path("src/module.py"),))
        self.assertEqual(task.interface_contracts, ("export main()",))
        self.assertEqual(task.criterion_ids, ("C1",))
        self.assertEqual(task.check_ids, ("K1",))
        self.assertEqual(check.cwd, Path("src"))
        self.assertEqual(check.argv, ("python", "-m", "unittest", ""))
        self.assertEqual(check.timeout_seconds, 20)
        self.assertEqual(check.environment, ("TEST_MODE",))
        self.assertTrue(check.replay_safe)

    def test_default_executable_cap_ignores_group_nodes(self):
        self.payload["tasks"] = [
            {**self.payload["tasks"][0], "id": f"task-{index}"} for index in range(200)
        ]
        plan = parse_plan(self.payload, self.config)
        self.assertEqual(len(plan.tasks), 200)
        self.assertEqual(len(plan.groups), 1)
        self.payload["tasks"].append({**self.payload["tasks"][0], "id": "too-many"})
        with self.assertRaises(ValueError):
            parse_plan(self.payload, self.config)

    def test_total_graph_cap_counts_groups(self):
        config = load_config(self.repo, {"budget": {"max_graph_nodes": 2}})
        self.payload["groups"].append({"id": "G2", "parent_group": "G1"})
        with self.assertRaises(ValueError):
            parse_plan(self.payload, config)

    def test_dependency_and_group_cycles_are_rejected(self):
        cycle_tasks = deepcopy(self.payload)
        cycle_tasks["tasks"][0]["dependencies"] = ["T2"]
        cycle_tasks["tasks"].append({
            **cycle_tasks["tasks"][0], "id": "T2", "dependencies": ["T1"],
        })
        cycle_groups = deepcopy(self.payload)
        cycle_groups["groups"][0]["parent_group"] = "G2"
        cycle_groups["groups"].append({"id": "G2", "parent_group": "G1"})
        for payload in [cycle_tasks, cycle_groups]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                parse_plan(payload, self.config)

    def test_malformed_or_dangling_graph_ids_are_rejected(self):
        for section, field, value in [
            ("tasks", "id", "T/1"), ("tasks", "id", "G1"),
            ("tasks", "parent_group", "missing"), ("tasks", "dependencies", ["missing"]),
            ("tasks", "criterion_ids", ["missing"]), ("tasks", "check_ids", ["missing"]),
            ("criteria", "requirement_id", "missing"), ("checks", "criterion_ids", ["missing"]),
        ]:
            with self.subTest(section=section, field=field, value=value), self.assertRaises(ValueError):
                payload = deepcopy(self.payload)
                payload[section][0][field] = value
                parse_plan(payload, self.config)

    def test_unchecked_requirements_and_criteria_are_rejected(self):
        unchecked_requirement = deepcopy(self.payload)
        unchecked_requirement["requirements"].append({"id": "R2", "description": "Verify filters"})
        missing_check = deepcopy(self.payload)
        missing_check["tasks"][0]["check_ids"] = []
        for payload in [unchecked_requirement, missing_check]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                parse_plan(payload, self.config)

    def test_explicit_manual_criterion_is_allowed_without_command(self):
        self.payload["criteria"][0]["manual"] = True
        self.payload["checks"] = []
        self.payload["tasks"][0]["check_ids"] = []
        plan = parse_plan(self.payload, self.config)
        self.assertTrue(plan.criteria[0].manual)
        self.assertEqual(plan.tasks[0].check_ids, ())

    def test_write_scopes_reject_unsafe_windows_paths(self):
        for path in ["../escape", "src\\..\\escape", "C:drive-relative", "C:\\abs",
                     "\\\\server\\share", "/outside", "src/aux.txt", "src/file:stream",
                     "src/COM².txt", "src/file. ", "src/*.py"]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.payload["tasks"][0]["write_scopes"] = [path]
                parse_plan(self.payload, self.config)

    def test_check_accepts_argv_and_worktree_relative_cwd_only(self):
        for setting, value in [
            ("argv", "python -m unittest"), ("argv", []), ("argv", [""]),
            ("argv", ["python", "nul\x00byte"]), ("cwd", "../outside"),
            ("timeout_seconds", 601), ("timeout_seconds", False),
        ]:
            with self.subTest(setting=setting), self.assertRaises(ValueError):
                payload = deepcopy(self.payload)
                payload["checks"][0][setting] = value
                parse_plan(payload, self.config)

    def test_plan_cannot_grant_its_own_tool_or_approval_authority(self):
        self.payload["tasks"][0]["tools"] = ["publish"]
        with self.assertRaises(ValueError):
            parse_plan(self.payload, self.config)
        config = load_config(self.repo, {"policy": {"allowed_tools": ["publish"]}})
        self.assertEqual(parse_plan(self.payload, config).tasks[0].tools, ("publish",))
        self.payload["baseline_fingerprint"] = "planner-assertion"
        with self.assertRaises(ValueError):
            parse_plan(self.payload, config)

    def test_approval_hash_binds_plan_and_each_controller_input(self):
        inputs = ApprovalInputs("baseline", "policy", "checks", "routing", "instructions", "skills", "config")
        original = plan_hash(parse_plan(self.payload, self.config), inputs)
        self.assertRegex(original, r"^[a-f0-9]{64}$")
        for field in fields(inputs):
            with self.subTest(field=field.name):
                self.assertNotEqual(
                    original, plan_hash(parse_plan(self.payload, self.config), replace(inputs, **{field.name: "changed"})),
                )
        for section, field, value in [
            ("tasks", "write_scopes", ["src/other.py"]),
            ("checks", "argv", ["python", "-m", "different"]),
            ("tasks", "risk", "high"),
        ]:
            with self.subTest(field=field):
                payload = deepcopy(self.payload)
                payload[section][0][field] = value
                self.assertNotEqual(original, plan_hash(parse_plan(payload, self.config), inputs))

    def test_display_changes_and_json_layout_do_not_change_approval_hash(self):
        inputs = ApprovalInputs("baseline", "policy", "checks", "routing", "instructions", "skills", "config")
        self.payload["display"] = {"markdown": "# First view"}
        first = parse_plan(self.payload, self.config)
        self.payload["display"] = {"markdown": "## Reformatted\n\nNext line"}
        reordered = json.loads(json.dumps(self.payload, sort_keys=True, indent=2))
        second = parse_plan(reordered, self.config)
        self.assertEqual(plan_hash(first, inputs), plan_hash(second, inputs))
