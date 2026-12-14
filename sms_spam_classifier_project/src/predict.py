"""Predict whether an SMS message is spam or legitimate."""
from pathlib import Path
import argparse
import argparse
from pathlib import Path

import joblib

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = ROOT / "models" / "linear_svm.joblib"
model = joblib.load(MODEL_PATH)

def predict_message(message: str) -> str:
    prediction = model.predict([message])[0]
    return "SPAM" if prediction == "spam" else "HAM (legitimate)"

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="SMS Spam Classifier")
    parser.add_argument("message", nargs="*", help="SMS message to classify")
    args = parser.parse_args()
    text = " ".join(args.message) or input("Enter an SMS message: ")
    print("Prediction:", predict_message(text))
