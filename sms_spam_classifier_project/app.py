"""FastAPI application for the SpamShield SMS classifier."""
from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any

import joblib
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
MODEL_DIR = ROOT / "models"
REPORT_DIR = ROOT / "reports"
TEMPLATES_DIR = ROOT / "templates"
STATIC_DIR = ROOT / "static"
MODEL_FILES = {
    "linear_svm": "linear_svm.joblib",
    "logistic_regression": "logistic_regression.joblib",
    "multinomial_naive_bayes": "multinomial_naive_bayes.joblib",
}
MODEL_LABELS = {
    "linear_svm": "Linear SVM",
    "logistic_regression": "Logistic Regression",
    "multinomial_naive_bayes": "Multinomial Naive Bayes",
}
MAX_REQUEST_BYTES = 8192
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("spamshield")


def load_models() -> dict[str, Any]:
    loaded = {}
    for model_id, filename in MODEL_FILES.items():
        path = MODEL_DIR / filename
        if not path.is_file():
            logger.error("Model artifact is missing: %s", path)
            continue
        try:
            loaded[model_id] = joblib.load(path)
        except Exception:
            logger.exception("Could not load model artifact %s", path)
    return loaded


MODELS = load_models()
app = FastAPI(title="SpamShield API", version="1.0.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def limit_prediction_request_size(request: Request, call_next):
    """Cap prediction request bodies before JSON parsing to bound memory use."""
    if request.url.path != "/predict":
        return await call_next(request)

    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > MAX_REQUEST_BYTES:
        return JSONResponse(
            status_code=413,
            content={"detail": "Prediction requests must be 8 KB or smaller."},
        )

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_REQUEST_BYTES:
            return JSONResponse(
                status_code=413,
                content={"detail": "Prediction requests must be 8 KB or smaller."},
            )
        body.extend(chunk)

    request._body = bytes(body)
    return await call_next(request)


class PredictionRequest(BaseModel):
    message: str = Field(..., max_length=2000, description="SMS text to classify")
    model: str = Field(default="linear_svm", description="Model identifier")


def read_csv_rows(filename: str) -> list[dict[str, str]]:
    path = REPORT_DIR / filename
    if not path.is_file():
        raise HTTPException(status_code=503, detail=f"Required report is missing: {filename}")
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as report:
            return list(csv.DictReader(report))
    except (OSError, csv.Error) as exc:
        logger.exception("Could not read report %s", path)
        raise HTTPException(status_code=503, detail="A report could not be read.") from exc


@app.get("/", response_class=HTMLResponse)
async def home() -> HTMLResponse:
    page = TEMPLATES_DIR / "index.html"
    try:
        return HTMLResponse(page.read_text(encoding="utf-8"))
    except OSError as exc:
        logger.exception("Could not read frontend template")
        raise HTTPException(status_code=500, detail="The frontend is unavailable.") from exc


@app.get("/health")
async def health() -> dict[str, Any]:
    missing = sorted(set(MODEL_FILES) - set(MODELS))
    if missing:
        raise HTTPException(status_code=503, detail={"status": "unhealthy", "missing_models": missing})
    return {"status": "ok", "models_loaded": len(MODELS)}


@app.get("/api/models")
async def models() -> dict[str, Any]:
    return {
        "default": "linear_svm",
        "models": [
            {"id": model_id, "name": MODEL_LABELS[model_id], "available": model_id in MODELS}
            for model_id in MODEL_FILES
        ],
    }


@app.post("/predict")
async def predict(request: PredictionRequest) -> dict[str, str]:
    message = request.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="Enter a message before analyzing it.")
    if request.model not in MODEL_FILES:
        raise HTTPException(status_code=400, detail="Choose one of the available classifiers.")
    model = MODELS.get(request.model)
    if model is None:
        raise HTTPException(status_code=503, detail=f"{MODEL_LABELS[request.model]} is unavailable.")
    try:
        label = str(model.predict([message])[0]).lower()
        if label not in {"spam", "ham"}:
            raise ValueError(f"Unexpected model label: {label}")
        return {"prediction": label, "model": request.model, "model_name": MODEL_LABELS[request.model]}
    except Exception as exc:
        logger.exception("Prediction failed for model %s", request.model)
        raise HTTPException(status_code=500, detail="Prediction failed. Please try again.") from exc


@app.get("/api/metrics")
async def metrics() -> dict[str, Any]:
    rows = read_csv_rows("model_comparison.csv")
    try:
        models_data = [
            {
                "id": row["Model"],
                "name": MODEL_LABELS.get(row["Model"], row["Model"]),
                "accuracy": float(row["Accuracy"]),
                "precision": float(row["Spam Precision"]),
                "recall": float(row["Spam Recall"]),
                "f1": float(row["Spam F1"]),
            }
            for row in rows
        ]
    except (KeyError, ValueError) as exc:
        logger.exception("Model metrics report has an invalid format")
        raise HTTPException(status_code=503, detail="The model metrics report has an invalid format.") from exc
    return {"models": models_data, "positive_class": "spam"}


@app.get("/api/dataset")
async def dataset() -> dict[str, Any]:
    rows = read_csv_rows("dataset_summary.csv")
    try:
        return {
            "classes": [
                {"label": row["Class"], "messages": int(row["Messages"]), "percentage": float(row["Percentage"])}
                for row in rows
            ]
        }
    except (KeyError, ValueError) as exc:
        logger.exception("Dataset summary report has an invalid format")
        raise HTTPException(status_code=503, detail="The dataset summary has an invalid format.") from exc


@app.get("/api/confusion-matrices")
async def confusion_matrices() -> dict[str, Any]:
    rows = read_csv_rows("confusion_matrices.csv")
    try:
        return {
            "models": [
                {
                    "name": row["Model"],
                    "true_ham": int(row["True Ham"]),
                    "false_spam": int(row["False Spam"]),
                    "missed_spam": int(row["Missed Spam"]),
                    "detected_spam": int(row["Detected Spam"]),
                }
                for row in rows
            ]
        }
    except (KeyError, ValueError) as exc:
        logger.exception("Confusion matrix report has an invalid format")
        raise HTTPException(status_code=503, detail="The confusion matrix report has an invalid format.") from exc
