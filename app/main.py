import csv
import io
import json
import logging
import os
import socket
import time
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from redis import RedisError

from app import auth
from app.logs import setup_logging
from app.schemas import BlockRequest, Credentials, PasswordChange, Prediction, Review, Transaction
from app.signals import risk_signals
from app.store import make_store
from ml.config import resolve
from ml.features import FEATURES
from ml.model import FraudModel

setup_logging("fraud-api")
log = logging.getLogger("fraudshield.api")

APP_VERSION = os.environ.get("APP_VERSION", "dev")
POD = os.environ.get("POD_NAME") or socket.gethostname()
STATIC_DIR = Path(__file__).parent / "static"
QUIET_PATHS = ("/health", "/api/predict", "/api/recent", "/api/stats", "/static/", "/favicon.ico")

CardId = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9_-]{1,32}$")]


@asynccontextmanager
async def lifespan(app):
    model_path = resolve(os.environ.get("MODEL_PATH", "artifacts/model.joblib"))
    app.state.model = FraudModel.load(model_path)
    metrics_path = model_path.parent / "metrics.json"
    app.state.metrics = json.loads(metrics_path.read_text()) if metrics_path.exists() else {}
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


@app.exception_handler(RedisError)
def store_unavailable(request: Request, exc: RedisError):
    log.warning("store unavailable", extra={"fields": {"event": "store_error", "error": str(exc)}})
    return JSONResponse({"detail": "Store unavailable, try again shortly."}, status_code=503)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def audit(user, action, target=None, **fields):
    log.info(f"{user} {action}", extra={"fields": {
        "event": "audit", "user": user, "action": action, "target": target, "pod": POD, **fields,
    }})


def session_user(request: Request):
    token = request.cookies.get(auth.SESSION_COOKIE)
    return request.app.state.store.session_user(token) if token else None


def current_user(request: Request) -> str:
    username = session_user(request)
    if not username:
        raise HTTPException(401, "Sign in required.")
    return username


User = Annotated[str, Depends(current_user)]


# pages

@app.get("/", include_in_schema=False)
def console(request: Request):
    if not session_user(request):
        return RedirectResponse("/login", status_code=303)
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/login", include_in_schema=False)
def login_page(request: Request):
    if session_user(request):
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC_DIR / "login.html")


# service endpoints, used by probes, the pipeline and the payment flow

@app.get("/health")
def health(request: Request):
    return {"status": "ok", "model_version": request.app.state.model.version, "app_version": APP_VERSION}


@app.get("/model-info")
def model_info(request: Request):
    return {**request.app.state.model.info, "app_version": APP_VERSION, "served_by": POD}


def score(model, txn, blocked=None):
    start = time.perf_counter()
    probability, flagged = model.score([txn.model_dump()])[0]
    latency_ms = round((time.perf_counter() - start) * 1000, 2)

    if blocked:
        decision, signals = "decline", [f"card blocked by {blocked['by']}"]
    elif flagged:
        decision, signals = "review", risk_signals(txn)
    else:
        decision, signals = "approve", []

    return Prediction(
        txn_id=txn.txn_id,
        fraud_probability=round(probability, 4),
        is_fraud=flagged or bool(blocked),
        decision=decision,
        risk_signals=signals,
        model_version=model.version,
        latency_ms=latency_ms,
        served_by=POD,
    )


@app.post("/api/predict", response_model=Prediction)
def predict(txn: Transaction, request: Request):
    model, store = request.app.state.model, request.app.state.store
    blocked = None
    try:
        blocked = store.blocked(txn.card_id)
    except RedisError as e:
        log.warning("could not check blocked cards", extra={"fields": {"event": "store_error", "error": str(e)}})

    result = score(model, txn, blocked)
    record = {
        **txn.model_dump(mode="json", exclude={"timestamp"}),
        **result.model_dump(),
        "model_type": model.info["model_type"],
        "app_version": APP_VERSION,
        "scored_at": now(),
    }
    try:
        store.add_prediction(record, open_case=result.decision == "review")
    except RedisError as e:
        log.warning("could not save prediction", extra={"fields": {"event": "store_error", "error": str(e)}})

    log.info("prediction", extra={"fields": {"event": "prediction", **record}})
    return result


