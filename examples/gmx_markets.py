"""List GMX market identities and the provider's observation time."""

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
    if result.state != "available":
        print("Skipping the market listing because the response is incomplete or stale.")
        return
    for market in result.data["markets"]:
        print(result.data["network"], market["symbol"], market["address"])


if __name__ == "__main__":
    main()
