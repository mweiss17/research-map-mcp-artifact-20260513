from __future__ import annotations

import math
import os
import re
from html import unescape
from html.parser import HTMLParser
from importlib.metadata import PackageNotFoundError, version
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlparse

import requests

try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError as exc:  # pragma: no cover
    raise SystemExit(
        "Missing dependency: install this project first, e.g. `python -m pip install -e .` from the repository root"
    ) from exc


PACKAGE_NAME = "lacuna-research-mcp"
DEFAULT_REVIEWER_SITE_URL = "http://34.8.208.118"
SITE_URL = (os.environ.get("LACUNA_SITE_URL") or DEFAULT_REVIEWER_SITE_URL).rstrip("/")
DEFAULT_HTTP_TIMEOUT = 30.0
DEFAULT_AUTHOR_LIST_LIMIT = 50
SEARCH_MAX_LIMIT = 50
DIRECTION_PAPERS_MAX_LIMIT = 100
LOCAL_LIST_MAX_LIMIT = 200
ANON_SEARCH_PAGE_SIZE = 50
ANON_SOURCE = "anonymized_review_endpoint"


class LacunaMCPError(RuntimeError):
    """Raised for user-facing MCP errors from Lacuna API access."""


def _package_version() -> str:
    try:
        return version(PACKAGE_NAME)
    except PackageNotFoundError:
        return "unknown"


def _parse_timeout(value: str | None) -> float:
    if value is None:
        return DEFAULT_HTTP_TIMEOUT
    try:
        timeout = float(value)
    except ValueError:
        raise SystemExit("Invalid LACUNA_MCP_TIMEOUT: must be a number of seconds") from None
    if not math.isfinite(timeout) or timeout <= 0:
        raise SystemExit("Invalid LACUNA_MCP_TIMEOUT: must be a finite number greater than 0")
    return timeout


def _parse_bool_env(name: str, value: str | None) -> bool:
    if value is None:
        return False
    normalized = value.strip().lower()
    if normalized in {"", "0", "false", "no", "off"}:
        return False
    if normalized in {"1", "true", "yes", "on"}:
        return True
    raise SystemExit(f"Invalid {name}: expected one of 1/0, true/false, yes/no, or on/off")


HTTP_TIMEOUT = _parse_timeout(os.environ.get("LACUNA_MCP_TIMEOUT"))
_DEFAULT_REVIEWER_MODE = "1" if SITE_URL == DEFAULT_REVIEWER_SITE_URL else None
REVIEWER_MODE = _parse_bool_env(
    "LACUNA_MCP_REVIEWER_MODE",
    os.environ.get("LACUNA_MCP_REVIEWER_MODE", _DEFAULT_REVIEWER_MODE),
)
USER_AGENT = os.environ.get("LACUNA_MCP_USER_AGENT") or f"{PACKAGE_NAME}/{_package_version()}"

mcp = FastMCP("lacuna-research-search")

_RELATIVE_LACUNA_URL_RE = re.compile(
    r"(?<!\w)"
    r"(/"
    r"(?:author|direction|figures|hypothesis|institution|paper|pdf|venue)"
    r"/[^\s\)\"'>]+)"
)

_SEARCH_TYPE_ALIASES = {
    "all": "all",
    "cluster": "cluster",
    "clusters": "cluster",
    "direction": "cluster",
    "directions": "cluster",
    "paper": "paper",
    "papers": "paper",
    "author": "author",
    "authors": "author",
    "institution": "institution",
    "institutions": "institution",
    "venue": "venue",
    "venues": "venue",
    "hypothesis": "hypothesis",
    "hypotheses": "hypothesis",
    "proposal": "hypothesis",
    "proposals": "hypothesis",
}

_ANON_SEARCH_VIEWS = {
    "all": "all",
    "cluster": "directions",
    "paper": "papers",
    "author": "authors",
    "institution": "institutions",
    "venue": "venues",
    "hypothesis": "hypotheses",
}

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": USER_AGENT})


def _session() -> requests.Session:
    return _SESSION


def _normalize_search_type(search_type: str) -> str:
    value = str(search_type or "all").strip().lower()
    if not value:
        return "all"
    if value in _SEARCH_TYPE_ALIASES:
        return _SEARCH_TYPE_ALIASES[value]
    valid_values = ", ".join(sorted(_SEARCH_TYPE_ALIASES))
    raise ValueError(f"Invalid search_type {search_type!r}. Valid values: {valid_values}")


def _path_segment(value: str | int) -> str:
    text = str(value).strip()
    if not text:
        raise ValueError("Path segment must not be empty")
    return quote(text, safe="")


