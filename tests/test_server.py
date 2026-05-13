from __future__ import annotations

import os
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest
import requests

from lacuna_research_mcp import server


class FakeResponse:
    def __init__(
        self,
        payload: Any = None,
        *,
        status_code: int = 200,
        text: str = "",
        url: str = "https://lacuna.example/api",
        json_error: Exception | None = None,
    ) -> None:
        self.payload = payload
        self.status_code = status_code
        self.text = text
        self.url = url
        self.reason = "reason"
        self.json_error = json_error

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError("http error", response=self)

    def json(self) -> Any:
        if self.json_error is not None:
            raise self.json_error
        return self.payload


class FakeSession:
    def __init__(self, response: FakeResponse | None = None, exc: Exception | None = None) -> None:
        self.response = response or FakeResponse({})
        self.exc = exc
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def get(self, *args: Any, **kwargs: Any) -> FakeResponse:
        self.calls.append((args, kwargs))
        if self.exc is not None:
            raise self.exc
        return self.response


def test_user_agent_uses_package_identity() -> None:
    if os.environ.get("LACUNA_MCP_USER_AGENT"):
        pytest.skip("user agent overridden by environment")

    assert server.USER_AGENT == f"{server.PACKAGE_NAME}/{version(server.PACKAGE_NAME)}"


def test_timeout_env_parsing_is_explicit() -> None:
    assert server._parse_timeout(None) == server.DEFAULT_HTTP_TIMEOUT
    assert server._parse_timeout("3.5") == 3.5

    with pytest.raises(SystemExit, match="must be a number"):
        server._parse_timeout("not-a-number")
    with pytest.raises(SystemExit, match="finite number greater than 0"):
        server._parse_timeout("0")
    with pytest.raises(SystemExit, match="finite number greater than 0"):
        server._parse_timeout("inf")
    with pytest.raises(SystemExit, match="finite number greater than 0"):
        server._parse_timeout("nan")


def test_bool_env_parsing_is_explicit() -> None:
    assert server._parse_bool_env("FLAG", None) is False
    assert server._parse_bool_env("FLAG", "") is False
    assert server._parse_bool_env("FLAG", "0") is False
    assert server._parse_bool_env("FLAG", "false") is False
    assert server._parse_bool_env("FLAG", "1") is True
    assert server._parse_bool_env("FLAG", "true") is True
    assert server._parse_bool_env("FLAG", "yes") is True

    with pytest.raises(SystemExit, match="Invalid FLAG"):
        server._parse_bool_env("FLAG", "maybe")


