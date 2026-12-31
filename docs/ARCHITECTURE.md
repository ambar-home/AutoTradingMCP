# AutoTradingMCP architecture

**NSE equities · INR paper accounts · One scheduler per ledger**

| Document control | Value |
| --- | --- |
| System and scope | AutoTradingMCP, project version 0.1.0. Python source, local tools, persistence, web UI, image and Compose service |
| Status | As built from the source tree on 29 December 2026. Proposed work is marked separately. |
| Audience | Operator, developer, reviewer, and maintainer of the paper simulator |
| Maintenance | Update this document with changes to the trading boundary, tools, account format, models, data providers, timing, or deployment. Verify executable settings against the linked source. |
| Related runbook | [Docker setup, commands and troubleshooting](../DOCKER.md) |

### The architecture in one minute

**Where a decision starts.** The operator selects a watchlist and funds the simulator. The scheduler checks the NSE calendar and validates required quotes before asking four agents to make decisions. Agents may research, buy, sell, change strategy or do nothing.

**Where a decision ends.** The account tool calculates a simulated fill in rupees and writes to one SQLite ledger. Zerodha receives session and quote requests only. The browser reads the same ledger and can ask for fresh valuations.

**What persists.** Accounts, simulated fills, valuation history, logs, cached prices and per-trader research survive container recreation in the same volume. The next decision mode lives in the scheduler process. A new process begins in trading mode.

**What the operator still does.** Complete the interactive Kite sign-in, choose the universe and starting cash, monitor costs and investigate skipped rounds. A paper fill never spends brokerage funds. AI and research calls can consume a paid allowance.

## How to use this document

