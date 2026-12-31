"""Offline examples for the local NSE cash-equity fee schedule."""
import unittest

from paper_charges import estimate_round_trip, session_charges


class ChargeTests(unittest.TestCase):
    def test_zerodha_intraday_example_and_per_order_cap(self):
        buy, sell = session_charges([(500, 100), (-500, 105)])
        self.assertEqual((buy.stt, sell.stt), (0, 13))
        self.assertEqual((buy.brokerage, sell.brokerage), (15, 15.75))
        self.assertEqual((buy.dp, sell.dp, sell.stamp), (0, 0, 0))
        self.assertEqual(buy.stamp, 1.5)
        self.assertEqual(session_charges([(1000, 100), (-1, 105)])[0].brokerage, 20)

    def test_sale_first_and_partial_matching(self):
        sale, buy, second = session_charges([(-50, 100), (25, 100), (-20, 100)])
        self.assertEqual([t.intraday_quantity for t in (sale, buy, second)], [25, 25, 0])
        self.assertEqual((sale.dp, second.dp), (15.34, 0))
        self.assertEqual(sale.brokerage, 1.5)
        self.assertEqual(second.brokerage, 0)
        self.assertEqual(session_charges([(-10, 100), (10, 101)])[0].dp, 0)

    def test_delivery_and_intraday_returns_at_unchanged_quote(self):
        delivery = estimate_round_trip(100, 100, 100, False)
        self.assertEqual(delivery["buy_charges"]["total"], 11.88)
        self.assertEqual(delivery["sell_charges"]["total"], 25.72)
        self.assertEqual(delivery["net_profit_inr"], -77.60)
        intraday = estimate_round_trip(100, 100, 100, True)
        self.assertEqual(intraday["sell_charges"]["dp"], 0)
        self.assertEqual(intraday["net_profit_inr"], -51.14)

    def test_research_input_validation(self):
        for quantity, price in [(0, 100), (1.5, 100), (True, 100), (1, float("nan")), (1, -1)]:
            with self.assertRaises(ValueError):
                estimate_round_trip(quantity, 100, price, False)
