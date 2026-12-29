# Bitpont for Python

Read public market data with Python 3.10+ and the standard library. The client
sends GET requests to `https://www.bitpont.com/api/v1` and refuses redirects.
It needs no API key or wallet. It has no trading,
signing, account or transaction methods.

[Open the GMX market list on Bitpont.com](https://www.bitpont.com/api/v1/read/gmx.markets) to see the JSON behind the Python example. Look for `data.network` and `data.markets`. The [API quickstart](https://www.bitpont.com/developers/quickstart/) covers a first request and the [API reference](https://www.bitpont.com/developers/api-reference/) lists the other reads.

## Choose a public GET request

Open the response in your browser or pass the same parameters to `client.read`.
Each example makes one request. The [resource catalog](https://www.bitpont.com/api/v1/resources)
lists allowed parameters and pagination rules.

| What to inspect | Browser | Python |
|---|---|---|
| USDC supply on Ethereum | [Aave reserve](https://www.bitpont.com/api/v1/read/aave.reserve?network=ethereum) | `client.read("aave.reserve", network="ethereum")` |
| Collateral and loan tokens on Base | [Morpho markets](https://www.bitpont.com/api/v1/read/morpho.markets?network=base) | `client.read("morpho.markets", network="base")` |
| Maturities on Ethereum | [Pendle markets](https://www.bitpont.com/api/v1/read/pendle.markets?network=ethereum&expired=0) | `client.read("pendle.markets", network="ethereum", expired="0")` |
| Perpetual market identifiers | [Hyperliquid markets](https://www.bitpont.com/api/v1/read/hyperliquid.markets?kind=perp) | `client.read("hyperliquid.markets", kind="perp")` |
| Vaults on Solana | [Jupiter Lend](https://www.bitpont.com/api/v1/read/jupiter-lending.vaults) | `client.read("jupiter-lending.vaults")` |

In the [Python request generator](https://www.bitpont.com/developers/api-reference/?resource=hyperliquid.markets#api-explorer), switch `kind` from **Not set** to **spot**. See [用 Python 区分省略参数、空字符串和指定值](examples/query-parameters.zh-CN.md) for a worked example in Chinese. You can compare the URLs offline before making a request.

## Try a live read

Run these examples from the repository root without installation.

```sh
python -m examples.gmx_markets
python -m examples.hyperliquid_directory
python -m examples.pendle_markets --live
```

The [Pendle example](examples/pendle_markets.py) reads up to two pages of
active Ethereum markets. It prints the network, market address and source
time for each row. It stops before using a partial or stale page, or when
there is no next cursor. Omit `--live` to see help without making a request.

Open [Ethereum Pendle markets on Bitpont Earn](https://www.bitpont.com/earn/pendle/markets/ethereum/).
Match the contract address and maturity against `address` and `expiry` in the
[first page of active markets](https://www.bitpont.com/api/v1/read/pendle.markets?network=ethereum&expired=0).
Markets with the same underlying token can mature on different dates.

To inspect the same market lookup in an AI client, [connect to hosted Bitpont MCP](https://www.bitpont.com/help/ai-agents/connect-bitpont-mcp/).
The bare URL advertises 15 helpers. Keep the dispatcher disabled for inspection.

1. Search with `bitpont_discoverTools` and `{"q":"Pendle markets","limit":5}`.
2. If the results include `bitpont_read_pendle_markets`, inspect it with
   `bitpont_getToolSchema` and `{"name":"bitpont_read_pendle_markets"}`.
   Check for a public `GET` with scope `discovery:read`, read-only and
   non-destructive hints, and no wallet requirement.

For a direct read, select `?catalog=full` on the same connection. Follow
`nextCursor` in `tools/list` until you find `bitpont_read_pendle_markets`.
Review its inputs and approve only that operation with
`{"network":"ethereum","expired":"0"}`. MCP expects the string `"0"`
where the Python example uses the integer `0`. Stop if the tool or its
permissions differ, or if the result is stale or incomplete.

## Inspect funding data without a wallet

The [funding discovery example](examples/funding_discovery.py) in this checkout
makes one public GET per command. Leave out `--live` for offline help.
These three reads require the source checkout until the next SDK release.

| Command from the repository root | What to check |
| --- | --- |
| `python -m examples.funding_discovery routing --live` | [Hyperliquid routing](https://www.bitpont.com/api/v1/read/hyperliquid.routing) reports deposit and withdrawal route names separately. |
| `python -m examples.funding_discovery cursor --live` | The [withdrawal cursor](https://www.bitpont.com/api/v1/read/hyperliquid.withdrawal-cursor) gives a starting block on Arbitrum. It does not confirm that a withdrawal occurred. |
| `python -m examples.funding_discovery options --live` | [Options funding](https://www.bitpont.com/api/v1/read/options.funding?currency=ETH&managerId=1&amount=12.345600) checks a sample USDC amount for an ETH underlying. |

For the options example, `currency` selects the underlying. The amount is
denominated in the collateral token. Pass it as a decimal string to preserve
the six USDC decimal places.

```python
from bitpont import BitpontClient

result = BitpontClient().read("options.funding", currency="ETH", managerId=1, amount="12.345600")
```

The example checks for an available response with a source timestamp,
the Ethereum USDC contract, the requested 12,345,600 atomic units and
the selected manager. It keeps a reported `false` distinct from a missing
minimum check. The result says nothing about a particular wallet's balance
or approval. No transaction is prepared or submitted.

## Install in another project

With Git installed, use a fresh Python virtual environment to install
[version 0.1.1](https://github.com/bitpont/sdk-python/releases/tag/v0.1.1).
It rejects unexpected HTTP 206 responses, non-finite numeric values and
responses shorter than their declared `Content-Length`, even when the
received bytes form valid JSON.

```sh
python -m pip install "bitpont-sdk @ git+https://github.com/bitpont/sdk-python.git@v0.1.1"
python -m pip show bitpont-sdk
```

Check that the installed version is `0.1.1`. See the [changelog](CHANGELOG.md) for upgrade details. For a local checkout,
run `python -m pip install .` from the repository root.
The distribution is `bitpont-sdk` and the import is `bitpont`.

```python
from bitpont import BitpontClient

client = BitpontClient(timeout=30)
result = client.read("gmx.markets")
print(result.state, result.freshness, result.observed_at_ms)
if result.state == "available" and result.freshness == "observed" and result.observed_at_ms:
    for market in result.data["markets"]:
        if market.get("available") is True:
            print(result.data["network"], market["symbol"], market["address"])
```

## Find a resource

`bitpont.SUPPORTED_RESOURCES` lists the market reads this client accepts.
Use `client.resources()` for Bitpont's broader catalogue, parameter schemas
and current request budgets. Provider availability can change.

| What to read | Python call |
| --- | --- |
| Bridge token identities | `client.read("bridge.tokens", chainId="evm:1", q="USDC")` |
| Pendle markets | `client.read("pendle.markets", network="ethereum", expired=0)` |
| [Explore Earn on Bitpont](https://www.bitpont.com/earn/explore/) | `client.read("earn.opportunities", network="base", limit=5)` |

Use the [API parameter names](https://www.bitpont.com/developers/api-reference/)
exactly, including case. Values may be strings or integers. Pass decimal
amounts as strings and binary flags as `1` or `0`.

## Keep pages and timestamps together

```python
for page in client.pages("hyperliquid.directory", kind="perp", limit=3, max_pages=2):
    print(page.request_id, page.state, page.freshness, page.observed_at_ms)
    if page.state != "available" or page.freshness == "stale":
        break
    for item in page.data["items"]:
        print(item["market"], item["label"])
```

`pages()` requests each page on demand and preserves the original filters.
It follows the service's page number or cursor until there is no continuation
or the required `max_pages` bound is reached. A repeated token raises
`ResponseError`. In this checkout, the client also rejects invalid next page
numbers and stops before requesting an earlier page. Page numbers range
from 1 through 10,000. Cursors stay opaque. A page limit can leave more
results on the server.

Each `ReadResult` retains the provider's data fields and units in `data`.
Check both `state` and `freshness` even after HTTP 200. An available response
can contain stale observations. Individual GMX markets with `available: false`
can also omit their address. The [GMX example](examples/gmx_markets.py)
checks every eligible identity before printing market rows.
`observed_at_ms` is the source timestamp in Unix milliseconds. A value of
`None` means the source time is unknown. Use `served_at_ms` and
`cached_at_ms` only for server and cache timing. A market read is an
estimate or observation, never an executable order.

## Handle failures

The client makes one request per read, with a 30-second socket timeout by
default and a 2 MiB response limit. It does not retry automatically.
It rejects unsolicited HTTP 206 responses and non-finite numeric values.
An HTTP 200 result can still report `state="partial"` for limited market coverage.

- `APIError` exposes HTTP `status`, `code`, `request_id`, `retryable`,
  `retry_after` and `rate_limit_remaining`. Optional fields can be `None`.
  Budget and delay headers are returned as strings. Respect `Retry-After`
  before requesting again. See the [GMX example](examples/gmx_markets.py).
- A short HTTP 200 body raises `TransportError`. For a short HTTP error
  body, `APIError` retains the HTTP status and header details while
  discarding the incomplete payload.
- `TransportError` also covers network and timeout failures. `ResponseError`
  indicates invalid JSON, unexpected response metadata or a pagination loop.
  All three inherit from `BitpontError`.
- Unsupported resources and parameter names raise `ValueError` locally.
  Unsupported value types raise `TypeError`. The API validates required
  parameters and their permitted values.

Run the offline tests with `python -m unittest discover -s tests -v`.

[Access and limits](https://www.bitpont.com/developers/free-access/) ·
[Error guide](https://www.bitpont.com/developers/errors/) ·
[Public integration materials license](LICENSE)

[First contribution](CONTRIBUTING.md#a-first-contribution) · [License](LICENSE) · [Security](SECURITY.md)
