"""A saved delivery plan must never replace resources or touch the database stack."""

import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "delivery_tf", Path(__file__).parents[1] / "tf.py"
)
delivery_tf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(delivery_tf)


class PlanGuardTest(unittest.TestCase):
    def change(self, address, actions):
        return {
            "resource_changes": [{"address": address, "change": {"actions": actions}}]
        }

    def test_accepts_delivery_update(self):
        plan = self.change('google_pubsub_subscription.push["commands"]', ["update"])
        self.assertEqual(len(delivery_tf.check_plan(plan)), 1)

    def test_rejects_unrelated_creation(self):
        with self.assertRaises(ValueError):
            delivery_tf.check_plan(
                self.change("google_sql_database_instance.db", ["create"])
            )

    def test_rejects_deletion_and_replacement(self):
        for actions in (["delete"], ["delete", "create"], ["create", "delete"]):
            with self.subTest(actions=actions), self.assertRaises(ValueError):
                delivery_tf.check_plan(
                    self.change("google_pubsub_subscription.dlq", actions)
                )

    def test_accepts_empty_plan(self):
        self.assertEqual(delivery_tf.check_plan({"resource_changes": []}), [])


if __name__ == "__main__":
    unittest.main()
