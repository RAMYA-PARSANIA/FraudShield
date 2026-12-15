"""Streams generated card transactions to the scoring API.

Normal mode sends a steady flow. Surge mode ("Black Friday") multiplies the rate
and brings a wave of card-testing attacks, which drives the autoscaler.

The simulator knows which transactions are fraud, so it also logs whether the
model caught each one. Those logs feed the model-quality views in Kibana.
"""

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone

import httpx

from ml.generate_data import FRAUD_SCENARIOS, IST, TransactionGenerator

SURGE_SCENARIOS = {**FRAUD_SCENARIOS, "card_testing": 0.5}
LABEL_FIELDS = ("is_fraud", "fraud_type")


def emit(event, **fields):
    entry = {
        "@timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "level": "error" if event == "request_failed" else "info",
        "service": "simulator",
        "event": event,
        **fields,
    }
    print(json.dumps(entry), flush=True)


def outcome(actual, predicted):
    """Where one prediction lands in the confusion matrix.

    caught / missed / false_alarm / clear are true positive, false negative,
    false positive and true negative; Kibana builds live recall and precision
    from these counts.
    """
    if actual:
        return "caught" if predicted else "missed"
    return "false_alarm" if predicted else "clear"


class Simulator:
    def __init__(self, api_url, rate, mode, surge_factor, fraud_rate, customers, concurrency, seed=None):
        self.api_url = api_url.rstrip("/")
        self.mode = mode
        surge = mode == "surge"
        self.rate = rate * (surge_factor if surge else 1)
        self.generator = TransactionGenerator(
            customers=customers,
            fraud_rate=fraud_rate * (2 if surge else 1),
            seed=seed,
            scenario_weights=SURGE_SCENARIOS if surge else FRAUD_SCENARIOS,
        )
        self.slots = asyncio.Semaphore(concurrency)
        self.sent = self.failed = 0

    async def send(self, client, txn):
        # the API must never see the answer, so the fraud labels stay here
        # and are only used to grade the response
        payload = {k: v for k, v in txn.items() if k not in LABEL_FIELDS}
        try:
            resp = await client.post(f"{self.api_url}/api/predict", json=payload)
            resp.raise_for_status()
            result = resp.json()
        except httpx.HTTPError as e:
            self.failed += 1
            emit("request_failed", txn_id=txn["txn_id"], error=str(e) or type(e).__name__)
            return
        finally:
            self.slots.release()

        self.sent += 1
        actual = bool(txn["is_fraud"])
        emit(
            "simulated_transaction",
            mode=self.mode,
            txn_id=txn["txn_id"],
            amount=txn["amount"],
            merchant_category=txn["merchant_category"],
            fraud_type=txn["fraud_type"] or None,
            actual_fraud=actual,
            predicted_fraud=result["is_fraud"],
            outcome=outcome(actual, result["is_fraud"]),
            fraud_probability=result["fraud_probability"],
            model_version=result["model_version"],
            served_by=result["served_by"],
        )

    async def run(self, duration=None):
        emit("simulator_started", mode=self.mode, rate_per_sec=self.rate, api_url=self.api_url)
        loop = asyncio.get_running_loop()
        start = next_at = loop.time()
        last_report = start
        tasks = set()

        # A fresh connection per transaction, as if each came from a different
        # terminal. Kept-alive connections would pin all traffic to one pod and
        # new pods added by the autoscaler would sit idle.
        limits = httpx.Limits(max_keepalive_connections=0)
        async with httpx.AsyncClient(timeout=5, limits=limits) as client:
            while duration is None or loop.time() - start < duration:
                await self.slots.acquire()
                txn = self.generator.generate(at=datetime.now(IST))
                task = asyncio.create_task(self.send(client, txn))
                tasks.add(task)
                task.add_done_callback(tasks.discard)

                if loop.time() - last_report >= 10:
                    emit("simulator_progress", mode=self.mode, sent=self.sent, failed=self.failed)
                    last_report = loop.time()

                next_at += 1 / self.rate
                delay = next_at - loop.time()
                if delay > 0:
                    await asyncio.sleep(delay)
                else:
                    next_at = loop.time()  # fell behind; don't try to catch up in a burst

            await asyncio.gather(*tasks)
        emit("simulator_stopped", mode=self.mode, sent=self.sent, failed=self.failed)


def main():
    env = os.environ.get
    parser = argparse.ArgumentParser(description="FraudShield transaction simulator")
    parser.add_argument("--api-url", default=env("API_URL", "http://localhost:8000"))
    parser.add_argument("--rate", type=float, default=float(env("RATE", "5")), help="transactions per second")
    parser.add_argument("--mode", choices=["normal", "surge"], default=env("MODE", "normal"))
    parser.add_argument("--surge-factor", type=float, default=float(env("SURGE_FACTOR", "10")))
    parser.add_argument("--fraud-rate", type=float, default=float(env("FRAUD_RATE", "0.02")))
    parser.add_argument("--customers", type=int, default=int(env("CUSTOMERS", "2000")))
    parser.add_argument("--concurrency", type=int, default=int(env("CONCURRENCY", "50")))
    parser.add_argument("--duration", type=float, default=None, help="stop after this many seconds")
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args()

    sim = Simulator(args.api_url, args.rate, args.mode, args.surge_factor, args.fraud_rate,
                    args.customers, args.concurrency, args.seed)
    try:
        asyncio.run(sim.run(args.duration))
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
