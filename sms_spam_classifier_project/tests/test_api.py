from __future__ import annotations

import io
import unittest
from email.message import EmailMessage

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook

import app as spamshield


def pdf_with_text(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 20 90 Td ({text}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref_offset = len(output)
    output.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode())
    return bytes(output)


def xlsx_with_messages() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Message", "From", "Subject"])
    sheet.append(["Congratulations, claim your free prize now", "alerts@example.test", "Winner"])
    sheet.append(["Are we still meeting tomorrow?", "friend@example.test", "Coffee"])
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def docx_with_text(text: str) -> bytes:
    document = Document()
    document.add_paragraph(text)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def eml_message() -> bytes:
    message = EmailMessage()
    message["From"] = "Security Desk <notify@account-check.example>"
    message["To"] = "user@example.test"
    message["Reply-To"] = "helpdesk@free-mail.example"
    message["Subject"] = "Urgent: verify your account immediately"
    message["Authentication-Results"] = "mx.example; spf=pass; dkim=pass; dmarc=fail"
    message.set_content("Your account will be suspended. Reply with your password and OTP at http://192.0.2.10/login")
    message.add_attachment(b"not executed", maintype="application", subtype="octet-stream", filename="account.docm")
    return message.as_bytes()


class SpamShieldApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(spamshield.app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.close()

    def test_existing_sms_models_and_metrics_routes(self) -> None:
        self.assertEqual(self.client.get("/health").status_code, 200)
        message = "Congratulations, you won a free prize. Call now!"
        for model in spamshield.MODEL_FILES:
            response = self.client.post("/predict", json={"message": message, "model": model})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["prediction"], "spam")
        self.assertEqual(self.client.get("/metrics").json(), self.client.get("/api/metrics").json())
        self.assertEqual(self.client.get("/").status_code, 200)
        for asset in ("/static/style.css", "/static/script.js", "/static/csv-export.js"):
            self.assertEqual(self.client.get(asset).status_code, 200)

    def test_input_validation_and_request_caps(self) -> None:
        self.assertEqual(self.client.post("/predict", json={"message": "  "}).status_code, 400)
        self.assertEqual(self.client.post("/predict", json={"message": "hello", "model": "bad"}).status_code, 400)
        self.assertEqual(self.client.post("/predict", json={"message": "x" * 2_001}).status_code, 422)
        self.assertEqual(self.client.post("/predict", content=b"x" * 9_000, headers={"content-type": "application/json"}).status_code, 413)

    def test_email_analysis_is_transparent_and_does_not_claim_authenticity(self) -> None:
        response = self.client.post("/analyze-email", json={
            "sender": "Security Team <notify@account-check.example>",
            "reply_to": "helpdesk@free-mail.example",
            "subject": "Urgent: verify your account",
            "body": "Reply with your password and OTP at http://192.0.2.10/login",
            "attachment_names": ["account.docm"],
            "authentication_results": ["mx; spf=pass; dkim=pass; dmarc=fail"],
        })
        result = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(result["classification"], "potential_phishing")
        self.assertTrue(result["reasons"])
        self.assertEqual(result["authentication_claims"]["spf"]["trust"], "unverified header claim")
        self.assertIn("not independently verified", result["authenticity_note"])
        self.assertEqual(self.client.post("/analyze-email", json={}).json()["classification"], "insufficient_evidence")

    def test_table_inspection_and_individual_file_results_for_all_formats(self) -> None:
        csv_data = b"Message,From,Subject\nFree prize claim now,offers@example.test,Winner\nDinner at seven?,friend@example.test,Plans\n"
        xlsx_data = xlsx_with_messages()
        inspection = self.client.post("/inspect-files", files=[
            ("files", ("batch.csv", csv_data, "text/csv")),
            ("files", ("batch.xlsx", xlsx_data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
        ], data={"mode": "sms"})
        self.assertEqual(inspection.status_code, 200)
        self.assertEqual(inspection.json()["files"][0]["columns"], ["Message", "From", "Subject"])
        self.assertEqual(inspection.json()["files"][1]["columns"], ["Message", "From", "Subject"])

        filenames = [
            ("sms.txt", b"Congratulations, claim your free prize now\nAre we meeting tomorrow?", "text/plain"),
            ("rows.csv", csv_data, "text/csv"),
            ("rows.xlsx", xlsx_data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            ("message.pdf", pdf_with_text("Congratulations free prize call now"), "application/pdf"),
            ("message.docx", docx_with_text("Are we still meeting tomorrow?"), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            ("message.eml", eml_message(), "message/rfc822"),
            ("corrupt.pdf", b"%PDF-not-a-pdf", "application/pdf"),
            ("empty.txt", b"", "text/plain"),
            ("unknown.exe", b"MZ", "application/octet-stream"),
        ]
        form = {
            "mode": "sms",
            "model": "linear_svm",
            "column_names": ["Message" if filename.endswith((".csv", ".xlsx")) else "" for filename, _, _ in filenames],
        }
        response = self.client.post("/bulk-predict", files=[("files", item) for item in filenames], data=form)
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["files_received"], len(filenames))
        per_file = {item["filename"]: item for item in payload["files"]}
        for filename in ("sms.txt", "rows.csv", "rows.xlsx", "message.pdf", "message.docx", "message.eml"):
            self.assertEqual(per_file[filename]["status"], "ok", per_file[filename])
        for filename in ("corrupt.pdf", "empty.txt", "unknown.exe"):
            self.assertEqual(per_file[filename]["status"], "error", per_file[filename])
        self.assertEqual(per_file["message.eml"]["results"][0]["classification"], "potential_phishing")
        self.assertEqual(payload["messages_analyzed"], 9)
        self.assertNotIn("Your account will be suspended", response.text)

    def test_missing_table_column_oversized_upload_and_file_count(self) -> None:
        missing_column = self.client.post("/bulk-predict", files=[("files", ("rows.csv", b"Text\nhello\n", "text/csv"))], data={"mode": "sms"})
        self.assertEqual(missing_column.status_code, 200)
        self.assertEqual(missing_column.json()["files"][0]["status"], "error")
        too_big = self.client.post("/bulk-predict", files=[("files", ("large.txt", b"x" * (5 * 1024 * 1024 + 1), "text/plain"))], data={"mode": "sms"})
        self.assertEqual(too_big.status_code, 200)
        self.assertEqual(too_big.json()["files"][0]["status"], "error")
        over_count = self.client.post("/inspect-files", files=[("files", (f"{i}.txt", b"hi", "text/plain")) for i in range(11)], data={"mode": "sms"})
        self.assertEqual(over_count.status_code, 400)

    def test_eml_inspection_exposes_metadata_without_body_and_malformed_files_fail_cleanly(self) -> None:
        inspected = self.client.post("/inspect-files", files=[("files", ("message.eml", eml_message(), "message/rfc822"))])
        self.assertEqual(inspected.status_code, 200)
        metadata = inspected.json()["files"][0]["email"]
        self.assertEqual(metadata["sender"], "notify@account-check.example")
        self.assertEqual(metadata["recipients"], ["user@example.test"])
        self.assertEqual(metadata["attachment_names"], ["account.docm"])
        self.assertIn("http://192.0.2.10/login", metadata["urls"])
        self.assertNotIn("body", metadata)

        malformed = [
            ("broken.docx", b"not a zip archive"),
            ("broken.xlsx", b"PK not a workbook"),
            ("broken.eml", b"\x00\x00\x00"),
            ("broken.pdf", b"not a pdf"),
        ]
        response = self.client.post("/bulk-predict", files=[("files", (name, data, "application/octet-stream")) for name, data in malformed])
        self.assertEqual(response.status_code, 200)
        self.assertTrue(all(item["status"] == "error" for item in response.json()["files"]))
        self.assertTrue(all(item["error"] for item in response.json()["files"]))

    def test_multipart_request_body_cap(self) -> None:
        # A body beyond the aggregate request cap is rejected before multipart parsing.
        oversized_file = b"x" * (26 * 1024 * 1024 + 1)
        response = self.client.post(
            "/bulk-predict",
            files=[("files", ("large.txt", oversized_file, "text/plain"))],
            data={"mode": "sms"},
        )
        self.assertEqual(response.status_code, 413)


if __name__ == "__main__":
    unittest.main()
