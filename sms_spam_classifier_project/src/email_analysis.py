"""Transparent heuristic checks for email risk; this is not a trained classifier."""
from __future__ import annotations

import re
from email.utils import parseaddr
from urllib.parse import urlsplit

MAX_TEXT_CHARS = 50_000
MAX_URLS = 50
MAX_ATTACHMENTS = 20

URGENT_TERMS = re.compile(
    r"\b(?:urgent|immediately|act now|final warning|account suspended|within 24 hours|"
    r"verify now|limited time|unauthorized activity|failure to respond|legal action)\b",
    re.I,
)
CREDENTIAL_TERMS = re.compile(
    r"\b(?:password|passcode|one[- ]time (?:password|code|passcode)|otp|security code|"
    r"bank(?:ing)? details|credit card|debit card|account number|social security number|"
    r"wire transfer|seed phrase|recovery phrase)\b",
    re.I,
)
BRANDS = {
    "paypal": ("paypal.com",),
    "microsoft": ("microsoft.com", "office.com", "live.com", "outlook.com"),
    "apple": ("apple.com", "icloud.com"),
    "google": ("google.com", "googlemail.com"),
    "amazon": ("amazon.com", "amazon.co.uk"),
    "netflix": ("netflix.com",),
}
RISKY_EXTENSIONS = {
    ".bat", ".cmd", ".com", ".cpl", ".hta", ".jar", ".js", ".jse", ".lnk",
    ".msi", ".ps1", ".scr", ".vbe", ".vbs", ".wsf", ".docm", ".dotm",
    ".xlsm", ".xltm", ".pptm", ".ppsm", ".zip", ".rar", ".7z", ".iso",
}
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "is.gd", "ow.ly", "cutt.ly"}
URL_PATTERN = re.compile(r"(?i)(?:https?://|www\.)[^\s<>\"']{1,2048}")


def _address(value: str | None) -> tuple[str, str]:
    _, parsed = parseaddr(value or "")
    parsed = parsed.strip().lower()
    if "@" not in parsed:
        return parsed, ""
    return parsed, parsed.rsplit("@", 1)[1].rstrip(".")


def _header_claims(authentication_results: list[str], received_spf: list[str]) -> dict[str, dict[str, str]]:
    claims: dict[str, dict[str, str]] = {}
    for header in authentication_results:
        for mechanism, outcome in re.findall(
            r"\b(spf|dkim|dmarc)\s*=\s*(pass|fail|softfail|neutral|none|temperror|permerror)\b",
            header,
            re.I,
        ):
            claims.setdefault(mechanism.lower(), {"reported": outcome.lower(), "trust": "unverified header claim"})
    for header in received_spf:
        match = re.match(r"\s*(pass|fail|softfail|neutral|none|temperror|permerror)\b", header, re.I)
        if match and "spf" not in claims:
            claims["spf"] = {"reported": match.group(1).lower(), "trust": "unverified header claim"}
    return claims


def _url_reasons(urls: list[str]) -> list[str]:
    reasons: list[str] = []
    categories: list[str] = []
    for raw in urls[:MAX_URLS]:
        candidate = raw.strip().strip("<>()[]{}.,;\"'")
        if candidate.lower().startswith("www."):
            candidate = "http://" + candidate
        try:
            parsed = urlsplit(candidate)
        except ValueError:
            categories.append("a link has malformed URL syntax")
            continue
        host = (parsed.hostname or "").lower().rstrip(".")
        if not host:
            continue
        try:
            is_ip = bool(re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host))
        except ValueError:
            is_ip = False
        if is_ip and "an IP address instead of a domain" not in categories:
            categories.append("a link uses an IP address instead of a domain")
        if "xn--" in host and "an internationalized punycode domain" not in categories:
            categories.append("a link uses an internationalized punycode domain")
        if host in SHORTENERS and "a link uses a URL shortener" not in categories:
            categories.append("a link uses a URL shortener that obscures its destination")
        if parsed.username or parsed.password:
            categories.append("a link contains user-info before its host")
        if parsed.scheme.lower() == "http":
            categories.append("a link uses unencrypted HTTP")
    reasons.extend(dict.fromkeys(categories))
    return reasons


