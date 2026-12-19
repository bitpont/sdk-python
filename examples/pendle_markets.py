"""List up to two pages of active Ethereum Pendle markets."""

import argparse
import re

from bitpont import BitpontClient, BitpontError, ResponseError


def list_markets(client: BitpontClient) -> None:
    pages = client.pages("pendle.markets", network="ethereum", expired=0, max_pages=2)
    for page in pages:
        if page.state != "available" or page.freshness == "stale":
            reason = page.state if page.state != "available" else page.freshness
            print(f"Skipping {reason} data and stopping before the next page.")
            return

        network = page.data.get("network")
        markets = page.data.get("markets")
        if network != "ethereum" or not isinstance(markets, list):
            raise ResponseError("Expected an Ethereum Pendle market page")

        observed = "unknown" if page.observed_at_ms is None else f"{page.observed_at_ms} ms"
        addresses = []
        for market in markets:
            address = market.get("address") if isinstance(market, dict) else None
            if not isinstance(address, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", address):
                raise ResponseError("Expected a Pendle market address")
            addresses.append(address)
        for address in addresses:
            print(f"{network} | {address} | observed {observed}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Request public pages from Bitpont")
    if not parser.parse_args().live:
        parser.print_help()
    else:
        try:
            list_markets(BitpontClient())
        except BitpontError as exc:
            raise SystemExit(str(exc)) from exc
