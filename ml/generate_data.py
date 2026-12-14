"""Card transaction generator.

Builds the training set, and is reused by the simulator to produce live traffic.
Each transaction comes with the context a payment processor attaches before
scoring: distance from the cardholder's home, recent activity on the card and
how the amount compares with their usual spend.
"""

import argparse
import csv
import math
import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ml.config import load_config, resolve
from ml.features import MERCHANT_CATEGORIES

IST = timezone(timedelta(hours=5, minutes=30))

HOME_CITIES = {
    "Bengaluru": (12.97, 77.59),
    "Mumbai": (19.08, 72.88),
    "Delhi": (28.61, 77.21),
    "Hyderabad": (17.39, 78.49),
    "Chennai": (13.08, 80.27),
    "Pune": (18.52, 73.86),
    "Kolkata": (22.57, 88.36),
    "Ahmedabad": (23.02, 72.57),
    "Jaipur": (26.91, 75.79),
    "Kochi": (9.93, 76.27),
}

FOREIGN_CITIES = {
    "Dubai": (25.20, 55.27),
    "Singapore": (1.35, 103.82),
    "London": (51.51, -0.13),
    "New York": (40.71, -74.01),
    "Bangkok": (13.76, 100.50),
    "Hong Kong": (22.32, 114.17),
    "Lagos": (6.52, 3.38),
    "Moscow": (55.76, 37.62),
}

# typical amount (INR), spread of log-amount, share of card-not-present purchases, merchants
CATEGORY_PROFILES = {
    "grocery": (1200, 0.6, 0.15, ["FreshMart", "GreenBasket", "DailyNeeds"]),
    "restaurant": (900, 0.6, 0.05, ["Spice Route", "Urban Tadka", "Cafe Mocha"]),
    "fuel": (1800, 0.4, 0.0, ["Highway Fuels", "QuickFill", "CityFuel"]),
    "pharmacy": (600, 0.7, 0.2, ["MediCare Pharmacy", "WellLife", "HealthPlus"]),
    "apparel": (2500, 0.7, 0.4, ["StyleHub", "Threads", "UrbanWear"]),
    "entertainment": (800, 0.6, 0.5, ["CineWorld", "PlayZone", "StreamBox"]),
    "online_retail": (2000, 0.8, 1.0, ["ShopKart", "BuyNow", "MegaMart Online"]),
    "electronics": (15000, 0.9, 0.5, ["Digital Point", "GadgetBay", "TechWorld"]),
    "travel": (12000, 0.8, 0.7, ["SkyWays", "RailGo", "TripNest"]),
    "gift_cards": (2000, 0.6, 0.8, ["GiftBox", "CardCentral", "VoucherHub"]),
}

LEGIT_CATEGORY_WEIGHTS = [28, 18, 12, 8, 8, 8, 10, 3, 3, 2]

# relative activity by hour of day for an ordinary cardholder
HOUR_WEIGHTS = [1, 0.5, 0.3, 0.2, 0.2, 0.5, 2, 4, 6, 7, 7, 8, 9, 8, 7, 7, 8, 9, 10, 10, 9, 7, 4, 2]
NIGHT_OWL_HOUR_WEIGHTS = [5, 4, 3, 1, 0.5, 0.5, 1, 2, 3, 4, 5, 6, 7, 6, 6, 6, 7, 8, 9, 10, 10, 9, 8, 7]

FRAUD_SCENARIOS = {
    "card_testing": 0.27,
    "account_takeover": 0.37,
    "cloned_card": 0.28,
    "mimicry": 0.08,
}


@dataclass
class Customer:
    card_id: str
    home_city: str
    spend_scale: float
    avg_amount: float
    txns_per_day: float
    night_owl: bool
    traveller: bool


def haversine_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


