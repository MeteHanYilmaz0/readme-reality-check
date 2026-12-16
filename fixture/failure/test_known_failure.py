"""A deliberate test-only failure for the README checker; not a PatchProof release defect."""
import unittest


class ExpectedNegativeFixture(unittest.TestCase):
    def test_intentional_failure_for_reporting(self):
        self.assertEqual("expected-demo-result", "intentional-negative-fixture")
