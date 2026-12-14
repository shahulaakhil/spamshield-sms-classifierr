"""FastAPI application for the SpamShield SMS classifier."""
from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any

import joblib
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from src.email_analysis import analyze_email
from src.file_processing import (
    MAX_BATCH_BYTES,
    MAX_FILE_BYTES,
    MAX_FILES,
    ExtractionError,
    extract_upload,
    inspect_upload,
    safe_filename,
)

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
MAX_EMAIL_REQUEST_BYTES = 64 * 1024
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
    """Bound JSON and multipart bodies before the framework parses them."""
    limits = {
        "/predict": MAX_REQUEST_BYTES,
        "/analyze-email": MAX_EMAIL_REQUEST_BYTES,
        "/bulk-predict": MAX_BATCH_BYTES + 1024 * 1024,
        "/inspect-files": MAX_BATCH_BYTES + 1024 * 1024,
    }
    limit = limits.get(request.url.path)
    if limit is None:
        return await call_next(request)

    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > limit:
        return JSONResponse(
            status_code=413,
            content={"detail": f"Request body exceeds the {limit // (1024 * 1024)} MB limit."},
        )

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            return JSONResponse(
                status_code=413,
                content={"detail": f"Request body exceeds the {limit // (1024 * 1024)} MB limit."},
            )
        body.extend(chunk)

    request._body = bytes(body)
    return await call_next(request)


class PredictionRequest(BaseModel):
    message: str = Field(..., max_length=2000, description="SMS text to classify")
    model: str = Field(default="linear_svm", description="Model identifier")


class EmailAnalysisRequest(BaseModel):
    sender: str = Field(default="", max_length=500)
    reply_to: str = Field(default="", max_length=500)
    subject: str = Field(default="", max_length=1_000)
    body: str = Field(default="", max_length=50_000)
    urls: list[str] = Field(default_factory=list, max_length=50)
    attachment_names: list[str] = Field(default_factory=list, max_length=20)
    authentication_results: list[str] = Field(default_factory=list, max_length=10)
    received_spf: list[str] = Field(default_factory=list, max_length=10)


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


@app.post("/analyze-email")
async def analyze_email_endpoint(request: EmailAnalysisRequest) -> dict[str, Any]:
    """Apply transparent email indicators; the SMS model is not an email classifier."""
    return await run_in_threadpool(analyze_email, **request.model_dump())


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


def _email_record_result(record: dict[str, Any]) -> dict[str, Any]:
    metadata = record.get("metadata", {})
    assessment = analyze_email(
        sender=metadata.get("sender", ""),
        reply_to=metadata.get("reply_to", ""),
        subject=metadata.get("subject", ""),
        body=metadata.get("body", record.get("content", "")),
        urls=metadata.get("urls", []),
        attachment_names=metadata.get("attachment_names", []),
        authentication_results=metadata.get("authentication_results", []),
        received_spf=metadata.get("received_spf", []),
    )
    return {"classification": assessment["classification"], **assessment}


async def _read_upload(upload: UploadFile) -> tuple[str, bytes]:
    filename = safe_filename(upload.filename)
    if upload.size is not None and upload.size > MAX_FILE_BYTES:
        raise ExtractionError("File exceeds the 5 MB per-file limit.")
    data = await upload.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ExtractionError("File exceeds the 5 MB per-file limit.")
    return filename, data


def _error_file(filename: str, error: str) -> dict[str, Any]:
    return {"filename": filename, "file_type": "unknown", "status": "error", "message_count": 0, "results": [], "error": error}


@app.post("/inspect-files")
async def inspect_files(
    files: list[UploadFile] = File(...),
    mode: str = Form("sms"),
) -> dict[str, Any]:
    """Inspect selected files and report table columns without returning file contents."""
    if mode not in {"sms", "email"}:
        raise HTTPException(status_code=400, detail="Mode must be sms or email.")
    if not files:
        raise HTTPException(status_code=400, detail="Select at least one file.")
    if len(files) > MAX_FILES:
        for upload in files:
            await upload.close()
        raise HTTPException(status_code=400, detail=f"Select no more than {MAX_FILES} files at once.")

    inspected = []
    for upload in files:
        filename = safe_filename(upload.filename)
        try:
            filename, data = await _read_upload(upload)
            inspected.append(await run_in_threadpool(inspect_upload, filename, data, mode))
        except ExtractionError as exc:
            inspected.append({"filename": filename, "columns": [], "error": str(exc)})
        except Exception:
            inspected.append({"filename": filename, "columns": [], "error": "Could not inspect this file safely."})
        finally:
            await upload.close()
    return {"files": inspected, "max_file_bytes": MAX_FILE_BYTES, "max_files": MAX_FILES}


