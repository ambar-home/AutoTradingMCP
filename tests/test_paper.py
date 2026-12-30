"""Offline regression checks. Run with uv run python -m unittest discover -s tests."""
import json
import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values


class PaperTradingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        directory = Path(folder.name)
        cwd = Path.cwd()
        os.chdir(directory)
        self.addCleanup(os.chdir, cwd)
        self.enterContext(patch.dict(os.environ, {"ZERODHA_API_KEY": "testkey", "ZERODHA_ACCESS_TOKEN": ""}))
        import market
        import database
        from accounts import Account
        import zerodha_login
        self.market = market
        self.login = zerodha_login
        self.env = directory / ".env"
        self.enterContext(patch.object(market, "ENV_FILE", self.env))
        self.enterContext(patch.object(zerodha_login, "ENV_FILE", self.env))
        self.enterContext(patch.object(database, "DB", str(directory / "test.db")))
        database.initialize_database()
        self.enterContext(patch.object(market, "DB", database.DB))
        self.enterContext(patch.object(market, "WATCHLIST", ("NSE:INFY", "NSE:TCS")))
        self.enterContext(patch("accounts.WATCHLIST", market.WATCHLIST))
        self.enterContext(patch.object(market, "is_market_open", return_value=True))
        self.http = self.enterContext(patch("requests.sessions.Session.request"))
        self.http.return_value.status_code = 200
        self.env.write_text("ZERODHA_API_KEY=testkey\nZERODHA_API_SECRET=testsecret\nZERODHA_ACCESS_TOKEN=testsession\n")
        self.enterContext(patch("accounts.ENV_FILE", self.env))
        for key in list(os.environ):
            if key == "INITIAL_BALANCE" or key.startswith("INITIAL_BALANCE_"):
                os.environ.pop(key)
        self.account = Account.get("warren")

    def test_initial_balance_and_persisted_cash(self):
        self.assertEqual(self.account.balance, 10000)
        self.env.write_text("INITIAL_BALANCE=25000.50\nINITIAL_BALANCE_WARREN=30000\n")
        self.assertEqual(self.account.get("warren").balance, 10000)
        self.assertEqual(self.account.get("ray").balance, 25000.50)
        self.account.reset("fixture")
        self.assertEqual(self.account.get("Warren").balance, 30000)
        self.env.write_text("INITIAL_BALANCE=50000\n")
        self.assertEqual(self.account.get("warren").balance, 30000)
        self.assertEqual(self.account.get("ray").balance, 25000.50)

    def test_docker_starting_capital_sync_preserves_legacy_trades(self):
        from accounts import sync_starting_balances
        from database import read_account, write_account

        self.quotes(100)
        self.account.buy_shares("INFY", 1, "fixture")
        self.account.sell_shares("INFY", 1, "fixture")
        self.account.buy_shares("INFY", 2, "fixture")
        legacy = read_account("warren")
        del legacy["starting_capital"]
        write_account("warren", legacy)
        ray = self.account.get("ray")
        self.env.write_text("INITIAL_BALANCE=25000\nINITIAL_BALANCE_WARREN=30000\n")

        self.assertEqual(sync_starting_balances(), 2)
        self.assertEqual(sync_starting_balances(), 0)
        warren = read_account("warren")
        self.assertAlmostEqual(warren["balance"], legacy["balance"] + 20000)
        self.assertEqual(warren["starting_capital"], 30000)
        for key in ("holdings", "transactions", "strategy", "portfolio_value_time_series"):
            self.assertEqual(warren[key], legacy[key])

        self.assertEqual(ray.get("ray").balance, 25000)
        self.assertEqual(ray.get("cathie").balance, 25000)
        self.env.write_text("")
        self.assertEqual(sync_starting_balances(), 0)
        self.assertEqual(read_account("warren"), warren)

    def test_funding_reduction_rolls_back_every_account_if_cash_is_short(self):
        from accounts import sync_starting_balances
        from database import read_account

        ray = self.account.get("ray")
        self.quotes(100)
        ray.buy_shares("INFY", 90, "fixture")
        warren_before = read_account("warren")
        ray_before = read_account("ray")
        self.env.write_text("INITIAL_BALANCE=25000\nINITIAL_BALANCE_RAY=10\n")
        with self.assertRaisesRegex(ValueError, "Ray has insufficient"):
            sync_starting_balances()
        self.assertEqual(read_account("warren"), warren_before)
        self.assertEqual(read_account("ray"), ray_before)

    def test_startup_uses_dotenv_only_and_validates_all_amounts(self):
        from accounts import sync_starting_balances

        with patch.dict(os.environ, {"INITIAL_BALANCE": "99999"}):
            self.assertEqual(self.account.get("ray").balance, 10000)
        self.env.write_text("INITIAL_BALANCE=25000\nINITIAL_BALANCE_RAY=invalid\n")
        with self.assertRaisesRegex(ValueError, "INITIAL_BALANCE_RAY"):
            sync_starting_balances()
        self.assertEqual(self.account.get("warren").balance, 10000)
        self.assertEqual(self.account.get("ray").balance, 10000)

    def test_invalid_starting_cash_leaves_ledger_intact(self):
        for amount in ("", "0", "-100", "nan", "inf", "abc"):
            with self.subTest(amount=amount):
                self.env.write_text(f"INITIAL_BALANCE={amount}\n")
                with self.assertRaisesRegex(ValueError, "INITIAL_BALANCE"):
                    self.account.reset("fixture")
                self.assertEqual(self.account.get("warren").balance, 10000)
                with self.assertRaises(ValueError):
                    self.account.get("ray")

    def quotes(self, price, timestamp=None):
        self.http.return_value.json.return_value = {
            "status": "success",
            "data": {"NSE:INFY": {
                "last_price": price,
                "timestamp": timestamp or datetime.now(self.market.IST).strftime("%Y-%m-%d %H:%M:%S"),
            }},
        }

    def test_local_fills_only_use_quote_endpoint(self):
        self.quotes(100)
        self.account.buy_shares("infy", 2, "fixture")
        self.assertEqual(self.account.holdings, {"NSE:INFY": 2})
        self.assertLess(self.account.balance, 10000)
        self.account.sell_shares("NSE:INFY", 1, "fixture")
        saved = self.account.get("warren")
        self.assertEqual(saved.holdings, {"NSE:INFY": 1})
        self.assertEqual([t.quantity for t in saved.transactions], [2, -1])
        self.assertTrue(json.loads(saved.report())["paper_trading"])
        self.http.assert_called_once()
        kwargs = self.http.call_args.kwargs
        self.assertEqual((kwargs["method"].upper(), kwargs["url"]), ("GET", "https://api.kite.trade/quote"))
        self.assertFalse(kwargs["allow_redirects"])

    def test_no_mutation_on_unavailable_quote(self):
        self.quotes(100)
        self.account.buy_shares("INFY", 1, "fixture")
        initial = self.account.model_dump()
        with patch("market.read_market", return_value=None):
            for price, stamp in [(0, None), (None, None), (-1, None), (float("nan"), None),
                                 (100, "2000-01-01 12:00:00")]:
                self.quotes(price, stamp)
                with self.assertRaises(self.market.MarketDataError):
                    self.account.sell_shares("INFY", 1, "fixture")
            self.http.return_value.status_code = 403
            with self.assertRaises(self.market.MarketDataError):
                self.account.buy_shares("INFY", 1, "fixture")
        self.assertEqual(initial, self.account.get("warren").model_dump())
        self.assertEqual(initial, self.account.model_dump())

    def test_missing_session_and_invalid_inputs(self):
        self.env.write_text("")
        for ticker, quantity in [("NSE:INFY", 0), ("INFY", -1), ("BSE:INFY", 1), ("AAPL", 1)]:
            with self.assertRaises(ValueError):
                self.account.buy_shares(ticker, quantity, "fixture")
        with self.assertRaises(self.market.MarketDataError):
            self.account.buy_shares("INFY", 1, "fixture")
        self.http.assert_not_called()
        self.assertFalse(self.account.transactions)

    def test_daily_login(self):
        self.http.return_value.json.return_value = {"status": "success", "data": {"access_token": "newsession"}}
        with patch("webbrowser.open", return_value=True), patch.object(
            self.login, "getpass", return_value="https://localhost/?request_token=fixture&status=success"
        ):
            self.login.main()
        self.assertEqual(self.http.call_args.kwargs["method"].upper(), "POST")
        self.assertEqual(self.http.call_args.kwargs["url"], "https://api.kite.trade/session/token")
        self.assertEqual(dotenv_values(self.env)["ZERODHA_ACCESS_TOKEN"], "newsession")
        self.quotes(100)
        self.assertEqual(self.market.get_share_price("INFY"), 100)
        self.assertEqual(self.http.call_args.kwargs["headers"]["Authorization"], "token testkey:newsession")

    def test_watchlist_and_insufficient_cash(self):
        self.quotes(100)
        with self.assertRaises(ValueError):
            self.account.buy_shares("INFY", 101, "fixture")
        with self.assertRaises(self.market.MarketDataError):
            self.account.buy_shares("TCS", 1, "no quote")
        self.assertEqual(self.account.balance, 10000)
        self.assertEqual(self.account.get("warren").transactions, [])

    def test_exchange_calendar(self):
        session = self.market._session(date(2026, 1, 27))
        self.assertEqual(session[0].astimezone(self.market.IST).strftime("%H:%M"), "09:15")
        self.assertEqual(session[1].astimezone(self.market.IST).strftime("%H:%M"), "15:30")
        self.assertIsNone(self.market._session(date(2026, 1, 26)))
        self.assertIsNone(self.market._session(date(2026, 1, 25)))
