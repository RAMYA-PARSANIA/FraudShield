import logging
import os
import socket
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from redis import RedisError

from app.logs import setup_logging
from app.schemas import Prediction, Transaction
from app.signals import risk_signals
from app.store import make_store
from ml.config import resolve
from ml.model import FraudModel

setup_logging("fraud-api")
log = logging.getLogger("fraudshield.api")

APP_VERSION = os.environ.get("APP_VERSION", "dev")
POD = os.environ.get("POD_NAME") or socket.gethostname()
STATIC_DIR = Path(__file__).parent / "static"
QUIET_PATHS = ("/health", "/api/predict", "/static/", "/favicon.ico")


@asynccontextmanager
async def lifespan(app):
    model_path = resolve(os.environ.get("MODEL_PATH", "artifacts/model.joblib"))
    app.state.model = FraudModel.load(model_path)
    app.state.store = make_store(os.environ.get("REDIS_URL"))
    log.info("service started", extra={"fields": {
        "event": "startup",
        "model_version": app.state.model.version,
        "model_type": app.state.model.info["model_type"],
        "app_version": APP_VERSION,
        "pod": POD,
    }})
    yield


app = FastAPI(title="FraudShield", version=APP_VERSION, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def access_log(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Served-By"] = POD
    if not request.url.path.startswith(QUIET_PATHS):
        log.info("request", extra={"fields": {
            "event": "http_request",
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "duration_ms": round((time.perf_counter() - start) * 1000, 2),
            "pod": POD,
        }})
    return response


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health(request: Request):
    return {"status": "ok", "model_version": request.app.state.model.version, "app_version": APP_VERSION}


@app.get("/model-info")
def model_info(request: Request):
    return {**request.app.state.model.info, "app_version": APP_VERSION, "served_by": POD}


@app.post("/api/predict", response_model=Prediction)
def predict(txn: Transaction, request: Request):
    model = request.app.state.model
    start = time.perf_counter()
    probability, flagged = model.score([txn.model_dump()])[0]
    latency_ms = round((time.perf_counter() - start) * 1000, 2)

    result = Prediction(
        txn_id=txn.txn_id,
        fraud_probability=round(probability, 4),
        is_fraud=flagged,
        risk_signals=risk_signals(txn) if flagged else [],
        model_version=model.version,
        latency_ms=latency_ms,
        served_by=POD,
    )
    record = {
        **txn.model_dump(mode="json", exclude={"timestamp"}),
        **result.model_dump(),
        "model_type": model.info["model_type"],
        "app_version": APP_VERSION,
        "scored_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
    }

    try:
        request.app.state.store.add(record)
    except RedisError as e:
        log.warning("could not save prediction", extra={"fields": {"event": "store_error", "error": str(e)}})

    log.info("prediction", extra={"fields": {"event": "prediction", **record}})
    return result


@app.get("/api/recent")
def recent(request: Request, limit: int = Query(50, ge=1, le=200)):
    try:
        return request.app.state.store.recent(limit)
    except RedisError:
        return JSONResponse({"detail": "store unavailable"}, status_code=503)


@app.get("/api/stats")
def stats(request: Request):
    try:
        s = request.app.state.store.stats()
    except RedisError:
        return JSONResponse({"detail": "store unavailable"}, status_code=503)
    s["fraud_rate"] = round(s["flagged"] / s["total"], 4) if s["total"] else 0.0
    return s