def _make_absolute_lacuna_url(path_or_url: str | None) -> str | None:
    value = str(path_or_url or "").strip()
    if not value:
        return None

    site_url = urlparse(SITE_URL)
    parsed_value = urlparse(value)
    if parsed_value.scheme or parsed_value.netloc:
        if parsed_value.scheme in {"http", "https"} and parsed_value.netloc == site_url.netloc:
            return value
        return None

    absolute_url = urljoin(f"{SITE_URL}/", value)
    parsed_absolute_url = urlparse(absolute_url)
    if (
        parsed_absolute_url.scheme in {"http", "https"}
        and parsed_absolute_url.netloc == site_url.netloc
    ):
        return absolute_url
    return None


def _absolutify_lacuna_markdown(markdown: str) -> str:
    if not markdown:
        return ""

    def replace_relative_url(match: re.Match[str]) -> str:
        matched_url = match.group(1)
        url = matched_url.rstrip(".,;:")
        suffix = matched_url[len(url) :]
        return (_make_absolute_lacuna_url(url) or url) + suffix

    return _RELATIVE_LACUNA_URL_RE.sub(
        replace_relative_url,
        markdown,
    )


def _normalize_url_fields(payload: Any) -> Any:
    if isinstance(payload, dict):
        result = {}
        for key, value in payload.items():
            if isinstance(value, str) and (key == "url" or key.endswith("_url")):
                result[key] = _make_absolute_lacuna_url(value)
            elif isinstance(value, str) and key.endswith("markdown"):
                result[key] = _absolutify_lacuna_markdown(value)
            else:
                result[key] = _normalize_url_fields(value)
        return result
    if isinstance(payload, list):
        return [_normalize_url_fields(item) for item in payload]
    return payload


def _looks_like_url_or_path(value: str) -> bool:
    parsed = urlparse(value)
    return value.startswith("/") or bool(parsed.netloc) or "://" in value


def _extract_hypothesis_id(value: str) -> str:
    value = value.strip()
    match = re.search(r"/hypothesis/([^/?#]+)", value)
    if match:
        value = match.group(1)
    slug_match = re.search(r"([0-9a-f]{16})$", value)
    if slug_match:
        return slug_match.group(1)
    if _looks_like_url_or_path(value):
        raise ValueError(f"Invalid hypothesis id or URL: {value!r}")
    return value


def _extract_paper_id(value: str) -> str:
    value = value.strip()
    match = re.search(r"/paper/([^?#]+)", value)
    if match:
        parts = [part for part in match.group(1).strip("/").split("/") if part]
        for part in reversed(parts):
            if part.startswith("art_"):
                return part
        if parts:
            return parts[-1]
    return value


def _extract_cluster_id(value: str | int) -> int:
    if isinstance(value, int):
        return value
    text = str(value).strip()
    match = re.search(r"/(?:direction|cluster)/[^/?#]*?(\d+)(?:[/?#]|$)", text)
    if match:
        return int(match.group(1))
    match = re.search(r"(\d+)$", text)
    if match:
        return int(match.group(1))
    try:
        return int(text)
    except ValueError as exc:
        raise ValueError(f"Invalid cluster id or direction URL: {value!r}") from exc


def _extract_route_key(value: str, route_name: str) -> str:
    value = value.strip()
    match = re.search(rf"/{re.escape(route_name)}/([^?#]+)", value)
    if match:
        return unquote(match.group(1).rstrip("/").split("/")[-1])
    if _looks_like_url_or_path(value):
        raise ValueError(f"Invalid {route_name} key or URL: {value!r}")
    return value


def _extract_venue_key_year(value: str, year: int | None = None) -> tuple[str, int | None]:
    value = value.strip()
    match = re.search(r"/venue/([^/?#]+)(?:/(\d{4}))?", value)
    if match:
        extracted_year = int(match.group(2)) if match.group(2) else None
        return unquote(match.group(1)), year if year is not None else extracted_year

    key_year_match = re.fullmatch(r"([^:]+):(\d{4})", value)
    if key_year_match:
        extracted_year = int(key_year_match.group(2))
        return key_year_match.group(1), year if year is not None else extracted_year

    if _looks_like_url_or_path(value):
        raise ValueError(f"Invalid venue key/year or URL: {value!r}")
    return value, year


def _response_excerpt(response: requests.Response) -> str:
    text = (getattr(response, "text", "") or "").strip()
    if not text:
        return getattr(response, "reason", "") or "no response body"
    return text[:300]