class TransactionGenerator:
    def __init__(self, customers=2000, fraud_rate=0.015, seed=None, scenario_weights=None):
        self.rng = random.Random(seed)
        self.fraud_rate = fraud_rate
        self.scenario_weights = scenario_weights or FRAUD_SCENARIOS
        self.customers = [self._new_customer(i) for i in range(customers)]

    def generate(self, at=None, fraud=None):
        """Return one transaction. `at` pins the timestamp (used for live traffic)."""
        rng = self.rng
        customer = rng.choice(self.customers)
        if fraud is None:
            fraud = rng.random() < self.fraud_rate

        if fraud:
            names, weights = zip(*self.scenario_weights.items())
            scenario = rng.choices(names, weights=weights)[0]
            txn = getattr(self, f"_{scenario}")(customer)
        else:
            scenario = ""
            txn = self._legit(customer)

        if at is not None:
            txn["hour"] = at.astimezone(IST).hour

        merchant = rng.choice(CATEGORY_PROFILES[txn["category"]][3])
        amount = round(max(txn["amount"], 1.0), 2)
        return {
            "txn_id": str(uuid.UUID(int=rng.getrandbits(128), version=4)),
            "timestamp": at.isoformat(timespec="seconds") if at else None,
            "card_id": customer.card_id,
            "merchant": merchant,
            "merchant_category": txn["category"],
            "city": txn["city"],
            "amount": amount,
            "hour": txn["hour"],
            "distance_from_home_km": round(txn["distance"], 1),
            "card_present": txn["card_present"],
            "is_foreign": txn["foreign"],
            "minutes_since_last_txn": round(max(txn["minutes"], 0.1), 1),
            "txn_count_24h": txn["count"],
            "amount_to_avg_ratio": round(amount / customer.avg_amount, 3),
            "is_fraud": int(fraud),
            "fraud_type": scenario,
        }

    def dataset(self, rows, days=90, end=datetime(2026, 11, 30, tzinfo=IST)):
        start = end - timedelta(days=days)
        out = []
        for _ in range(rows):
            txn = self.generate()
            day = start + timedelta(days=self.rng.randrange(days))
            ts = day.replace(hour=txn["hour"], minute=self.rng.randrange(60), second=self.rng.randrange(60))
            txn["timestamp"] = ts.isoformat(timespec="seconds")
            out.append(txn)
        out.sort(key=lambda t: t["timestamp"])
        return out

    def _new_customer(self, i):
        rng = self.rng
        spend_scale = rng.lognormvariate(0, 0.45)
        return Customer(
            card_id=f"C{i:05d}",
            home_city=rng.choice(list(HOME_CITIES)),
            spend_scale=spend_scale,
            # historical average spend, as the bank would see it
            avg_amount=1500 * spend_scale * rng.uniform(0.85, 1.15),
            txns_per_day=rng.uniform(0.5, 5),
            night_owl=rng.random() < 0.12,
            traveller=rng.random() < 0.08,
        )

    def _hour(self, customer):
        weights = NIGHT_OWL_HOUR_WEIGHTS if customer.night_owl else HOUR_WEIGHTS
        return self.rng.choices(range(24), weights=weights)[0]

    def _location(self, customer, where):
        rng = self.rng
        home = HOME_CITIES[customer.home_city]
        if where == "home":
            return customer.home_city, min(rng.expovariate(1 / 4), 40), False
        if where == "foreign":
            city = rng.choice(list(FOREIGN_CITIES))
            coords = FOREIGN_CITIES[city]
        else:
            city = rng.choice([c for c in HOME_CITIES if c != customer.home_city])
            coords = HOME_CITIES[city]
        return city, haversine_km(home, coords) * rng.uniform(0.97, 1.03), where == "foreign"

    def _poisson(self, lam):
        limit, k, p = math.exp(-lam), 0, 1.0
        while True:
            p *= self.rng.random()
            if p <= limit:
                return k
            k += 1

    def _amount(self, category, customer, sigma_scale=1.0):
        typical, sigma = CATEGORY_PROFILES[category][:2]
        return typical * customer.spend_scale * self.rng.lognormvariate(0, sigma * sigma_scale)

    def _legit(self, c):
        rng = self.rng
        category = rng.choices(MERCHANT_CATEGORIES, weights=LEGIT_CATEGORY_WEIGHTS)[0]
        online_share = CATEGORY_PROFILES[category][2]

        travelling = rng.random() < (0.3 if c.traveller else 0.02)
        if travelling:
            where = "foreign" if rng.random() < 0.25 else "domestic"
        else:
            where = "home"
        city, distance, foreign = self._location(c, where)

        minutes = rng.expovariate(c.txns_per_day / 1440)
        count = self._poisson(c.txns_per_day)
        if rng.random() < 0.03:
            # shopping spree: several purchases in quick succession
            minutes = rng.uniform(1, 15)
            count += rng.randint(3, 7)

        return {
            "category": category,
            "amount": self._amount(category, c),
            "hour": self._hour(c),
            "city": city,
            "distance": distance,
            "foreign": foreign,
            "card_present": rng.random() >= online_share,
            "minutes": min(minutes, 7 * 1440),
            "count": count,
        }

    def _card_testing(self, c):
        """Stolen card numbers checked with a burst of tiny online payments."""
        rng = self.rng
        city, distance, foreign = self._location(c, rng.choice(["home", "domestic", "foreign"]))
        return {
            "category": rng.choice(["online_retail", "gift_cards", "entertainment"]),
            "amount": rng.uniform(1, 150),
            "hour": rng.randrange(24),
            "city": city,
            "distance": distance,
            "foreign": foreign,
            "card_present": False,
            "minutes": rng.uniform(0.1, 4),
            "count": rng.randint(6, 35),
        }

    def _account_takeover(self, c):
        """Hijacked account used for large online purchases, often late at night."""
        rng = self.rng
        category = rng.choices(["electronics", "gift_cards", "online_retail", "travel"], weights=[40, 25, 20, 15])[0]
        where = rng.choices(["home", "domestic", "foreign"], weights=[40, 35, 25])[0]
        city, distance, foreign = self._location(c, where)
        hour = rng.randrange(0, 6) if rng.random() < 0.65 else self._hour(c)
        return {
            "category": category,
            "amount": self._amount(category, c, 0.5) * rng.uniform(2, 6),
            "hour": hour,
            "city": city,
            "distance": distance,
            "foreign": foreign,
            "card_present": False,
            "minutes": rng.uniform(1, 45),
            "count": rng.randint(3, 10),
        }

    def _cloned_card(self, c):
        """Skimmed card copied and used in person, far from the cardholder's home."""
        rng = self.rng
        category = rng.choices(["electronics", "apparel", "fuel", "grocery", "travel"], weights=[35, 25, 15, 15, 10])[0]
        city, distance, foreign = self._location(c, "foreign" if rng.random() < 0.7 else "domestic")
        return {
            "category": category,
            "amount": self._amount(category, c, 0.6) * rng.uniform(1, 4),
            "hour": self._hour(c),
            "city": city,
            "distance": distance,
            "foreign": foreign,
            "card_present": True,
            "minutes": rng.uniform(5, 600),
            "count": self._poisson(c.txns_per_day + 2),
        }

    def _mimicry(self, c):
        """Fraud made to look like the cardholder's normal spending."""
        txn = self._legit(c)
        txn["amount"] *= self.rng.uniform(1.5, 3)
        txn["count"] += self.rng.randint(1, 3)
        if self.rng.random() < 0.3:
            txn["hour"] = self.rng.randrange(0, 6)
        return txn


def write_csv(rows, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    cfg = load_config()["data"]
    parser = argparse.ArgumentParser(description="Generate the transaction dataset")
    parser.add_argument("--rows", type=int, default=cfg["rows"])
    parser.add_argument("--customers", type=int, default=cfg["customers"])
    parser.add_argument("--fraud-rate", type=float, default=cfg["fraud_rate"])
    parser.add_argument("--seed", type=int, default=cfg["seed"])
    parser.add_argument("--out", default=cfg["path"])
    args = parser.parse_args()

    gen = TransactionGenerator(args.customers, args.fraud_rate, args.seed)
    rows = gen.dataset(args.rows)
    out = resolve(args.out)
    write_csv(rows, out)

    frauds = sum(r["is_fraud"] for r in rows)
    print(f"wrote {len(rows)} transactions ({frauds} fraud, {frauds / len(rows):.2%}) to {out}")


if __name__ == "__main__":
    main()
