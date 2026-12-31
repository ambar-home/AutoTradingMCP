import os
from html import escape
import gradio as gr
from util import css, js, Color
import pandas as pd
from trading_floor import names, lastnames, short_model_names
import plotly.express as px
from accounts import Account
from database import read_log
from market import MarketDataError

mapper = {
    "trace": Color.WHITE,
    "agent": Color.CYAN,
    "function": Color.GREEN,
    "generation": Color.YELLOW,
    "response": Color.MAGENTA,
    "account": Color.RED,
}


TRANSACTION_COLUMNS = [
    "Timestamp", "Symbol", "Quantity", "Price", "Charges", "Intraday qty",
    "Brokerage", "STT", "NSE", "SEBI", "IPFT", "Stamp", "GST", "DP incl. GST", "Rationale",
]


class Trader:
    def __init__(self, name: str, lastname: str, model_name: str):
        self.name = name
        self.lastname = lastname
        self.model_name = model_name
        self.account = Account.get(name)

    def reload(self):
        self.account = Account.get(self.name)

    def get_title(self) -> str:
        panel_id = f"strategy-{self.name.lower()}"
        strategy = self.account.strategy.strip() or "No strategy has been set yet."
        return f"""
        <div class="trader-title">
            {escape(self.name)} <span>({escape(self.model_name)}) –</span>
            <span class="trader-trait">{escape(self.lastname)}
                <button type="button" class="strategy-info" popovertarget="{panel_id}"
                        aria-label="Show {escape(self.name)}’s {escape(self.lastname)} strategy">i</button>
                <span id="{panel_id}" class="strategy-panel" popover="auto" role="region"
                      aria-label="{escape(self.name)}’s strategy" tabindex="0">
                    <strong>{escape(self.name)} · {escape(self.lastname)}</strong>
                    {escape(strategy)}
                </span>
            </span>
        </div>
        """

    def get_portfolio_value_df(self) -> pd.DataFrame:
        df = pd.DataFrame(self.account.portfolio_value_time_series, columns=["datetime", "value"])
        df["datetime"] = pd.to_datetime(df["datetime"])
        return df

    def get_portfolio_value_chart(self):
        df = self.get_portfolio_value_df()
        fig = px.line(df, x="datetime", y="value")
        margin = dict(l=40, r=20, t=20, b=40)
        fig.update_layout(
            height=300,
            margin=margin,
            xaxis_title=None,
            yaxis_title=None,
            paper_bgcolor="#bbb",
            plot_bgcolor="#dde",
        )
        fig.update_xaxes(
            tickformat="%m/%d", tickangle=45, tickfont=dict(size=8),
            hoverformat="%d:%m:%Y,%H:%M",
        )
        fig.update_yaxes(tickfont=dict(size=8), tickprefix="₹", tickformat=",.0f")
        return fig

    def get_holdings_df(self) -> pd.DataFrame:
        """Convert holdings to DataFrame for display"""
        holdings = self.account.get_holdings()
        if not holdings:
            return pd.DataFrame(columns=["Symbol", "Quantity"])

        df = pd.DataFrame(
            [{"Symbol": symbol, "Quantity": quantity} for symbol, quantity in holdings.items()]
        )
        return df

    def get_transactions_df(self) -> pd.DataFrame:
        """Convert transactions to DataFrame for display"""
        rows = []
        for trade in self.account.transactions:
            fees = trade.charges
            rows.append([
                trade.timestamp, trade.symbol, trade.quantity, trade.price, trade.fees,
                fees.intraday_quantity if fees else "Legacy",
                fees.brokerage if fees else 0, fees.stt if fees else 0,
                fees.exchange if fees else 0, fees.sebi if fees else 0,
                fees.ipft if fees else 0, fees.stamp if fees else 0,
                fees.gst if fees else 0, fees.dp if fees else 0, trade.rationale,
            ])
        return pd.DataFrame(rows, columns=TRANSACTION_COLUMNS)

    def get_portfolio_value(self) -> str:
        """Calculate total portfolio value based on current prices"""
        try:
            portfolio_value = self.account.calculate_portfolio_value()
        except MarketDataError as error:
            return f"<div>Paper valuation unavailable. {escape(str(error))}</div>"
        pnl = self.account.calculate_profit_loss(portfolio_value) or 0.0
        color = "green" if pnl >= 0 else "red"
        emoji = "⬆" if pnl >= 0 else "⬇"
        gross = self.account.gross_profit_loss(portfolio_value)
        return (
            f"<div style='text-align:center;background-color:{color};'>"
            f"<span style='font-size:26px'>₹{portfolio_value:,.2f}</span>"
            f"<div>{emoji} Net P&amp;L ₹{pnl:,.2f}</div>"
            f"<div>Gross ₹{gross:,.2f} · Charges ₹{self.account.total_charges():,.2f}</div></div>"
        )

    def get_logs(self, previous=None) -> str:
        logs = read_log(self.name, last_n=13)
        response = ""
        for log in logs:
            timestamp, type, message = log
            color = mapper.get(type, Color.WHITE).value
            response += f"<span style='color:{color}'>{timestamp} : [{type}] {message}</span><br/>"
        response = f"<div style='height:250px; overflow-y:auto;'>{response}</div>"
        if response != previous:
            return response
        return gr.update()