def test_bad_timeout_fails_import_with_clear_message() -> None:
    env = os.environ.copy()
    env["LACUNA_MCP_TIMEOUT"] = "not-a-number"

    completed = subprocess.run(
        [sys.executable, "-c", "import lacuna_research_mcp.server"],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 1
    assert "Invalid LACUNA_MCP_TIMEOUT: must be a number of seconds" in completed.stderr


def test_search_type_aliases_and_invalid_values() -> None:
    assert server._normalize_search_type("papers") == "paper"
    assert server._normalize_search_type("directions") == "cluster"
    assert server._normalize_search_type("") == "all"

    with pytest.raises(ValueError, match="Invalid search_type 'foo'"):
        server._normalize_search_type("foo")


def test_id_extractors_handle_urls_and_bad_cluster_ids() -> None:
    assert (
        server._extract_paper_id(f"{server.SITE_URL}/paper/a/b/art_abc")
        == "art_abc"
    )
    assert (
        server._extract_paper_id(f"{server.SITE_URL}/paper/slug/art_abc/extra")
        == "art_abc"
    )
    assert server._extract_cluster_id(f"{server.SITE_URL}/direction/name-25284") == 25284

    with pytest.raises(ValueError, match="Invalid cluster id or direction URL"):
        server._extract_cluster_id("not-a-cluster-id")


def test_detail_ids_are_quoted_in_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[str] = []

    def fake_api_payload(path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        captured.append(path)
        return {}

    monkeypatch.setattr(server, "REVIEWER_MODE", False)
    monkeypatch.setattr(server, "_api_payload", fake_api_payload)

    server.get_paper("art_ok/extra?debug=1")
    server.get_author("author_ok/extra?debug=1")
    server.get_venue_context("venue_ok/2025?debug=1")
    server.get_institution_context("inst_ok/extra?debug=1")

    assert captured == [
        "/api/v1/papers/art_ok%2Fextra%3Fdebug%3D1",
        "/api/v1/authors/author_ok%2Fextra%3Fdebug%3D1",
        "/api/v1/context/venue/venue_ok%2F2025%3Fdebug%3D1",
        "/api/v1/context/institution/inst_ok%2Fextra%3Fdebug%3D1",
    ]


def test_url_derived_ids_are_unquoted_before_api_path_quoting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[str] = []

    def fake_api_payload(path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        captured.append(path)
        return {}

    monkeypatch.setattr(server, "REVIEWER_MODE", False)
    monkeypatch.setattr(server, "_api_payload", fake_api_payload)

    server.get_author(f"{server.SITE_URL}/author/profile/Smith%20Alice")
    server.get_venue_context(f"{server.SITE_URL}/venue/ACM%2FSIGIR/2024")
    server.get_institution_context(f"{server.SITE_URL}/institution/ACME%2FResearch")

    assert captured == [
        "/api/v1/authors/Smith%20Alice",
        "/api/v1/context/venue/ACM%2FSIGIR/2024",
        "/api/v1/context/institution/ACME%2FResearch",
    ]


def test_url_like_ids_must_match_expected_routes() -> None:
    assert server._extract_route_key("orcid:0000-0001", "author") == "orcid:0000-0001"
    assert server._extract_venue_key_year("venue_key:2024") == ("venue_key", 2024)

    with pytest.raises(ValueError, match="Invalid hypothesis id or URL"):
        server._extract_hypothesis_id(f"{server.SITE_URL}/hypotheses/abc")
    with pytest.raises(ValueError, match="Invalid author key or URL"):
        server._extract_route_key(f"{server.SITE_URL}/authors/abc", "author")
    with pytest.raises(ValueError, match="Invalid institution key or URL"):
        server._extract_route_key("/institutions/abc", "institution")
    with pytest.raises(ValueError, match="Invalid venue key/year or URL"):
        server._extract_venue_key_year(f"{server.SITE_URL}/venues/abc")


def test_hypothesis_id_is_quoted_in_both_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[str] = []

    def fake_api_object(path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        captured.append(path)
        return {}

    monkeypatch.setattr(server, "REVIEWER_MODE", False)
    monkeypatch.setattr(server, "_api_object", fake_api_object)

    server.get_hypothesis("abc/def?debug=1")

    assert captured == [
        "/api/v1/hypotheses/abc%2Fdef%3Fdebug%3D1",
        "/api/v1/context/hypothesis/abc%2Fdef%3Fdebug%3D1",
    ]


def test_api_errors_are_wrapped(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_session = FakeSession(FakeResponse({}, status_code=404, text="missing", url="https://x.test/nope"))
    monkeypatch.setattr(server, "_session", lambda: fake_session)

    with pytest.raises(server.LacunaMCPError, match="404.*missing"):
        server._api_get("/nope")


def test_api_timeout_and_json_errors_are_wrapped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_session", lambda: FakeSession(exc=requests.Timeout("slow")))
    with pytest.raises(server.LacunaMCPError, match="timed out"):
        server._api_get("/slow")

    fake_session = FakeSession(FakeResponse(json_error=ValueError("bad json")))
    monkeypatch.setattr(server, "_session", lambda: fake_session)
    with pytest.raises(server.LacunaMCPError, match="invalid JSON"):
        server._api_get("/bad-json")


def test_api_payload_requires_object(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_session", lambda: FakeSession(FakeResponse([])))

    assert server._api_get("/list") == []
    with pytest.raises(server.LacunaMCPError, match="expected JSON object"):
        server._api_payload("/list")


def test_url_and_markdown_normalization() -> None:
    payload = {
        "url": "/paper/slug/art_1",
        "pdf_url": "/pdf/art_1",
        "summary_markdown": "See /paper/slug/art_1 and /author/name/aut_1.",
        "items": [{"url": "/venue/v1"}],
    }

    normalized = server._normalize_url_fields(payload)

    assert normalized["url"] == f"{server.SITE_URL}/paper/slug/art_1"
    assert normalized["pdf_url"] == f"{server.SITE_URL}/pdf/art_1"
    assert f"{server.SITE_URL}/paper/slug/art_1" in normalized["summary_markdown"]
    assert f"{server.SITE_URL}/author/name/aut_1" in normalized["summary_markdown"]
    assert normalized["items"][0]["url"] == f"{server.SITE_URL}/venue/v1"


def test_url_normalization_rejects_external_and_unsafe_schemes() -> None:
    assert server._make_absolute_lacuna_url("/paper/slug/art_1") == (
        f"{server.SITE_URL}/paper/slug/art_1"
    )
    assert server._make_absolute_lacuna_url(f"{server.SITE_URL}/paper/slug/art_1") == (
        f"{server.SITE_URL}/paper/slug/art_1"
    )
    assert server._make_absolute_lacuna_url("//evil.example/x") is None
    assert server._make_absolute_lacuna_url("https://evil.example/x") is None
    assert server._make_absolute_lacuna_url("javascript:alert(1)") is None
    assert server._make_absolute_lacuna_url("data:text/html,x") is None

    normalized = server._normalize_url_fields(
        {
            "url": "//evil.example/x",
            "pdf_url": "javascript:alert(1)",
            "items": [{"url": "https://evil.example/x"}],
        }
    )

    assert normalized == {
        "url": None,
        "pdf_url": None,
        "items": [{"url": None}],
    }


def test_markdown_normalization_preserves_sentence_punctuation() -> None:
    markdown = (
        "See /paper/slug/art_1. Compare /author/name/aut_1, "
        "then /venue/v1: done; and /paper/slug/art_2?tab=abstract."
    )

    assert server._absolutify_lacuna_markdown(markdown) == (
        f"See {server.SITE_URL}/paper/slug/art_1. "
        f"Compare {server.SITE_URL}/author/name/aut_1, "
        f"then {server.SITE_URL}/venue/v1: done; "
        f"and {server.SITE_URL}/paper/slug/art_2?tab=abstract."
    )


def test_anonymous_document_parser_extracts_markdown_and_links() -> None:
    html = """
    <html>
      <head><title>Research Browser</title></head>
      <body>
        <header><a href="/home/anonymized">Research Browser</a></header>
        <main class="md-doc">
          <h1>Search results for dropout</h1>
          <p><em>8,751 results</em></p>
          <ul>
            <li>
              <a href="/md/render/direction/mechanisms-of-dropout-regularization-13048">
                Mechanisms of Dropout Regularization
              </a> - direction | 720 papers
            </li>
            <li>
              <a href="/md/render/hypothesis/dropout-proposal-af5916022ccd4c3c">
                Dropout Proposal
              </a> - proposal
            </li>
          </ul>
        </main>
      </body>
    </html>
    """

    document = server._anonymous_document_from_html(html)

    assert document["title"] == "Search results for dropout"
    assert "8,751 results" in document["summary_markdown"]
    assert (
        f"[Mechanisms of Dropout Regularization]"
        f"({server.SITE_URL}/md/render/direction/mechanisms-of-dropout-regularization-13048)"
    ) in document["summary_markdown"]
    assert document["links"] == [
        {
            "title": "Mechanisms of Dropout Regularization",
            "url": (
                f"{server.SITE_URL}"
                "/md/render/direction/mechanisms-of-dropout-regularization-13048"
            ),
        },
        {
            "title": "Dropout Proposal",
            "url": f"{server.SITE_URL}/md/render/hypothesis/dropout-proposal-af5916022ccd4c3c",
        },
    ]


def test_anonymous_search_results_parse_ids_and_totals() -> None:
    markdown = "\n".join(
        [
            "# Search results for dropout",
            "",
            "8,751 results",
            "",
            (
                "- [Mechanisms of Dropout Regularization]"
                f"({server.SITE_URL}/md/render/direction/mechanisms-of-dropout-regularization-13048)"
                " - direction | 720 papers"
            ),
            (
                "- [Dropout Proposal]"
                f"({server.SITE_URL}/md/render/hypothesis/dropout-proposal-af5916022ccd4c3c)"
                " - proposal"
            ),
        ]
    )

    results = server._anonymous_results_from_markdown(markdown)

    assert server._anonymous_total_results(markdown, fallback=0) == 8751
    assert results[0]["type"] == "direction"
    assert results[0]["id"] == 13048
    assert results[1]["type"] == "hypothesis"
    assert results[1]["id"] == "af5916022ccd4c3c"


def test_anonymous_search_lacuna_uses_view_and_slices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_http_get_text(
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        assert path == "/md/render/explore"
        assert params == {
            "q": "dropout",
            "view": "hypotheses",
            "page": 2,
            "sort": "relevance",
        }
        rows = "\n".join(
            f'<li><a href="/md/render/hypothesis/proposal-{i:016x}">Proposal {i}</a> - proposal</li>'
            for i in range(50)
        )
        html = (
            "<main class=\"md-doc\"><h1>Search results for dropout</h1>"
            "<p><em>75 results</em></p><ul>"
            f"{rows}</ul></main>"
        )
        return html, f"{server.SITE_URL}/md/render/explore?q=dropout&view=hypotheses&page=2"

    monkeypatch.setattr(server, "_http_get_text", fake_http_get_text)

    payload = server._anonymous_search_lacuna(
        "dropout",
        search_type="hypotheses",
        normalized_type="hypothesis",
        limit=3,
        offset=52,
        year_from=None,
        year_to=None,
        venue=None,
        sort="relevance",
    )

    assert payload["source"] == server.ANON_SOURCE
    assert payload["view"] == "hypotheses"
    assert payload["total_results"] == 75
    assert [row["title"] for row in payload["results"]] == ["Proposal 2", "Proposal 3", "Proposal 4"]


def test_list_shaping_caps_and_records_truncation() -> None:
    payload = {"papers": list(range(5)), "levels": {"cluster": list(range(4))}}

    assert server._shape_payload_list(payload, "papers", limit=500, offset=1, full=False)
    assert payload["papers"] == [1, 2, 3, 4]
    assert payload["papers_limit"] == server.LOCAL_LIST_MAX_LIMIT
    assert payload["truncation"]["papers"] == {
        "total": 5,
        "offset": 1,
        "limit": server.LOCAL_LIST_MAX_LIMIT,
        "returned": 4,
        "truncated": True,
    }

    assert server._shape_levels_clusters(payload, limit=2, offset=0, full=False)
    assert payload["levels"]["cluster"] == [0, 1]
    assert payload["levels_cluster_total"] == 4
    assert payload["truncation"]["levels.cluster"] == {
        "total": 4,
        "offset": 0,
        "limit": 2,
        "returned": 2,
        "truncated": True,
    }


def test_list_shaping_replaces_non_dict_truncation_metadata() -> None:
    payload = {"papers": list(range(3)), "truncation": None}

    assert server._shape_payload_list(payload, "papers", limit=2, offset=0, full=False)
    assert payload["truncation"]["papers"] == {
        "total": 3,
        "offset": 0,
        "limit": 2,
        "returned": 2,
        "truncated": True,
    }

    levels_payload = {
        "truncation": "upstream string",
        "levels": {"cluster": list(range(3)), "truncation": None},
    }

    assert server._shape_levels_clusters(levels_payload, limit=2, offset=0, full=False)
    assert levels_payload["levels"]["truncation"]["cluster"] == {
        "total": 3,
        "offset": 0,
        "limit": 2,
        "returned": 2,
        "truncated": True,
    }
    assert levels_payload["truncation"]["levels.cluster"] == {
        "total": 3,
        "offset": 0,
        "limit": 2,
        "returned": 2,
        "truncated": True,
    }
