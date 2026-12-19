"""Fetch up to two pages of Hyperliquid perpetual market identifiers."""

from bitpont import BitpontClient, BitpontError


def main() -> None:
    client = BitpontClient()
    pages = client.pages("hyperliquid.directory", kind="perp", limit=3, max_pages=2)
    for page in pages:
        observed = "unknown" if page.observed_at_ms is None else f"{page.observed_at_ms} ms"
        print(f"{page.state} | {page.freshness} | source time {observed} | {page.request_id}")
        if page.state != "available" or page.freshness == "stale":
            print("Stopping before the next page. Check the provider state.")
            break
        for item in page.data["items"]:
            print(f"  {item['market']:<14} {item['label']}")


if __name__ == "__main__":
    try:
        main()
    except BitpontError as exc:
        raise SystemExit(str(exc)) from exc
