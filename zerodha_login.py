"""Interactive Kite login. No brokerage operations are exposed to agents."""
from getpass import getpass
import re
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from hashlib import sha256
import webbrowser

from dotenv import dotenv_values, set_key
import requests
from requests.exceptions import RequestException

ENV_FILE = Path(__file__).with_name(".env")


def main():
    config = dotenv_values(ENV_FILE)
    key = config.get("ZERODHA_API_KEY")
    secret = config.get("ZERODHA_API_SECRET")
    if not key or not secret:
        raise SystemExit("Configure ZERODHA_API_KEY and ZERODHA_API_SECRET in .env.")
    query = urlencode({"v": 3, "api_key": key})
    if not webbrowser.open(f"https://kite.zerodha.com/connect/login?{query}"):
        raise SystemExit("Open the Kite login URL for your app in a local browser and retry.")
    text = getpass("After signing in, paste the redirect URL or request_token (hidden): ").strip()
    if "?" in text:
        text = parse_qs(urlsplit(text).query).get("request_token", [""])[0]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", text):
        raise SystemExit("Missing or invalid request_token. Retry login.")
    checksum = sha256((key + text + secret).encode()).hexdigest()
    try:
        response = requests.post(
            "https://api.kite.trade/session/token",
            headers={"X-Kite-Version": "3"},
            data={"api_key": key, "request_token": text, "checksum": checksum},
            timeout=10,
            allow_redirects=False,
        )
        response.raise_for_status()
        payload = response.json()
    except (RequestException, ValueError):
        raise SystemExit("Kite login failed. Check the app credentials and sign in again.") from None
    if not isinstance(payload, dict) or payload.get("status") != "success":
        raise SystemExit("Kite login failed. Retry with a fresh request token.")
    session = payload.get("data")
    token = session.get("access_token") if isinstance(session, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", token):
        raise SystemExit("Kite did not return a valid session token.")
    set_key(str(ENV_FILE), "ZERODHA_ACCESS_TOKEN", token)
    print("Kite session saved locally. Run uv run market.py to verify paper prices.")


if __name__ == "__main__":
    main()
