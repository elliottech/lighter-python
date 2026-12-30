import asyncio
import time
import lighter
from examples.utils import default_example_setup

SYMBOL = "ETH"
USDC_SCALE = 10**6  # RFQ quote amounts are signed package totals in 1e-6 USDC
SPREAD_BPS = 500    # +/- 5% around mark-derived package value
QUOTE_TTL_MS = 60 * 1000
# Optional: target a specific rfq_index, or None to quote the first visible RFQ
RFQ_INDEX = None


async def main():
    client, api_client, _ = default_example_setup()
    options_api = lighter.OptionsApi(api_client)

    try:
        auth_token, auth_err = client.create_auth_token_with_expiry()
        if auth_err is not None:
            raise Exception(auth_err)

        # 1. List RFQs visible to this account (open RFQs for whitelisted makers + RFQs directed to us)
        rfqs_resp = await options_api.options_rfqs(
            account_index=client.account_index,
            symbol=SYMBOL,
            authorization=auth_token,
        )
        print(f"Visible {SYMBOL} RFQs: {len(rfqs_resp.rfqs)}")
        for r in rfqs_resp.rfqs:
            legs_summary = ", ".join(f"{leg.side} {leg.size} {leg.symbol}" for leg in r.legs)
            print(f"  rfq_index={r.rfq_index} is_own={r.is_own} expires={r.expired_at} legs=[{legs_summary}]")

        # Pick an RFQ we don't own (you cannot quote your own RFQ)
        target = next(
            (
                r
                for r in rfqs_resp.rfqs
                if not r.is_own and (RFQ_INDEX is None or r.rfq_index == RFQ_INDEX)
            ),
            None,
        )
        if target is None:
            print("No quotable RFQ found (create a directed RFQ to this account or whitelist this maker).")
            return

        # 2. Estimate the package mark value from active option marks (in 1e-6 USDC ticks)
        expiries = await options_api.options_expiries(symbol=target.symbol, status="active")
        mark_by_market = {
            b.market_id: float(b.stats.mark_price)
            for e in expiries.expiries
            for b in e.order_books
            if b.stats.mark_price
        }
        package_usdc = 0.0
        gross_notional_usdc = 0.0
        for leg in target.legs:
            leg_mark = mark_by_market.get(leg.market_id, 0.0)
            leg_value = float(leg.size) * leg_mark
            sign = -1.0 if leg.is_ask else 1.0
            package_usdc += sign * leg_value
            gross_notional_usdc += abs(leg_value)

        half_spread = max(0.01, gross_notional_usdc * SPREAD_BPS / 10_000)
        bid_amount = int(round((package_usdc - half_spread) * USDC_SCALE))
        ask_amount = int(round((package_usdc + half_spread) * USDC_SCALE))
        quote_expired_at = min(target.expired_at, int(time.time() * 1000) + QUOTE_TTL_MS)

        # 3. Post a two-sided quote (bid_amount <= ask_amount; either can be negative for credit packages)
        tx, resp, err = await client.set_rfq_quote(
            rfq_index=target.rfq_index,
            bid_amount=bid_amount,
            bid_expired_at=quote_expired_at,
            ask_amount=ask_amount,
            ask_expired_at=quote_expired_at,
        )
        print(
            f"set_rfq_quote (rfq_index={target.rfq_index}, "
            f"bid={bid_amount / USDC_SCALE:.2f}, ask={ask_amount / USDC_SCALE:.2f}): {resp=} {err=}"
        )
        if err is not None:
            raise Exception(err)

        await asyncio.sleep(1.5)

        # 4. Read back the RFQ to verify our quote is live
        try:
            updated = await options_api.options_rfq(
                account_index=client.account_index,
                rfq_index=target.rfq_index,
                authorization=auth_token,
            )
        except lighter.exceptions.ApiException as e:
            if "22109" in str(e):
                print(f"RFQ {target.rfq_index} was already filled or expired.")
                return
            raise
        if updated.rfq is None:
            print(f"RFQ {target.rfq_index} was already filled or expired.")
            return
        print(f"Updated RFQ bids={updated.rfq.bids} asks={updated.rfq.asks}")

        # 5. Remove our quote (bid_amount=None, ask_amount=None clears both sides)
        try:
            tx, resp, err = await client.set_rfq_quote(rfq_index=target.rfq_index)
        except lighter.exceptions.ApiException as e:
            if "22109" in str(e):
                print(f"RFQ {target.rfq_index} was already filled or expired.")
                return
            raise
        print(f"set_rfq_quote (clear): {resp=} {err=}")
        if err is not None:
            if "22109" in str(err):
                print(f"RFQ {target.rfq_index} was already filled or expired.")
                return
            raise Exception(err)
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
