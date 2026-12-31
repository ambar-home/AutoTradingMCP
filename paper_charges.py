"""Local NSE cash-equity estimates for ordinary Zerodha retail paper accounts."""
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite

from pydantic import BaseModel, computed_field

SPREAD = 0.002
DP_INCLUDING_GST = 15.34
PAISE = Decimal("0.01")


def money(value: Decimal) -> float:
    return float(value.quantize(PAISE, rounding=ROUND_HALF_UP))


def execution_price(quote: float, signed_quantity: int) -> float:
    if not isfinite(quote) or quote <= 0:
        raise ValueError("Use a finite positive INR quote.")
    return round(quote * (1 + SPREAD if signed_quantity > 0 else 1 - SPREAD), 6)


class Charges(BaseModel):
    intraday_quantity: int
    brokerage: float
    stt: float
    exchange: float
    sebi: float
    ipft: float
    stamp: float
    gst: float
    dp: float

    @computed_field
    @property
    def total(self) -> float:
        return round(self.brokerage + self.stt + self.exchange + self.sebi +
                     self.ipft + self.stamp + self.gst + self.dp, 2)


def session_charges(fills: list[tuple[int, float]]) -> list[Charges]:
    """Reprice one account, symbol and IST date. Each signed fill is one order.

    Match the earliest buys against the earliest sales, including sell-first
    sessions. Any unmatched shares are delivery. See https://zerodha.com/charges/
    """
    buys = sum(q for q, _ in fills if q > 0)
    sells = sum(-q for q, _ in fills if q < 0)
    pairs = min(buys, sells)
    remaining = {True: pairs, False: pairs}
    matched = []
    matched_value = Decimal(0)
    for quantity, price in fills:
        buy = quantity > 0
        count = min(abs(quantity), remaining[buy])
        remaining[buy] -= count
        matched.append(count)
        matched_value += Decimal(str(price)) * count

    # Intraday STT uses the volume-weighted price of both matched legs.
    average = matched_value / (2 * pairs) if pairs else Decimal(0)
    stt_due = Decimal(0)
    stt_paid = 0
    dp_paid = False
    result = []
    for (quantity, price), count in zip(fills, matched):
        buy = quantity > 0
        unit = Decimal(str(price))
        turnover = unit * abs(quantity)
        delivery = unit * (abs(quantity) - count)
        # Even a partial same-day square-off attracts brokerage on the full order.
        brokerage = min(Decimal(20), turnover * Decimal("0.0003")) if count else Decimal(0)
        exchange = turnover * Decimal("0.0000307")
        sebi = turnover * Decimal("0.000001")
        ipft = turnover * Decimal("0.000000001")
        gst = (brokerage + exchange + sebi + ipft) * Decimal("0.18")
        stamp = delivery * Decimal("0.00015") + unit * count * Decimal("0.00003") if buy else 0
        stt_due += delivery * Decimal("0.001")
        if not buy:
            stt_due += average * count * Decimal("0.00025")
        # Allocate rounded daily tax cumulatively so splitting fills cannot erase STT.
        rounded_stt = int(stt_due.to_integral_value(rounding=ROUND_HALF_UP))
        debit_dp = not buy and delivery > 0 and not dp_paid
        dp_paid |= debit_dp
        result.append(Charges(
            intraday_quantity=count, brokerage=money(brokerage), stt=rounded_stt - stt_paid,
            exchange=money(exchange), sebi=money(sebi), ipft=money(ipft),
            stamp=money(stamp) if buy else 0, gst=money(gst),
            dp=DP_INCLUDING_GST if debit_dp else 0,
        ))
        stt_paid = rounded_stt
    return result


def estimate_round_trip(quantity: int, buy_quote: float, sell_quote: float, same_day: bool) -> dict:
    """Estimate standalone NSE paper profit after spread and charges for a proposed round trip.

    Args:
        quantity: Positive whole shares.
        buy_quote: Entry quote in INR before spread.
        sell_quote: Hypothetical exit quote in INR before spread.
        same_day: True for an intraday round trip, False for delivery.
    """
    if type(quantity) is not int or quantity <= 0:
        raise ValueError("Use a positive whole number of shares.")
    buy = (quantity, execution_price(buy_quote, quantity))
    sell = (-quantity, execution_price(sell_quote, -quantity))
    if same_day:
        entry, exit_fees = session_charges([buy, sell])
    else:
        entry, exit_fees = session_charges([buy])[0], session_charges([sell])[0]
    gross = quantity * (sell[1] - buy[1])
    return {
        "gross_after_spread": round(gross, 2),
        "buy_charges": entry.model_dump(),
        "sell_charges": exit_fees.model_dump(),
        "net_profit_inr": round(gross - entry.total - exit_fees.total, 2),
    }
