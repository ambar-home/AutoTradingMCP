from pydantic import BaseModel
import json
import math
import sqlite3
from dotenv import dotenv_values
from datetime import datetime
from market import ENV_FILE, IST, WATCHLIST, get_share_prices, nse_symbol
from paper_charges import Charges, execution_price, session_charges
from reset import STRATEGIES
import database
from database import write_account, read_account, write_log

DEFAULT_INITIAL_BALANCE = 10_000.0


def configured_initial_balance(name: str, settings: dict[str, str | None]) -> float | None:
    """Resolve the per-trader override before the shared .env amount."""
    key = f"INITIAL_BALANCE_{name.upper()}"
    if name.lower() not in STRATEGIES or key not in settings:
        key = "INITIAL_BALANCE"
    if key not in settings:
        return None
    message = f"{key} must be a positive, finite INR amount."
    try:
        amount = float(settings[key] or "")
    except ValueError:
        raise ValueError(message) from None
    if not math.isfinite(amount) or amount <= 0:
        raise ValueError(message)
    return amount


def initial_balance(name: str) -> float:
    return configured_initial_balance(name, dotenv_values(ENV_FILE)) or DEFAULT_INITIAL_BALANCE


def sync_starting_balances() -> int:
    """Apply .env funding changes once, before the dashboard and traders start."""
    settings = dotenv_values(ENV_FILE)
    targets = {name: configured_initial_balance(name, settings) for name in STRATEGIES}
    changed = 0
    with sqlite3.connect(database.DB) as conn:
        conn.execute("BEGIN IMMEDIATE")
        for name, target in targets.items():
            if target is None:
                continue
            row = conn.execute("SELECT account FROM accounts WHERE name = ?", (name,)).fetchone()
            if row is None:
                continue  # Account.get() funds new accounts from .env.
            record = json.loads(row[0])
            previous = record.get("starting_capital")
            if previous == target:
                continue
            if previous is None:
                # Legacy buys have positive quantities and sells have negative
                # quantities. Undo their signed cash flows to recover funding.
                cash_used = math.fsum(
                    trade["price"] * trade["quantity"] + (trade.get("charges") or {}).get("total", 0)
                    for trade in record["transactions"]
                )
                previous = record["balance"] + cash_used
            adjustment = target - previous
            balance = record["balance"] + adjustment
            if not math.isfinite(balance) or balance < -1e-8:
                raise ValueError(f"{name.title()} has insufficient paper cash for that starting-capital reduction.")
            if math.isclose(adjustment, 0, abs_tol=1e-8):
                balance = record["balance"]
            else:
                changed += 1
            record["balance"] = max(0.0, balance)
            record["starting_capital"] = target
            conn.execute("UPDATE accounts SET account = ? WHERE name = ?", (json.dumps(record), name))
    return changed


class Transaction(BaseModel):
    symbol: str
    quantity: int
    price: float
    timestamp: str
    rationale: str
    charges: Charges | None = None  # Pre-fee history keeps its original cash flows.

    @property
    def fees(self) -> float:
        return self.charges.total if self.charges else 0.0

    def total(self) -> float:
        return self.quantity * self.price
    
    def __repr__(self):
        return f"{abs(self.quantity)} shares of {self.symbol} at {self.price} each."


