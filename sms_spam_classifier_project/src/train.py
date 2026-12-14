"""Train and compare three SMS spam classifiers."""
from pathlib import Path
import pandas as pd
import joblib
from sklearn.model_selection import train_test_split
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import Pipeline
from sklearn.naive_bayes import MultinomialNB
from sklearn.linear_model import LogisticRegression
from sklearn.svm import LinearSVC
from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score

ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "SMSSpamCollection"
MODEL_DIR = ROOT / "models"
REPORT_DIR = ROOT / "reports"
MODEL_DIR.mkdir(exist_ok=True)
REPORT_DIR.mkdir(exist_ok=True)

rows = []
for line in DATA_PATH.read_text(encoding="utf-8").splitlines():
    if "\t" in line:
        label, message = line.split("\t", 1)
        rows.append((label.strip().lower(), message))
df = pd.DataFrame(rows, columns=["label", "message"])

X_train, X_test, y_train, y_test = train_test_split(
    df.message, df.label, test_size=0.20, random_state=42, stratify=df.label
)

classifiers = {
    "multinomial_naive_bayes": MultinomialNB(),
    "logistic_regression": LogisticRegression(max_iter=1000),
    "linear_svm": LinearSVC(),
}
results = []
for name, classifier in classifiers.items():
    model = Pipeline([
        ("tfidf", TfidfVectorizer(lowercase=True, stop_words="english",
                                  ngram_range=(1, 2), sublinear_tf=True)),
        ("classifier", classifier),
    ])
    model.fit(X_train, y_train)
    pred = model.predict(X_test)
    joblib.dump(model, MODEL_DIR / f"{name}.joblib")
    results.append({
        "Model": name,
        "Accuracy": accuracy_score(y_test, pred),
        "Spam Precision": precision_score(y_test, pred, pos_label="spam"),
        "Spam Recall": recall_score(y_test, pred, pos_label="spam"),
        "Spam F1": f1_score(y_test, pred, pos_label="spam"),
    })

result_df = pd.DataFrame(results).sort_values("Spam F1", ascending=False)
result_df.to_csv(REPORT_DIR / "model_comparison.csv", index=False)
print(result_df.to_string(index=False))
print("\\nSaved trained models in:", MODEL_DIR)
