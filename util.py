"""Errors, clock, input validation and pagination."""
from datetime import datetime, timezone

from flask import request


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def bad(message):
    return ApiError(400, "invalid_input", message)


def now():
    return datetime.now(timezone.utc)


def stamp(value=None):
    """Fixed-width UTC string, so string order equals time order."""
    return (value or now()).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_time(value, field):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
        return stamp(parsed)
    except (ValueError, AttributeError, OverflowError):
        raise bad(f"{field} must be ISO 8601 with a timezone, e.g. 2027-01-05T10:00:00+05:30")


def text(max_length, required_text=True):
    def check(value, field):
        if not isinstance(value, str):
            raise bad(f"{field} must be a string")
        value = value.strip()
        if required_text and not value:
            raise bad(f"{field} cannot be empty")
        if len(value) > max_length:
            raise bad(f"{field} is longer than {max_length} characters")
        return value
    return check


def positive_int_or_null(value, field):
    if value is None:
        return None
    if type(value) is not int or not 0 < value <= 100_000:
        raise bad(f"{field} must be an integer from 1 to 100000, or null")
    return value


def body(rules, required=()):
    """Validate the JSON body. Unknown fields are rejected so typos are not silently ignored."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise bad("Send a JSON object with Content-Type: application/json")
    unknown = sorted(set(data) - set(rules))
    if unknown:
        raise bad(f"Unknown fields: {', '.join(unknown)}")
    missing = [f for f in required if f not in data]
    if missing:
        raise bad(f"Missing fields: {', '.join(missing)}")
    return {k: rules[k](v, k) for k, v in data.items()}


def page_args():
    try:
        page = int(request.args.get("page", 1))
        size = int(request.args.get("page_size", 20))
    except ValueError:
        raise bad("page and page_size must be integers")
    if not (1 <= page <= 100_000 and 1 <= size <= 100):
        raise bad("page must be >= 1 and page_size from 1 to 100")
    return page, size


def paginate(conn, sql, params):
    page, size = page_args()
    total = conn.execute(f"SELECT COUNT(*) FROM ({sql})", params).fetchone()[0]
    rows = conn.execute(f"{sql} LIMIT ? OFFSET ?", [*params, size, (page - 1) * size])
    return {"items": [dict(r) for r in rows], "page": page, "page_size": size, "total": total}
