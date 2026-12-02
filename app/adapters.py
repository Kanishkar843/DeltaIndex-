"""Documented Greenhouse GET adapter and bounded local JSON/JSONL input."""

import html, json, re, time
from html.parser import HTMLParser
from pathlib import Path
import httpx, ssl, truststore
from .core import Posting


class AdapterError(RuntimeError):
    pass


MAX_BOARD_BYTES = 10_000_000


def read_board(response):
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise AdapterError("Unexpected board response encoding")

    body = bytearray()
    for chunk in response.iter_bytes():
        if len(body) + len(chunk) > MAX_BOARD_BYTES:
            raise AdapterError("Board response exceeds 10 MB")
        body.extend(chunk)
    return json.loads(body)


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def plain(value):
    parser = PlainText()
    parser.feed(html.unescape(value))
    return " ".join(" ".join(parser.parts).split())


def bounded_description(value):
    suffix = " [Description shortened; see original job URL.]"
    return value if len(value) <= 10000 else value[: 10000 - len(suffix)] + suffix


def greenhouse(board, transport=None, sleep=time.sleep):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", board):
        raise ValueError("Invalid public board token")
    with httpx.Client(
        verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
        timeout=15,
        transport=transport,
        follow_redirects=False,
        headers={"Accept-Encoding": "identity"},
    ) as client:
        for attempt in range(3):
            try:
                with client.stream(
                    "GET",
                    f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs",
                    params={"content": "true"},
                ) as response:
                    if attempt < 2 and (
                        response.status_code == 429 or response.status_code >= 500
                    ):
                        retry_after = response.headers.get("Retry-After", "1")
                    else:
                        response.raise_for_status()
                        rows = read_board(response)["jobs"]
                        break
                sleep(
                    min(4, int(retry_after))
                    if re.fullmatch(r"[0-9]{1,4}", retry_after)
                    else 1
                )
            except httpx.HTTPStatusError as error:
                raise AdapterError(
                    f"Board returned HTTP {error.response.status_code}"
                ) from None
            except httpx.RequestError as error:
                if attempt == 2:
                    raise AdapterError(type(error).__name__) from None
                sleep(0.25 * 2**attempt)
            except (KeyError, TypeError, ValueError):
                raise AdapterError("Invalid board response") from None
        try:
            if not isinstance(rows, list):
                raise AdapterError("Invalid board job list")
            if len(rows) > 2000:
                raise AdapterError(
                    "Board exceeds batch limit; use a narrower approved source"
                )
            return [
                Posting(
                    external_id=str(j["id"]),
                    title=j["title"],
                    employer=board,
                    description=bounded_description(
                        plain(j.get("content", "")) or j["title"]
                    ),
                    location=j.get("location", {}).get("name") or "Unspecified",
                    remote="remote" in j.get("location", {}).get("name", "").lower(),
                    skills=[],
                    synthetic=False,
                    url=j.get("absolute_url"),
                ).model_dump()
                for j in rows
            ]
        except (AttributeError, KeyError, TypeError, ValueError):
            raise AdapterError("Invalid board job data") from None


def local_file(path):
    p = Path(path)
    if p.stat().st_size > 10_000_000:
        raise ValueError("Input exceeds 10 MB")
    raw = p.read_text(encoding="utf-8-sig")
    rows = (
        [json.loads(line) for line in raw.splitlines() if line.strip()]
        if p.suffix == ".jsonl"
        else json.loads(raw)
    )
    if not isinstance(rows, list) or len(rows) > 2000:
        raise ValueError("Expected at most 2000 postings")
    return [Posting.model_validate(r).model_dump() for r in rows]
