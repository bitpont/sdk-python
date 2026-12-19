"""List GMX market identities and the provider's observation time."""

import re
from datetime import datetime, timezone

from bitpont import APIError, BitpontClient, BitpontError


def main() -> None:
    try:
        result = BitpontClient().read("gmx.markets")
    except APIError as exc:
        print(f"HTTP {exc.status} | code={exc.code} | request={exc.request_id}")
        if exc.retry_after is not None:
            print(f"Retry-After: {exc.retry_after}")
        raise SystemExit(1) from exc
    except BitpontError as exc:
        raise SystemExit(str(exc)) from exc

    print(f"GMX | {result.state} | source time {result.freshness}")
    if result.observed_at_ms is not None:
        observed = datetime.fromtimestamp(result.observed_at_ms / 1000, tz=timezone.utc)
        print(f"Observed at {observed.isoformat()}")
    if result.state != "available" or result.freshness == "stale":
        print("Skipping the market listing because the response is incomplete or stale.")
        return
    network = result.data.get("network")
    markets = result.data.get("markets")
    if not isinstance(network, str) or not network.strip() or not isinstance(markets, list):
        raise SystemExit("Expected a GMX network and market list")

    # An unavailable market can omit its address. Check the full list before printing rows.
    rows = []
    for market in markets:
        if not isinstance(market, dict) or type(market.get("available")) is not bool:
            raise SystemExit("Missing GMX market availability")
        if not market["available"]:
            continue
        symbol, address = market.get("symbol"), market.get("address")
        if (not isinstance(symbol, str) or not symbol.strip() or
                not isinstance(address, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", address)):
            raise SystemExit("Invalid GMX market identity")
        rows.append((symbol, address))
    for symbol, address in rows:
        print(network, symbol, address)


if __name__ == "__main__":
    main()
