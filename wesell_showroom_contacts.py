"""Public showroom contact formatting. Private notification emails are never included."""
import re
from urllib.parse import quote, urlsplit


def public_email(value):
    """Validate an optional public email, without silently truncating it."""
    value = (value or "").strip().lower()
    if not value:
        return ""
    if len(value) > 254 or not re.fullmatch(r"[^@\s\x00-\x1f\x7f]+@[^@\s\x00-\x1f\x7f]+\.[^@\s\x00-\x1f\x7f]+", value):
        raise ValueError("Enter valid sales and service email addresses.")
    return value


def _email(value):
    try:
        address = public_email(value)
    except ValueError:
        return None
    return {"text": address, "href": "mailto:" + quote(address, safe="@.+-")} if address else None


def _phone(value):
    number = (value or "").strip()
    if not re.fullmatch(r"[0-9+(). \-]{7,30}", number):
        return None
    digits = re.sub(r"[^0-9]", "", number)
    if not 7 <= len(digits) <= 15 or number.count("+") > 1 or ("+" in number and not number.startswith("+")):
        return None
    return {"text": number, "href": "tel:" + ("+" if number.startswith("+") else "") + digits}


def safe_website(value):
    value = (value or "").strip()
    if not value or len(value) > 500 or any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c == "\\" for c in value):
        return ""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme in {"http", "https"} and parsed.hostname
                and parsed.username is None and parsed.password is None
                and (parsed.port is None or parsed.port > 0)):
            return value
    except ValueError:
        pass
    return ""


def normalize_website(value):
    """Accept an optional domain or full public HTTP(S) URL; default to HTTPS."""
    value = (value or "").strip()
    if not value:
        return ""
    if not re.match(r"^https?://", value, flags=re.IGNORECASE):
        value = "https://" + value
    normalized = safe_website(value)
    try:
        # Only DNS-style domain names (including IDNs) are accepted here.
        # In particular, malformed schemes, empty labels and internal hostnames fail.
        hostname = urlsplit(normalized).hostname or ""
        ascii_host = hostname.rstrip(".").encode("idna").decode("ascii")
        labels = ascii_host.split(".")
        valid_host = (len(ascii_host) <= 253 and len(labels) >= 2
                      and all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                              for label in labels))
    except (ValueError, UnicodeError):
        valid_host = False
    if not normalized or not valid_host:
        raise ValueError("Enter a valid dealership website, such as www.your-dealership.com.")
    return normalized



def public_showroom_contacts(dealer, showroom=None):
    """Return only explicit public business contacts for the selected dealership."""
    departments = []
    for kind in ("sales", "service"):
        email = _email(dealer.get(kind + "_email"))
        phone = _phone(dealer.get(kind + "_phone"))
        if email or phone:
            departments.append({"label": kind.title(), "email": email, "phone": phone})
    general = _email(dealer.get("email"))
    if general and any(department["email"] == general for department in departments):
        general = None
    website = safe_website((showroom or {}).get("website"))
    return {"departments": departments, "general": general, "website": website}
