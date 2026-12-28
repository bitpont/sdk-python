"""Inspect a single public funding resource without a wallet."""

import argparse
import json

from bitpont import BitpontClient, BitpontError, ResponseError

READS = {
    "routing": ("hyperliquid.routing", {}),
    "cursor": ("hyperliquid.withdrawal-cursor", {}),
    "options": ("options.funding", {"currency": "ETH", "managerId": 1, "amount": "12.345600"}),
}


def inspect_funding(client: BitpontClient, name: str) -> dict:
    resource, params = READS[name]
    result = client.read(resource, **params)
    if (result.state != "available" or result.freshness != "observed"
            or result.observed_at_ms is None or result.observed_at_ms <= 0):
        raise ResponseError("Expected complete funding data with a source timestamp")

    data = result.data
    output = {"resource": resource, "observedAt": result.observed_at_ms}
    if name == "routing":
        for key in ("depositRoute", "withdrawalRoute"):
            route = data.get(key)
            if not isinstance(route, str) or not route.strip():
                raise ResponseError("Missing Hyperliquid route name")
            output[key] = route
    elif name == "cursor":
        block = data.get("startBlock")
        if data.get("chainId") != 42161 or type(block) is not int or block < 0:
            raise ResponseError("Expected an Arbitrum start block")
        output.update(chainId=42161, startBlock=block)
    else:
        # The example uses an ETH underlying, with the amount denominated in USDC.
        address = data.get("tokenAddress")
        managers = data.get("managers")
        if (data.get("state") != "available" or data.get("network") != "ethereum"
                or data.get("chainId") != 1 or data.get("token") != "USDC" or data.get("decimals") != 6
                or not isinstance(address, str) or address.lower() != "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
                or data.get("amountAtomic") != "12345600" or not isinstance(managers, list) or len(managers) != 1):
            raise ResponseError("Expected the requested Ethereum USDC amount and one manager")
        manager = managers[0]
        if (not isinstance(manager, dict) or type(manager.get("managerId")) is not int
                or manager["managerId"] != params["managerId"] or not isinstance(manager.get("underlyings"), list)
                or params["currency"] not in manager["underlyings"] or type(manager.get("meetsMinimum")) is not bool):
            raise ResponseError("Expected an ETH manager and an explicit minimum check")
        output.update(token="USDC", amountAtomic=data["amountAtomic"], managerId=manager["managerId"],
                      meetsMinimum=manager["meetsMinimum"])
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=READS, nargs="?", default="routing")
    parser.add_argument("--live", action="store_true", help="Make one public GET request to Bitpont")
    args = parser.parse_args()
    if not args.live:
        parser.print_help()
    else:
        try:
            print(json.dumps(inspect_funding(BitpontClient(), args.name)))
        except BitpontError as exc:
            raise SystemExit(str(exc)) from exc