# accounts

def start_session(response, store, username):
    token = auth.new_session_token()
    store.start_session(token, username, auth.SESSION_TTL)
    response.set_cookie(
        auth.SESSION_COOKIE, token, max_age=auth.SESSION_TTL, httponly=True, samesite="strict", path="/",
    )


@app.post("/api/signup", status_code=201)
def signup(creds: Credentials, request: Request, response: Response):
    store = request.app.state.store
    username = creds.username.strip().lower()
    if not auth.USERNAME_PATTERN.match(username):
        raise HTTPException(422, "Username must be 3-32 characters: letters, digits, dot, dash or underscore.")
    problem = auth.password_problem(creds.password)
    if problem:
        raise HTTPException(422, problem)
    if not store.create_user(username, {"password": auth.hash_password(creds.password), "created_at": now()}):
        raise HTTPException(409, "That username is taken.")
    start_session(response, store, username)
    audit(username, "signup")
    return {"username": username}


@app.post("/api/login")
def login(creds: Credentials, request: Request, response: Response):
    store = request.app.state.store
    username = creds.username.strip().lower()
    if store.failed_logins(username) >= auth.MAX_FAILED_LOGINS:
        audit(username, "login_locked")
        raise HTTPException(429, "Too many failed attempts. Try again in 5 minutes.")

    user = store.user(username)
    valid = auth.verify_password(creds.password, user["password"] if user else auth.DUMMY_HASH)
    if not (user and valid):
        store.record_failed_login(username, auth.LOCKOUT_SECONDS)
        audit(username, "login_failed")
        raise HTTPException(401, "Wrong username or password.")

    store.clear_failed_logins(username)
    start_session(response, store, username)
    audit(username, "login")
    return {"username": username}


@app.post("/api/logout", status_code=204)
def logout(request: Request, response: Response):
    token = request.cookies.get(auth.SESSION_COOKIE)
    if token:
        request.app.state.store.end_session(token)
    response.delete_cookie(auth.SESSION_COOKIE, path="/")


@app.get("/api/me")
def me(user: User, request: Request):
    data = request.app.state.store.user(user) or {}
    return {"username": user, "created_at": data.get("created_at")}


@app.post("/api/account/password", status_code=204)
def change_password(change: PasswordChange, user: User, request: Request):
    store = request.app.state.store
    data = store.user(user)
    if not data or not auth.verify_password(change.current_password, data["password"]):
        raise HTTPException(403, "Current password is wrong.")
    problem = auth.password_problem(change.new_password)
    if problem:
        raise HTTPException(422, problem)
    store.update_user(user, {**data, "password": auth.hash_password(change.new_password)})
    audit(user, "password_changed")


# monitoring

@app.get("/api/recent")
def recent(user: User, request: Request, limit: int = Query(50, ge=1, le=200)):
    return request.app.state.store.recent(limit)


@app.get("/api/stats")
def stats(user: User, request: Request):
    store = request.app.state.store
    s = store.stats()
    s["fraud_rate"] = round(s["flagged"] / s["total"], 4) if s["total"] else 0.0
    s["open_cases"] = sum(1 for c in store.cases() if c["status"] == "open")
    s["blocked_cards"] = len(store.all_blocked())
    return s


@app.post("/api/check", response_model=Prediction)
def check(txn: Transaction, user: User, request: Request):
    """Score a hand-entered transaction without recording it."""
    result = score(request.app.state.model, txn)
    audit(user, "manual_check", target=txn.txn_id, fraud_probability=result.fraud_probability)
    return result


# case review

@app.get("/api/cases")
def list_cases(
    user: User,
    request: Request,
    status: Literal["open", "confirmed", "legitimate", "all"] = "open",
    q: str = Query("", max_length=64),
    limit: int = Query(100, ge=1, le=500),
):
    items = request.app.state.store.cases()
    counts = Counter(c["status"] for c in items)
    if status != "all":
        items = [c for c in items if c["status"] == status]
    if q:
        needle = q.strip().lower()
        items = [c for c in items if any(needle in str(c.get(f, "")).lower()
                                         for f in ("card_id", "merchant", "city", "txn_id"))]
    return {
        "counts": {s: counts.get(s, 0) for s in ("open", "confirmed", "legitimate")},
        "items": items[:limit],
    }