| Question | Start here |
| --- | --- |
| Why build this system? What does a user see? | [Purpose](#1-purpose) · [Simple architecture](#2-simple-architecture) · [User journeys](#3-user-journeys) |
| What starts what? How does a trader decide? | [Detailed architecture](#4-detailed-architecture) · [Runtime flows](#5-runtime-flows) · [Agents and models](#6-agents-and-models) |
| Which tools, APIs and credentials are involved? | [MCP contracts](#7-mcp-contracts) · [API inventory](#8-api-inventory) |
| How are prices, fills and balances calculated? | [Market data](#9-market-data) · [Paper ledger](#10-paper-ledger) · [Storage](#11-storage) |
| How do I operate, troubleshoot and test it? | [Dashboard](#12-dashboard) · [Deployment](#13-deployment) · [Configuration](#14-configuration) · [Operations](#15-operations) · [Verification](#16-verification) |
| Where are the risks and extension points? | [Trust boundaries](#17-trust-boundaries) · [Decisions](#18-architecture-decisions) · [Roadmap](#19-roadmap) · [Source map](#20-source-map) · [Glossary and references](#21-glossary-and-references) |

The diagrams use Mermaid. Open the file in a Markdown viewer that supports Mermaid. The overview explains responsibility. The component view follows process boundaries. The sequences specify call order and failure branches. The structure draws on [C4 views](https://c4model.com/diagrams) and [arc42 architecture documentation](https://docs.arc42.org/home/). The quality scenarios describe checks and constraints, not a certification or production service guarantee.

## 1. Purpose

### People and their questions

| Stakeholder | Decision this guide supports | Inspect |
| --- | --- | --- |
| Operator | Can I leave the scheduler running, and why was this round skipped? | [User journeys](#3-user-journeys), [admission logic](#5-runtime-flows) and [operations](#15-operations) |
| Strategy reviewer | Did the value change come from the market, a fill, or a funding adjustment? | [Ledger calculation](#10-paper-ledger) and [saved history](#11-storage) |
| Integration developer | Which tools can the model request, and which process actually calls each provider? | [Tool contracts](#7-mcp-contracts) and [network contracts](#8-api-inventory) |
| Service owner | Which files do I protect, which services can incur charges and how do I recover? | [Deployment](#13-deployment), [failure handling](#15-operations) and [trust boundaries](#17-trust-boundaries) |

### Why run a paper experiment?

A developer wants to compare four investment approaches against the same Indian equity market. One might wait for a price below estimated value. Another might act on a macroeconomic event. To make the comparison meaningful, each needs its own cash, positions, strategy, and research history, with common price checks and execution rules. Repeating this manually would make it hard to reconstruct what happened, which price was used, or how much of a difference came from funding.

AutoTradingMCP runs those decisions as a **paper experiment**. Zerodha supplies NSE quotes. AI agents can research opportunities, decide to hold cash, and simulate buying or selling. A local ledger records each fill and its rationale. The dashboard lets an operator compare portfolios and inspect activity. The outcomes depend on the prompts, timing, models and data. They do not establish the future performance of a strategy.

### Goals and constraints

| Goal | How to recognize it in the implementation |
| --- | --- |
| Keep brokerage money out of the simulation | Only login and quotes use Kite. The two paper fill tools change a local account. There is no broker order submission, brokerage account reconciliation, or funds transfer path. |
| Give each trader a defined opportunity set | An operator selects the allowed symbols. Agents select possible trades within that watchlist. Python enforces membership on buys. |
| Make bad market data visible | A missing or rejected quote blocks affected valuation or execution. Preflight checks the full watchlist. There is no synthetic price fallback. |
| Explain each portfolio | The UI shows the current strategy, simulated holdings, signed transaction history, rationale, value, P&L and recent activity. |
| Preserve experiments across restarts | A named volume stores the INR ledger and local research memory. Starting capital changes apply by difference on supervised startup. |
| Control operating cost | Check the exchange and quotes before agent work. Model, research and search usage can still cost real money. |

**Intended operating envelope.** One trusted operator, one writable local ledger, four named paper traders and one supervisor. A local development session and a Docker deployment normally use different data directories. The code does not implement a multi-tenant brokerage, a backtester, a streaming exchange, or an order-management system. No production latency, return, or availability target has been measured.

## 2. Simple architecture

Read the arrows as the direction of a request or a write. Every paper buy and sell ends at the local ledger. The only market-data path to Zerodha is for quotes.

```mermaid
flowchart TB
    U["Operator"]
    UI["Dashboard · Gradio"]
    S["Scheduler · NSE calendar and quote check"]
    A["Four paper traders and their researchers"]
    M["Account and price tools"]
    R["Search, Fetch and Memory tools"]
    L["AI model providers"]
    K["Zerodha Kite quotes"]
    DB[("Local paper ledger, logs and prices")]
    G[("Per-trader research memory")]
    WWW["SearXNG and public websites"]
    U -->|View| UI
    U -->|Configure and start| S
    S -->|Eligible round| A
    A -->|Reason| L
    A --> M
    A --> R
    R --> G
    R --> WWW
    M -->|Paper fills| DB
    M -->|Read prices| K
    UI -->|Read accounts and logs| DB
    UI -->|Value holdings| K
    S -->|Check watchlist| K
```

The three arrows into Kite share the same quote code and cache. The browser does not run agents. The scheduler can trade while every browser is closed. Conversely, a user can open the UI while the scheduler is asleep and still cause a price lookup for an existing holding.

## 3. User journeys

### 3.1 First use

1. **Configure on the host.** Keep the existing private `.env`. For a new installation start with [the example](../.env.example). Choose a starting amount, optional trader overrides, the NSE list, run cadence and provider credentials. Avoid copying the file into the image or sharing its contents.
2. **Authorize market data.** Run `uv run zerodha_login.py` on a host with a browser. Kite authenticates the user. Paste the registered redirect URL or request token into the hidden terminal prompt. [The helper](../zerodha_login.py) exchanges it and writes the session token into the local file. The dashboard has no interactive login callback.
3. **Check one quote.** `uv run market.py` requests the first watchlist symbol through the usual quote path. A host check uses the host's own working directory, session file and quote cache. It does not confirm that an existing container sees the same mount.
4. **Start the pair.** Use `docker compose up -d --build --wait` from this project directory. Stop any separately launched scheduler first. SearXNG starts first. The trading service starts the dashboard and then the scheduler. The first eligible check can start paid AI work immediately.
5. **Observe.** Open [the dashboard](http://localhost:7860) on the host. Each column represents an independent account. Hover the information icon or tap it, scroll the strategy, and compare current value, P&L, holdings, fills and activity. The dashboard provides no order-entry form.
6. **Diagnose a quiet round.** Check the scheduler logs for a closed exchange or quote failure before diagnosing an agent. If the UI is healthy but prices are unavailable, run `docker compose exec -T trading python /app/market.py` to check the actual container environment. A successful CLI quote covers one symbol. A scheduled preflight needs all watchlist symbols.

### 3.2 Daily operation and configuration changes

| Operator action | Result and next check |
| --- | --- |
| Start before market open | The first check can skip. With the default interval a 09:00 IST start can next check around 10:00, even if a session opens at 09:15. There is no separate wake-up at the opening bell. |
| Leave the UI open | Each active card periodically refreshes portfolio and logs. Refreshes can read quotes when holdings exist. The timers do not run the AI agents. |
| Renew a Kite token | Complete the host login. Run `docker compose up -d --force-recreate --wait` to remount the current file, then check a quote inside the container. No image rebuild is needed for a token change. |
| Change simulated funding | Adjust `INITIAL_BALANCE` and applicable overrides in `.env`. Recreate the service after the current round finishes. Inspect the startup log and refresh the dashboard. See [capital reconciliation](#10-paper-ledger). |
| Change the code or image dependencies | Rebuild and recreate with `docker compose up -d --build --force-recreate --wait`. Each new scheduler starts in trading mode. |
| Stop for maintenance | `docker compose stop` stops both processes. `docker compose down` also removes the service container and project network while retaining its named volume. Keep the Compose project name and volume consistent. |

### 3.3 A concrete journey through one round

Suppose Warren starts with ₹25,000 cash and no positions. During an eligible session, a complete watchlist snapshot is available. The agent reads the portfolio and strategy. It can ask the researcher for evidence about a watchlisted company, inspect the current share price, then choose to hold cash or call a paper tool. A buy preview for ten shares at ₹100 shows a ₹100.20 execution price and ₹1.19 in charges. A completed buy leaves ₹23,996.81 cash. The dashboard marks the shares at ₹1,000 and shows −₹3.19 net P&L. See [the fill sequence](#10-paper-ledger).

## 4. Detailed architecture

**Reading the component view.** Open the large diagram at full width for implementation work. Solid arrows show requests, process starts or writes. Dashed arrows show configuration or optional export. Each process imports its own copy of the Python domain modules. The shared cache, quote lock and persisted rows connect the copies.

- **Follow a decision.** Start with the floor, follow a trader through its researcher and tool sessions, then follow the account server to the ledger.
- **Follow a price.** Start with the scheduler, dashboard, market server or account method. Each can reach the same price reader and external quote endpoint.
- **Follow a secret.** Start with the host file. The login helper runs on the operator's machine. The read-only mount and selected child environment settings connect the remaining consumers.

Compose runs a private SearXNG service and a trading service. Inside the trading container, the UI and floor are independent Python processes. The diagram expands **one** of four concurrent trader runs. A solid arrow indicates a call, data access or process launch. A dotted arrow indicates an optional path or configuration dependency. The agent boxes represent SDK objects inside the scheduler. The five stdio servers are child processes.

```mermaid
%%{init: {"flowchart":{"nodeSpacing":15,"rankSpacing":35,"curve":"linear"}}}%%
flowchart TB
    subgraph Host["Host and operator"]
        U["Operator and browser"]
        Login["zerodha_login.py"]
        Env["Host .env"]
        U --> Login
        Login -->|Save session| Env
    end
    subgraph Service["Compose trading service"]
        Sup["docker_start.py"]
        UI["app.py and util.py"]
        Floor["trading_floor.py"]
        Sup -->|Start and probe UI| UI
        Sup -->|Start after readiness| Floor
        subgraph Lane["One trader lane inside traders.py"]
            Orchestrator["Trader.run and AsyncExitStack"]
            Client["accounts_client.py"]
            Prompts["templates.py"]
            Trader["Trader agent and Runner"]
            R["Researcher sub-agent"]
            T["SDK traces and tracers.py"]
            Orchestrator --> Client
            Orchestrator --> Prompts
            Prompts --> Trader
            Trader -->|Researcher tool| R
            Trader --> T
            R --> T
        end
        Floor -->|Gather four lanes| Orchestrator
        subgraph MCP["Local MCP servers over stdio"]
            AS["accounts_server.py"]
            MS["market_server.py"]
            F["Fetch"]
            Memory["LibSQL Memory"]
            Search["SearXNG MCP"]
        end
        Trader -->|Six tools| AS
        Trader -->|One price tool| MS
        Client -->|Two separate resource sessions| AS
        R --> F
        R --> Memory
        R --> Search
        subgraph Domain["Python modules imported in each process"]
            Acc["accounts.py and reset.py defaults"]
            Prices["market.py and NSE calendar"]
            Store["database.py"]
            Acc --> Prices
            Acc --> Store
            Prices --> Store
        end
        AS --> Acc
        MS --> Prices
        UI --> Acc
        UI -->|Read logs| Store
        Floor -->|Gate and preflight| Prices
        T -->|Trace events| Store
        Sup -->|Apply funding under lock| Acc
    end
    subgraph Disk["Persistent paper-data volume"]
        Ledger[("accounts_inr.db")]
        Mem[("memory per trader")]
        Locks["Scheduler and quote locks"]
    end
    subgraph Remote["Separate network and trust boundaries"]
        Kite["Kite login and session API"]
        Quotes["Kite GET quote"]
        AI["OpenAI or configured model provider"]
        Trace["Optional SDK trace export"]
        Web["Web origins and robots rules"]
        SX["SearXNG · private Compose service"]
    end
    U -->|Loopback HTTP 7860| UI
    Env -.->|Read-only mount| Sup
    Env -.-> Prices
    Login --> Kite
    Prices --> Quotes
    Trader --> AI
    R --> AI
    T -.-> Trace
    Search -->|HTTP POST /search| SX
    SX --> Engines["Public search engines"]
    F --> Web
    Memory --> Mem
    Store --> Ledger
    Sup --> Locks
    Prices --> Locks
```

### Boundaries and ownership

| Boundary | Owner and responsibility | Consequence |
| --- | --- | --- |
| Browser ↔ Gradio | [app.py](../app.py) builds and refreshes views. [util.py](../util.py) supplies styles, browser behavior and colors. | The dashboard reads Python objects and SQLite directly. It does not send portfolio refresh requests through the researcher. |
| Supervisor ↔ children | [docker_start.py](../docker_start.py) owns process order, lock, capital sync and shutdown. | A failed child ends this service instance. A valid HTTP response proves UI availability only. |
| Scheduler ↔ agent lanes | [trading_floor.py](../trading_floor.py) makes the admission decision. [traders.py](../traders.py) owns the agents and tool sessions. | Four asynchronous runs share a round boundary, with individual error handling. |
| Agent ↔ MCP | [mcp_params.py](../mcp_params.py) selects commands and environment. [accounts_client.py](../accounts_client.py) also reads resources independently. | A model chooses tools. Python validates fills. No Gradio route proxies an unrestricted JSON-RPC request. |
| Domain ↔ state | [accounts.py](../accounts.py) owns paper accounting. [database.py](../database.py) stores JSON and log rows. [market.py](../market.py) owns quote validation and snapshot access. | No separate backend API or database service is required. Multiple processes share a writable directory. |
| Local processes ↔ external systems | The login utility exchanges a session. Quotes, optional research, model inference and tracing cross separate network boundaries. | Quote access can fail while the UI and ledger remain available. Model and research requests can have independent costs. |

## 5. Runtime flows

| Task | Entry point | Completion condition |
| --- | --- | --- |
| Start both workers | [Supervisor](../docker_start.py) | Both processes run or the supervisor exits with the failing stage. |
| Check eligibility | [Trading floor](../trading_floor.py) | Skip or wait for the four trading attempts, then sleep. |
| Build an individual decision | [Trader](../traders.py) | A final answer, caught error or cancellation releases the managed sessions. |
| Record a fill | [Accounts server](../accounts_server.py) | A validated mutation is committed, or an exception reaches the tool client. See [the ledger sequence](#10-paper-ledger). |
| Update a card | [Dashboard](../app.py) | A callback returns new values or skips an unchanged component. See [UI refresh](#12-dashboard). |

### 5.1 Container boot and shutdown

```mermaid
sequenceDiagram
    participant Op as Operator
    participant C as Compose
    participant S as Supervisor
    participant DB as SQLite and locks
    participant U as Dashboard
    participant F as Scheduler
    Op->>C: Recreate service with current host file
    C->>S: Start under init, working directory /data
    S->>S: Load settings and check positive interval
    S->>DB: Acquire exclusive supervisor file lock
    S->>DB: Initialize tables and reconcile funding
    alt Lock busy or invalid initial funding
        S-->>C: Exit before starting workers
    else Ready to serve
        S->>U: Launch app.py
        U->>DB: Load or seed each account
        S->>U: Probe GET /config until ready
        alt Dashboard fails or startup times out
            S-->>C: Exit and clean up children
        else HTTP 200
            S->>F: Launch trading_floor.py
            F->>F: First exchange check immediately
            S->>S: Poll both child processes
        end
    end
    Op->>C: Stop service
    C->>S: Forward termination signal
    S->>U: Interrupt and wait
    S->>F: Interrupt and wait
    S->>DB: Release scheduler lock
```

1. [Compose](../compose.yaml) mounts the existing host file at `/app/.env` read-only and the named volume at `/data`. Missing bind sources fail early. The image runs a non-root user.
2. [docker_start.py](../docker_start.py) loads configuration with override enabled, validates the positive interval, creates `memory/` and attempts `.paper-scheduler.lock` with a zero-second wait. A competing supervisor against the same lock file exits. Direct invocations of `trading_floor.py` bypass this check.
3. Importing [database.py](../database.py) initializes tables if missing. The supervisor calls `sync_starting_balances()` under the lock. A rejected reduction stops startup before either child starts.
4. The supervisor launches [app.py](../app.py). It polls `http://127.0.0.1:7860/config` every 0.5 seconds with a two-second request timeout and a 90-second readiness deadline. Only a 200 response allows the scheduler to launch.
5. The supervisor checks child exit status every second. On shutdown or a child exit it interrupts remaining processes, waits up to ten seconds per child and kills a child that does not exit. Compose enables an init process, a 30-second stop grace period and `unless-stopped` restart behavior.
6. Docker's separate health check probes the Gradio config endpoint every 30 seconds. It has a five-second timeout, a 60-second start period and three retries. A failed quote check or a stuck agent can coexist with a healthy HTTP endpoint.

### 5.2 Scheduler decision tree

```mermaid
flowchart TD
    Boot["Register LogTracer and create four Trader objects"] --> Check{"Override enabled or NSE session open?"}
    Check -->|No| Closed["Log closed market"]
    Check -->|Yes| Pre["Get required watchlist prices in a worker thread"]
    Pre -->|MarketDataError| Skip["Print skip reason"]
    Pre -->|All required prices present| Run["Run four traders concurrently"]
    Run --> Done["Wait for every trader to return"]
    Skip --> Sleep["Sleep configured minutes"]
    Closed --> Sleep
    Done --> Sleep
    Sleep --> Check
```

[The loop](../trading_floor.py) uses an integer number of minutes. The next check is **finish time plus interval**, so a 14:45 round lasting 12 minutes with a 60-minute interval leads to a check near 15:57. There is no backfill of missed rounds. Each admitted round starts only after the preceding one has returned in that scheduler.

- **Closed at entry.** With the default override disabled, the loop skips preflight and trader runs. That branch creates no research sessions or model turns. The SDK and local tracer may already have initialized.
- **Open at entry.** A synchronous quote read runs via `asyncio.to_thread`. A `MarketDataError` prints a skip reason. A failed preflight never enters `asyncio.gather`. A calendar failure or unexpected exception outside that handler can exit the scheduler.
- **Closes during work.** No deadline cancels a previously admitted agent round. Further provider calls, tool invocations and paper fills may occur after close. An independent dashboard valuation can also fetch prices.
- **Override enabled.** The scheduler bypasses the exchange gate for testing. It still needs valid price data. The quote filter uses the actual calendar when judging timestamps. Off-session last prices can be old.

### 5.3 One trader, from resource read to saved decision

```mermaid
sequenceDiagram
    participant F as Trading floor
    participant T as Trader object
    participant C as Account client
    participant A as Accounts MCP
    participant Run as Agent runner
    participant R as Researcher tool
    participant M as Market MCP
    participant L as Local account and SQLite
    F->>T: run in parallel with the other traders
    T->>T: Create trace and enter five MCP sessions
    T->>T: Build Researcher tool and trader agent
    T->>C: Read account resource
    C->>A: New stdio session, initialize and read
    A->>L: Account.get and report, save valuation
    L-->>T: JSON report via resource client
    T->>T: Drop time series from initial message
    T->>C: Read strategy in another short session
    C->>A: Initialize and read strategy
    A-->>T: Strategy text via client
    T->>Run: Trade or rebalance message, max 30 outer turns
    opt Agent requests research
        Run->>R: Pass question to nested agent
        R->>R: Optionally search, fetch and use graph
        R-->>Run: Research summary
    end
    opt Agent looks up a stock
        Run->>M: lookup_share_price
        M-->>Run: INR price or error
    end
    opt Agent requests a simulated fill
        Run->>A: buy_shares or sell_shares
        A->>L: Validate, price, update and report
        L-->>Run: Paper receipt and account JSON via MCP
    end
    Run-->>T: Final response or error
    T->>T: Close sessions and trace, flip mode
    T-->>F: Finish this lane
```

Tool order and call counts vary by model. The diagram shows one possible path. The two resource reads use their own short-lived account-server processes. Subsequent account tool calls use the server attached for the round. The UI constructs a separate `app.Trader` presentation object. It never calls the scheduler's `traders.Trader.run`.

### 5.4 State transition rules

| Event | Next decision mode | Durable effect |
| --- | --- | --- |
| Construct a scheduler | Trade for all four | Existing ledger and research files remain available. |
| Closed market or preflight rejection | Keep current mode | Preflight can update the quote cache. No agent account report is requested. |
| Trade attempt completes, holds, or raises an exception caught by `Trader.run` | Rebalance | Successful earlier tool mutations remain committed. |
| Rebalance attempt completes or raises a caught exception | Trade | Strategy changes and fills already made survive. |
| Scheduler process restarts | Trade | In-memory alternation starts over. There is no durable round cursor or resume token. |

A failed discovery call on one lane can put that trader into rebalancing on its next attempt even if it made no transactions. Inspect the trace and account log before manually repeating a round.

## 6. Agents and models

### 6.1 Fixed identities and mutable behavior

The order of [trading_floor.py](../trading_floor.py) determines the association of trader name, displayed trait and model. [reset.py](../reset.py) supplies initial instructions under lower-case names. Each trader can change the strategy text on its account. The UI trait stays associated with its configured name.

| Trader and displayed trait | Initial strategy translated into an operating question | Optional multi-model selection |
| --- | --- | --- |
| Warren · Patience | Is a durable company priced below its estimated value? | `OPENAI_MODEL` |
| George · Bold | Does a macroeconomic shift challenge the market's prevailing assumptions? | `deepseek-chat` |
| Ray · Systematic | How do cycles, rates and diversification affect portfolio risk? | `gemini-2.5-flash-preview-04-17` |
| Cathie · Innovation | Which Indian businesses show evidence of adoption and growth in new technologies? | `grok-3-mini-beta` |

Each trader and its researcher share a model. With `USE_MANY_MODELS=false`, all four use `OPENAI_MODEL` (default `gpt-5.4-nano`). With mixed models enabled, this setting applies to Warren and his researcher. Model IDs describe the configured strings. Verify preview or beta availability with the provider before enabling the alternative set. Comparisons across different models and different strategies confound both variables.

### 6.2 Code path and prompts

| Stage | Call and effect |
| --- | --- |
| Start | `create_traders()` zips the three parallel configuration lists. Each `Trader` holds its identity, model, current agent and `do_trade=True`. The scheduler retains these four objects across checks. |
| Scope | `run_with_trace()` chooses a trace name. `run_with_mcp_servers()` opens trader and researcher contexts with nested `AsyncExitStack` instances. Servers open before the model chooses whether to use their tools. A broken research server can therefore block a lane even when no search would be requested. |
| Research | `get_researcher()` builds a new agent with a research prompt and the three research servers. `get_researcher_tool()` exposes that agent under `Researcher`. Its own tool calls and model turns occur inside the nested run. |
| Agent | `create_agent()` pairs that tool with the two trader servers and trader instructions. Both agents use the same model choice for one lane. The researcher lacks the account and market server lists. |
| Context | `get_account_report()` reads a report, decodes JSON, drops `portfolio_value_time_series` from this copy, and re-encodes the rest. The strategy is fetched again as a resource. Holdings, balances, transactions and rationales can still reach the model. Paper tool replies can contain the entire report including time series. |
| Decision | [templates.py](../templates.py) builds researcher instructions, research tool description, trader instructions, and trade or rebalance messages. Trading emphasizes new candidates. Rebalancing emphasizes existing exposure and possible strategy revision. Both include time, account, watchlist and simulated INR constraints. |
| Execution | `Runner.run(..., max_turns=MAX_TURNS)` allows 30 outer agent turns. The application's nested tool does not pass that limit to its own runner. The installed Agents SDK resolves a separate default for that call. One round can incur multiple requests per trader, research calls, retries and trace export. |
| Completion | The SDK result is awaited. The scheduler discards the returned final appraisal. The persisted account, tool effects and selected trace events are the operator-visible evidence. A caught per-trader error is printed before the phase toggles. |

The researcher prompt suggests multiple searches, URL retrieval on rate limits and reuse of entity knowledge. These instructions guide a probabilistic agent. There is no fixed number of searches or enforced automatic fallback. The trader prompt refers to shared memory, but only the researcher receives the graph server and each name selects its own database. This discrepancy matters when explaining why another trader cannot recall a fact.

### 6.3 Model routing

[traders.py](../traders.py) checks the model identifier in order. A slash takes priority over provider-specific substring tests. The first match wins. [trading_floor.py](../trading_floor.py) supplies the configured list. No provider failover policy is implemented.

| Matching rule | Model route | Secret variable | Normal use |
| --- | --- | --- | --- |
| Contains `/` | OpenRouter via `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` | Extension route for a qualified model ID, absent from both built-in lists |
| Contains `deepseek` | DeepSeek via `https://api.deepseek.com/v1` | `DEEPSEEK_API_KEY` | George in multi-model mode |
| Contains `grok` | xAI via `https://api.x.ai/v1` | `GROK_API_KEY` | Cathie in multi-model mode |
| Contains `gemini` | Google via `https://generativelanguage.googleapis.com/v1beta/openai/` | `GOOGLE_API_KEY` | Ray in multi-model mode |
| Otherwise | String model resolved by the Agents SDK and OpenAI client | `OPENAI_API_KEY` | All four by default, Warren in multi-model mode |

The alternative branches require their own key and create `AsyncOpenAI` clients wrapped in `OpenAIChatCompletionsModel`. Requests use the provider's compatible chat interface. The default SDK provider normally uses the Responses API for these plain OpenAI model names. SDK defaults and provider model availability depend on installed versions. A missing selected alternate key raises when the agent is built. See [API inventory](#8-api-inventory) for data leaving the process.

## 7. MCP contracts

**Five distinct MCP programs.** The application owns three Python MCP servers and starts two third-party programs. Every one communicates locally over stdio. The private SearXNG JSON API and the URLs retrieved by Fetch are separate network services. There is no project-managed remote HTTP MCP endpoint.

### 7.1 Who can call what?

```mermaid
flowchart TB
    subgraph Host["Agent host in trading_floor.py"]
        T["Trader agent"]
        R["Researcher agent"]
        C["Direct resource client"]
        T -->|Nested SDK tool| R
    end
    subgraph Local["Project MCP servers"]
        A["Accounts · six tools and two resources"]
        P["Market · one price tool"]
        S["SearXNG bridge · Python"]
    end
    subgraph Third["Fetch and Memory subprocesses"]
        F["Fetch · Python"]
        G["Memory · Node"]
    end
    T -->|stdio tools| A
    T -->|stdio tools| P
    C -->|stdio resources| A
    R -->|stdio| F
    R -->|stdio| G
    R -->|stdio| S
    A -->|Local account methods| DB[("INR ledger")]
    A -->|Direct price import| Price["market.py"]
    P --> Price
    Price -->|Quote snapshot| DB
    Price -->|HTTPS| Kite["Kite"]
    F -->|URL request| Page["Web origin"]
    G --> Graph[("Trader-specific file")]
    S -->|HTTP POST /search| Search["Private SearXNG"]
    Search --> Engines["Public search engines"]
```

The trader has seven directly discovered MCP tools plus one SDK agent tool. The researcher has three MCP connections and one local SDK calculator, `estimate_round_trip`, for standalone entry and exit scenarios. An MCP **tool** is a callable operation with a schema. An MCP **resource** is read by URI. The SDK's `Researcher` is an agent exposed as a tool inside the runner. Its invocation creates nested model work without adding a sixth MCP program.

### 7.2 Server launch and lifetime

| Implementation | Client and scope | Docker command | Host command or configuration |
| --- | --- | --- | --- |
| [accounts_server.py](../accounts_server.py) | Trader actions, and temporary client sessions for account and strategy | Current Python interpreter and absolute script path | Same interpreter as the parent, resolved from the source path |
| [market_server.py](../market_server.py) | Trader price lookup | Current Python interpreter and absolute script path | Same as accounts |
| Fetch | Researcher per trader | `mcp-server-fetch` in `/opt/fetch` | `uvx mcp-server-fetch` |
| Memory | Researcher per trader | `mcp-memory-libsql` | `npx -y mcp-memory-libsql` with `LIBSQL_URL=file:./memory/{name}.db` |
| SearXNG | Researcher per trader | search_server.py via the current Python interpreter | SEARXNG_URL defaults to http://127.0.0.1:8888 on the host |

<!-- Disabled Tavily configuration for rollback:
| Tavily | Researcher per trader | `tavily-mcp` | `npx -y tavily-mcp@latest` with `TAVILY_API_KEY` |
-->

[Server parameters](../mcp_params.py) choose preinstalled third-party binaries when `MCP_PREINSTALLED=1`. The image sets that switch. Host commands can resolve packages at runtime, and can therefore drift from the [Node lockfile](../package-lock.json) and [Fetch installation](../Dockerfile). For a comparable experiment use the same image and record its ID.

**Protocol lifecycle.** The client starts a child process, initializes the MCP session, discovers tools or reads a resource, consumes responses and closes the streams. MCP carries JSON-RPC messages on stdin and stdout. Keep diagnostics on stderr to protect the protocol stream. The five managed sessions per trader have a 120-second client session timeout setting. The two direct resource clients use `mcp.ClientSession` with its own defaults. An SDK round has no application-wide time deadline.

**Capacity calculation.** When all four lanes reach tool setup, 4 × (2 trader + 3 research) gives 20 managed server sessions. Two extra short account-server launches per lane give eight additional starts across a successful full round, up to 28 logical server launches excluding wrapper processes. The short resource sessions are sequential within each lane. This is a planning count, not a count of simultaneous processes or API charges. No round-level pool keeps these five servers alive between rounds.

### 7.3 Project-owned tools

These are stdio operations. The name column is the tool's public identifier. Money values use simulated INR. `name` is a string provided by the caller. Every registered tool is visible to the corresponding agent whenever that server is attached.

| Tool | Required arguments | Result and side effects | Important failure or constraint |
| --- | --- | --- | --- |
| `get_balance` | `name: str` | Returns paper cash as a float. `Account.get` can create a new account. | Cash differs from portfolio value when stocks are held. |
| `get_holdings` | `name: str` | Returns a symbol-to-integer-quantity mapping. | Name case normalizes. The caller is not bound to the account by an authorization check. |
| `preview_trade` | `name: str, side: str, symbol: str, quantity: int` | Estimates a buy or sell, including fee revisions, cash change and affordability. | Uses the quote cache and leaves the paper account untouched. Execution rechecks prices and fees. |
| `buy_shares` | `name: str, symbol: str, quantity: int, rationale: str` | Calls `Account.buy_shares`. Returns a receipt string followed by the serialized report. | Requires an allowed ticker, positive whole shares, valid quotes for the post-fill valuation and enough cash including spread and fees. |
| `sell_shares` | Same four inputs | Calls `Account.sell_shares`. Records a negative transaction quantity and returns the paper receipt and report. | Requested size must be available. Sale of an existing holding is possible after watchlist removal. |
| `change_strategy` | `name: str, strategy: str` | Replaces the account strategy, saves, logs and returns confirmation text. | The rebalance prompt mentions this capability. The server is also present in trading mode. |
| `lookup_share_price` | `symbol: str` | Returns one watchlisted last price as a float. | Invalid symbols, non-members, missing quotes and access failures surface as errors. |

[Account contracts](../accounts_server.py) · [Market contract](../market_server.py) · [Business rules](../accounts.py)

In this implementation the MCP functions call account methods directly. A client receiving a tool-level error needs to distinguish that from server startup failure. The repository has no custom, stable application error envelope for every tool. Type hints and MCP input schemas are the first validation layer. Account methods enforce inventory and cash independently. The model can submit a rationale as text. There is no automated check that its assertions are true.

### 7.4 Resources and client helpers

| URI template | Resource response | Side effects and consumer |
| --- | --- | --- |
| `accounts://accounts_server/{name}` | JSON text from `Account.report()` | Loads or creates the named account, prices holdings, appends a valuation sample, saves, and logs. The trader removes chart history from the initial model input. This read can change local state. |
| `accounts://strategy/{name}` | Current strategy text | Loads or creates the account and logs a strategy read. The agent receives it separately even though the account report also includes the strategy. |

[accounts_client.py](../accounts_client.py) calls `stdio_client` and `ClientSession.initialize()` for each resource read and consumes the first text block. The functions for `list_accounts_tools`, `call_accounts_tool` and `get_accounts_tools_openai` provide an alternative FunctionTool adapter. The scheduled path attaches server instances directly and uses this client only for the two resources. Treat discovery helpers as a separate integration surface when modifying schemas.

### 7.5 Research tool catalogue

The table records the **offline discovery** result from the local `auto-trading-mcp:local` image. A temporary, network-disabled container used ephemeral storage without search credentials. Each entry shows the required argument names advertised by `tools/list`. The live session's schema supplies optional fields and result formats. Tool discovery does not invoke a paid search, a website or a broker.

| Server and tool | Required input | Typical result or state change |
| --- | --- | --- |
| Fetch · `fetch` | `url` | Retrieves a requested web resource. May also consult robots policies. A site can reject, redirect or return content that cannot be extracted. |
| Memory · `create_entities` | `entities` | Creates named entities with observations in the trader's graph. |
| Memory · `search_nodes` | `query` | Retrieves matching stored nodes. |
| Memory · `read_graph` | None | Reads the graph visible in that database. Large graphs can increase model context. |
| Memory · `create_relations` | `relations` | Links entities. |
| Memory · `delete_entity` | `name` | Removes a stored entity. A graph change can survive account resets. |
| Memory · `delete_relation` | `source, target, type` | Removes an identified edge. |
| Search · search_web | query | Returns up to five titles, source URLs, bounded snippets and optional publication dates. Optional limit defaults to four. time_range accepts day, month or year. |

<!-- Disabled Tavily configuration for rollback:
| Tavily · `tavily_search` | `query` | Search results with source links and excerpts. |
| Tavily · `tavily_extract` | `urls` | Content extracted from a set of URLs. |
| Tavily · `tavily_crawl` | `url` | Related page content from a starting URL. |
| Tavily · `tavily_map` | `url` | Discoverable URLs under a site. |
| Tavily · `tavily_research` | `input` | A research task or result handled by Tavily. This is distinct from the application's nested `Researcher` agent. |
-->

The researcher uses `search_web` for discovery, Fetch for details and Memory for recall. The configured model (`gpt-6-luna` in the operator setup) summarizes the returned evidence with source URLs, dates where available and uncertainty. Search engines can block requests. An empty list means no matches. The bridge reports engine failures separately. The instructions request up to three searches and two page fetches per research request. These are model instructions, not enforced quotas. Discovery reports 15 MCP tools across five programs, plus two account resource templates.

### 7.6 Examples for an integration developer

The examples show **illustrative client arguments**. Use a disposable ledger and fixture prices when exercising them. They are not HTTP paths.

```json
{
  "name": "buy_shares",
  "arguments": {
    "name": "Warren",
    "symbol": "NSE:INFY",
    "quantity": 2,
    "rationale": "Synthetic fixture for the paper ledger"
  }
}
```

In an MCP session, pass the name and arguments to `session.call_tool`. To read the account, `session.read_resource("accounts://accounts_server/Warren")` returns MCP content. The receipt begins with human-readable confirmation, while the account resource supplies JSON text. A consumer should parse the resource JSON rather than passing the entire fill receipt to `json.loads`.

## 8. API inventory

### Choosing an integration point

| Desired change | Use this interface | Reason |
| --- | --- | --- |
| Add a read-only quote operation | Add a typed method in [market_server.py](../market_server.py) over [market.py](../market.py). | Provider access and validation stay behind a common Python boundary. |
| Add an account mutation | Put deterministic checks and persistence in [accounts.py](../accounts.py). Expose a scoped MCP tool only if the model needs it. | Cash, watchlist and position limits must hold regardless of the prompt. |
| Supply report text to a runner | Use resource readers in [accounts_client.py](../accounts_client.py). | The application controls what enters the initial context even when the agent decides to call no tools. |
| Show a stored fact in a card | Add a view reader and an output to [app.py](../app.py). | A dashboard read need not start a researcher or append a valuation sample. |
| Add a research service | Add a descriptor in [mcp_params.py](../mcp_params.py), select the role and define its network and data boundaries. | A stdio server can still call a paid external endpoint. |

The project exposes functionality through Gradio callbacks, Python methods, MCP operations, CLI commands and SQLite. Each row below names the integration owner. An API key for one provider cannot substitute for another provider's credentials.

### 8.1 Direct application calls

| Initiator and transport | Target and contract | Failure behavior or usage |
| --- | --- | --- |
| Browser navigation from [zerodha_login.py](../zerodha_login.py) | `https://kite.zerodha.com/connect/login` with `v=3` and the application key | The browser returns to a pre-registered redirect. The operator pastes the redirect URL or its request token. No server callback is installed. |
| Host login helper · HTTPS POST | `https://api.kite.trade/session/token` with form fields `api_key`, `request_token` and `checksum`, plus `X-Kite-Version: 3` | Ten-second Requests timeout, redirects disabled. Validate success and the token shape before replacing `ZERODHA_ACCESS_TOKEN`. Keep the secret and generated material out of logs. |
| [market.py](../market.py) · HTTPS GET | `https://api.kite.trade/quote` with repeated `i=NSE:SYMBOL`, version 3 and token authorization | Eight-second Requests timeout, redirects disabled. Reads the `data` object keyed by normalized symbol. Invalid responses raise `MarketDataError`. |
| Host browser · HTTP | `http://localhost:7860/` through Compose's loopback port | Gradio serves the UI and its framework-generated callback transport. [app.py](../app.py) wires Python functions to components. There is no separately authored public trading REST controller. |
| Supervisor and image probe · HTTP GET | `http://127.0.0.1:7860/config` inside the container | Startup gate and Docker health probe. No model completion, trade execution or account reset is needed for the probe. |

### 8.2 Provider and tool traffic

| Caller | External API or destination | Data crossing the boundary |
| --- | --- | --- |
| OpenAI Agents SDK and client | Default `https://api.openai.com/v1/responses` in the inspected SDK configuration | Instructions, strategy, paper account context, tool schemas, research and results as selected by the run. Model output can ask for local tools. |
| Alternative model clients | Compatible chat completions beneath the [provider base URLs](#6-agents-and-models) | Provider-specific model ID and conversation. OpenRouter can forward data to another inference provider. Choices and availability depend on the account. |
| SDK tracing processor | Default exporter targets `https://api.openai.com/v1/traces/ingest` when enabled and configured | Trace and span data may include model inputs, responses or tool data. The additional local log processor is independent of remote export. |
| Local search MCP | POST http://searxng:8080/search (form data, format=json) | The bridge sends public keywords to SearXNG, which queries external engines. Only the trading service mounts the private .env. Search has no published port. |

<!-- Disabled Tavily configuration for rollback:
| Local Tavily tool | The inspected package references `https://api.tavily.com/search`, `/extract`, `/crawl`, `/map` and `/research` on that host | Search queries, source URLs, optional parameters or research input. The project passes the key to the stdio wrapper. The wrapper handles network transport and result conversion. |
-->
| Local Fetch tool | Web URLs chosen during research, with site-specific HTTP behavior | The destination sees the request and network origin. Content is external input. Fetch is not authenticated to the trader's Kite account by this application. |
| Research graph | `file:./memory/{name}.db` supplied to the local libSQL client | Entity and relation storage uses the configured local file URL. The application does not supply a hosted graph service endpoint. |
| Build and host package tooling | Docker image registry, Python package index and npm registry | Dependency names, versions and artifacts. Preinstalling tools moves package acquisition into the image build. Host `uvx` and `npx` execution can still require downloads. |

Provider URLs taken from SDK or packaged server defaults can differ with other releases, proxies and environment settings. Check the pinned local clients when developing provider-specific integrations. Only the login and quote calls above are direct application-owned requests to Kite. There is no Kite MCP order tool, broker portfolio sync, webhook receiver or remote action exposed by an outbound order API.

### 8.3 Session renewal

```mermaid
sequenceDiagram
    actor User as Operator
    participant Host as Host login helper
    participant Site as Kite browser login
    participant Token as Kite session API
    participant File as Host .env
    participant App as Docker service
    User->>Host: uv run zerodha_login.py
    Host->>File: Read application credentials
    Host->>Site: Open registered login flow
    User->>Site: Complete interactive authentication
    Site-->>User: Redirect with one-time request token
    User->>Host: Paste redirect or token at hidden prompt
    Host->>Token: Exchange token and checksum
    alt Valid response
        Token-->>Host: Session access token
        Host->>File: Save access token locally
        User->>App: Force-recreate with same named volume
        App->>File: Read updated read-only mount
        App->>App: Verify quote and check next round
    else Invalid response
        Token-->>Host: Rejection
        Host-->>User: Retry login with a fresh request token
    end
```

Kite's documented access token ordinarily expires at **06:00 IST the following day** and can be invalidated earlier. The request token is short-lived and used once. [Kite session documentation](https://kite.trade/docs/connect/v3/user/)

The quote client rereads the file on each network refresh. An editor or `set_key` can replace the host file, leaving an existing single-file bind mount attached to the previous file. Recreating the service reconnects it. Current scheduling treats denial as a skipped round. No automatic reauthorization, password storage, browser callback listener, daily alert or immediate retry upon re-login is implemented.

## 9. Market data

### 9.1 Session, watchlist and quote selection

[market.py](../market.py) normalizes each comma-separated watchlist entry by trimming, uppercasing, removing a leading `NSE:` and checking the ticker syntax. The first character must be alphanumeric. Up to 29 additional letters, digits, ampersands, dots or hyphens are accepted. A canonical symbol has a single `NSE:` prefix. First appearance determines order after deduplication. A BSE prefix, empty entry or arbitrary extra separator is invalid. Passing the syntax check does not prove the instrument exists.

The built-in ten-symbol list is `RELIANCE,TCS,INFY,HDFCBANK,ICICIBANK,SBIN,ITC,LT,MARUTI,BHARTIARTL`. `NSE_WATCHLIST` replaces that list. There is no scheduled NSE instrument download, index reconstitution job or automatic inclusion of all Nifty constituents. The operator sets the candidate universe. Agents decide what to examine or hold.

The session resolver queries the `NSE` calendar from `pandas_market_calendars` for the IST date and caches two date results per process. A session includes the opening instant and excludes the closing instant. The existing fixture checks 09:15–15:30 IST for 27 January 2026, a weekend and Republic Day. An installed calendar is a schedule. It cannot report an unexpected real-time trading halt.

### 9.2 Shared price retrieval

```mermaid
flowchart TB
    Req["Normalize and deduplicate requested symbols"] --> Empty{"Any required symbols?"}
    Empty -->|No| Cash["Return empty mapping, no quote call"]
    Empty -->|Yes| Union["Sort requested symbols plus watchlist"]
    Union --> Limit{"More than 500?"}
    Limit -->|Yes| Small["Use requested symbols alone"]
    Small --> Too{"Still over 500?"}
    Too -->|Yes| Err["Raise MarketDataError"]
    Too -->|No| Lock["Acquire quote file lock"]
    Limit -->|No| Lock
    Lock -->|Timeout| Err
    Lock --> Cache{"Same symbol list and snapshot age under 5 seconds?"}
    Cache -->|Yes| Needed{"Every requested price present?"}
    Cache -->|No| Live["Read session file and request Kite quotes"]
    Live -->|Transport or envelope error| Err
    Live -->|Success| Filter["Filter by price and in-session exchange timestamp"]
    Filter --> Store["Save accepted subset, batch and fetch time"]
    Store --> Needed
    Needed -->|No| Err
    Needed -->|Yes| Return["Return requested INR prices"]
```

| Rule | Behavior | Reason it matters |
| --- | --- | --- |
| Batch | The watchlist limit is 500. The union falls back to requested instruments alone if it would exceed 500. An oversized request itself fails. | A position removed from the watchlist can still be valued and sold if a valid quote exists. |
| Serialization | `FileLock` on `accounts_inr.db.quotes.lock`, 12-second acquisition timeout. | Prevents concurrent cache refreshes across processes using the same ledger directory. There is no general API rate limiter. |
| Cache key | `market` table, key `NSE`, exact sorted batch and wall-clock age `0 ≤ age < 5 s`. | A subset or a changed watchlist can result in a different batch. A cached response can outlive a token change for the rest of its short lifetime. |
| Access | Read the project's `.env` again on a cache miss. Fall back to the process key and access token when needed. Denied sessions and unavailable quotes produce an actionable market error. | The market module does not need the Kite secret to read quotes. Repeatedly hitting the endpoint cannot repair an expired token. |
| Payload | Require a successful response envelope, a mapping for each quote, and a positive finite numeric `last_price`. | Reject missing, non-numeric, infinite, nonpositive and boolean prices before using a fill price. |
| Freshness | During trading, interpret the response timestamp as IST. Accept an age from −30 through +300 seconds inclusive. | A quote 31 seconds in the future or 301 seconds old fails this filter. A clock error can affect the decision. Outside trading hours this timestamp test is bypassed. |
| Completeness | Store accepted prices, then compare them to the **requested** set. | A partial snapshot can be cached. One missing watchlist price prevents a scheduled round. A smaller query can still succeed when its own required set is complete. |
| Recovery | Missing data, file-lock timeout or provider failure aborts the affected quote operation. The scheduler waits for its next check. | No random number, fabricated fill price, zero-valued substitution or unbounded retry loop. An empty position set values at cash. |

These checks apply at refresh time. The cache does not guarantee a single immutable quote for the full decision. A long research task can span multiple snapshots. Both [the price MCP](../market_server.py) and the ledger call into this module. The ledger independently obtains quotes for the requested fill and every position. A number embedded in a prompt or search result cannot directly set an execution price.

## 10. Paper ledger

### 10.1 Model and fill invariants

[accounts.py](../accounts.py) defines Pydantic account and transaction objects. The server converts the submitted symbol to its canonical NSE form, validates the quantity, retrieves the required prices, and checks cash or existing inventory. A failed required quote prevents a position or cash mutation in the normal fill path.

| Input or rule | Buy | Sell |
| --- | --- | --- |
| Candidate | Symbol must be in the watchlist. | Position must exist in sufficient quantity. Removing a symbol from the list does not force liquidation. |
| Quantity | Strict positive whole number at the account-method boundary | Same. The MCP server's typed input layer can coerce some inputs before the method runs. |
| Required snapshot | Current holdings plus requested symbol | Current holdings plus requested symbol |
| Fill price | Last price × (1 + 0.002) | Last price × (1 − 0.002) |
| Cash movement | Deduct execution cost plus net charge change | Credit proceeds less net charge change |
| Position movement | Increment by requested quantity | Decrement, deleting a zero position |
| Stored transaction | Positive quantity, spread-adjusted price, IST time and rationale | Negative quantity, spread-adjusted price, IST time and rationale |

[paper_charges.py](../paper_charges.py) applies the existing 0.2% spread to each side and estimates standard retail NSE cash-equity charges on the resulting turnover. The simulation assumes one complete fill per order, ordinary shares and one account per trader. It omits order-book depth, margin, special settlement and account-specific discounts.

1. The trader instructions request `preview_trade` before every order. The researcher compares hypothetical net returns with `estimate_round_trip`. Both share the execution and fee functions. The ledger independently enforces the cash and inventory limits even if an agent skips its preview.
2. Each account groups fee-enabled transactions by NSE symbol and IST date. The earliest buys match the earliest sales up to the smaller side's quantity. This includes a sale from inventory followed by a repurchase. Unmatched quantities count as delivery. Prior dates and legacy fills stay frozen.
3. An affected intraday order pays 0.03% brokerage up to ₹20 on its full turnover. Delivery brokerage is zero. Delivery STT is 0.1% on both legs. Intraday sale STT uses 0.025% of matched quantity times the volume-weighted average price of both legs. The simulator rounds cumulative STT per symbol and day to rupees, half up.
4. Buy stamp duty is 0.015% for delivery and 0.003% intraday. Both sides incur NSE transaction fees of 0.00307%, SEBI ₹10/crore and IPFT ₹0.01/crore. GST is 18% on these and brokerage. The first remaining delivery sale per stock per day adds ₹15.34 DP including GST. Component estimates use decimal arithmetic and paise rounding. Order-level rounding and DP eligibility can differ from a contract note.
5. The ledger calculates the difference between revised session charges and charges already paid. Only that difference changes cash alongside the signed execution amount. A negative difference refunds fees. An unaffordable fill fails before any account mutation. The receipt exposes the latest order and prior adjustments. Revised rows show the current fee allocation. Earlier chart points retain the cash valuation observed at that time.

Rate references include the [Zerodha schedule](https://zerodha.com/charges/), [STT examples](https://support.zerodha.com/category/account-opening/resident-individual/ri-charges/articles/how-is-the-securities-transaction-tax-stt-calculated) and [partial square-off rules](https://support.zerodha.com/category/account-opening/resident-individual/ri-charges/articles/brokerage-charged-for-partial-delivery). Rates are a local snapshot. Review them when the broker changes its schedule.

### 10.2 Paper fill sequence

```mermaid
sequenceDiagram
    participant Model as Trader agent
    participant Tool as Account MCP
    participant Ac as Account object
    participant Q as Shared quote reader
    participant DB as Local SQLite
    Model->>Tool: buy_shares or sell_shares
    Tool->>Ac: Account.get and operation
    Ac->>DB: Read lower-case account JSON
    Ac->>Ac: Normalize ticker and check size and eligibility
    Ac->>Q: Request current holdings and candidate
    alt Missing price or rejected input
        Ac-->>Tool: Failure before portfolio mutation
        Tool-->>Model: Tool error
    else Prices are usable
        Q-->>Ac: One validated snapshot for this fill
        Ac->>Ac: Apply spread, reprice daily charges and validate cash and inventory
        Ac->>Ac: Update holdings, signed fills and cash
        Ac->>Ac: Append marked portfolio sample
        Ac->>DB: Save entire account JSON and commit
        Ac->>DB: Write report and execution logs separately
        Ac-->>Tool: Receipt with serialized report
        Tool-->>Model: Local paper result
    end
```

The success branch presumes sufficient funds or shares. An insufficient balance or quantity raises before state changes. A failure **after** the save, such as a lost MCP reply, may leave a committed fill. Always inspect the ledger before retrying a potentially completed request.

### 10.3 Valuation and P&L

Let `C` be current cash, `q` a held quantity, `P` its latest validated quote, `n` a signed transaction quantity, and `F` the transaction's stored execution price.

```text
portfolio value    = C + sum(q × P)
net trade spend    = sum(n × F)       buys positive, sells negative
gross P&L          = portfolio value − net trade spend − C
net P&L            = gross P&L − sum(transaction charges)
```

| Synthetic event | Cash | Shares | Value at ₹100 | Net P&L |
| --- | ---: | ---: | ---: | ---: |
| Start | ₹25,000 | 0 | ₹25,000 | ₹0 |
| Buy 10 at ₹100.20 | ₹23,996.81 | 10 | ₹24,996.81 | −₹3.19 |
| Sell 4 at ₹99.80 the same day | ₹24,395.56 | 6 | ₹24,995.56 | −₹4.44 |
| Increase starting capital by ₹5,000 | ₹29,395.56 | 6 | ₹29,995.56 | −₹4.44 |

The initial buy costs ₹1.19 in charges. The partial exit revises the buy to ₹1.49 and adds ₹0.15 for the sale. Portfolio value already includes the fee deduction through cash. Gross P&L measures the signed fills against marked holdings, so its conversion to net P&L subtracts the current total once. Legacy rows without a charge breakdown contribute zero estimated fees.

### 10.4 Starting-capital reconciliation

**Problem.** Recreating a container preserves its volume. Therefore an existing account first funded with ₹10,000 could still show ₹10,000 when its mounted setting was ₹25,000. Resetting the account would also remove its positions and history.

**Current algorithm.** The supervisor calls `sync_starting_balances()` before either worker starts.

1. Read the mounted file once. Resolve each known trader's override before the common amount. A specified amount must be a finite positive number. A present but invalid override cannot silently fall through to a valid global amount.
2. Start one SQLite `BEGIN IMMEDIATE` transaction. Skip accounts without a target and missing rows. The first `Account.get` for a new trader creates the account with the configured starting amount, or ₹10,000 by default.
3. Read `starting_capital`. Older records can lack it. For those, estimate prior funding as current cash plus the sum of signed transaction prices times quantities plus recorded charges. This assumes the transaction history captures the prior trading cash flows. Separate manual deposits and withdrawals cannot be reconstructed individually from that history.
4. Compute `adjustment = target − previous` and `new cash = existing cash + adjustment`. If a target is unchanged, skip the write. The code tolerates tiny floating-point residuals around zero.
5. Refuse a non-finite result or a reduction beyond available cash. SQLite rolls back the whole batch on failure. A successful update writes cash and its funding baseline together. It preserves the rest of each record, including its strategy and previous valuation points.
6. Release the transaction and start the UI. Reapplying the same amount gives a zero adjustment. A repeated ₹25,000 setting never deposits another ₹25,000.

The operator can remove all individual overrides and set one common amount. A new shared amount does not supersede explicit per-name overrides. The local two-terminal start bypasses the supervisor's existing-account synchronization. [Balance instructions](../DOCKER.md#starting-paper-cash) · [Funding tests](../tests/test_paper.py)

## 11. Storage

### 11.1 State and file locations

| Artifact | Docker location | Purpose, retention and owner |
| --- | --- | --- |
| Python application | `/app/*.py` | Code from image build. Changes require a new image. |
| Credentials and configuration | `/app/.env` | Host file, read-only mount. The host login process updates the source. Keep an independent secure recovery path. |
| Ledger | `/data/accounts_inr.db` | SQLite for paper accounts, recent activity and the latest market cache. Each Python process uses the same relative database name under its working directory. |
| Research graph | `/data/memory/{name}.db` | Local file URL selected by the research server launcher. Expect one file per trader to appear as the tool uses it. |
| Quote lock | `/data/accounts_inr.db.quotes.lock` | Coordinates cache readers and refreshers. File presence alone does not indicate a currently held lock. |
| Supervisor lock | `/data/.paper-scheduler.lock` | Excludes a second supervisor using the same backing filesystem while the first holds its lock. |
| SQLite companions | Alongside the associated database | Journal, WAL or shared-memory files may appear according to the SQLite mode. Keep them together during recovery. |
| Runtime logs | Container stdout and stderr plus SQLite `logs` | Docker log retention is distinct from rows persisted by the app. |

### 11.2 Logical schema and data ownership

```mermaid
erDiagram
    ACCOUNTS {
        TEXT name PK
        TEXT account
    }
    LOGS {
        INTEGER id PK
        TEXT name
        DATETIME datetime
        TEXT type
        TEXT message
    }
    MARKET {
        TEXT date PK
        TEXT data
    }
    ACCOUNT_DOCUMENT {
        string name
        float balance
        float starting_capital
        string strategy
        object holdings
        array transactions
        array portfolio_value_time_series
    }
    TRANSACTION_ITEM {
        string symbol
        int quantity
        float price
        string timestamp
        string rationale
    }
    VALUE_SAMPLE {
        string timestamp
        float inr_value
    }
    ACCOUNTS ||--|| ACCOUNT_DOCUMENT : serializes
    ACCOUNT_DOCUMENT ||--o{ TRANSACTION_ITEM : embeds
    ACCOUNT_DOCUMENT ||--o{ VALUE_SAMPLE : embeds
    ACCOUNTS ||..o{ LOGS : "same lower-case name"
```

Only `accounts`, `logs` and `market` are SQL tables in the main ledger. The remaining boxes explain structures embedded in JSON. The dotted name association has no database foreign key. The memory tool manages a separate schema in each libSQL database.

| Data | Grain and key | Reads and writes |
| --- | --- | --- |
| `accounts` | One JSON value per lower-case account name | Creation on first access, complete document upsert on save. Account resources and successful fills also save reports. |
| `logs` | One event per auto-incrementing `id` | Trace, span and account events use separate inserts. Log reads filter by lower-case name, select newest rows by descending UTC datetime, limit and reverse for display. Equal-second rows have no secondary sort by ID. |
| `market` | One JSON snapshot in the row keyed `NSE` | The column called `date` is used as a market key here. The object contains the sorted symbol list, fetch time in Unix seconds and a price map. It cannot reconstruct an intraday price history. |
| Graph | Research facts in a file keyed by trader name | The external memory MCP manages entities and relations. Account reset does not clear this graph. |

The ledger uses SQL parameter binding, creates tables on import and opens short SQLite connections per operation. Portfolio samples and fill times are formatted as local IST without a stored offset. Log insertion uses SQLite `datetime('now')` in UTC, while Docker timestamps describe log emission. Compare a 09:15 IST transaction with roughly 03:45 UTC in container logs. A fill and its log can land in different seconds.

### 11.3 Account document example

This fictional response illustrates the cash-only case after a report. The persisted object stops at the valuation history. `currency`, `paper_trading` and the two totals are added to the returned copy.

```json
{
  "name": "warren",
  "balance": 25000.0,
  "starting_capital": 25000.0,
  "strategy": "Illustrative strategy text",
  "holdings": {},
  "transactions": [],
  "portfolio_value_time_series": [["2026-01-27 09:20:00", 25000.0]],
  "currency": "INR",
  "paper_trading": true,
  "total_portfolio_value": 25000.0,
  "total_profit_loss": 0.0
}
```

### 11.4 Consistency, recovery and growth

- A single report saves its account snapshot as one row. The later log insert is separate. A crash between them can leave the portfolio ahead of the activity feed. The tool may have committed before the caller receives a response.
- The funding transaction protects the group during setup. Normal tool calls read, mutate and replace an account in separate steps. Two stale copies of the same account can overwrite each other. The quote lock protects prices, and the supervisor lock protects process ownership. Neither serializes this read-modify-write cycle.
- Resource reads are significant writes. A report values holdings, appends history, saves and logs. Repeated reads grow the JSON. A Gradio portfolio refresh uses the calculation path and does not append report history by itself.
- Market cache and account data share the SQLite file. Trace-heavy runs, multiple browsers, large transaction lists and frequent updates can increase contention. Memory is stored separately from account JSON. There is no application history compaction, schema-version table, event replay service or point-in-time restore.
- A native startup resolves `accounts_inr.db` and `./memory` relative to the working directory. Run UI, child servers and floor from the same project directory. In Docker, `WORKDIR /data` gives them a consistent parent. An existing host database does not automatically seed a named volume.

## 12. Dashboard

### 12.1 What the operator sees and what the code reads

[app.py](../app.py) imports the scheduler's names, display labels and model labels. It creates one UI-side `Trader` and `TraderView` per identity. The only direct coupling between the two worker processes is their shared configuration, code and files. Importing `trading_floor` does not execute its guarded main block.

| Surface | Code flow | How to interpret it |
| --- | --- | --- |
| Column title and ⓘ | `Trader.get_title` escapes the saved strategy and title text. A native HTML popover uses one unique target per trader. [util.py](../util.py) handles placement, hover, wrapping, scroll and theme. | Hover and move into the panel to scroll, tap on mobile, or focus and press Enter. Escape or outside interaction closes the panel. The strategy can change while the label stays constant. |
| Value and P&L | `get_portfolio_value` computes a fresh mark from cash plus holdings and derives cumulative P&L. | Values are INR, rounded for display. Green includes flat P&L. A handled market failure produces an escaped availability message. The dashboard can remain usable during a provider failure. |
| Chart | Construct a pandas frame from saved IST samples. Plotly draws portfolio value with a rupee axis. | Uneven time intervals reflect when reports were saved. A cash injection can create a step. No benchmark, drawdown or funding-adjusted return series is calculated. |
| Activity | Read the latest 13 events, choose a color by event type and render a scrollable HTML region. | Trace start/end explains execution progress. An account write and a trace ending are distinct events. A blank log can mean the agent has not started. |
| Holdings and transactions | Read positive inventory and signed transaction models with itemized estimates and intraday quantities, converting them to pandas tables. Empty tables retain their configured column sets. | A negative transaction quantity is a sale. A zero position is removed. A recent row and a displayed valuation can be from different refreshes. |

### 12.2 Browser callbacks and internal APIs

| Interface | Request | Response and timing |
| --- | --- | --- |
| `create_ui()` → `TraderView.make_ui()` | Construct the four UI models, load initial state and register component callables | A Gradio Blocks object. UI launch at the module entry point opens the desktop browser for a normal local run. Docker disables automatic browser opening. |
| `TraderView.refresh()` | No browser-supplied account identifier. The view references its trader and reloads from the database. | Every 120 seconds per card while active. Returns title or `gr.skip()`, value HTML, figure, holdings frame and transactions frame. Unchanged strategies avoid replacing the header. |
| `Trader.get_logs(previous)` | Previous HTML component value and the trader name owned by the view | Every 0.5 seconds per card while active. Returns updated markup or `gr.update()` when unchanged. A database read still occurs. |
| `Account.get / save / report` | Name, model or price mapping as appropriate | Load or seed, persist, or value and record the current state. `report` persists a sample. `calculate_portfolio_value` only computes a value, apart from possible cache updates. |
| `database.read_* / write_*` | SQLite parameters and JSON documents | Return dictionaries or log rows. Each operation owns its connection. See [database.py](../database.py) for SQL contracts. |

Both timers use `queue=False` and suppress the progress display. A slow quote can delay a UI callback. Assuming four active cards and one connected browser, log callbacks can generate about **8 log reads per second**, or 480 per minute. Actual work depends on active sessions, browser throttling and server load. Chart refresh and the scheduler operate at separate rates. Reload a page or inspect the transaction table if a chart has not yet caught up.

```mermaid
sequenceDiagram
    actor User as Viewer
    participant Page as Browser
    participant UI as Gradio TraderView
    participant DB as Paper SQLite
    participant Q as Local quote reader
    User->>Page: Open dashboard
    Page->>UI: Load cards
    UI->>DB: Get or initialize four accounts
    UI-->>Page: Titles, values, charts, tables and logs
    User->>Page: Hover or activate strategy info
    Page->>Page: Show and scroll escaped strategy
    loop Active log timer for each card
        Page->>UI: Previous log panel
        UI->>DB: Read 13 recent rows
        UI-->>Page: Changed HTML or unchanged update
    end
    loop Active portfolio timer for each card
        Page->>UI: Refresh
        UI->>DB: Reload account
        opt Holdings exist
            UI->>Q: Request validated quotes
            Q-->>UI: Prices or market error
        end
        UI-->>Page: Strategy if changed, valuation or error, chart and tables
    end
```

Log rows are interpolated into HTML. Strategy and selected valuation-error renderers escape text, while the log formatter lacks equivalent escaping for messages. Treat untrusted span content as a risk even in a paper simulator. See [trust boundaries](#17-trust-boundaries).

## 13. Deployment

### 13.1 Deployment topology

```mermaid
flowchart TB
    subgraph Machine["Docker host"]
        Desktop["Browser or SSH forward"]
        CLI["Host uv and browser login"]
        Settings["Project .env"]
        CLI --> Settings
        subgraph Compose["Compose project"]
            subgraph Unit["trading container · non-root user"]
                Code["Image code in /app"]
                Bind["Read-only /app/.env"]
                Main["init and docker_start.py"]
                WebUI["Gradio on 0.0.0.0 port 7860"]
                Engine["Scheduler and transient stdio processes"]
                Working["Working directory /data"]
                Main --> WebUI
                Main --> Engine
                Code --> Main
                Bind --> Main
                WebUI --> Working
                Engine --> Working
            end
            Persist[("paper-data named volume")]
            Working --> Persist
        end
        Settings -->|Bind mount| Bind
        Desktop -->|127.0.0.1 port 7860| WebUI
    end
    Engine -->|Model and research traffic| Providers["External providers and websites"]
    Engine -->|Quotes| K["Kite"]
    WebUI -->|Position marks| K
```

### 13.2 Two available ways to run

| Concern | Compose | Native development |
| --- | --- | --- |
| Prerequisites | Docker Engine / Desktop, Compose v2 and the host session helper | Python 3.12+, `uv`, `uvx`, Node and `npx` for external tools. Use the project root for both terminals. |
| Startup | `docker compose up -d --build --wait` | Start the [host search endpoint](../DOCKER.md#private-web-research). After `uv sync --locked`, create `memory/` if necessary. Run `uv run app.py` and `uv run trading_floor.py` in two terminals. |
| Initialization | Supervisor owns lock, interval validation, funding reconciliation, UI readiness and cleanup. | Database tables initialize on import. The two independent commands omit supervisor-only controls. |
| Tool binaries | Installed when the image builds | Selected from the parent interpreter, `uvx` and `npx` |
| Storage root | `/data`, backed by the project volume | Current working directory and local `memory/` |
| Access | Browser on the Docker host, or via SSH tunnel | Gradio defaults to local access and can launch a browser. |

A fresh Docker volume and a pre-existing project-folder database represent different experiments. Check the active volume and working directory before interpreting an empty screen as a data loss incident. Run one scheduler for any given experiment. The startup file lock cannot detect a separate instance writing to another volume or a host-only scheduler.

### 13.3 Image build, reproducibility and documentation boundary

1. [Dockerfile](../Dockerfile) uses a Node 22 build stage with `npm ci`, omitting development dependencies and lifecycle scripts. It copies the runtime and installed tool tree into a Python 3.12 slim image.
2. The Python Fetch server uses its own environment at `/opt/fetch`. This avoids upgrading or downgrading the agent application's MCP dependencies when the Fetch package requires a different SDK.
3. The main interpreter installs [requirements.txt](../requirements.txt) and runs `pip check`. [pyproject.toml](../pyproject.toml) defines the project's direct dependencies. [uv.lock](../uv.lock) records the resolved Python set. [package.json](../package.json) and [package-lock.json](../package-lock.json) define the Node tools.
4. `COPY *.py ./` copies root Python scripts into `/app`. `WORKDIR /data` separates writable runtime files from image code. The image runs the `paper` user. Gradio listens on all container interfaces for Docker port forwarding. The published host address is loopback.
5. [The Docker ignore file](../.dockerignore) excludes everything by default and allows the root Python sources, required manifests and Dockerfile. **`docs/ARCHITECTURE.md` stays on the host.** Its folder has no runtime mount and is absent from the image. A documentation edit needs no deployment, build or application restart. `tests/` is also excluded and mounted explicitly by the offline test command.
6. Code, lockfiles and base images can evolve independently. The Python application and Node manifests fix many package versions. The upstream base tags, Fetch's isolated transitive dependencies and local `@latest` launches still require release discipline. Record the image digest for a reproducible rollback.

### 13.4 Scenario-based quality requirements

These are design checks that a maintainer can observe. Unless marked as a test result, they are targets to validate after a change.

| Stimulus | Expected response | Signal to collect |
| --- | --- | --- |
| UI child cannot answer on boot | Scheduler stays unstarted. Supervisor stops failed children. | Startup log and `/config` within the readiness window |
| Two containers mount the same ledger | Second supervisor fails its nonblocking lock attempt before a second loop starts. | Lock error, process list and one round per scheduler interval |
| NSE closed at admission | Skip new agent work by default. | Closed message and absence of a new trading trace for that check |
| Missing required price | Skip an affected action without changing simulated cash, transactions or positions. | Saved state before and after, sanitized price error |
| Financing edit repeated | Apply only the unaccounted funding difference. | Starting-capital and cash checks across two boots |
| One trader cannot fund a reduction | Reject the whole startup adjustment transaction. | Startup failure plus unchanged accounts in an isolated database |
| Volume retained after recreation | Restore account rows and existing memory paths under the same Compose project. | Checksum or fixture verification of the restored records |
| Search service unavailable | Search returns a tool error. The UI can remain healthy. | Check service health, JSON format and upstream engine availability |

## 14. Configuration

Read [the credential-free example](../.env.example) alongside [trading_floor.py](../trading_floor.py), [traders.py](../traders.py) and [market.py](../market.py). This document intentionally gives variable names and public defaults only. An operator's effective secret values are outside the architecture record.

| Setting | Default or source | Consumer, timing and boundary |
| --- | --- | --- |
| `OPENAI_API_KEY` | Operator | OpenAI model calls and possible default SDK tracing. The SDK reads the environment. A dashboard import alone does not run a trade. |
| SEARXNG_URL | Compose supplies http://searxng:8080 | Researcher search subprocess. A host Python run defaults to http://127.0.0.1:8888. See DOCKER.md for startup. |

<!-- Disabled Tavily configuration for rollback:
| `TAVILY_API_KEY` | Operator | Research tool subprocess. Its absence may prevent startup or use of the search tool even if other servers work. |
-->
| `ZERODHA_API_KEY` | Operator | Login and quotes. Use the same app for the secret, redirect and subsequent access. |
| `ZERODHA_API_SECRET` | Host file | Interactive login only in project code. Required by the helper. There is no need to pass it as a model argument. |
| `ZERODHA_ACCESS_TOKEN` | Login helper | Quote path. The token is active until expiry or invalidation. A cached price can temporarily mask a session problem. |
| `INITIAL_BALANCE` | ₹10,000 for a new unfunded account | Shared starting paper cash in INR. The file is the authoritative source for the capital resolver. |
| `INITIAL_BALANCE_WARREN`, `INITIAL_BALANCE_GEORGE`, `INITIAL_BALANCE_RAY`, `INITIAL_BALANCE_CATHIE` | Optional | Overrides win before the global field. If all four exist, changing the global alone cannot change those targets. |
| `NSE_WATCHLIST` | Ten defaults from `market.py` | A comma-separated list, normalized at import. Syntax errors can stop imports. A well-formed but unknown symbol can later block preflight. |
| `RUN_EVERY_N_MINUTES` | `60` | Integer, validated as positive by Docker startup. The standalone floor converts it to an integer without the supervisor's guard. |
| `RUN_EVEN_WHEN_MARKET_IS_CLOSED` | `false` | The trimmed lower-case string `true` bypasses the scheduler gate. Can incur model costs and lead to paper fills at last known prices. |
| `OPENAI_MODEL` | `gpt-5.4-nano` | OpenAI model ID for trading and research. Missing and blank values select the default. |
| `USE_MANY_MODELS` | `false` | Selects one of the two model lists on import. |
| `DEEPSEEK_API_KEY`, `GOOGLE_API_KEY`, `GROK_API_KEY`, `OPENROUTER_API_KEY` | Optional provider-specific settings | Needed when the configured model resolves to each corresponding client. Keys for unused providers are not required by the default route. |
| `MCP_PREINSTALLED` | Docker sets `1` | Server command selection. Leave unset for a native launch with `uvx` and `npx`. |
| `LIBSQL_URL` | Generated by [mcp_params.py](../mcp_params.py) | File URL specific to the research lane. The path uses the configured trader's name and preserves its spelling. |
| `GRADIO_SERVER_NAME`, `GRADIO_SERVER_PORT`, `GRADIO_ANALYTICS_ENABLED` | Image sets `0.0.0.0`, `7860` and `False` | Gradio process and launch behavior. Change only the host port for a host conflict. The internal readiness probe and health check assume 7860. |
| `OPENAI_AGENTS_DISABLE_TRACING`, `OPENAI_AGENTS_TRACE_INCLUDE_SENSITIVE_DATA` | Agents SDK settings | SDK initialization can happen before the floor loads its dotenv file in a native launch. Set tracing controls before importing agents and verify both local and remote effects for the pinned SDK. |

Different modules use different loading paths. The Docker supervisor loads `.env` before spawning workers. The floor, trader and MCP configuration modules also call `load_dotenv(override=True)`. Starting amounts read the explicit project file. Login reads the file alongside its script. Quote refresh rereads the file and falls back to environment values for the key and token. In particular, a generic `docker run --env-file` invocation does not automatically give an isolated MCP child the same bootstrap settings as the supported read-only mount.

## 15. Operations

### 15.1 Safe routine checks

```sh
docker compose ps
docker compose logs --timestamps --tail=60 trading
docker compose exec -T trading python /app/market.py
```

The first line checks service status. The second shows recent process events. The last can make an authenticated quote request and update the price cache. Use it when checking market-data access. For an offline review use the tests instead. Docker log timestamps display transport time, while Gradio activity rows come from SQLite. Redact diagnostic output before sharing it.

### 15.2 Failure isolation

| Observation | First discriminator | Safe response |
| --- | --- | --- |
| Browser cannot load the page | Inspect container state and the supervisor's startup stage. | Verify Docker, the port mapping, file readability, interval and funding settings. Check the local HTTP endpoint before debugging models. |
| Dashboard healthy and all four traders quiet | Find the latest floor message. | Check the calendar, last completed round and sleep interval. If closed, wait for an eligible check. Avoid enabling the override just to resolve an expired login. |
| Host quote succeeds but the container skips | File replacement, different mount or expired session | Renew on host if needed, force-recreate under the same Compose project and run the quote check inside the service. |
| Quote available for one instrument but rounds still fail | Compare the full watchlist, symbols, timestamp rules and permissions. | Correct invalid entries or stale data. Watch for access denied, invalid quote, cache timeout and missing instrument errors. |
| Agent fails at initialization | Distinguish child command discovery, MCP session timeout and model routing. | Use [offline discovery](#16-verification), verify memory permissions and check the selected provider key names. Rebuild if an installed tool is absent. |
| One trader errors after a fill | Check the transaction table and latest log before repeating any operation. | The run can fail after a successful paper mutation. An additional call can double the simulated position. |
| Accounts show unexpected amounts | Check overrides, project name, named volume, funding log and holdings. | Distinguish starting capital, spendable cash and marked valuation. Recreate the correct service with the appropriate configuration. |
| Database locked or writes appear lost | Check simultaneous local and container schedulers, same-name tools and file permissions. | Stop competing writers, back up and inspect a copy. Avoid blind retries of simulated fills. |
| Costs after the exchange closes | Match the last trace start to the scheduler check. | A prior round can finish later. Check the override, other processes and optional nested tools. Dashboard marks can cause Kite traffic independently. |

### 15.3 Logs, timestamps and health

[tracers.py](../tracers.py) creates a `trace_` identifier with a trader tag, a zero delimiter and a random suffix. `LogTracer` extracts the lower-case identity from the identifier. Trace start and end events include the workflow. Span rows can include the span kind, tool name, originating server and an error. Its flush and shutdown hooks have no batch work to perform. The trace processor writes synchronously to SQLite. Account methods emit additional account events. Console logs report launch, skips and per-trader exceptions.

`add_trace_processor` adds the local processor. The installed SDK also supports a default remote processor. Check configured exporters and the SDK's sensitive-data flags before sending portfolio data to a model. Filtering the initial prompt history does not sanitize every later tool result, error or trace. Use separate access policies for local ledgers, Docker logs, memory and third-party observability.

A health check that reads `/config` answers one question: can the Gradio server respond? To measure useful service, track the last completed per-trader round, last successful full quote preflight, missing instrument count, rejected actions and time since the last scheduler check. The project does not yet publish those as a metrics endpoint.

### 15.4 Capacity, latency and cost

| Driver | Estimate or bound | Practical consequence |
| --- | --- | --- |
| Scheduler | One immediate evaluation, then completion plus the configured wait | Effective cadence includes AI, search and tool startup time. |
| AI usage | Four concurrent lanes, 30 maximum outer turns each, plus optional nested runs | A 120-turn aggregate outer allowance is not a billing cap. Total spend also depends on prompt sizes, tool results, retries, search tasks and providers. |
| Quote calls | A fresh exact-batch snapshot can serve several workers during five seconds | Changing the requested batch can trigger another provider call within five seconds. Check [Kite request limits](https://kite.trade/docs/connect/v3/exceptions/) before increasing concurrency. |
| Children | Five managed sessions per active trader plus temporary readers | Startup CPU and memory can be significant on a small VM. Measure peak resident memory and file descriptors before sizing a server. |
| UI load | Four cards, two independent timer frequencies | More tabs increase database traffic. Compare active-browser and idle scheduler profiles before changing polling frequency. |
| History | Full account blob, all transactions and accumulating samples | Longer histories increase database read, serialization and context costs. There is no automatic log rotation inside the ledger. |

A cost investigation should compare one named trader trace to its provider requests, nested research calls, tool outputs and scheduler start time. Use provider-side usage reports rather than assuming a fixed cost per timer tick.

### 15.5 Data recovery

1. Identify the actual Compose project, attached volume and last known good image. Record which watchlist and capital overrides applied at that point.
2. After any active paper round finishes, stop writers with `docker compose stop`. Retain the whole volume including graph files and SQLite companions using the host's backup process. Keep credentials separate.
3. Restore into a **new isolated volume**. Use a disposable environment with external traffic disabled. Confirm ledger integrity, trader count, strategies, transaction signs, cash, price cache shape and memory access before redirecting any running service.
4. Compare the restored starting capital to the proposed settings. Bringing up a supervisor with different amounts can immediately change the recovered accounts.
5. On a failed verification, keep the original volume and use the previous known-good image and settings. Preserve evidence of the failure. Removing a container leaves a normal named volume intact. Removing the named volume requires recovery from a backup.

**Reset scope.** Running [reset.py](../reset.py) explicitly iterates the configured accounts, resets strategies, starting cash, holdings, transactions and valuation samples, and saves each separately. It does not perform a group transaction or clear stored research, the whole log table, or all price cache rows. It is destructive to paper results and unnecessary for daily login or ordinary funding adjustments.

## 16. Verification

All examples and calculations here use synthetic data. No active portfolio, credential file, operating scheduler, external model or live quote was needed to validate the local contracts. The build-context test used the project's exact ignore rules with a dummy Python marker and a copy of this document. The builder received the marker and excluded the entire documentation directory.

### 16.1 Evidence and limits

| Check | Observed result | What remains unverified |
| --- | --- | --- |
| Review of the application source, contracts, build manifests and tests | The source map covers all 16 root Python files and both test scripts. | A running container might use an older image. There is no Git revision in this checkout to identify that build. |
| Unit discovery in an isolated source copy | 11 tests passed with temporary ledgers, a fixture session and mocked quotes. Calendar libraries emitted dependency deprecation warnings. | The checks cannot establish today's live exchange status or access rights. |
| Tool and resource discovery in a disposable image with networking disabled | The three project servers and two third-party servers initialized. The catalogues in [section 7](#7-mcp-contracts) record the advertised tool names and required arguments. | Recheck after package updates. Discovery cannot establish the quality of search results, a model's reasoning, or the reliability of a third-party API. |

To reproduce the offline unit checks, use a scratch copy of the sources, no real keys, and the matching Python environment:

```sh
uv run python -m unittest discover -s tests -v
```

The [offline container command](../DOCKER.md#offline-verification) mounts the test scripts read-only at `/checks` and disables networking. [container_check.py](../tests/container_check.py) checks the image user and credentials boundary, reads a fixture account, and lists tools from each server with a 30-second test deadline. Use a fresh disposable volume because that resource read seeds and reports a synthetic account.

### 16.2 Test matrix

| Behavior | Current checks in [test_paper.py](../tests/test_paper.py) | Suggested next regression |
| --- | --- | --- |
| Starting cash | Default, override, reload, legacy signed trades, repeated funding sync, invalid inputs, group rollback | Exercise a fresh volume and a restored volume with different overrides. |
| Paper execution | Mocked quote-only endpoint, signed buy/sell, spread effect, insufficient cash, invalid quantity and watchlist rejection | Replay a duplicate tool call after the save but before its response. Check that a stale writer cannot silently replace a newer fill. |
| Price failures | Missing, invalid, stale, denied quotes and no mutation on pricing failure | Exercise lock contention, exact five-second expiry, a partial batch and a held instrument removed from the list. |
| Session | Mock browser flow, token exchange, file update and use of the replacement access token | Replace the mounted file and verify access after service recreation in a fixture deployment. |
| Calendar | Normal session bounds, weekend and holiday | A shortened session, an exceptional closure and a running round that crosses the close. |
| MCP discovery | Dedicated [container test](../tests/container_check.py) | Verify per-trader graph persistence and isolation across restarts. Check that a researcher cannot discover account tools. |
| Gradio and scheduler | Separate startup, readiness probe and timer callbacks in the implementation | Exercise missing prices, keyboard and touch interactions, untrusted log content, child failure and repeated dashboard connections. |

### 16.3 Acceptance checklist for a change

1. Review the affected rows in the [source map](#20-source-map). Check the public MCP names, input schemas, URIs, provider routing and persisted account shape against callers.
2. Run focused fixture checks first, then offline test discovery and tool initialization. If a contract changes, compare the new tool and resource lists and document client compatibility.
3. Run a disposable trial with a separate volume, temporary sessions and controlled network access. Confirm the ledger survives service recreation, the four named accounts have the correct funding, and the supervisor admits only one scheduler.
4. Verify that a paper fill cannot contact a broker order endpoint, even after provider or tool changes. Check invalid, stale and unavailable data as well as successful paths.
5. Update the diagrams, host runbook and field descriptions. Check that the image still excludes the host credentials, paper state, research memory, tests and `docs/`.

## 17. Trust boundaries

**What enforces a rule?** Quote validation, spread, inventory checks, watchlist restrictions and funding reconciliation run in Python. Preferences about research, timing and strategic discipline come from instructions to the model. Access to the host and service credentials depends on the deployment. Review those three layers separately whenever adding a new tool.

### 17.1 Data leaving each boundary

| Data | Destination | What the operator should consider |
| --- | --- | --- |
| Kite credentials | Interactive host helper, browser login and session exchange. The quote service uses the key and token. | The mounted file is read-only in the service. Processes that can read it may see more settings than their role requires. The application's paper boundary rests on the endpoints it implements, not a guarantee about all permissions on the user's broker account. |
| Strategies, holdings and simulated transactions | Configured inference providers, the account tools and the local dashboard | The initial prompt removes only the valuation history. Provider requests may contain portfolio data, research, strategy and transaction rationales. |
| Search context | Research agent, SearXNG, upstream engines and selected web origins | Agent-chosen queries and URL requests can disclose interests. The application has no dedicated query redaction or URL allowlist. |
| Research memory | The trader's graph database and graph results returned to an agent | Separate paths create logical separation. Child processes share host permissions. Research memory files are outside the primary ledger. |
| Traces and errors | The SQLite feed, process output, and possibly a remote SDK exporter | Errors can include provider content. Raw logs and trace exports require separate review before sharing. |
| Browser session | Loopback mapping or a private SSH tunnel | No application-defined user login, per-account authorization or private multi-user workspace is implemented. Terminate TLS and enforce authentication and access control before allowing remote users. |

### 17.2 Important failure and abuse cases

| Risk | Existing boundary | Residual risk and recommended control |
| --- | --- | --- |
| Wrong trader affected | The prompt names the account and memory paths are per trader. | Account tools take a caller-supplied name. A model could act on another trader's paper ledger. Bind an allowed identity in the server before granting separate users access. |
| Malicious web or graph content | The researcher has a separate tool set. Price and fill rules live in Python. | Search content can influence a decision or enter future memory. Treat downloaded text as evidence with a source and date. Limit network destinations, credentials and files available to the child. |
| Repeated or lost updates | Cash, inventory and quote checks plus separate file locks | Two copies can write stale JSON. A reply lost after commit makes a retry ambiguous. Use an account version and a unique action key. |
| Unexpected external charges | Session gate, preflight, interval and turn cap | No global daily spend limit or hard close-time cancellation. Set provider-specific usage limits and monitor nested tool work. |
| Script or markup injection | The dashboard escapes titles, strategy and selected errors. | The activity panel interpolates log messages into HTML. Escape messages, type labels and errors consistently. Test hostile fixture content before exposing it to more viewers. |
| Dependency drift | Docker installs the locked Node set and separates Fetch from the app environment. | A local `@latest` launch or a rebuilt base image can change behavior. Record digests and compare discovered tools in each release. |
| Data loss | Persistent volume, quote checks and startup funding transaction | Operator resets, deleting a volume and losing the Docker host need independent backup and restore procedures. Test restoring both the graph and the ledger. |

The security model assumes a trusted operator. A named volume provides persistence. It does not provide a second copy, encryption policy, or an authorization boundary for untrusted local server packages.

## 18. Architecture decisions

These concise decision records explain the engineering consequences of the current code. Their rationale is inferred from the implementation and source comments. No separate historical approvals or performance guarantees are implied.

| ID | Problem | Choice and benefit | Consequence |
| --- | --- | --- | --- |
| AD-01 | Compare autonomous decisions without exposing brokerage cash | Use Kite quotes and make local simulated fills. | Orders have no real exchange queue. The operator can audit the paper rules but cannot infer slippage or actual liquidity from them. |
| AD-02 | Agents need actions with explicit schemas | Three project-owned MCP servers expose account, quote and public search methods over stdio. | Simple local discovery and no new listening port. Starting multiple processes costs time and memory. |
| AD-03 | Research requires broader network permissions than accounting | Use a nested researcher with its own memory, search and retrieval tools. | Research context and cost are nested. An untrusted page can influence results. |
| AD-04 | A trader needs current balances, strategy and context | Read two resources for each attempt and persist account valuations. | Reads can mutate the ledger and transaction history can grow the prompt. |
| AD-05 | Avoid separate database infrastructure on a single host | Store one document per trader, plus logs and one price snapshot in SQLite. | Simple backups and queries. Whole-document saves can conflict, and histories grow without automatic compaction. |
| AD-06 | Keep scheduled rounds separate | Complete concurrent traders, then sleep. | Long rounds shift subsequent checks. A strict close-time deadline would require another control inside each lane. |
| AD-07 | Start the UI and scheduler with one command | Place both in a supervised container backed by one volume. | UI startup failure blocks scheduling and one worker's exit interrupts its peer. |
| AD-08 | Preserve an experiment across funding edits | Apply a signed capital adjustment transaction during startup. | The ledger and P&L survive. A jump in the absolute value graph still needs a capital-flow explanation. |
| AD-09 | Keep deployment independent from documentation and sensitive runtime state | Include only root code and dependency inputs in Docker. | Adding a new runtime file type requires explicit review of both the ignore rules and copy steps. |

## 19. Roadmap

**What is already delivered.** A human can authenticate for real NSE quotes, fund four paper accounts, run concurrent research and simulated decisions, review signed fills, read strategies, examine the activity feed, and keep state across container replacements. The following items are proposals. Their order reflects trust and data-integrity risks before new research capabilities.

| Priority | Proposed change and starting point | Acceptance criterion |
| --- | --- | --- |
| P0 | Scope [account operations](../accounts_server.py) to the trader bound to the MCP session. Allowlist identities. | A deliberately wrong name cannot create or read another portfolio, alter its strategy, or move its paper cash. |
| P0 | Add an action ID, account version, and atomic journal to [the ledger](../accounts.py). | Concurrent stale requests fail cleanly. A response lost after commit can be retried with exactly one transaction. |
| P0 | Harden [HTML output](../app.py), traces, process permissions and research egress. | Untrusted log text renders literally. Secret access and private network destinations fail in a sandbox. Trace fixtures contain no secret or unintended account details. |
| P1 | Add a session-required state and private login callback. Notify once for a confirmed invalid session, then preflight after operator sign-in. | A deliberately expired session requests login once. A transport timeout or rate limit takes its own path. The operator completes Kite authentication. |
| P1 | Add a close-time gate before each expensive action, a run deadline and daily cost caps. | A fake clock crosses the close during nested research. No new controlled call starts after the limit and servers close promptly. |
| P1 | Align prompts with graph ownership and available research tool names. | Each agent receives accurate capability descriptions. |
| P1 | Add dated research citations and an evidence evaluation using known relevant, conflicting, stale and adversarial documents. | A versioned offline evaluation measures retrieval recall, citation support, abstention and cross-account isolation independently of paper returns. |
| P2 | Add deterministic quote replay and cash-flow-adjusted charts. | Two runs with identical mocked decisions and quotes yield the same signed paper transactions. Capital changes have separate chart annotations. |
| P2 | Add request timing, provider cost attribution, retention policies and a tested backup restore. | An operator can attribute a slow or expensive run to a trader and recover paper positions and memory in an isolated volume. |

A real execution system would require a separate design, permissions, risk limits, review process, reconciliation and operational controls. Paper ledger tools should remain incapable of placing orders.

## 20. Source map

### Reading the source for the first time

1. Start at [the CLI block](../trading_floor.py) and put a breakpoint at the watchlist call. Check the calendar and observe the preflight gate with a fixture. The Gradio launch is a separate call tree.
2. Follow one lane through [the agent host](../traders.py), [its account reader](../accounts_client.py) and [instructions](../templates.py). Compare the locally persisted history with the initial context that reaches the model.
3. At [the server boundary](../accounts_server.py) pick a simulated buy. Follow the symbol and quantity into [the account domain](../accounts.py), [price reader](../market.py) and [SQLite methods](../database.py). Observe the account save before the fill acknowledgement.
4. Trace the reverse path from [a view refresh](../app.py) to the same row. Compare the event time, the saved value sample and the current mark. Cross-check the latest activity against [the trace processor](../tracers.py).
5. Finally inspect [the supervisor](../docker_start.py) and [Compose mounts](../compose.yaml). These explain the behavioral differences between the two local terminals and the trading container.

The project has 17 Python modules at its root and two test scripts. The table follows ownership rather than import order. Each link opens the implementation from the host checkout.

| Source | Responsibility | What to review first when changing it |
| --- | --- | --- |
| [docker_start.py](../docker_start.py) | Supervise the UI and one scheduler | Funding gate, process lock, interval, launch order, readiness, signal delivery and cleanup |
| [trading_floor.py](../trading_floor.py) | Run the decision loop | Identities, model lists, exchange gate, preflight, concurrent tasks and delay |
| [traders.py](../traders.py) | Manage one trading lane | Provider routing, nested agents, resource reads, report trimming, tool lifetime, trace scope and phase switching |
| [templates.py](../templates.py) | Define the model's task | Watchlist, market context, research, order of decisions, rebalance instructions and current time |
| [reset.py](../reset.py) | Seed the four strategy texts and implement an explicit reset | Which initial strategies apply to new records and what is lost on a reset |
| [search_server.py](../search_server.py) | Private SearXNG MCP bridge | Form encoding, result schema, timeouts, content limits and search failures |
| [mcp_params.py](../mcp_params.py) | Define server startup parameters | Local interpreter, command arguments, installation mode, graph URL and search endpoint |
| [accounts_client.py](../accounts_client.py) | Read resources and supply an optional tool adapter | Initialization, account and strategy URIs, response shape and conversion of MCP tools |
| [accounts_server.py](../accounts_server.py) | Serve paper account tools and resources | Five callable contracts, two resource templates, authorization scope, text results and errors |
| [market_server.py](../market_server.py) | Expose one watchlist-bound price tool | Symbol input and read-only return value |
| [accounts.py](../accounts.py) | Implement the INR domain | Capital, account and transaction fields, share rules, valuation, signed history, strategy edits and persistence |
| [database.py](../database.py) | Initialize and access SQLite | Table names, JSON upserts, cache, lower-case keys, timestamp semantics and log ordering |
| [market.py](../market.py) | Read and validate Kite data | Symbol parsing, session calendar, token refresh, HTTP status, five-second snapshot, required prices and the quote CLI |
| [zerodha_login.py](../zerodha_login.py) | Host-side authorization | Browser handoff, hidden input, token exchange, error handling and local token update |
| [tracers.py](../tracers.py) | Associate traces with local accounts | Trace ID convention, events, processor shutdown and activity messages |
| [app.py](../app.py) | Render operator state | UI-side model and view classes, popover markup, valuation, timers, logs, charts, tables and refresh outputs |
| [util.py](../util.py) | Render the browser theme and interactions | CSS, dark theme redirect, strategy popover listeners, activity colors and table sizing |
| [tests/test_paper.py](../tests/test_paper.py) | Exercise paper behavior without real credentials | Isolated ledger, login and HTTP fixtures, signed trades, calendar and capital rules |
| [tests/container_check.py](../tests/container_check.py) | Smoke-test the installed MCP clients and programs | Disposable account, server discovery, image permissions and session initialization |

### 20.1 Configuration and packaging inventory

| Files | Contract |
| --- | --- |
| [Dockerfile](../Dockerfile) and [compose.yaml](../compose.yaml) | Image, system packages, executable paths, service identity, health, lifecycle and storage wiring |
| [.dockerignore](../.dockerignore) and [.gitignore](../.gitignore) | Independent filters for build context and version control. Protect both when introducing runtime artifacts. |
| [.env.example](../.env.example) and [DOCKER.md](../DOCKER.md) | Operator-facing settings, token renewal, funding, deployment commands, persistence and validation |
| [pyproject.toml](../pyproject.toml), [uv.lock](../uv.lock) and [requirements.txt](../requirements.txt) | Python 3.12 minimum, application dependencies, resolved versions and image installation set |
| [package.json](../package.json) and [package-lock.json](../package-lock.json) | Node memory package and transitive distribution metadata |

### 20.2 Change-impact guide

| Change | Coupled files and concerns | Completion check |
| --- | --- | --- |
| Add a trader | Strategy key, scheduler identity list, model IDs and labels, capital override, memory path and Gradio layout | All parallel lists have equal lengths. The lane is independently funded, uses its own graph and appears in the UI. `zip` silently truncates to the shortest input. |
| Change market provider | `market.py`, authentication CLI, calendar, error handling, watchlist syntax, prompts and paper quotes | Validate symbols, currency, zero prices, holidays, stale quotes, previous holdings and no external order calls. Use separate ledgers for different currencies. |
| Change a tool | Server implementation, MCP startup, prompt contract, schema and [tool catalogue](#7-mcp-contracts) | Discover offline, reject invalid requests, test cancellations and check that only the intended role receives the capability. |
| Change a model | Route precedence in `get_model`, scheduler model array, display labels, credentials and budget | Exercise missing credentials, nested research, compatible endpoint and a single-provider failure. |
| Change the UI | View builder, return tuple, card output list and CSS/JS selectors | Empty, normal, stale and error states. Check Strategy on a phone, hover on desktop, keyboard focus and Escape. |
| Change ledger format | `accounts.py`, `database.py`, client trimming, UI tables, tests and migration instructions | Reopen a legacy record. Verify signed fills and P&L. Reapply funding twice. Restore an isolated volume. |
| Add a runtime asset | [Ignore rules](../.dockerignore) and [copy instructions](../Dockerfile) | Confirm only required runtime assets enter the image. Keep documentation, credentials and customer data on their intended side of the build boundary. |

## 21. Glossary and references

| Term | Meaning here |
| --- | --- |
| Lane | One scheduled trader identity with its current mode, agent, researcher and processes. |
| Round | A check admitted through preflight and the four resulting attempts. A round can produce zero fills. |
| Turn | One agent processing step. Provider HTTP calls, SDK turns, research tool calls and ledger transactions have different counts. |
| MCP | Model Context Protocol. This application communicates with child programs through standard input and output. |
| Preflight | A price check covering the candidate list before work starts. An individual fill will validate prices again. |
| Mark | Price used to compute the current simulated value of a position. |
| Fill | Simulated execution that changes paper cash and quantity at a spread-adjusted price. |
| NSE, IST, INR | National Stock Exchange of India, India Standard Time and Indian rupees. |
| P&L | Cumulative marked gain or loss after spread and recorded paper charges. |
| Trace and span | A trace represents one trader attempt. Spans capture work inside it such as a model turn or MCP operation. |
| Ledger and memory | The account JSON determines holdings and cash. The graph carries research knowledge forward. Restoring one does not restore the other. |

### Primary references

Start with the [source map](#20-source-map) for project behavior. The links below explain provider contracts and documentation conventions. They can change independently of the deployed versions.

- **Architecture conventions.** The [C4 diagrams guide](https://c4model.com/diagrams) defines levels of detail. [arc42](https://docs.arc42.org/home/) describes runtime views, decisions, constraints, risks and quality scenarios.
- **MCP.** [Transport](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports) · [Tool contracts](https://modelcontextprotocol.io/specification/2025-06-18/server/tools) · [Resource contracts](https://modelcontextprotocol.io/specification/2025-06-18/server/resources). Each session negotiates a protocol version.
- **Market data.** [Kite session lifecycle](https://kite.trade/docs/connect/v3/user/) · [quote response and instrument query](https://kite.trade/docs/connect/v3/market-quotes/) · [errors and throttling](https://kite.trade/docs/connect/v3/exceptions/).
- **Agents and research.** [Agents SDK MCP](https://openai.github.io/openai-agents-python/mcp/) · [SDK tracing](https://openai.github.io/openai-agents-python/tracing/) · [SearXNG Search API](https://docs.searxng.org/dev/search_api.html) · [Fetch](https://github.com/modelcontextprotocol/servers/tree/main/src/fetch). Use the tool inventory of the actual installed release when diagnosing a provider change.
- **Docker.** [Build context and ignore patterns](https://docs.docker.com/build/concepts/context/) · [Compose recreation](https://docs.docker.com/reference/cli/docker/compose/up/) · [Named volumes](https://docs.docker.com/engine/storage/volumes/). See [deployment](#13-deployment) for this project's specific configuration.

