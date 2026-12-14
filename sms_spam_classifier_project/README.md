# SpamShield SMS and Email Threat Analysis

SpamShield is a single-service FastAPI application with a responsive HTML, CSS, and vanilla JavaScript dashboard. It keeps the project's three trained SMS classifiers and checked-in evaluation reports, and adds transparent rule-based email indicators plus bounded, in-memory document uploads.

## Features

- Classify a single SMS using Linear SVM, Logistic Regression, or Multinomial Naive Bayes.
- Review the supplied SMS evaluation metrics and dataset reports.
- Analyze email text and EML files for explainable indicators such as urgency, credential requests, sender/Reply-To domain differences, URLs, risky attachment extensions, and reported SPF/DKIM/DMARC outcomes.
- Upload up to ten TXT, CSV, XLSX, PDF, DOCX, and EML files together. CSV and XLSX users select the content column; rows are analyzed independently. Mixed batches return file and record errors alongside successful results.
- View results, filter/search them, track in-session counts, and download CSV with spreadsheet formula protection.

Email results are rule-based screening indicators. The SMS models have not been trained or validated as email phishing classifiers. Authentication values supplied in email headers are unverified claims. SpamShield does not visit URLs, perform DNS/reputation checks, execute or inspect attachment contents, or verify sender identity. Scanned PDF pages are not OCR processed.

## Limits and privacy

- 2,000 characters per SMS; 8 KB single-SMS request body; 64 KB email JSON request body.
- 5 MB per file, 25 MB of combined file contents, and 10 files per request. The HTTP multipart body cap allows up to 1 MB of multipart overhead.
- 500 records and 256 columns per table/text file; 100 PDF pages; 50,000 extracted email/document characters. Office archives have entry, expanded-size, and compression-ratio limits.
- Uploads are parsed in memory, then closed. The app does not keep uploaded files or log message bodies. Results remain in the browser session only until cleared or the page is closed.

## Project contents

```text
app.py                         FastAPI application and API endpoints
src/email_analysis.py          Transparent email risk rules
src/file_processing.py         Bounded file parsers
models/*.joblib                Existing trained SMS pipelines
reports/*.csv                  Existing evaluation and dataset reports
templates/index.html           Dashboard markup
static/style.css               Responsive light and dark themes
static/script.js               Frontend behavior and charts
static/csv-export.js           CSV export and formula escaping
tests/                         API and CSV-export tests
render.yaml                    Single Render web-service Blueprint
```

## Run locally

Use Python 3.13.9 from the project directory:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8000
```

Visit `http://127.0.0.1:8000`. Interactive API docs are at `/docs`; health is at `/health`.

## API

- `GET /health`: service/model health.
- `POST /predict`: JSON `{"message":"...", "model":"linear_svm"}`. Model ids: `linear_svm`, `logistic_regression`, `multinomial_naive_bayes`.
- `POST /analyze-email`: JSON fields `sender`, `reply_to`, `subject`, `body`, `urls`, `attachment_names`, `authentication_results`, and `received_spf`.
- `POST /inspect-files`: multipart fields `files` (repeated) and optional `mode` (`sms` or `email`); returns table columns and EML metadata without message bodies.
- `POST /bulk-predict`: multipart fields `files` (repeated), `mode`, `model`, and `column_names` (one per file; blank for non-table files).
- `GET /metrics` and `GET /api/metrics`: model evaluation metrics from `reports/model_comparison.csv`.
- `GET /api/models`, `GET /api/dataset`, and `GET /api/confusion-matrices`: model availability and checked-in report data.

Empty SMS text and invalid model/mode values are rejected. Oversized requests return HTTP 413. Individual file and record extraction errors are reported in the batch response so other files can still be analyzed.

## Tests and checks

Install the test client dependency and run from this directory:

```powershell
pip install -r requirements-test.txt
python -m unittest discover -s tests -v
node tests/test_csv_export.cjs
node tests/test_frontend.cjs
node --check static/script.js
```

## Existing model evaluation

The reports use the supplied stratified 80:20 train/test split (`random_state=42`), with spam as the positive class. Dashboard evaluation figures are read from checked-in CSV reports. They describe the SMS dataset only and do not measure email-analysis performance. The existing model artifacts were loaded with scikit-learn 1.7.2 and Joblib 1.5.2; those and numerical dependencies are pinned in `requirements.txt`. Application startup does not train or overwrite models. `src/train.py` is optional and will save artifacts if manually run.

## Deploy to Render

`render.yaml` defines the existing single Python web service, installs `requirements.txt`, starts Uvicorn, and checks `/health`. To deploy, push this project directory to a GitHub repository, then in Render choose **New → Blueprint**, connect that repository, and apply the checked-in Blueprint. Render provides the service URL after deployment. No secrets or external services are required. Chart.js and the dashboard fonts load from public CDNs, so those visual assets need an internet connection.

To push to a new GitHub repository, run these commands from this project directory and replace the repository placeholders:

```powershell
git init
git add .
git commit -m "Prepare SpamShield for Render deployment"
git branch -M main
git remote add origin https://github.com/YOUR-USERNAME/YOUR-REPOSITORY.git
git push -u origin main
```

If Git is already initialized, omit `git init`. If `origin` already exists, use `git remote set-url origin https://github.com/YOUR-USERNAME/YOUR-REPOSITORY.git`.
