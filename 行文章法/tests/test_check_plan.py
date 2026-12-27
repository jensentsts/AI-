"""Exercise the same graph and replay functions as the CLI on the published plan."""

import json
import sys
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "narrative-dag"
sys.path.insert(0, str(SKILL / "scripts"))
from check_plan import check_graph, replay, unique_keys


class PlanTests(unittest.TestCase):
    def setUp(self):
        example = (SKILL / "references/queue.json").read_text(encoding="utf-8")
        self.plan = json.loads(example, object_pairs_hook=unique_keys)
        self.steps = self.plan["steps"]

    def play(self):
        graph, _ = check_graph(self.plan)
        return replay(self.plan, graph)

    def test_published_plan(self):
        order, states = self.play()
        self.assertEqual(order, ["N1", "N2", "N3", "N4"])
        self.assertEqual(states, {"Q": "6 人", "W": "3 个"})

    def test_graph_before_outline(self):
        del self.plan["steps"]
        graph, order = check_graph(self.plan)
        for key, needs in graph.items():
            for dep in needs:
                self.assertLess(order.index(dep), order.index(key))

    def test_other_valid_topological_order(self):
        self.steps[3]["teach"], self.steps[4]["teach"] = "N4", "N3"
        self.steps[4]["uses"] = ["N1", "N2", "N4"]
        self.assertEqual(self.play()[0][-2:], ["N4", "N3"])

    def test_duplicate_json_key(self):
        with self.assertRaises(ValueError):
            json.loads('{"N1":1,"N1":2}', object_pairs_hook=unique_keys)

    def test_unreachable_cycle_and_self_reference(self):
        self.plan["nodes"]["X"] = {"text": "额外分支", "needs": ["X"]}
        with self.assertRaisesRegex(ValueError, "X → X"):
            check_graph(self.plan)
        self.plan["nodes"]["X"]["needs"] = ["Y"]
        self.plan["nodes"]["Y"] = {"text": "相互定义", "needs": ["X"]}
        with self.assertRaisesRegex(ValueError, "X → Y → X|Y → X → Y"):
            check_graph(self.plan)

    def test_invalid_prerequisites(self):
        for needs in ([], ["Z"], ["K1", "K1"]):
            with self.subTest(needs=needs), self.assertRaises(ValueError):
                self.plan["nodes"]["N1"]["needs"] = needs
                check_graph(self.plan)

    def test_missing_prior_test(self):
        del self.plan["k0"]["K1"]["test"]
        with self.assertRaisesRegex(ValueError, "K1.test"):
            check_graph(self.plan)

    def test_island(self):
        self.plan["targets"] = ["N3"]
        with self.assertRaisesRegex(ValueError, "N4"):
            check_graph(self.plan)

    def test_cannot_use_what_the_step_teaches(self):
        self.steps[0]["uses"].append("N1")
        with self.assertRaisesRegex(ValueError, "提前调用.*N1"):
            self.play()

    def test_prerequisite_must_come_first(self):
        self.steps[0]["teach"] = "N3"
        with self.assertRaisesRegex(ValueError, "N3.*N1.*N2"):
            self.play()

    def test_object_initial_knowledge(self):
        self.plan["objects"]["W"]["needs"] = ["N2"]
        with self.assertRaisesRegex(ValueError, "W.*N2"):
            self.play()

    def test_state_held_during_absence(self):
        self.steps[3]["changes"]["Q"]["from"] = "6 人"
        with self.assertRaisesRegex(ValueError, "Q.*8 人"):
            self.play()

    def test_missing_cause_or_mechanism(self):
        for field in ("cause", "via"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                self.steps[4]["changes"]["Q"][field] = " "
                self.play()
            self.steps[4]["changes"]["Q"][field] = "补全"

    def test_untracked_focus(self):
        self.steps[2]["focus"] = "Q"
        with self.assertRaisesRegex(ValueError, "焦点 Q"):
            self.play()

    def test_cut_requires_bridge(self):
        self.steps[2].update(on=[], focus="N2")
        with self.assertRaisesRegex(ValueError, "无交集"):
            self.play()
        self.steps[2]["bridge"] = "顺着盖章声切到两叠刚领回的卡片，数一数一共有几张。"
        self.play()

    def test_interrupt_limit(self):
        self.plan["max_depth"] = 0
        with self.assertRaisesRegex(ValueError, "深度"):
            self.play()

    def test_nested_returns_must_be_lifo(self):
        self.plan["max_depth"] = 2
        self.steps[1]["enter"] = "N3"
        self.steps[4]["resume"] = "N3"
        self.play()
        self.steps[3]["resume"] = "N3"
        with self.assertRaisesRegex(ValueError, "出栈顺序"):
            self.play()

    def test_resume_requires_new_knowledge(self):
        self.steps[3]["uses"].remove("N2")
        with self.assertRaisesRegex(ValueError, "未使用插叙结果 N2"):
            self.play()

    def test_resume_requires_saved_focus(self):
        self.steps[3].update(on=["W"], focus="W", changes={})
        with self.assertRaisesRegex(ValueError, "原焦点 Q"):
            self.play()

    def test_missing_return(self):
        self.steps[3].pop("resume")
        with self.assertRaisesRegex(ValueError, "偏离插叙"):
            self.play()
        del self.steps[3:]
        with self.assertRaisesRegex(ValueError, "未返回主线"):
            self.play()

    def test_unfinished_plan(self):
        self.steps.pop()
        with self.assertRaisesRegex(ValueError, "N4"):
            self.play()


if __name__ == "__main__":
    unittest.main()
