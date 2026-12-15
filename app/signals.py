"""Human-readable reasons shown next to a flagged transaction."""

ONLINE_RISK_CATEGORIES = {"electronics", "gift_cards", "online_retail", "travel"}


def risk_signals(txn):
    """Plain-language reasons a transaction looks risky, for the analyst.

    These are fixed rules, separate from the model: they explain what stands
    out about a payment and don't change its score or decision.
    """
    signals = []
    if txn.txn_count_24h >= 6 and txn.minutes_since_last_txn < 5:
        signals.append(f"{txn.txn_count_24h} transactions in 24h, last {txn.minutes_since_last_txn:g} min ago")
    if txn.amount_to_avg_ratio >= 3:
        signals.append(f"{txn.amount_to_avg_ratio:.1f}x usual spend")
    if txn.distance_from_home_km >= 300:
        signals.append(f"{txn.distance_from_home_km:,.0f} km from home")
    if txn.is_foreign:
        signals.append("foreign location")
    if not txn.card_present and txn.merchant_category in ONLINE_RISK_CATEGORIES:
        signals.append(f"card not present ({txn.merchant_category.replace('_', ' ')})")
    if not txn.card_present and txn.amount <= 150:
        signals.append("small online amount")
    if txn.hour < 6:
        signals.append(f"at {txn.hour:02d}:00")
    return signals
