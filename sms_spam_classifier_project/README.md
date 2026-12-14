# SpamShield SMS Classifier

SpamShield is a single-service FastAPI application with an HTML, CSS, and vanilla JavaScript dashboard. It loads three existing scikit-learn pipelines, serves the frontend and API together, and reads dashboard metrics from the checked-in CSV reports. Application startup never trains or overwrites a model.

## Project contents

```text
app.py                         FastAPI app and API endpoints
render.yaml                    Render free web service configuration
.python-version                Python runtime version
requirements.txt               Pinned Python dependencies
templates/index.html           Dashboard markup
static/style.css               Responsive light and dark themes
static/script.js               Frontend behavior and charts
models/*.joblib                Existing trained classifier pipelines
reports/*.csv                  Checked-in metrics and dataset reports
data/SMSSpamCollection         Source dataset for optional retraining
src/train.py                   Optional model training script
src/predict.py                 Command-line prediction utility
```

The `.gitignore` intentionally does not exclude model files, report CSVs, frontend assets, or the dataset. These files must be committed so the deployed service can load its models and render the dashboard.

## Run locally

Use Python 3.13.9 and run these commands from the project directory:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8000
```

Visit `http://127.0.0.1:8000`. Interactive API documentation is at `/docs`; the health endpoint is `/health`.

## Deploy to Render

1. Create a new, empty GitHub repository.
2. Commit and push this project directory using the commands below.
3. In Render, choose **New → Blueprint**, connect the GitHub repository, and apply the checked-in `render.yaml`.
4. Render builds with `pip install -r requirements.txt`, then starts the service with `uvicorn app:app --host 0.0.0.0 --port $PORT`. The Blueprint uses the free web plan and checks `/health`.
5. Open the `onrender.com` URL Render shows after its first deploy. The app does not require secrets or external services.

### Push this project to GitHub

Run from this project directory. Replace `YOUR-USERNAME` and `YOUR-REPOSITORY` with the new GitHub repository details:

```powershell
git init
git add .
git commit -m "Prepare SpamShield for Render deployment"
git branch -M main
git remote add origin https://github.com/YOUR-USERNAME/YOUR-REPOSITORY.git
git push -u origin main
```

If you already initialized a repository, omit `git init`. If `origin` already exists, update it with `git remote set-url origin https://github.com/YOUR-USERNAME/YOUR-REPOSITORY.git` instead of adding it again.

## Models and package compatibility

The checked-in models were loaded locally with scikit-learn `1.7.2` and Joblib `1.5.2`; these versions and their NumPy/SciPy dependencies are pinned in `requirements.txt` to avoid unpickling with a different estimator implementation. Python `3.13.9` is pinned in `.python-version` and `render.yaml`. Do not run `src/train.py` as part of deployment; it intentionally saves new model artifacts when manually invoked.

All three model files together are about 3.8 MB. The service starts one Uvicorn worker by default, loads models once per process, accepts at most 8 KB per prediction request, and limits message text to 2,000 characters. SMS contents are not written to application logs. Free instances have limited memory and can spin down when idle; the first request after idle may take longer. Check Render’s current [free plan details](https://render.com/docs/free) before relying on it for ongoing production use.

## API

- `GET /health` returns `200` when all three models loaded and `503` otherwise.
- `POST /predict` accepts `{"message":"...", "model":"linear_svm"}`. Model ids are `linear_svm` (default), `logistic_regression`, and `multinomial_naive_bayes`.
- `GET /api/models` reports each classifier’s availability.
- `GET /api/metrics` reads accuracy, spam precision, spam recall, and spam F1 from `reports/model_comparison.csv`.
- `GET /api/dataset` reads class counts from `reports/dataset_summary.csv`.
- `GET /api/confusion-matrices` reads the supplied test-set counts from `reports/confusion_matrices.csv`.

Empty messages and invalid model ids return HTTP 400. Text over 2,000 characters is rejected by request validation; request bodies larger than 8 KB return HTTP 413. Metrics and predictions do not return model confidence scores.

## Existing evaluation

Metrics use the supplied stratified 80:20 train-test split (`random_state=42`), with spam as the positive class. The report shows Linear SVM accuracy of 98.39% and spam F1 of 0.9384. Dashboard values are read from the checked-in reports rather than being fabricated in frontend code.

Chart.js and the font families are fetched from public CDNs, so charts and custom fonts need an internet connection. The service and prediction API are served from the same Render origin. The dataset is an older English SMS collection; predictions are a screening aid, not proof that a message is fraudulent.