class Account(BaseModel):
    name: str
    balance: float
    starting_capital: float | None = None
    strategy: str
    holdings: dict[str, int]
    transactions: list[Transaction]
    portfolio_value_time_series: list[tuple[str, float]]

    @classmethod
    def get(cls, name: str, *, create: bool = True):
        fields = read_account(name.lower())
        if not fields:
            capital = initial_balance(name)
            fields = {
                "name": name.lower(),
                "balance": capital,
                "starting_capital": capital,
                "strategy": STRATEGIES.get(name.lower(), ""),
                "holdings": {},
                "transactions": [],
                "portfolio_value_time_series": []
            }
            if create:
                write_account(name, fields)
        return cls(**fields)
    
    
    def save(self):
        write_account(self.name.lower(), self.model_dump())

    def reset(self, strategy: str):
        self.starting_capital = initial_balance(self.name)
        self.balance = self.starting_capital
        self.strategy = strategy
        self.holdings = {}
        self.transactions = []
        self.portfolio_value_time_series = []
        self.save()

    def deposit(self, amount: float):
        """ Deposit funds into the account. """
        if amount <= 0:
            raise ValueError("Deposit amount must be positive.")
        self.balance += amount
        print(f"Deposited ₹{amount}. New balance: ₹{self.balance}")
        self.save()

    def withdraw(self, amount: float):
        """ Withdraw funds from the account, ensuring it doesn't go negative. """
        if amount > self.balance:
            raise ValueError("Insufficient funds for withdrawal.")
        self.balance -= amount
        print(f"Withdrew ₹{amount}. New balance: ₹{self.balance}")
        self.save()

    def _paper_prices(self, symbol: str, quantity: int) -> dict[str, float]:
        if type(quantity) is not int or quantity <= 0:
            raise ValueError("Use a positive whole number of shares.")
        # Value every position before changing the paper ledger.
        return get_share_prices([*self.holdings, symbol])

    def _prepare_trade(self, side: str, symbol: str, quantity: int):
        """Quote and validate a prospective fill without mutating the ledger."""
        if side not in ("buy", "sell"):
            raise ValueError("Use buy or sell.")
        symbol = nse_symbol(symbol)
        if side == "buy" and symbol not in WATCHLIST:
            raise ValueError("Choose a stock from the NSE paper watchlist.")
        if side == "sell" and self.holdings.get(symbol, 0) < quantity:
            raise ValueError(f"Cannot sell {quantity} shares of {symbol}. Not enough shares held.")
        prices = self._paper_prices(symbol, quantity)
        signed = quantity if side == "buy" else -quantity
        price = execution_price(prices[symbol], signed)
        timestamp = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
        previous = [
            t for t in self.transactions
            if t.charges is not None and t.symbol == symbol and t.timestamp[:10] == timestamp[:10]
        ]
        fills = [(t.quantity, t.price) for t in previous]
        revised = session_charges([*fills, (signed, price)])
        adjustment = round(sum(c.total for c in revised[:-1]) - sum(t.fees for t in previous), 2)
        fee_delta = round(revised[-1].total + adjustment, 2)
        cash_change = round(-signed * price - fee_delta, 8)
        balance_after = round(self.balance + cash_change, 8)
        preview = {
            "side": side, "symbol": symbol, "quantity": quantity, "timestamp": timestamp,
            "quote": prices[symbol], "fill_price": price, "charges": revised[-1].model_dump(),
            "prior_fee_adjustment": adjustment, "net_charges_change": fee_delta,
            "cash_change": cash_change, "balance_after": balance_after,
            "affordable": balance_after >= 0,
        }
        return preview, prices, previous, revised

    def preview_trade(self, side: str, symbol: str, quantity: int) -> dict:
        """Estimate the incremental INR cost, including same-day corrections."""
        return self._prepare_trade(side, symbol, quantity)[0]

    def _trade(self, side: str, symbol: str, quantity: int, rationale: str) -> str:
        preview, prices, previous, revised = self._prepare_trade(side, symbol, quantity)
        if not preview["affordable"]:
            raise ValueError("Insufficient funds after estimated paper charges.")
        symbol = preview["symbol"]
        signed = quantity if side == "buy" else -quantity
        transaction = Transaction(
            symbol=symbol, quantity=signed, price=preview["fill_price"],
            timestamp=preview["timestamp"], rationale=rationale, charges=revised[-1],
        )
        for prior, charges in zip(previous, revised[:-1]):
            prior.charges = charges
        self.transactions.append(transaction)
        self.balance = preview["balance_after"]
        self.holdings[symbol] = self.holdings.get(symbol, 0) + signed
        if not self.holdings[symbol]:
            del self.holdings[symbol]
        report = self._report(prices, preview)
        action = "bought" if signed > 0 else "sold"
        write_log(self.name, "account", f"Paper {action} {quantity} of {symbol}, "
                  f"net charge change ₹{preview['net_charges_change']:.2f}")
        return "Paper trade completed. Latest details:\n" + report

    def buy_shares(self, symbol: str, quantity: int, rationale: str) -> str:
        return self._trade("buy", symbol, quantity, rationale)

    def sell_shares(self, symbol: str, quantity: int, rationale: str) -> str:
        return self._trade("sell", symbol, quantity, rationale)

    def calculate_portfolio_value(self):
        return self._portfolio_value(get_share_prices(self.holdings))

    def _portfolio_value(self, prices: dict[str, float]):
        """ Calculate the total value of the user's portfolio. """
        total_value = self.balance
        for symbol, quantity in self.holdings.items():
            total_value += prices[symbol] * quantity
        return total_value

    def total_charges(self) -> float:
        return round(math.fsum(t.fees for t in self.transactions), 2)

    def gross_profit_loss(self, portfolio_value: float) -> float:
        """Signed spend includes the spread and excludes fees and capital flows."""
        return round(portfolio_value - self.balance - math.fsum(t.total() for t in self.transactions), 8)

    def calculate_profit_loss(self, portfolio_value: float) -> float:
        return round(self.gross_profit_loss(portfolio_value) - self.total_charges(), 8)

    def get_holdings(self):
        """ Report the current holdings of the user. """
        return self.holdings

    def get_profit_loss(self):
        """ Report the user's profit or loss at any point in time. """
        return self.calculate_profit_loss(self.calculate_portfolio_value())

    def list_transactions(self):
        """ List all transactions made by the user. """
        return [transaction.model_dump() for transaction in self.transactions]
    
    def report(self) -> str:
        """ Return a json string representing the account.  """
        return self._report(get_share_prices(self.holdings))

    def _report(self, prices: dict[str, float], receipt: dict | None = None) -> str:
        portfolio_value = self._portfolio_value(prices)
        self.portfolio_value_time_series.append((datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"), portfolio_value))
        self.save()
        pnl = self.calculate_profit_loss(portfolio_value)
        data = self.model_dump()
        data["currency"] = "INR"
        data["paper_trading"] = True
        data["total_portfolio_value"] = portfolio_value
        data["gross_profit_loss"] = self.gross_profit_loss(portfolio_value)
        data["total_charges"] = self.total_charges()
        data["total_profit_loss"] = pnl
        if receipt:
            data["last_fill"] = receipt
        write_log(self.name, "account", f"Retrieved account details")
        return json.dumps(data)
    
    def get_strategy(self) -> str:
        """ Return the strategy of the account """
        write_log(self.name, "account", f"Retrieved strategy")
        return self.strategy
    
    def change_strategy(self, strategy: str) -> str:
        """ At your discretion, if you choose to, call this to change your investment strategy for the future """
        self.strategy = strategy
        self.save()
        write_log(self.name, "account", f"Changed strategy")
        return "Changed strategy"
