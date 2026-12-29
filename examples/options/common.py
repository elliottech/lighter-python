from decimal import Decimal, ROUND_DOWN


def tick_for_price(price: Decimal, book) -> Decimal:
    tick = Decimal(book.tick_size)
    for step in sorted(book.tick_size_steps or [], key=lambda s: Decimal(s.above_price)):
        if price > Decimal(step.above_price):
            tick = Decimal(step.tick_size)
    return tick


def snap_price(price: Decimal, book) -> Decimal:
    tick = tick_for_price(price, book)
    return (price / tick).to_integral_value(rounding=ROUND_DOWN) * tick


def pick_tradeable_book(expiries):
    for exp in expiries:
        for book in exp.order_books:
            s = book.stats
            if not s.is_frozen and not s.is_mark_stale and s.mark_price and s.min_price and s.max_price:
                return book
    raise RuntimeError("No active, unfrozen option book with a fresh mark price found")


def passive_bid_price(book) -> Decimal:
    min_p = Decimal(book.stats.min_price)
    max_p = Decimal(book.stats.max_price)
    mark_p = Decimal(book.stats.mark_price)
    raw = min(mark_p * Decimal("0.8"), max_p)
    if raw < min_p:
        raw = min_p
    bid = snap_price(raw, book)
    if bid < min_p:
        bid = snap_price(min_p + tick_for_price(min_p, book), book)
    return bid
