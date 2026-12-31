# NSE paper trading with Docker

Compose runs a private SearXNG search service and a trading container with
the dashboard and scheduler. The scheduler checks the market at startup.
Paper fills use simulated INR. Model calls for research and decisions can incur
OpenAI charges.

## Start

1. Start Docker. In this directory, keep your existing `.env`. For a new
   installation only, copy `.env.example` to `.env` and fill in the keys.
   Use an OpenAI key and a Kite app with quote access. SearXNG needs no API key.
2. On the host, run `uv run zerodha_login.py` if your Kite session has expired.
   Complete the browser login and paste the redirect URL at the hidden prompt.
   Run `uv run market.py` to check a quote. Keep the secret file private.
3. Stop any separate local scheduler to avoid duplicate rounds. Run:

   ```sh
   docker compose up -d --build --wait
   docker compose ps
   ```

4. Open **http://localhost:7860**. The browser runs on your computer.
   On a remote server, forward the local-only port via
   `ssh -N -L 7860:127.0.0.1:7860 user@server`, then open the same address.

## Private web research

After the current round finishes, run `docker compose up -d --build --wait`
from this directory. Use `docker compose ps` to check both services.
The existing paper volume stays attached to the trading container.
Only the trading service mounts the host's .env. The search service has no
published port. Compose supplies `SEARXNG_URL=http://searxng:8080` internally.

Each researcher can use `search_web` via [search_server.py](search_server.py).
SearXNG sends public keywords to external engines and returns source links and
snippets. The existing researcher uses the selected OpenAI model to summarize
them. Fetch can retrieve a source for details. External engines may throttle or
block requests. A healthy `/healthz` confirms readiness, not upstream coverage.

The private service excludes two Tor engines and three engines that require
a public contact URL. It loads the bundled limiter defaults and trusts the
image's proxy settings. The health probe reports its loopback address. The
search bridge supplies its container IP only to the internal Compose endpoint.

To verify research from the trading container, run this public test query.
It contacts search engines and prints only the number of linked results.

```sh
docker compose exec -T trading python -c "from search_server import search_web; print(len(search_web('SearXNG documentation', limit=3)))"
```

For HTTP 403, check [docker/search-settings.yml](docker/search-settings.yml)
for `json` under `search.formats`, then recreate the search service. Check
logs with `docker compose logs --tail=50 searxng`.

For local Python runs, start just the search service in another terminal with
`docker compose run --rm --no-deps -p 127.0.0.1:8888:8080 searxng`.
The local MCP server defaults to `http://127.0.0.1:8888`. A custom
`SEARXNG_URL` in the root .env overrides the Compose address too.

### Restore the previous provider

The original Tavily MCP block is commented in `mcp_params.py`. Swap that block
with the local search entry, uncomment `TAVILY_API_KEY` in the private .env,
and run `npm install --save-exact tavily-mcp@0.2.22` to restore the pinned
dependency and regenerate its lockfile. Restore the previous researcher
instructions in `templates.py` and the discovery checks in
`tests/container_check.py`. Rebuild with `docker compose up -d --build --wait`.
This enables paid usage again. The Docker volume can be reused throughout.

## OpenAI model

Set the model ID in the host project's `.env` file.

```dotenv
OPENAI_MODEL=gpt-6-luna
USE_MANY_MODELS=false
```

All four traders and their researchers share this model. Missing or blank
`OPENAI_MODEL` selects GPT-5.4 nano. With `USE_MANY_MODELS=true`, only Warren and
his researcher use the OpenAI setting. The dashboard shows the configured ID.

For the first code update run `docker compose up -d --build --wait`.
For later model edits run `docker compose up -d --force-recreate --wait`.
Both commands reuse the paper data volume.

## Starting paper cash

1. Edit the host project's `.env`. Use one assignment per line, with no
   trailing backslashes, currency signs, or commas. For example:

   ```dotenv
   INITIAL_BALANCE=25000
   # Optional per-trader override
   # INITIAL_BALANCE_WARREN=30000
   ```

   The suffixes are `WARREN`, `GEORGE`, `RAY`, and `CATHIE`. Keep or update an
   override if you want that trader to use a different amount. Delete an
   override to use the shared amount. If all four overrides are present, editing
   only `INITIAL_BALANCE` has no effect. For the same ₹25,000 for everyone,
   keep just `INITIAL_BALANCE=25000` and comment out all four overrides.

2. For the first start after this code update, rebuild and recreate the service:

   ```sh
   docker compose up -d --build --force-recreate --wait
   ```