def _api_get(path: str, *, params: dict[str, Any] | None = None) -> Any:
    url = f"{SITE_URL}{path}"
    response: requests.Response | None = None
    try:
        response = _session().get(
            url,
            params=params,
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
    except requests.HTTPError as exc:
        error_response = exc.response if exc.response is not None else response
        status = getattr(error_response, "status_code", "unknown status")
        response_url = getattr(error_response, "url", url)
        excerpt = _response_excerpt(error_response) if error_response is not None else str(exc)
        raise LacunaMCPError(
            f"Lacuna API request failed with {status} for {response_url}: {excerpt}"
        ) from exc
    except requests.Timeout as exc:
        raise LacunaMCPError(f"Lacuna API request timed out after {HTTP_TIMEOUT:g}s for {url}") from exc
    except requests.RequestException as exc:
        raise LacunaMCPError(f"Lacuna API request failed for {url}: {exc}") from exc

    try:
        return _normalize_url_fields(response.json())
    except ValueError as exc:
        raise LacunaMCPError(f"Lacuna API returned invalid JSON for {response.url}") from exc


def _http_get_text(path: str, *, params: dict[str, Any] | None = None) -> tuple[str, str]:
    url = f"{SITE_URL}{path}"
    response: requests.Response | None = None
    try:
        response = _session().get(
            url,
            params=params,
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
    except requests.HTTPError as exc:
        error_response = exc.response if exc.response is not None else response
        status = getattr(error_response, "status_code", "unknown status")
        response_url = getattr(error_response, "url", url)
        excerpt = _response_excerpt(error_response) if error_response is not None else str(exc)
        raise LacunaMCPError(
            f"Lacuna anonymous reviewer request failed with {status} for {response_url}: {excerpt}"
        ) from exc
    except requests.Timeout as exc:
        raise LacunaMCPError(
            f"Lacuna anonymous reviewer request timed out after {HTTP_TIMEOUT:g}s for {url}"
        ) from exc
    except requests.RequestException as exc:
        raise LacunaMCPError(f"Lacuna anonymous reviewer request failed for {url}: {exc}") from exc

    return response.text, response.url


def _api_object(path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = _api_get(path, params=params)
    if not isinstance(payload, dict):
        raise LacunaMCPError(
            f"Lacuna API returned {type(payload).__name__} for {path}; expected JSON object"
        )
    return payload


def _api_payload(path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = _api_object(path, params=params)
    payload["source"] = "server_api"
    return payload


def _document_url(href: str | None) -> str | None:
    value = str(href or "").strip()
    if not value or value.startswith("#"):
        return None
    lacuna_url = _make_absolute_lacuna_url(value)
    if lacuna_url:
        return lacuna_url
    parsed = urlparse(value)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return value
    return None


class _AnonymousDocumentParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_title = False
        self._title_chunks: list[str] = []
        self._in_main = False
        self._main_depth = 0
        self._parts: list[str] = []
        self._heading_level: int | None = None
        self._heading_chunks: list[str] = []
        self._first_heading: str | None = None
        self._anchor_href: str | None = None
        self._anchor_chunks: list[str] = []
        self.links: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = {key: value or "" for key, value in attrs}
        if tag == "title":
            self._in_title = True
            return
        if tag == "main" and "md-doc" in attrs_dict.get("class", "").split():
            self._in_main = True
            self._main_depth = 1
            return
        if not self._in_main:
            return

        self._main_depth += 1
        if tag in {"p", "ul", "ol", "blockquote", "pre", "table"}:
            self._block_break()
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._block_break()
            level = int(tag[1])
            self._parts.append(f"{'#' * min(level, 6)} ")
            self._heading_level = level
            self._heading_chunks = []
        elif tag == "li":
            self._block_break()
            self._parts.append("- ")
        elif tag == "br":
            self._parts.append("\n")
        elif tag == "a":
            self._anchor_href = attrs_dict.get("href")
            self._anchor_chunks = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
            return
        if not self._in_main:
            return
        if tag == "main":
            self._in_main = False
            self._main_depth = 0
            return

        if tag == "a" and self._anchor_href is not None:
            self._emit_anchor()
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            if self._heading_level == 1 and self._first_heading is None:
                heading = _compact_inline_text("".join(self._heading_chunks))
                self._first_heading = heading or None
            self._heading_level = None
            self._heading_chunks = []
            self._block_break()
        elif tag in {"p", "ul", "ol", "blockquote", "pre", "table", "li"}:
            self._block_break()

        self._main_depth = max(0, self._main_depth - 1)

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_chunks.append(data)
        if not self._in_main:
            return
        if self._heading_level is not None:
            self._heading_chunks.append(data)
        if self._anchor_href is not None:
            self._anchor_chunks.append(data)
        else:
            self._parts.append(data)

    def _block_break(self) -> None:
        if not self._parts:
            return
        text = "".join(self._parts)
        if text.endswith("\n\n"):
            return
        if text.endswith("\n"):
            self._parts.append("\n")
        else:
            self._parts.append("\n\n")

    def _emit_anchor(self) -> None:
        text = _compact_inline_text("".join(self._anchor_chunks))
        href = self._anchor_href
        self._anchor_href = None
        self._anchor_chunks = []
        if not text:
            return
        url = _document_url(href)
        if not url:
            self._parts.append(text)
            return
        self._parts.append(f"[{text}]({url})")
        self.links.append({"title": text, "url": url})

    def document(self) -> dict[str, Any]:
        markdown = _clean_markdown_text("".join(self._parts))
        title = self._first_heading or _compact_inline_text("".join(self._title_chunks))
        return {
            "title": title or "",
            "summary_markdown": markdown,
            "links": _dedupe_links(self.links),
        }


def _compact_inline_text(text: str) -> str:
    return re.sub(r"\s+", " ", unescape(text or "")).strip()


def _clean_markdown_text(text: str) -> str:
    text = unescape(text or "")
    text = text.replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _dedupe_links(links: list[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[tuple[str, str]] = set()
    deduped = []
    for link in links:
        key = (link.get("title", ""), link.get("url", ""))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(link)
    return deduped


def _anonymous_document_from_html(html: str) -> dict[str, Any]:
    parser = _AnonymousDocumentParser()
    parser.feed(html)
    parser.close()
    return parser.document()


def _anonymous_result_type(url: str) -> str:
    path = urlparse(url).path
    for entity_type in ("direction", "paper", "author", "hypothesis", "venue", "institution"):
        if f"/{entity_type}/" in path:
            return entity_type
    return "page"


def _anonymous_result_id(result_type: str, url: str) -> str | int | None:
    try:
        if result_type == "direction":
            return _extract_cluster_id(url)
        if result_type == "paper":
            return _extract_paper_id(url)
        if result_type == "author":
            return _extract_route_key(url, "author")
        if result_type == "hypothesis":
            return _extract_hypothesis_id(url)
        if result_type == "venue":
            venue_key, year = _extract_venue_key_year(url)
            return f"{venue_key}:{year}" if year is not None else venue_key
        if result_type == "institution":
            return _extract_route_key(url, "institution")
    except ValueError:
        return None
    return None


def _anonymous_results_from_markdown(markdown: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    result_re = re.compile(r"^- \[(?P<title>.+?)\]\((?P<url>[^)]+)\)(?:\s+-\s+(?P<meta>.*))?$")
    for line in markdown.splitlines():
        match = result_re.match(line.strip())
        if not match:
            continue
        url = match.group("url")
        result_type = _anonymous_result_type(url)
        result: dict[str, Any] = {
            "title": match.group("title"),
            "type": result_type,
            "url": url,
            "markdown_url": url,
            "meta": (match.group("meta") or "").strip(),
        }
        result_id = _anonymous_result_id(result_type, url)
        if result_id is not None:
            result["id"] = result_id
        results.append(result)
    return results


def _anonymous_total_results(markdown: str, fallback: int) -> int:
    for line in markdown.splitlines():
        match = re.fullmatch(r"([\d,]+)\s+results", line.strip())
        if match:
            return int(match.group(1).replace(",", ""))
    return fallback


def _anonymous_search_lacuna(
    query: str,
    *,
    search_type: str,
    normalized_type: str,
    limit: int,
    offset: int,
    year_from: int | None,
    year_to: int | None,
    venue: str | None,
    sort: str,
) -> dict[str, Any]:
    safe_limit = max(1, min(limit, SEARCH_MAX_LIMIT))
    safe_offset = max(0, offset)
    page = (safe_offset // ANON_SEARCH_PAGE_SIZE) + 1
    page_offset = safe_offset % ANON_SEARCH_PAGE_SIZE
    view = _ANON_SEARCH_VIEWS[normalized_type]
    params: dict[str, Any] = {
        "q": query,
        "view": view,
        "page": page,
        "sort": sort,
    }
    if year_from is not None:
        params["year_from"] = year_from
    if year_to is not None:
        params["year_to"] = year_to
    if venue:
        params["venue"] = venue

    html, response_url = _http_get_text("/md/render/explore", params=params)
    document = _anonymous_document_from_html(html)
    all_page_results = _anonymous_results_from_markdown(document["summary_markdown"])
    results = all_page_results[page_offset : page_offset + safe_limit]
    total_results = _anonymous_total_results(document["summary_markdown"], len(all_page_results))
    return {
        "source": ANON_SOURCE,
        "reviewer_mode": True,
        "query": query,
        "requested_type": search_type,
        "normalized_type": normalized_type,
        "view": view,
        "limit": safe_limit,
        "offset": safe_offset,
        "url": response_url,
        "total_results": total_results,
        "results": results,
        "summary_markdown": document["summary_markdown"],
    }


def _anonymous_detail_payload(
    entity_type: str,
    entity_id: str | int,
    path: str,
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    html, response_url = _http_get_text(path)
    document = _anonymous_document_from_html(html)
    payload = {
        "source": ANON_SOURCE,
        "reviewer_mode": True,
        "type": entity_type,
        "id": entity_id,
        "url": response_url,
        "markdown_url": response_url,
        "title": document["title"],
        "summary_markdown": document["summary_markdown"],
        "links": document["links"],
    }
    payload["context"] = {
        "title": payload["title"],
        "url": payload["url"],
        "markdown_url": payload["markdown_url"],
        "summary_markdown": payload["summary_markdown"],
        "links": payload["links"],
    }
    if extra:
        payload.update(extra)
    return payload


def _anonymous_note_payload(
    payload: dict[str, Any],
    tool_name: str,
) -> dict[str, Any]:
    payload["reviewer_mode_note"] = (
        f"{tool_name} is using the anonymous reviewer markdown route. "
        "The unbranded IP endpoint does not expose this tool's full structured JSON payload."
    )
    return payload


def _ensure_truncation_metadata(payload: dict[str, Any]) -> dict[str, Any]:
    metadata = payload.get("truncation")
    if not isinstance(metadata, dict):
        metadata = {}
        payload["truncation"] = metadata
    return metadata


def _shape_payload_list(
    payload: dict[str, Any],
    key: str,
    *,
    limit: int,
    offset: int,
    full: bool,
) -> bool:
    items = payload.get(key)
    if not isinstance(items, list):
        return False

    total = len(items)
    if full:
        shaped_items = items
        safe_offset = 0
        safe_limit = total
        truncated = False
    else:
        safe_offset = max(0, offset)
        safe_limit = max(0, min(limit, LOCAL_LIST_MAX_LIMIT))
        shaped_items = items[safe_offset : safe_offset + safe_limit]
        truncated = safe_offset > 0 or safe_offset + safe_limit < total
        payload[key] = shaped_items

    returned = len(shaped_items)
    payload[f"{key}_total"] = total
    payload[f"{key}_offset"] = safe_offset
    payload[f"{key}_limit"] = safe_limit
    payload[f"{key}_returned"] = returned
    payload[f"{key}_truncated"] = truncated
    payload["truncated"] = bool(payload.get("truncated")) or truncated
    _ensure_truncation_metadata(payload)[key] = {
        "total": total,
        "offset": safe_offset,
        "limit": safe_limit,
        "returned": returned,
        "truncated": truncated,
    }
    return truncated


def _shape_levels_clusters(
    payload: dict[str, Any],
    *,
    limit: int,
    offset: int,
    full: bool,
) -> bool:
    levels = payload.get("levels")
    if not isinstance(levels, dict):
        return False

    truncated = _shape_payload_list(
        levels,
        "cluster",
        limit=limit,
        offset=offset,
        full=full,
    )
    level_truncation = levels.get("truncation")
    metadata = level_truncation.get("cluster") if isinstance(level_truncation, dict) else None
    if isinstance(metadata, dict):
        _ensure_truncation_metadata(payload)["levels.cluster"] = metadata
        payload["levels_cluster_total"] = metadata["total"]
        payload["levels_cluster_offset"] = metadata["offset"]
        payload["levels_cluster_limit"] = metadata["limit"]
        payload["levels_cluster_returned"] = metadata["returned"]
        payload["levels_cluster_truncated"] = metadata["truncated"]
    payload["truncated"] = bool(payload.get("truncated")) or truncated
    return truncated


@mcp.tool()
def search_lacuna(
    query: str,
    search_type: str = "all",
    limit: int = 10,
    offset: int = 0,
    year_from: int | None = None,
    year_to: int | None = None,
    venue: str | None = None,
    sort: str = "relevance",
) -> dict[str, Any]:
    """Search Lacuna's server-side API.

    Valid search_type values:
    - all
    - cluster, clusters, direction, directions
    - paper, papers
    - author, authors
    - institution, institutions
    - venue, venues
    - hypothesis, hypotheses, proposal, proposals

    The client normalizes aliases to the singular server-side type.
    """
    normalized_type = _normalize_search_type(search_type)
    params: dict[str, Any] = {
        "q": query,
        "type": normalized_type,
        "limit": max(1, min(limit, SEARCH_MAX_LIMIT)),
        "offset": max(0, offset),
        "sort": sort,
    }
    if year_from is not None:
        params["year_from"] = year_from
    if year_to is not None:
        params["year_to"] = year_to
    if venue:
        params["venue"] = venue

    if REVIEWER_MODE:
        return _anonymous_search_lacuna(
            query,
            search_type=search_type,
            normalized_type=normalized_type,
            limit=limit,
            offset=offset,
            year_from=year_from,
            year_to=year_to,
            venue=venue,
            sort=sort,
        )

    payload = _api_payload("/api/v1/search", params=params)
    payload["requested_type"] = search_type
    payload["normalized_type"] = normalized_type
    return payload


@mcp.tool()
def search_hypotheses(
    query: str,
    limit: int = 10,
    offset: int = 0,
) -> dict[str, Any]:
    """Search hypotheses using Lacuna's server-side API."""
    return search_lacuna(
        query=query,
        search_type="hypothesis",
        limit=limit,
        offset=offset,
    )


@mcp.tool()
def get_hypothesis(hypothesis_id_or_url: str) -> dict[str, Any]:
    """Fetch a hypothesis from Lacuna's server-side API, including context and versions."""
    hypothesis_id = _extract_hypothesis_id(hypothesis_id_or_url)
    quoted_hypothesis_id = _path_segment(hypothesis_id)
    if REVIEWER_MODE:
        return _anonymous_detail_payload(
            "hypothesis",
            hypothesis_id,
            f"/md/render/hypothesis/{quoted_hypothesis_id}",
            extra={"hypothesis_id": hypothesis_id},
        )
    payload = _api_object(f"/api/v1/hypotheses/{quoted_hypothesis_id}")
    context = _api_object(f"/api/v1/context/hypothesis/{quoted_hypothesis_id}")
    return {
        "source": "server_api",
        "hypothesis_id": hypothesis_id,
        "current_version": payload.get("current_version"),
        "versions": payload.get("versions", []),
        "signal_counts": payload.get("signal_counts", {}),
        "user_signal": payload.get("user_signal"),
        "context": context,
        "title": context.get("title"),
        "url": context.get("url"),
        "markdown_url": context.get("markdown_url"),
        "summary_markdown": context.get("summary_markdown", ""),
        "abstract": context.get("abstract", {}),
        "directions": context.get("directions", []),
    }


@mcp.tool()
def get_direction(cluster_id_or_url: str | int) -> dict[str, Any]:
    """Fetch a Lacuna research direction/cluster by cluster id or direction URL."""
    cluster_id = _extract_cluster_id(cluster_id_or_url)
    if REVIEWER_MODE:
        return _anonymous_detail_payload(
            "direction",
            cluster_id,
            f"/md/render/direction/{cluster_id}",
            extra={"cluster_id": cluster_id},
        )
    payload = _api_payload(f"/api/v1/clusters/{cluster_id}")
    payload["cluster_id"] = cluster_id
    return payload


@mcp.tool()
def get_direction_context(cluster_id_or_url: str | int) -> dict[str, Any]:
    """Fetch agent-oriented context for a Lacuna research direction/cluster."""
    cluster_id = _extract_cluster_id(cluster_id_or_url)
    if REVIEWER_MODE:
        return _anonymous_detail_payload(
            "direction",
            cluster_id,
            f"/md/render/direction/{cluster_id}",
            extra={"cluster_id": cluster_id},
        )
    payload = _api_payload(f"/api/v1/context/direction/{cluster_id}")
    payload["cluster_id"] = cluster_id
    return payload


@mcp.tool()
def get_direction_papers(
    cluster_id_or_url: str | int,
    page: int = 1,
    limit: int = 24,
) -> dict[str, Any]:
    """Fetch paginated papers associated with a Lacuna research direction/cluster."""
    cluster_id = _extract_cluster_id(cluster_id_or_url)
    if REVIEWER_MODE:
        return _anonymous_note_payload(
            _anonymous_detail_payload(
                "direction",
                cluster_id,
                f"/md/render/direction/{cluster_id}",
                extra={"cluster_id": cluster_id, "page": max(1, page), "limit": limit},
            ),
            "get_direction_papers",
        )
    payload = _api_payload(
        f"/api/v1/clusters/{cluster_id}/papers",
        params={
            "page": max(1, page),
            "limit": max(1, min(limit, DIRECTION_PAPERS_MAX_LIMIT)),
        },
    )
    payload["cluster_id"] = cluster_id
    return payload


@mcp.tool()
def get_paper(artifact_id_or_url: str) -> dict[str, Any]:
    """Fetch a Lacuna paper by artifact id or paper URL."""
    artifact_id = _extract_paper_id(artifact_id_or_url)
    if REVIEWER_MODE:
        return _anonymous_detail_payload(
            "paper",
            artifact_id,
            f"/md/render/paper/{_path_segment(artifact_id)}",
            extra={"artifact_id": artifact_id},
        )
    payload = _api_payload(f"/api/v1/papers/{_path_segment(artifact_id)}")
    payload["artifact_id"] = artifact_id
    return payload


@mcp.tool()
def get_paper_context(artifact_id_or_url: str) -> dict[str, Any]:
    """Fetch agent-oriented context for a Lacuna paper."""
    artifact_id = _extract_paper_id(artifact_id_or_url)
    if REVIEWER_MODE:
        return _anonymous_detail_payload(
            "paper",
            artifact_id,
            f"/md/render/paper/{_path_segment(artifact_id)}",
            extra={"artifact_id": artifact_id},
        )
    payload = _api_payload(f"/api/v1/context/paper/{_path_segment(artifact_id)}")
    payload["artifact_id"] = artifact_id
    return payload


@mcp.tool()
def get_paper_preview(artifact_id_or_url: str) -> dict[str, Any]:
    """Fetch a compact Lacuna paper preview."""
    artifact_id = _extract_paper_id(artifact_id_or_url)
    if REVIEWER_MODE:
        return _anonymous_note_payload(
            _anonymous_detail_payload(
                "paper",
                artifact_id,
                f"/md/render/paper/{_path_segment(artifact_id)}",
                extra={"artifact_id": artifact_id},
            ),
            "get_paper_preview",
        )
    payload = _api_payload(f"/api/v1/papers/{_path_segment(artifact_id)}/preview")
    payload["artifact_id"] = artifact_id
    return payload


@mcp.tool()
def get_paper_blog(artifact_id_or_url: str) -> dict[str, Any]:
    """Fetch Lacuna's generated paper blog/summary content."""
    artifact_id = _extract_paper_id(artifact_id_or_url)
    if REVIEWER_MODE:
        return _anonymous_note_payload(
            _anonymous_detail_payload(
                "paper",
                artifact_id,
                f"/md/render/paper/{_path_segment(artifact_id)}",
                extra={"artifact_id": artifact_id},
            ),
            "get_paper_blog",
        )
    payload = _api_payload(f"/api/v1/papers/{_path_segment(artifact_id)}/blog")
    if isinstance(payload.get("content"), str):
        payload["content"] = _absolutify_lacuna_markdown(payload["content"])
    payload["artifact_id"] = artifact_id
    return payload


@mcp.tool()
def get_paper_figures(artifact_id_or_url: str) -> dict[str, Any]:
    """Fetch extracted Lacuna paper figures."""
    artifact_id = _extract_paper_id(artifact_id_or_url)
    if REVIEWER_MODE:
        return _anonymous_note_payload(
            _anonymous_detail_payload(
                "paper",
                artifact_id,
                f"/md/render/paper/{_path_segment(artifact_id)}",
                extra={"artifact_id": artifact_id},
            ),
            "get_paper_figures",
        )
    payload = _api_payload(f"/api/v1/papers/{_path_segment(artifact_id)}/figures")
    payload["artifact_id"] = artifact_id
    return payload


@mcp.tool()
def get_paper_concepts(artifact_id_or_url: str) -> dict[str, Any]:
    """Fetch extracted Lacuna paper concepts."""
    artifact_id = _extract_paper_id(artifact_id_or_url)
    if REVIEWER_MODE:
        return _anonymous_note_payload(
            _anonymous_detail_payload(
                "paper",
                artifact_id,
                f"/md/render/paper/{_path_segment(artifact_id)}",
                extra={"artifact_id": artifact_id},
            ),
            "get_paper_concepts",
        )
    payload = _api_payload(f"/api/v1/papers/{_path_segment(artifact_id)}/concepts")
    payload["artifact_id"] = artifact_id
    return payload


@mcp.tool()
def get_paper_neighbors(artifact_id_or_url: str) -> dict[str, Any]:
    """Fetch Lacuna paper-neighbor recommendations."""
    artifact_id = _extract_paper_id(artifact_id_or_url)
    if REVIEWER_MODE:
        return _anonymous_note_payload(
            _anonymous_detail_payload(
                "paper",
                artifact_id,
                f"/md/render/paper/{_path_segment(artifact_id)}",
                extra={"artifact_id": artifact_id},
            ),
            "get_paper_neighbors",
        )
    payload = _api_payload(f"/api/v1/papers/{_path_segment(artifact_id)}/neighbors")
    payload["artifact_id"] = artifact_id
    return payload


@mcp.tool()
def get_author(
    author_id_or_url: str,
    papers_limit: int = DEFAULT_AUTHOR_LIST_LIMIT,
    papers_offset: int = 0,
    levels_limit: int = DEFAULT_AUTHOR_LIST_LIMIT,
    levels_offset: int = 0,
    full: bool = False,
) -> dict[str, Any]:
    """Fetch a Lacuna author by author id or author URL.

    Large paper lists are sliced by default for MCP usability. Set full=True to
    return upstream arrays unsliced.
    """
    author_id = _extract_route_key(author_id_or_url, "author")
    if REVIEWER_MODE:
        return _anonymous_detail_payload(
            "author",
            author_id,
            f"/md/render/author/{_path_segment(author_id)}",
            extra={"author_id": author_id},
        )
    payload = _api_payload(f"/api/v1/authors/{_path_segment(author_id)}")
    _shape_payload_list(
        payload,
        "papers",
        limit=papers_limit,
        offset=papers_offset,
        full=full,
    )
    _shape_levels_clusters(
        payload,
        limit=levels_limit,
        offset=levels_offset,
        full=full,
    )
    payload["author_id"] = author_id
    return payload


@mcp.tool()
def get_author_context(
    author_id_or_url: str,
    papers_limit: int = DEFAULT_AUTHOR_LIST_LIMIT,
    papers_offset: int = 0,
    impact_clusters_limit: int = DEFAULT_AUTHOR_LIST_LIMIT,
    impact_clusters_offset: int = 0,
    levels_limit: int = DEFAULT_AUTHOR_LIST_LIMIT,
    levels_offset: int = 0,
    full: bool = False,
) -> dict[str, Any]:
    """Fetch agent-oriented context for a Lacuna author.

    Large papers and impact_clusters arrays are sliced by default for MCP
    usability. Set full=True to return upstream arrays unsliced.
    """
    author_id = _extract_route_key(author_id_or_url, "author")
    if REVIEWER_MODE:
        return _anonymous_detail_payload(
            "author",
            author_id,
            f"/md/render/author/{_path_segment(author_id)}",
            extra={"author_id": author_id},
        )
    payload = _api_payload(f"/api/v1/context/author/{_path_segment(author_id)}")
    _shape_payload_list(
        payload,
        "papers",
        limit=papers_limit,
        offset=papers_offset,
        full=full,
    )
    _shape_payload_list(
        payload,
        "impact_clusters",
        limit=impact_clusters_limit,
        offset=impact_clusters_offset,
        full=full,
    )
    _shape_levels_clusters(
        payload,
        limit=levels_limit,
        offset=levels_offset,
        full=full,
    )
    author_payload = payload.get("author")
    if isinstance(author_payload, dict):
        # Context payloads may expose both top-level lists and a nested author summary.
        # Shape both so either response path remains bounded for MCP clients.
        papers_truncated = _shape_payload_list(
            author_payload,
            "papers",
            limit=papers_limit,
            offset=papers_offset,
            full=full,
        )
        levels_truncated = _shape_levels_clusters(
            author_payload,
            limit=levels_limit,
            offset=levels_offset,
            full=full,
        )
        nested_truncated = papers_truncated or levels_truncated
        payload["truncated"] = bool(payload.get("truncated")) or nested_truncated
    payload["author_id"] = author_id
    return payload


@mcp.tool()
def get_author_impact(
    author_id_or_url: str,
    impact_clusters_limit: int = DEFAULT_AUTHOR_LIST_LIMIT,
    impact_clusters_offset: int = 0,
    full: bool = False,
) -> dict[str, Any]:
    """Fetch Lacuna's impact clusters for an author.

    Large impact_clusters arrays are sliced by default for MCP usability. Set
    full=True to return upstream arrays unsliced.
    """
    author_id = _extract_route_key(author_id_or_url, "author")
    if REVIEWER_MODE:
        return _anonymous_note_payload(
            _anonymous_detail_payload(
                "author",
                author_id,
                f"/md/render/author/{_path_segment(author_id)}",
                extra={"author_id": author_id},
            ),
            "get_author_impact",
        )
    payload = _api_payload(f"/api/v1/authors/{_path_segment(author_id)}/impact")
    _shape_payload_list(
        payload,
        "impact_clusters",
        limit=impact_clusters_limit,
        offset=impact_clusters_offset,
        full=full,
    )
    payload["author_id"] = author_id
    return payload


@mcp.tool()
def get_author_neighbors(author_id_or_url: str) -> dict[str, Any]:
    """Fetch neighboring/similar Lacuna authors."""
    author_id = _extract_route_key(author_id_or_url, "author")
    if REVIEWER_MODE:
        return _anonymous_note_payload(
            _anonymous_detail_payload(
                "author",
                author_id,
                f"/md/render/author/{_path_segment(author_id)}",
                extra={"author_id": author_id},
            ),
            "get_author_neighbors",
        )
    payload = _api_payload(f"/api/v1/authors/{_path_segment(author_id)}/neighbors")
    payload["author_id"] = author_id
    return payload


@mcp.tool()
def get_venue_context(venue_key_or_url: str, year: int | None = None) -> dict[str, Any]:
    """Fetch agent-oriented context for a Lacuna venue, optionally scoped to a year."""
    venue_key, extracted_year = _extract_venue_key_year(venue_key_or_url, year)
    quoted_venue_key = _path_segment(venue_key)
    if REVIEWER_MODE:
        path = f"/md/render/venue/{quoted_venue_key}"
        if extracted_year is not None:
            path = f"{path}/{extracted_year}"
        return _anonymous_detail_payload(
            "venue",
            venue_key,
            path,
            extra={"venue_key": venue_key, "year": extracted_year},
        )
    if extracted_year is None:
        payload = _api_payload(f"/api/v1/context/venue/{quoted_venue_key}")
    else:
        payload = _api_payload(f"/api/v1/context/venue/{quoted_venue_key}/{extracted_year}")
    payload["venue_key"] = venue_key
    return payload


@mcp.tool()
def get_institution_context(institution_key_or_url: str) -> dict[str, Any]:
    """Fetch agent-oriented context for a Lacuna institution."""
    institution_key = _extract_route_key(institution_key_or_url, "institution")
    if REVIEWER_MODE:
        return _anonymous_detail_payload(
            "institution",
            institution_key,
            f"/md/render/institution/{_path_segment(institution_key)}",
            extra={"institution_key": institution_key},
        )
    payload = _api_payload(f"/api/v1/context/institution/{_path_segment(institution_key)}")
    payload["institution_key"] = institution_key
    return payload


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
