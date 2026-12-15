NUMERIC_FEATURES = [
    "amount",
    "hour",
    "distance_from_home_km",
    "minutes_since_last_txn",
    "txn_count_24h",
    "amount_to_avg_ratio",
]
BOOLEAN_FEATURES = ["card_present", "is_foreign"]
# Long right tails (a few huge amounts, very long gaps between payments), so
# FeatureEncoder puts these through log1p before standardising them.
SKEWED_FEATURES = ["amount", "distance_from_home_km", "minutes_since_last_txn", "txn_count_24h", "amount_to_avg_ratio"]
CATEGORICAL_FEATURES = ["merchant_category"]

FEATURES = NUMERIC_FEATURES + BOOLEAN_FEATURES + CATEGORICAL_FEATURES
TARGET = "is_fraud"

# The order fixes the one-hot columns, so a saved model only matches the list
# it was trained with: add new categories at the end and retrain.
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
