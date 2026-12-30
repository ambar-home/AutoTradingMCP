from pydantic import BaseModel
import json
import math
import sqlite3
from dotenv import dotenv_values
from datetime import datetime
from market import ENV_FILE, IST, WATCHLIST, get_share_prices, nse_symbol
from reset import STRATEGIES
import database
from database import write_account, read_account, write_log

DEFAULT_INITIAL_BALANCE = 10_000.0
SPREAD = 0.002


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
                    trade["price"] * trade["quantity"] for trade in record["transactions"]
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
    def get(cls, name: str):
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

    def buy_shares(self, symbol: str, quantity: int, rationale: str) -> str:
        """ Buy shares of a stock if sufficient funds are available. """
        symbol = nse_symbol(symbol)
        if symbol not in WATCHLIST:
            raise ValueError("Choose a stock from the NSE paper watchlist.")
        prices = self._paper_prices(symbol, quantity)
        price = prices[symbol]
        buy_price = price * (1 + SPREAD)
        total_cost = buy_price * quantity
        
        if total_cost > self.balance:
            raise ValueError("Insufficient funds to buy shares.")
        
        # Update holdings
        self.holdings[symbol] = self.holdings.get(symbol, 0) + quantity
        timestamp = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
        # Record transaction
        transaction = Transaction(symbol=symbol, quantity=quantity, price=buy_price, timestamp=timestamp, rationale=rationale)
        self.transactions.append(transaction)
        
        # Update balance
        self.balance -= total_cost
        report = self._report(prices)
        write_log(self.name, "account", f"Paper bought {quantity} of {symbol}")
        return "Paper trade completed. Latest details:\n" + report

    def sell_shares(self, symbol: str, quantity: int, rationale: str) -> str:
        """ Sell shares of a stock if the user has enough shares. """
        symbol = nse_symbol(symbol)
        if self.holdings.get(symbol, 0) < quantity:
            raise ValueError(f"Cannot sell {quantity} shares of {symbol}. Not enough shares held.")
        
        prices = self._paper_prices(symbol, quantity)
        price = prices[symbol]
        sell_price = price * (1 - SPREAD)
        total_proceeds = sell_price * quantity
        
        # Update holdings
        self.holdings[symbol] -= quantity
        
        # If shares are completely sold, remove from holdings
        if self.holdings[symbol] == 0:
            del self.holdings[symbol]
        timestamp = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
        # Record transaction
        transaction = Transaction(symbol=symbol, quantity=-quantity, price=sell_price, timestamp=timestamp, rationale=rationale)  # negative quantity for sell
        self.transactions.append(transaction)

        # Update balance
        self.balance += total_proceeds
        report = self._report(prices)
        write_log(self.name, "account", f"Paper sold {quantity} of {symbol}")
        return "Paper trade completed. Latest details:\n" + report

    def calculate_portfolio_value(self):
        return self._portfolio_value(get_share_prices(self.holdings))

    def _portfolio_value(self, prices: dict[str, float]):
        """ Calculate the total value of the user's portfolio. """
        total_value = self.balance
        for symbol, quantity in self.holdings.items():
            total_value += prices[symbol] * quantity
        return total_value

    def calculate_profit_loss(self, portfolio_value: float):
        """ Calculate profit or loss from the initial spend. """
        initial_spend = sum(transaction.total() for transaction in self.transactions)
        return portfolio_value - initial_spend - self.balance

    def get_holdings(self):
        """ Report the current holdings of the user. """
        return self.holdings

    def get_profit_loss(self):
        """ Report the user's profit or loss at any point in time. """
        return self.calculate_profit_loss()

    def list_transactions(self):
        """ List all transactions made by the user. """
        return [transaction.model_dump() for transaction in self.transactions]
    
    def report(self) -> str:
        """ Return a json string representing the account.  """
        return self._report(get_share_prices(self.holdings))

    def _report(self, prices: dict[str, float]) -> str:
        portfolio_value = self._portfolio_value(prices)
        self.portfolio_value_time_series.append((datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"), portfolio_value))
        self.save()
        pnl = self.calculate_profit_loss(portfolio_value)
        data = self.model_dump()
        data["currency"] = "INR"
        data["paper_trading"] = True
        data["total_portfolio_value"] = portfolio_value
        data["total_profit_loss"] = pnl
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
