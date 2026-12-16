import unittest
from shipping import free_shipping

class ShippingTests(unittest.TestCase):
    def test_below_threshold(self):
        self.assertFalse(free_shipping(499))

    def test_above_threshold(self):
        self.assertTrue(free_shipping(501))
