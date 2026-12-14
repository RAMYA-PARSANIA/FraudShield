NUMERIC_FEATURES = [
    "amount",
    "hour",
    "distance_from_home_km",
    "minutes_since_last_txn",
    "txn_count_24h",
    "amount_to_avg_ratio",
]
BOOLEAN_FEATURES = ["card_present", "is_foreign"]
SKEWED_FEATURES = ["amount", "distance_from_home_km", "minutes_since_last_txn", "txn_count_24h", "amount_to_avg_ratio"]
CATEGORICAL_FEATURES = ["merchant_category"]

FEATURES = NUMERIC_FEATURES + BOOLEAN_FEATURES + CATEGORICAL_FEATURES
TARGET = "is_fraud"

MERCHANT_CATEGORIES = [
    "grocery",
    "restaurant",
    "fuel",
    "pharmacy",
    "apparel",
    "entertainment",
    "online_retail",
    "electronics",
    "travel",
    "gift_cards",
]
