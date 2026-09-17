"""
Query-parameter types that treat an empty string as "not provided".

Browsers submit every field in a form, including untouched ones, as
`name=` - so a form with optional number/date inputs sends
`?pe_ratio_min=&from_date=`. FastAPI's default coercion rejects `""` for
`float | None` and `date | None`, producing a 422 the moment a user submits a
form without filling in every single field.

These `Annotated` aliases normalise `""` (and whitespace) to None before
validation, so an untouched field means "no filter" - which is what the form
looks like it means.

Use them as `from_date: OptionalDate = None`, NOT
`from_date: OptionalDate = Query(default=None)`: assigning a `Query(...)`
default makes FastAPI ignore the `Annotated` metadata entirely, silently
dropping the validator (which is exactly how the 422 this fixes got shipped).
`Query()` is baked into each alias instead, so there is nothing to get wrong
at the call site.
"""

from datetime import date
from typing import Annotated

from fastapi import Query
from pydantic import BeforeValidator


def _blank_to_none(value):
    if isinstance(value, str) and not value.strip():
        return None
    return value


OptionalDate = Annotated[date | None, BeforeValidator(_blank_to_none), Query()]
OptionalFloat = Annotated[float | None, BeforeValidator(_blank_to_none), Query()]
OptionalInt = Annotated[int | None, BeforeValidator(_blank_to_none), Query()]
OptionalStr = Annotated[str | None, BeforeValidator(_blank_to_none), Query()]
