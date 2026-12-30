import asyncio
import time
import lighter
from examples.utils import default_example_setup

SYMBOL = "ETH"
SIZE = 0.1
PERP_SIZE = 0.01        # Optional perp delta-hedge leg (set INCLUDE_PERP_LEG = False to omit)
INCLUDE_PERP_LEG = True
SPOT_SIZE = 0.01        # Optional spot leg (not enabled on all environments yet)
INCLUDE_SPOT_LEG = False
RFQ_TTL_MS = 2 * 60 * 1000  # 2 minutes (max lifetime is 5 minutes; pass 0 for default max)
# Set to a maker's account_index for a directed RFQ, or None for an open RFQ (visible to whitelisted makers).
# Directed RFQs require L1 signing via ETH_PRIVATE_KEY (leave None for open RFQs).
RECIPIENT_ACCOUNT_INDEX = None
ETH_PRIVATE_KEY = None
# Set to True to execute against the best live ask if a maker quotes the RFQ
EXECUTE_IF_QUOTED = True
WAIT_FOR_QUOTE_SEC = 10  # Poll for maker quotes up to this many seconds before canceling


async def main():
    client, api_client, _ = default_example_setup()
    options_api = lighter.OptionsApi(api_client)
    order_api = lighter.OrderApi(api_client)

    try:
        # 1. Discover the underlying, two active option legs, and optional perp/spot legs
        u = (await options_api.options_underlyings(symbol=SYMBOL)).underlyings[0]
        expiries = await options_api.options_expiries(symbol=SYMBOL, status="active")
        active_books = [
            b
            for e in expiries.expiries
            for b in e.order_books
            if not b.stats.is_frozen and not b.stats.is_mark_stale and b.stats.mark_price
        ]
        if len(active_books) < 2:
            raise Exception(f"Need at least 2 active {SYMBOL} option books, found {len(active_books)}")

        leg1, leg2 = active_books[0], active_books[1]
        option_legs = [
            {"market_index": leg1.market_id, "size": int(SIZE * 10**leg1.size_decimals), "is_ask": False},
            {"market_index": leg2.market_id, "size": int(SIZE * 10**leg2.size_decimals), "is_ask": False},
        ]

        perp_leg = None
        spot_leg = None
        if INCLUDE_PERP_LEG or INCLUDE_SPOT_LEG:
            obs = (await order_api.order_books()).order_books
            if INCLUDE_PERP_LEG and u.perp_market_id is not None:
                perp_ob = next((ob for ob in obs if ob.market_id == u.perp_market_id), None)
                if perp_ob is not None:
                    perp_leg = {
                        "market_index": perp_ob.market_id,
                        "size": int(PERP_SIZE * 10**perp_ob.supported_size_decimals),
                        "is_ask": True,
                    }
            if INCLUDE_SPOT_LEG:
                spot_symbol = f"{u.symbol}/{u.settlement_asset}"
                spot_ob = next(
                    (ob for ob in obs if ob.market_type == "spot" and ob.symbol == spot_symbol),
                    None,
                )
                if spot_ob is not None:
                    spot_leg = {
                        "market_index": spot_ob.market_id,
                        "size": int(SPOT_SIZE * 10**spot_ob.supported_size_decimals),
                        "is_ask": False,
                    }

        print(
            f"Underlying {u.symbol} (system_asset_index={u.system_asset_index}): "
            f"option_legs=[{leg1.symbol} ({leg1.market_id}), {leg2.symbol} ({leg2.market_id})], "
            f"perp_leg={perp_leg}, spot_leg={spot_leg}"
        )

        # 2. Create (or replace) our active RFQ
        rfq_expired_at = int(time.time() * 1000) + RFQ_TTL_MS
        tx, resp, err = await client.set_rfq(
            system_asset_index=u.system_asset_index,
            option_legs=option_legs,
            perp_leg=perp_leg,
            spot_leg=spot_leg,
            recipient_account_index=RECIPIENT_ACCOUNT_INDEX,
            rfq_expired_at=rfq_expired_at,
            eth_private_key=ETH_PRIVATE_KEY,
        )
        print(f"set_rfq (create): {resp=} {err=}")
        if err is not None:
            raise Exception(err)

        # 3. Poll for our active RFQ and any live quotes from makers (in production, use WS `account_options_rfq`)
        auth_token, auth_err = client.create_auth_token_with_expiry()
        if auth_err is not None:
            raise Exception(auth_err)

        rfq = None
        for _ in range(WAIT_FOR_QUOTE_SEC):
            await asyncio.sleep(1.0)
            active = await options_api.options_rfq(
                account_index=client.account_index,
                authorization=auth_token,
            )
            rfq = active.rfq
            if rfq is not None and (not EXECUTE_IF_QUOTED or rfq.asks):
                break
        print(f"Active RFQ: {rfq}")

        if rfq is not None and EXECUTE_IF_QUOTED and rfq.asks:
            # 4a. Buy the package from the best (lowest) ask with a limit price in 1e-6 USDC
            best_ask = rfq.asks[0]
            print(f"Executing RFQ {rfq.rfq_index} against best ask={best_ask.amount} USDC")
            tx, resp, err = await client.execute_rfq(
                rfq_index=rfq.rfq_index,
                is_ask=False,
                limit_amount=best_ask.raw_amount,
            )
            print(f"execute_rfq: {resp=} {err=}")
            if err is not None:
                raise Exception(err)
        else:
            # 4b. Cancel our active RFQ (system_asset_index=0 with no legs)
            tx, resp, err = await client.set_rfq()
            print(f"set_rfq (cancel): {resp=} {err=}")
            if err is not None:
                raise Exception(err)

        await asyncio.sleep(1.5)

        # 5. Inspect recent RFQ history (set / cancel / execute)
        history = await options_api.options_rfq_history(
            account_index=client.account_index,
            limit=5,
            authorization=auth_token,
        )
        print(f"RFQ history ({len(history.entries)} entries):")
        for entry in history.entries:
            print(
                f"  type={entry.type} rfq_index={entry.rfq_index} "
                f"status={entry.status} tx_hash={entry.tx_hash}"
            )
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
