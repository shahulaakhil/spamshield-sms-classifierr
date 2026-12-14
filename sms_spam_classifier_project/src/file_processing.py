"""Bounded, in-memory extractors for supported SpamShield upload types."""
from __future__ import annotations

import csv
import io
import re
import zipfile
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import Any

SUPPORTED_EXTENSIONS = {".txt", ".csv", ".xlsx", ".pdf", ".docx", ".eml"}
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_BATCH_BYTES = 25 * 1024 * 1024
MAX_FILES = 10
MAX_RECORDS_PER_FILE = 500
MAX_EMAIL_CHARS = 50_000
MAX_PDF_PAGES = 100
MAX_ARCHIVE_ENTRIES = 1_000
MAX_ARCHIVE_EXPANDED_BYTES = 25 * 1024 * 1024
MAX_ARCHIVE_RATIO = 100
MAX_COLUMNS = 256

URL_PATTERN = re.compile(r"(?i)(?:https?://|www\.)[^\s<>\"']{1,2048}")


class ExtractionError(ValueError):
    """An upload was malformed or could not be safely extracted."""


class VisibleHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.urls: list[str] = []
        self.hidden_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "noscript"}:
            self.hidden_depth += 1
        if tag.lower() in {"a", "area"}:
            href = dict(attrs).get("href")
            if href:
                self.urls.append(href[:2048])

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript"} and self.hidden_depth:
            self.hidden_depth -= 1
        if tag.lower() in {"p", "div", "br", "li", "tr", "td", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden_depth:
            self.parts.append(data)


def safe_filename(filename: str | None) -> str:
    """Return a display-only basename; uploaded paths are never used on disk."""
    raw = (filename or "unnamed").replace("\\", "/").rsplit("/", 1)[-1]
    raw = "".join(ch for ch in raw if ch.isprintable() and ch not in "\r\n\x00")
    return raw[:180] or "unnamed"


def extension_for(filename: str) -> str:
    return "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _validate_zip(data: bytes, expected_parts: set[str]) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                raise ExtractionError("Archive contains too many entries.")
            expanded = 0
            names: set[str] = set()
            for info in infos:
                name = info.filename.replace("\\", "/")
                parts = PurePosixPath(name).parts
                if name.startswith("/") or ".." in parts or (parts and ":" in parts[0]):
                    raise ExtractionError("Archive contains an unsafe path.")
                if info.flag_bits & 0x1:
                    raise ExtractionError("Encrypted archives are not supported.")
                expanded += info.file_size
                if info.file_size > MAX_ARCHIVE_EXPANDED_BYTES:
                    raise ExtractionError("An archive entry exceeds the extraction limit.")
                if info.file_size and info.compress_size == 0:
                    raise ExtractionError("Archive compression metadata is invalid.")
                if info.compress_size and info.file_size / info.compress_size > MAX_ARCHIVE_RATIO:
                    raise ExtractionError("Archive compression ratio exceeds the safety limit.")
                if expanded > MAX_ARCHIVE_EXPANDED_BYTES:
                    raise ExtractionError("Archive expands beyond the 25 MB safety limit.")
                names.add(name)
            if not expected_parts.issubset(names):
                raise ExtractionError("The file is not a valid supported Office document.")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ExtractionError("The Office document archive is malformed.") from exc


def _urls(text: str) -> list[str]:
    return list(dict.fromkeys(match.rstrip(".,;:!?)]}") for match in URL_PATTERN.findall(text)))[:50]


def _text_records(data: bytes, mode: str) -> list[dict[str, Any]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ExtractionError("Text file must be UTF-8 encoded.") from exc
    if "\x00" in text:
        raise ExtractionError("Text file contains binary data.")
    if mode == "email":
        cleaned = text.strip()
        if not cleaned:
            raise ExtractionError("No readable text was found.")
        return [{"content": cleaned[:MAX_EMAIL_CHARS], "metadata": {"body": cleaned[:MAX_EMAIL_CHARS]}}]
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise ExtractionError("No readable messages were found.")
    if len(lines) > MAX_RECORDS_PER_FILE:
        raise ExtractionError(f"Text files are limited to {MAX_RECORDS_PER_FILE} messages.")
    return [{"content": line, "metadata": {}} for line in lines]


def _table_records(
    data: bytes,
    extension: str,
    column_name: str | None,
    mode: str,
    *,
    inspect_only: bool = False,
) -> tuple[list[str], list[dict[str, Any]]]:
    if extension == ".csv":
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ExtractionError("CSV must be UTF-8 encoded.") from exc
        if "\x00" in text:
            raise ExtractionError("CSV contains binary data.")
        sample = text[:8192]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|") if sample else csv.excel
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(io.StringIO(text, newline=""), dialect=dialect)
        columns = [str(c).strip() for c in (reader.fieldnames or [])]
        source_rows = []
        for row in reader:
            if len(source_rows) >= MAX_RECORDS_PER_FILE:
                raise ExtractionError(f"Table files are limited to {MAX_RECORDS_PER_FILE} messages.")
            source_rows.append(row)
    else:
        _validate_zip(data, {"[Content_Types].xml", "xl/workbook.xml"})
        workbook = None
        try:
            from openpyxl import load_workbook
            workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
            sheet = workbook.active
            rows = sheet.iter_rows(values_only=True)
            header = next(rows, None)
            columns = [str(value).strip() if value is not None else "" for value in (header or ())]
            source_rows = []
            for values in rows:
                if len(source_rows) >= MAX_RECORDS_PER_FILE:
                    raise ExtractionError(f"Spreadsheet files are limited to {MAX_RECORDS_PER_FILE} messages.")
                source_rows.append({columns[i]: values[i] if i < len(values) else None for i in range(len(columns))})
        except ExtractionError:
            raise
        except Exception as exc:
            raise ExtractionError("Could not read the XLSX workbook.") from exc
        finally:
            if workbook is not None:
                workbook.close()

    columns = [column for column in columns if column]
    if not columns:
        raise ExtractionError("No header row or content columns were found.")
    if len(columns) > MAX_COLUMNS:
        raise ExtractionError(f"Table files are limited to {MAX_COLUMNS} columns.")
    if len(source_rows) > MAX_RECORDS_PER_FILE:
        raise ExtractionError(f"Table files are limited to {MAX_RECORDS_PER_FILE} messages.")
    if inspect_only:
        return columns, []
    if not column_name or column_name not in columns:
        raise ExtractionError("Choose a valid content column for this file.")

    lookup = {column.strip().casefold(): column for column in columns}
    def field(row: dict[str, Any], *names: str) -> str:
        for name in names:
            actual = lookup.get(name.casefold())
            if actual and row.get(actual) is not None:
                return str(row.get(actual)).strip()
        return ""

    records: list[dict[str, Any]] = []
    for row_index, row in enumerate(source_rows, start=2):
        content_value = row.get(column_name)
        content = str(content_value).strip() if content_value is not None else ""
        if not content:
            continue
        metadata: dict[str, Any] = {}
        if mode == "email":
            metadata = {
                "sender": field(row, "from", "sender", "email", "email address"),
                "reply_to": field(row, "reply-to", "reply_to", "reply to"),
                "subject": field(row, "subject"),
                "attachment_names": [part.strip() for part in field(row, "attachments", "attachment names").split(",") if part.strip()][:20],
                "body": content,
                "row": row_index,
            }
        records.append({"content": content, "metadata": metadata, "row": row_index})
    if not records:
        raise ExtractionError("No non-empty messages were found in the selected column.")
    return columns, records


def _pdf_record(data: bytes) -> dict[str, Any]:
    if not data.startswith(b"%PDF-"):
        raise ExtractionError("The file does not have a valid PDF signature.")
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data), strict=True)
        if reader.is_encrypted:
            raise ExtractionError("Encrypted PDFs are not supported.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ExtractionError(f"PDFs are limited to {MAX_PDF_PAGES} pages.")
        text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError("Could not extract readable text from this PDF.") from exc
    if not text:
        raise ExtractionError("No readable text was extracted from this PDF (scanned images are not OCR processed).")
    text = text[:MAX_EMAIL_CHARS]
    return {"content": text, "metadata": {"body": text}}


def _docx_record(data: bytes) -> dict[str, Any]:
    _validate_zip(data, {"[Content_Types].xml", "word/document.xml"})
    try:
        from docx import Document
        document = Document(io.BytesIO(data))
        parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
        for table in document.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        text = "\n".join(parts).strip()
    except Exception as exc:
        raise ExtractionError("Could not extract readable text from this DOCX file.") from exc
    if not text:
        raise ExtractionError("No readable text was found in this DOCX file.")
    text = text[:MAX_EMAIL_CHARS]
    return {"content": text, "metadata": {"body": text}}


def _email_record(data: bytes) -> dict[str, Any]:
    if not data.strip():
        raise ExtractionError("EML file is empty.")
    try:
        message = BytesParser(policy=policy.default).parsebytes(data)
        if not list(message.keys()):
            raise ExtractionError("EML file has no readable email headers.")
        plain_parts: list[str] = []
        html_parts: list[str] = []
        attachment_names: list[str] = []
        for part in message.walk():
            if part.is_multipart():
                continue
            filename = part.get_filename()
            disposition = part.get_content_disposition()
            if filename or disposition == "attachment":
                if filename and len(attachment_names) < 20:
                    attachment_names.append(safe_filename(filename))
                continue
            content_type = part.get_content_type().lower()
            if content_type not in {"text/plain", "text/html"}:
                continue
            try:
                payload = part.get_content()
                if not isinstance(payload, str):
                    continue
            except (LookupError, UnicodeError, KeyError):
                raw = part.get_payload(decode=True) or b""
                payload = raw.decode(part.get_content_charset() or "utf-8", errors="replace")
            if content_type == "text/html":
                html_parts.append(payload)
            else:
                plain_parts.append(payload)

        body = "\n".join(plain_parts).strip()
        html_urls: list[str] = []
        if html_parts:
            parser = VisibleHTML()
            parser.feed("\n".join(html_parts)[:MAX_EMAIL_CHARS])
            html_urls = parser.urls
            if not body:
                body = "".join(parser.parts).strip()
        all_text = (str(message.get("Subject", "")) + "\n" + body)[:MAX_EMAIL_CHARS]
        discovered_urls = list(dict.fromkeys(_urls(all_text) + html_urls))[:50]
        auth_results = [str(value)[:2048] for value in message.get_all("Authentication-Results", [])[:10]]
        received_spf = [str(value)[:2048] for value in message.get_all("Received-SPF", [])[:10]]
        sender_values = getaddresses(message.get_all("From", []))
        sender = next((address for _, address in sender_values if address), str(message.get("From", "")))
        recipients = [address for _, address in getaddresses(message.get_all("To", [])) if address][:20]
        metadata = {
            "sender": sender[:500],
            "recipients": recipients,
            "reply_to": str(message.get("Reply-To", ""))[:500],
            "subject": str(message.get("Subject", ""))[:1_000],
            "body": body[:MAX_EMAIL_CHARS],
            "urls": discovered_urls,
            "attachment_names": attachment_names,
            "authentication_results": auth_results,
            "received_spf": received_spf,
            "headers_unverified": True,
        }
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError("Could not parse this EML file.") from exc
    if not any((metadata["sender"], metadata["subject"], metadata["body"], metadata["urls"], metadata["attachment_names"])):
        raise ExtractionError("No readable sender, subject, body, URL, or attachment metadata was found.")
    return {"content": body, "metadata": metadata}


def inspect_upload(filename: str, data: bytes, mode: str = "sms") -> dict[str, Any]:
    name = safe_filename(filename)
    extension = extension_for(name)
    if extension not in SUPPORTED_EXTENSIONS:
        raise ExtractionError("Unsupported file type. Supported: TXT, CSV, XLSX, PDF, DOCX, EML.")
    if not data:
        raise ExtractionError("File is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise ExtractionError("File exceeds the 5 MB per-file limit.")

    if extension in {".csv", ".xlsx"}:
        columns, _ = _table_records(data, extension, None, mode, inspect_only=True)
        return {"filename": name, "file_type": extension[1:], "columns": columns}
    if extension == ".eml":
        record = _email_record(data)
        return {"filename": name, "file_type": "eml", "columns": [], "email": _public_email_metadata(record["metadata"])}
    return {"filename": name, "file_type": extension[1:], "columns": []}


def _public_email_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    return {key: metadata.get(key) for key in ("sender", "recipients", "reply_to", "subject", "urls", "attachment_names", "authentication_results", "received_spf")}


def extract_upload(filename: str, data: bytes, *, mode: str, column_name: str | None = None) -> tuple[list[dict[str, Any]], str]:
    name = safe_filename(filename)
    extension = extension_for(name)
    if extension not in SUPPORTED_EXTENSIONS:
        raise ExtractionError("Unsupported file type. Supported: TXT, CSV, XLSX, PDF, DOCX, EML.")
    if not data:
        raise ExtractionError("File is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise ExtractionError("File exceeds the 5 MB per-file limit.")
    if extension in {".csv", ".xlsx"}:
        _, records = _table_records(data, extension, column_name, mode)
        return records, extension[1:]
    if extension == ".txt":
        return _text_records(data, mode), "txt"
    if extension == ".pdf":
        return [_pdf_record(data)], "pdf"
    if extension == ".docx":
        return [_docx_record(data)], "docx"
    if extension == ".eml":
        return [_email_record(data)], "eml"
    raise ExtractionError("Unsupported file type.")
