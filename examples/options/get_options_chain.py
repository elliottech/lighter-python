import asyncio
import lighter


ENDPOINT_PROFILE = lighter.DEVNET
SYMBOL = "ETH"


async def main():
    api_client = lighter.ApiClient(
        configuration=lighter.Configuration(host=ENDPOINT_PROFILE.api_url)
    )
    options_api = lighter.OptionsApi(api_client)
    order_api = lighter.OrderApi(api_client)

    try:
        underlyings = await options_api.options_underlyings(symbol=SYMBOL)
        for u in underlyings.underlyings:
            print(
                f"Underlying {u.symbol} (system_asset_index={u.system_asset_index}): "
                f"index_price={u.index_price}, mmp_delta_decimals={u.mmp_delta_decimals}, "
                f"mmp_vega_decimals={u.mmp_vega_decimals}"
            )

        expiries = await options_api.options_expiries(symbol=SYMBOL, status="active")
        print(f"\nFound {len(expiries.expiries)} active {SYMBOL} expiries:")
        sample_market_id = None
        for exp in expiries.expiries:
            print(
                f"  expiry_ts={exp.expiry_ts} forward={exp.forward_price} "
                f"status={exp.status} books={len(exp.order_books)}"
            )
            for book in exp.order_books[:4]:
                s = book.stats
                print(
                    f"    {book.market_id} {book.symbol} ({book.option_type} K={book.strike}) "
                    f"mark={s.mark_price} iv={s.mark_iv} delta={s.delta} vega={s.vega} "
                    f"band=[{s.min_price}, {s.max_price}] frozen={s.is_frozen} stale={s.is_mark_stale}"
                )
                if sample_market_id is None and not s.is_frozen and not s.is_mark_stale and s.mark_price:
                    sample_market_id = book.market_id

        if sample_market_id is not None:
            ob = await order_api.order_book_orders(market_id=sample_market_id, limit=5)
            print(f"\nSample order book {sample_market_id}: {len(ob.bids)} bids, {len(ob.asks)} asks")
    finally:
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
