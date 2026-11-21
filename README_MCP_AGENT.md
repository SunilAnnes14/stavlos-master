# Stavlos MCP Server & Autonomous Yield Agent

This repository provides an institutional-grade **Model Context Protocol (MCP)** server and an **Autonomous Chain Optimizer Agent** designed for cross-chain stablecoin yield rotation.

---

## 🛡️ Core Safety Rule: Only Your Wallet Can Move Funds
> **The AI agent analyzes the best performing chain and prepares the transfer, but funds move only when the user signs each transaction in their own wallet.**

> **v2 note:** this file documents the v1 lending/rotation MCP tools. The repo now also contains a v2 trading agent with a *gated, paper-by-default* execution path and an operator signer (see `README.md` and `docs/threat_model.md`). None of that is reachable from MCP: the v2 MCP tools are read-only plus proposals the user must confirm.

For the v1 lending tools there is no execution tool and the user's key never leaves their wallet. The agent (MCP or REST) returns an **execution plan** of unsigned transactions and a `signing_url` (`http://localhost:3000/?plan=<id>`). The dashboard opens the plan and the user signs each step in MetaMask/Rabby. The backend checks every reported tx hash on-chain (sender = plan wallet, same contract, same calldata, succeeded) before it unlocks the next step.

## 💸 Rotation + Lending Flow (USDC only)
1. *(optional)* Withdraw from the source-chain lending market
2. Approve USDC → Circle CCTP V2 TokenMessenger
3. `depositForBurn` on source chain (standard transfer, no bridge fee)
4. Wait for Circle attestation (~13–20 min, polled automatically)
5. `receiveMessage` on destination chain (mints USDC to you)
6. Approve + `supply` into the destination lending market; interest accrues every second

| Chain | Testnet (default) | Mainnet |
| :--- | :--- | :--- |
| Ethereum | Sepolia · **Compound III** (Aave Sepolia doesn't list Circle USDC) | Aave v3 |
| Arbitrum | Arbitrum Sepolia · Aave v3 | Aave v3 |
| Optimism | OP Sepolia · Aave v3 | Aave v3 |
| Base | Base Sepolia · Aave v3 | Aave v3 |

Solana is analysis-only. Every address was verified on-chain. Config via env:
- `STAVLOS_NETWORK_MODE=testnet|mainnet` (default `testnet`)
- `STAVLOS_RPC_<CHAIN>` e.g. `STAVLOS_RPC_ARBITRUM=https://...` to use your own RPC
- `STAVLOS_DASHBOARD_URL` (default `http://localhost:3000`)

Testnet USDC: https://faucet.circle.com · gas: any Sepolia ETH faucet.

---

## 🚀 1. Running the MCP Server

The MCP server is implemented in [src/mcp_server.py](file:///d:/stavlos/src/mcp_server.py) using the official `mcp` library (FastMCP) over `stdio` transport.

### Direct Execution
```bash
python -m src.mcp_server
# or
python src/mcp_server.py
```

### Configuration for Claude Desktop / Cursor / Antigravity
Add this entry to your `claude_desktop_config.json` or MCP settings:

```json
{
  "mcpServers": {
    "stavlos-yield-optimizer": {
      "command": "python",
      "args": [
        "-m",
        "src.mcp_server"
      ],
      "cwd": "D:\\stavlos"
    }
  }
}
```

---

## 🛠️ MCP Tools & Capabilities

| Tool | Description |
| :--- | :--- |
| `analyze_chains_yield(symbol, min_tvl)` | Ranks Ethereum, Arbitrum, Optimism, Base and Solana by yield, liquidity depth and risk score. |
| `get_best_performing_chain(symbol)` | Top chain plus `best_executable_chain` (best chain Stavlos can route to). |
| `simulate_stablecoin_transfer(...)` | Friction, APY delta, first-year net gain and payback days. |
| `list_lending_markets()` | Live on-chain supply APR/APY per chain's USDC market. |
| `get_lending_positions(wallet)` | Supplied balance (incl. interest), lifetime interest earned, projected annual interest. |
| `prepare_lending_deposit(wallet, chain, amount)` | Unsigned approve + supply plan. |
| `prepare_lending_withdrawal(wallet, chain, amount=0)` | Unsigned withdraw plan (0 = everything incl. interest). |
| `prepare_stablecoin_rotation(wallet, source_chain, amount, destination_chain="")` | CCTP bridge + lend plan to the best chain. |
| `get_plan_status(plan_id)` | Progress, re-verified on-chain; polls Circle attestations. |

REST equivalents: `GET /api/v1/lending/markets`, `GET /api/v1/lending/positions/{wallet}`, `POST /api/v1/lending/plans/deposit|withdraw`, `POST /api/v1/agent/plans/rotation`, `GET /api/v1/lending/plans/{id}`, `POST /api/v1/lending/plans/{id}/steps/{i}` `{tx_hash}`.

---

## 🎨 Neo-Brutalism Dashboard UI

The Stavlos dashboard has been visually transformed into a bold, high-contrast **Neo-Brutalism** design:
1. **Raw over polished**: Stark off-white canvas (`#F5F3EF`), pure black borders (`2px-3px solid #000`), zero soft blurred gradients.
2. **Hard offset shadows**: `3px 3px 0px #000` and `4px 4px 0px #000` replacing all soft drop-shadows.
3. **Typography**: Heavy grotesque font (Archivo Black / Space Grotesk) for headings; tabular monospace (JetBrains Mono) for all financial metrics.
4. **Adjacent Rectangular Tabs**: Full color inversion on active tabs (Black/White), zero floating underlines.
5. **AI Agent + Lend & Earn tabs**: route calculator, step-by-step wallet signing, live APYs and interest tracking.

---

## 🧪 Testing

Run all unit tests (agent, MCP and lending; RPC is faked in tests):
```bash
python -m pytest
```
Result: **46 passed**.
