from mcp.server.fastmcp import FastMCP
from market import get_share_price

mcp = FastMCP("market_server")

@mcp.tool()
def lookup_share_price(symbol: str) -> float:
    """Return the last quoted INR price for an NSE paper watchlist stock.

    Args:
        symbol: exchange-qualified ticker such as NSE:INFY
    """
    return get_share_price(symbol)

if __name__ == "__main__":
    mcp.run(transport='stdio')