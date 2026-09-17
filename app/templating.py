from pathlib import Path
from urllib.parse import urlencode

from fastapi.templating import Jinja2Templates

BASE_DIR = Path(__file__).resolve().parent.parent

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def format_number(value) -> str:
    """Comma-separated integer, or 'N/A' - mirrors the old app's `format_number` filter."""
    if value is None:
        return "N/A"
    try:
        return f"{value:,.0f}"
    except (ValueError, TypeError):
        return "N/A"


def format_ratio(value, places: int = 2) -> str:
    """Plain decimal (e.g. a P/E ratio), or 'N/A'."""
    if value is None:
        return "N/A"
    try:
        return f"{value:,.{places}f}"
    except (ValueError, TypeError):
        return "N/A"


def format_percent(value, places: int = 2) -> str:
    """`value` is a fraction (0.15 -> '15.00%'), matching how these columns are stored."""
    if value is None:
        return "N/A"
    try:
        return f"{value * 100:.{places}f}%"
    except (ValueError, TypeError):
        return "N/A"


def format_field(value, fmt: str) -> str:
    """Dispatch to the right formatter by the `format` string used in app/display_specs.py."""
    return {"number": format_number, "ratio": format_ratio, "percent": format_percent}.get(fmt, format_ratio)(value)


def query_string_with(request, **overrides) -> str:
    """
    The current query string with some parameters replaced - used to build
    sort/pagination links that preserve every active filter. A value of None
    drops the parameter.
    """
    params = dict(request.query_params)
    for key, value in overrides.items():
        if value is None:
            params.pop(key, None)
        else:
            params[key] = value
    return urlencode(params)


templates.env.filters["format_number"] = format_number
templates.env.filters["format_ratio"] = format_ratio
templates.env.filters["format_percent"] = format_percent
templates.env.filters["format_field"] = format_field
templates.env.globals["APP_VERSION"] = "2.0.0"