def analyze_email(
    *,
    sender: str = "",
    reply_to: str = "",
    subject: str = "",
    body: str = "",
    urls: list[str] | None = None,
    attachment_names: list[str] | None = None,
    authentication_results: list[str] | None = None,
    received_spf: list[str] | None = None,
) -> dict[str, object]:
    """Assess indicators only. No network lookups, URL visits, or attachment execution."""
    body = (body or "")[:MAX_TEXT_CHARS]
    subject = (subject or "")[:1_000]
    discovered = [match.rstrip(".,;:!?)]}") for match in URL_PATTERN.findall(subject + "\n" + body)]
    urls = list(dict.fromkeys((urls or [])[:MAX_URLS] + discovered))[:MAX_URLS]
    attachment_names = (attachment_names or [])[:MAX_ATTACHMENTS]
    auth_results = (authentication_results or [])[:10]
    received_spf = (received_spf or [])[:10]
    sender_address, sender_domain = _address(sender)
    reply_address, reply_domain = _address(reply_to)
    reasons: list[str] = []
    strong_indicators = 0
    material = " ".join((subject, body))

    if not any((sender.strip(), reply_to.strip(), subject.strip(), body.strip(), urls, attachment_names)):
        return {
            "classification": "insufficient_evidence",
            "reasons": ["No sender, subject, message body, URL, or attachment information was available."],
            "sender_domain": "",
            "reply_to_mismatch": False,
            "urls": [],
            "authentication_claims": _header_claims(auth_results, received_spf),
            "authenticity_note": "Header values and message content cannot verify who sent an email.",
        }

    if not sender_address:
        reasons.append("No usable sender address was provided.")
    if sender_address and not sender_domain:
        reasons.append("The sender address could not be parsed as an email address.")

    reply_mismatch = bool(reply_domain and sender_domain and reply_domain != sender_domain)
    if reply_mismatch:
        reasons.append(f"Reply-To domain ({reply_domain}) differs from sender domain ({sender_domain}).")
        strong_indicators += 1

    if CREDENTIAL_TERMS.search(material):
        reasons.append("The message asks for a password, one-time code, financial detail, or similarly sensitive information.")
        strong_indicators += 2
    if URGENT_TERMS.search(material):
        reasons.append("The message uses urgent, threatening, or time-pressure language.")

    url_risks = _url_reasons(urls)
    reasons.extend(url_risks)
    if urls and (CREDENTIAL_TERMS.search(material) or reply_mismatch):
        strong_indicators += 1

    brand_mismatch = False
    lower_material = material.lower()
    for brand, expected_domains in BRANDS.items():
        if brand in lower_material and sender_domain and not any(
            sender_domain == domain or sender_domain.endswith("." + domain) for domain in expected_domains
        ):
            brand_mismatch = True
            reasons.append(f"The message mentions {brand.title()} but the sender domain is not an associated {brand.title()} domain.")
            strong_indicators += 1
            break

    risky_attachments = [
        name for name in attachment_names if path_extension(name) in RISKY_EXTENSIONS
    ]
    if risky_attachments:
        extensions = ", ".join(sorted({path_extension(name) for name in risky_attachments}))
        reasons.append(f"Attachment names include potentially executable, macro-enabled, or archive types ({extensions}); files were not opened or executed.")
        strong_indicators += 2

    auth_claims = _header_claims(auth_results, received_spf)
    failed_claims = [name.upper() for name, claim in auth_claims.items() if claim["reported"] in {"fail", "softfail", "permerror"}]
    if failed_claims:
        reasons.append("Unverified uploaded authentication headers report failure for " + ", ".join(sorted(failed_claims)) + ".")

    if strong_indicators >= 2:
        classification = "potential_phishing"
    elif reasons:
        classification = "suspicious"
    elif not any((sender_address, subject.strip(), body.strip(), urls, attachment_names)):
        classification = "insufficient_evidence"
        reasons.append("There was not enough email content to assess risk indicators.")
    else:
        classification = "likely_legitimate"
        reasons.append("No configured risk indicators were found in the supplied fields; this does not establish sender authenticity.")

    return {
        "classification": classification,
        "reasons": reasons,
        "sender_domain": sender_domain,
        "reply_to_mismatch": reply_mismatch,
        "urls": urls,
        "authentication_claims": auth_claims,
        "authenticity_note": "Rule-based indicators only. Sender identity, DNS authentication, URL reputation, and attachment safety were not independently verified.",
    }


def path_extension(filename: str) -> str:
    """Return a lowercase suffix without trusting or using an uploaded path."""
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    return "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
