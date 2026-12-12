"""
Missing Data Review of the Instrument List and I/O List generators: the request handler both routers register as POST /missing,
and the parsing of the TBA column selection their /generate endpoints accept. Nothing is stored.
"""
import io
import json

from fastapi import Depends, File, Form, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool

from ..auth.models import User
from ..deps import get_current_user


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _list(text: str, what: str) -> list:
    try:
        value = json.loads(text) if text and text.strip() else []
    except Exception as e:
        raise _bad(f"Invalid {what}: {e}")
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise _bad(f"Invalid {what}: a list of column names is expected.")
    return value


def parse_tba(text: str) -> list:
    return _list(text, "tba_columns")


def _review(data: bytes, columns: list, filters: dict):
    from utils.list_missing import missing_review, read_list_iodb

    df, written, err = read_list_iodb(io.BytesIO(data))
    if err:
        return None, f"Failed to read IODB: {err}"
    return missing_review(df, columns, filters or None, written)


async def missing_review_endpoint(
    iodb_file: UploadFile = File(...),
    selected_columns: str = Form(...),       # the same two fields /generate receives
    filters: str = Form("{}"),
    current_user: User = Depends(get_current_user),
):
    """Blank cells of the list that would be generated from these columns and filters."""
    columns = _list(selected_columns, "selected_columns")
    try:
        flt = json.loads(filters) if filters and filters.strip() else {}
        if not isinstance(flt, dict):
            raise ValueError("not an object")
    except Exception as e:
        raise _bad(f"Invalid filters format: {e}")
    review, err = await run_in_threadpool(_review, await iodb_file.read(), columns, flt)
    if err:
        raise _bad(err)
    return review