class TraderView:
    def __init__(self, trader: Trader):
        self.trader = trader
        self.title = None
        self.portfolio_value = None
        self.chart = None
        self.holdings_table = None
        self.transactions_table = None

    def make_ui(self):
        with gr.Column():
            self.title = gr.HTML(self.trader.get_title())
            with gr.Row():
                self.portfolio_value = gr.HTML(self.trader.get_portfolio_value)
            with gr.Row():
                self.chart = gr.Plot(
                    self.trader.get_portfolio_value_chart, container=True, show_label=False
                )
            with gr.Row(variant="panel"):
                self.log = gr.HTML(self.trader.get_logs)
            with gr.Row():
                self.holdings_table = gr.Dataframe(
                    value=self.trader.get_holdings_df,
                    label="Holdings",
                    headers=["Symbol", "Quantity"],
                    row_count=(5, "dynamic"),
                    col_count=2,
                    max_height=150,
                    elem_classes=["dataframe-fix-small"],
                )
            with gr.Row():
                self.transactions_table = gr.Dataframe(
                    value=self.trader.get_transactions_df,
                    label="Paper transactions (₹)",
                    headers=TRANSACTION_COLUMNS,
                    row_count=(5, "dynamic"),
                    col_count=len(TRANSACTION_COLUMNS),
                    max_height=200,
                    elem_classes=["dataframe-fix"],
                )

        timer = gr.Timer(value=120)
        timer.tick(
            fn=self.refresh,
            inputs=[],
            outputs=[
                self.title,
                self.portfolio_value,
                self.chart,
                self.holdings_table,
                self.transactions_table,
            ],
            show_progress="hidden",
            queue=False,
        )
        log_timer = gr.Timer(value=0.5)
        log_timer.tick(
            fn=self.trader.get_logs,
            inputs=[self.log],
            outputs=[self.log],
            show_progress="hidden",
            queue=False,
        )

    def refresh(self):
        previous_strategy = self.trader.account.strategy
        self.trader.reload()
        return (
            self.trader.get_title() if self.trader.account.strategy != previous_strategy else gr.skip(),
            self.trader.get_portfolio_value(),
            self.trader.get_portfolio_value_chart(),
            self.trader.get_holdings_df(),
            self.trader.get_transactions_df(),
        )


# Main UI construction
def create_ui():
    """Create the main Gradio UI for the trading simulation"""

    traders = [
        Trader(trader_name, lastname, model_name)
        for trader_name, lastname, model_name in zip(names, lastnames, short_model_names)
    ]
    trader_views = [TraderView(trader) for trader in traders]

    with gr.Blocks(
        title="NSE Paper Trading", css=css, js=js, theme=gr.themes.Default(primary_hue="sky"), fill_width=True
    ) as ui:
        gr.Markdown("### NSE paper trading · Simulated balances in INR")
        with gr.Row():
            for trader_view in trader_views:
                trader_view.make_ui()

    return ui


if __name__ == "__main__":
    ui = create_ui()
    ui.launch(inbrowser=os.getenv("GRADIO_SERVER_NAME") != "0.0.0.0")