@app.post("/bulk-predict")
async def bulk_predict(
    files: list[UploadFile] = File(...),
    mode: str = Form("sms"),
    model: str = Form("linear_svm"),
    column_names: list[str] | None = Form(None),
) -> dict[str, Any]:
    """Extract and analyze selected files sequentially; failures are file-local."""
    if mode not in {"sms", "email"}:
        raise HTTPException(status_code=400, detail="Mode must be sms or email.")
    if model not in MODEL_FILES:
        raise HTTPException(status_code=400, detail="Choose one of the available SMS classifiers.")
    if model not in MODELS:
        raise HTTPException(status_code=503, detail=f"{MODEL_LABELS[model]} is unavailable.")
    if not files:
        raise HTTPException(status_code=400, detail="Select at least one file.")
    if len(files) > MAX_FILES:
        for upload in files:
            await upload.close()
        raise HTTPException(status_code=400, detail=f"Select no more than {MAX_FILES} files at once.")

    total_upload_bytes = 0
    file_results: list[dict[str, Any]] = []
    total_records = 0
    classifier = MODELS[model]

    for index, upload in enumerate(files):
        filename = safe_filename(upload.filename)
        try:
            filename, data = await _read_upload(upload)
            total_upload_bytes += len(data)
            if total_upload_bytes > MAX_BATCH_BYTES:
                file_results.append(_error_file(filename, "Combined files exceed the 25 MB batch limit."))
                continue
            column_name = column_names[index] if column_names and index < len(column_names) else None
            records, file_type = await run_in_threadpool(
                extract_upload, filename, data, mode=mode, column_name=column_name
            )
            is_email = file_type == "eml" or mode == "email"
            results: list[dict[str, Any]] = []
            if is_email:
                for record_index, record in enumerate(records, start=1):
                    try:
                        result = await run_in_threadpool(_email_record_result, record)
                        result["record_index"] = record.get("row", record_index)
                        results.append(result)
                    except Exception:
                        results.append({"record_index": record.get("row", record_index), "classification": "error", "error": "Email analysis failed for this record."})
            else:
                eligible = []
                for record_index, record in enumerate(records, start=1):
                    content = record.get("content", "")
                    if not content.strip():
                        continue
                    if len(content) > 2_000:
                        results.append({"record_index": record.get("row", record_index), "classification": "error", "error": "SMS messages are limited to 2,000 characters."})
                    else:
                        eligible.append((record_index, record, content))
                if eligible:
                    try:
                        labels = await run_in_threadpool(classifier.predict, [content for _, _, content in eligible])
                        results.extend({
                            "record_index": record.get("row", record_index),
                            "classification": str(label).lower(),
                            "model": model,
                            "model_name": MODEL_LABELS[model],
                        } for (record_index, record, _), label in zip(eligible, labels))
                    except Exception:
                        results.extend({"record_index": record_index, "classification": "error", "error": "SMS classification failed for this record."} for record_index, _, _ in eligible)
            total_records += sum(1 for result in results if result["classification"] != "error")
            file_results.append({"filename": filename, "file_type": file_type, "status": "ok", "message_count": len(results), "results": results, "error": None})
        except ExtractionError as exc:
            file_results.append(_error_file(filename, str(exc)))
        except Exception:
            file_results.append(_error_file(filename, "Could not process this file safely."))
        finally:
            await upload.close()

    return {
        "files_received": len(files),
        "messages_analyzed": total_records,
        "mode": mode,
        "model": model if mode == "sms" else None,
        "files": file_results,
    }


@app.get("/api/metrics")
@app.get("/metrics")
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