3. For later edits to `.env`, recreate the container. Editors and login may
   replace the file, so a plain `docker compose restart` can reuse an older
   mount. Recreating the service keeps the named data volume. This also applies after `uv run zerodha_login.py`:

   ```sh
   docker compose up -d --force-recreate --wait
   docker compose logs --tail=35 trading
   ```

4. Check the logs for `Applied .env starting capital` when funding changes.
   Repeating the same configuration leaves cash unchanged. Refresh
   **http://localhost:7860**. The card displays total paper portfolio
   value, which includes cash and the value of any positions.

Docker reads the settings before starting the dashboard and scheduler.
Existing accounts receive the difference between the new and previously
applied capital exactly once. For example, changing ₹10,000 to ₹25,000
adds ₹15,000 to available paper cash. Holdings, strategies, trades, memory, and
valuation history persist. A trader that has already traded may show a
portfolio value different from the configured starting capital.

If a reduction would make any trader's cash negative, startup reports an
error and leaves all accounts at their prior amounts. Increase the target or
free up paper cash before trying again. When no balance is configured for an
existing trader, startup leaves their funding as saved. New traders without a
configured amount start at ₹10,000. A standalone local launch applies .env
amounts to new or explicitly reset accounts.

To verify a quote with the token mounted inside Docker, run
`docker compose exec -T trading python /app/market.py`. Startup checks the market immediately.
During market hours wait for the current round to finish before recreating
the service. Keep the same project folder and Compose project name to reuse
your existing ledger. You do not need to reset traders or remove the volume.

## Day-to-day use

| Task | Command |
| --- | --- |
| View both logs (Ctrl+C ends log viewing) | `docker compose logs -f --tail=60 trading` |
| View both logs with timestamp (Ctrl+C ends log viewing) | `docker compose logs --timestamps -f --tail=60 trading` |
| Stop both processes | `docker compose stop` |
| Start again with the same settings | `docker compose up -d --wait` |
| Reload a new token or edited .env | `docker compose up -d --force-recreate --wait` |
| Rebuild after changing code | `docker compose up -d --build --wait` |
| Remove the container and keep the volume | `docker compose down` |
| Remove the volume | `docker compose down -v` |

The token is still renewed interactively on the host. After login, recreate the
container so its read-only file mount sees the replacement file. A restart
checks the market immediately. Check the logs before restarting mid-round.
The default interval is 60 minutes after each completed or skipped check.

The named volume `paper-data` holds `/data/accounts_inr.db` and `/data/memory/`.
It starts fresh on first use. Existing local portfolios stay in the project
folder. Avoid `down -v` because it erases the Docker ledger and agent memory.
To return to the local setup, run `docker compose down`, then the two original
`uv run` commands in separate terminals.

## Troubleshooting

- **Missing or expired Kite session:** The scheduler skips a round. Renew the
  session as above. A healthy dashboard checks web availability only.
- **Port busy:** Stop the previous dashboard or change the host mapping in
  `compose.yaml` to `127.0.0.1:7861:7860` and open port 7861.
- **Permission denied:** The container runs as UID 10001. On Linux, grant that
  user read access to the mounted .env and write access to the data volume.
  Do not make secrets world-readable.
- **Build fails:** Check access to Docker Hub, PyPI, and the npm registry.
  After editing Python dependencies, regenerate the Python 3.12 requirements
  from the project lockfile with
  `uv export --locked --no-dev --no-emit-project --no-hashes --no-annotate --no-header -o requirements.txt`.
  Fetch runs in its own Python environment. The Node memory server uses
  `package-lock.json`. Both are installed at image build time.

## Paper charges

Rebuild with `docker compose up -d --build --wait` after a trading round finishes.
Keep the existing paper data volume. Earlier fills retain their recorded cash flows.
New buys and sales include [estimated NSE equity fees](docs/ARCHITECTURE.md#10-paper-ledger).
The dashboard displays gross P&L after spread, cumulative charges and net P&L.
Same-day opposite transactions can revise earlier charges for that stock.
The simulator uses the standard ₹15.34 delivery DP charge and local rate estimates.

<!-- Previous smoke-test option: -->
## Offline verification

After building, run the existing unit tests and check all five local MCP servers
in a disposable container with networking disabled. This uses its own data
volume. Search discovery runs offline without a key.

```sh
docker run --rm --init --network none --env PYTHONPATH=/app \
  --mount "type=bind,src=$PWD/tests,dst=/checks,readonly" auto-trading-mcp:local \
  sh -ec 'python -m unittest discover -s /checks && python /checks/container_check.py'
```