@app.get("/api/cases/{txn_id}")
def get_case(txn_id: str, user: User, request: Request):
    store = request.app.state.store
    case = store.case(txn_id)
    if not case:
        raise HTTPException(404, "Case not found.")
    return {**case, "card_blocked": store.blocked(case["card_id"]), "card_history": store.card_history(case["card_id"])}


@app.post("/api/cases/{txn_id}/review")
def review_case(txn_id: str, review: Review, user: User, request: Request):
    store = request.app.state.store
    case = store.case(txn_id)
    if not case:
        raise HTTPException(404, "Case not found.")
    if case["status"] != "open":
        raise HTTPException(409, f"Already reviewed by {case['reviewed_by']}.")

    case.update(status=review.decision, reviewed_by=user, reviewed_at=now(), note=review.note.strip())
    store.save_review(case)
    audit(user, f"case_{review.decision}", target=txn_id, card_id=case["card_id"],
          fraud_probability=case["fraud_probability"])

    if review.decision == "confirmed" and review.block_card and not store.blocked(case["card_id"]):
        store.block(case["card_id"], {"by": user, "at": now(), "reason": f"Confirmed fraud on {txn_id[:8]}"})
        audit(user, "card_blocked", target=case["card_id"])
    return case


@app.get("/api/reviews.csv")
def export_reviews(user: User, request: Request):
    """Analyst-labelled cases, ready to add to the next training set."""
    reviewed = [c for c in request.app.state.store.cases() if c["status"] != "open"]
    columns = ["txn_id", "scored_at", "card_id", "merchant", "city", *FEATURES,
               "fraud_probability", "model_version", "is_fraud", "reviewed_by", "reviewed_at", "note"]
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for case in reviewed:
        row = {**case, "is_fraud": int(case["status"] == "confirmed")}
        writer.writerow({k: _csv_safe(v) for k, v in row.items()})
    audit(user, "reviews_exported", rows=len(reviewed))
    return Response(out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="fraudshield-reviews.csv"'})


def _csv_safe(value):
    # stop spreadsheet apps from treating free text as a formula
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


# cards

@app.get("/api/cards/{card_id}")
def get_card(card_id: CardId, user: User, request: Request):
    store = request.app.state.store
    return {"card_id": card_id, "blocked": store.blocked(card_id), "history": store.card_history(card_id)}


@app.post("/api/cards/{card_id}/block")
def block_card(card_id: CardId, body: BlockRequest, user: User, request: Request):
    store = request.app.state.store
    info = {"by": user, "at": now(), "reason": body.reason.strip() or "Blocked by analyst"}
    store.block(card_id, info)
    audit(user, "card_blocked", target=card_id)
    return {"card_id": card_id, "blocked": info}


@app.post("/api/cards/{card_id}/unblock")
def unblock_card(card_id: CardId, user: User, request: Request):
    if not request.app.state.store.unblock(card_id):
        raise HTTPException(404, "Card is not blocked.")
    audit(user, "card_unblocked", target=card_id)
    return {"card_id": card_id, "blocked": None}


@app.get("/api/blocked")
def blocked_cards(user: User, request: Request):
    cards = [{"card_id": card, **info} for card, info in request.app.state.store.all_blocked().items()]
    return sorted(cards, key=lambda c: c["at"], reverse=True)


# model

@app.get("/api/model")
def model_details(user: User, request: Request):
    s = request.app.state.store.stats()
    reviewed = s["confirmed"] + s["legitimate"]
    return {
        **request.app.state.metrics,
        **request.app.state.model.info,
        "app_version": APP_VERSION,
        "served_by": POD,
        "feedback": {
            "reviewed": reviewed,
            "confirmed": s["confirmed"],
            "legitimate": s["legitimate"],
            "precision": round(s["confirmed"] / reviewed, 4) if reviewed else None,
        },
    }
