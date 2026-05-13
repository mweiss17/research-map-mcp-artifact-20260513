# Lacuna Research MCP

Standalone MCP server for the anonymous reviewer deployment at `http://34.8.208.118`.

It does not depend on the local Lacuna repository.

## Modes

The packaged default is anonymous reviewer mode:

- `LACUNA_SITE_URL=http://34.8.208.118`
- `LACUNA_MCP_REVIEWER_MODE=1`

Reviewer mode uses the unbranded IP-safe `/md/render/...` pages and returns parsed markdown plus page links. This avoids the branded JSON API host and is the recommended mode for double-blind review.

For a non-anonymous public deployment, set `LACUNA_SITE_URL` to the deployment origin and set `LACUNA_MCP_REVIEWER_MODE=0`. In that mode, the tools call the structured `/api/v1/...` JSON endpoints.

## What It Exposes

- `search_lacuna`
  Searches directions, papers, authors, venues, institutions, and hypotheses.
- `search_hypotheses`
  Convenience wrapper for `search_lacuna(..., search_type="hypothesis")`.
- `get_hypothesis`
  Fetches a research-proposal page by id or URL.
- Direction tools:
  `get_direction`, `get_direction_context`, `get_direction_papers`.
- Paper tools:
  `get_paper`, `get_paper_context`, `get_paper_preview`, `get_paper_blog`, `get_paper_figures`, `get_paper_concepts`, `get_paper_neighbors`.
- Author tools:
  `get_author`, `get_author_context`, `get_author_impact`, `get_author_neighbors`.
- Venue and institution tools:
  `get_venue_context`, `get_institution_context`.

In reviewer mode, page-backed tools return an object with:

- `source="anonymized_review_endpoint"`
- `url` and `markdown_url` pointing to the IP-based `/md/render/...` route
- `title`
- `summary_markdown`
- `links`

Tools whose public-mode behavior is more specialized, such as figure or neighbor endpoints, return the same unbranded page markdown with a note that the anonymous endpoint does not expose the full structured JSON payload.

## Wrapped APIs

| MCP tool | Anonymous reviewer endpoint | Public-mode endpoint |
| --- | --- | --- |
| `search_lacuna(query, search_type, limit, offset, year_from, year_to, venue, sort)` | `GET /md/render/explore` | `GET /api/v1/search` |
| `search_hypotheses(query, limit, offset)` | `GET /md/render/explore?view=hypotheses` | `GET /api/v1/search?type=hypothesis` |
| `get_hypothesis(hypothesis_id_or_url)` | `GET /md/render/hypothesis/{hypothesis_id}` | `GET /api/v1/hypotheses/{hypothesis_id}` and `GET /api/v1/context/hypothesis/{hypothesis_id}` |
| `get_direction(cluster_id_or_url)` | `GET /md/render/direction/{cluster_id}` | `GET /api/v1/clusters/{cluster_id}` |
| `get_direction_context(cluster_id_or_url)` | `GET /md/render/direction/{cluster_id}` | `GET /api/v1/context/direction/{cluster_id}` |
| `get_direction_papers(cluster_id_or_url, page, limit)` | `GET /md/render/direction/{cluster_id}` | `GET /api/v1/clusters/{cluster_id}/papers` |
| `get_paper(artifact_id_or_url)` | `GET /md/render/paper/{artifact_id}` | `GET /api/v1/papers/{artifact_id}` |
| `get_paper_context(artifact_id_or_url)` | `GET /md/render/paper/{artifact_id}` | `GET /api/v1/context/paper/{artifact_id}` |
| `get_author(author_id_or_url, ...)` | `GET /md/render/author/{author_id}` | `GET /api/v1/authors/{author_id}` |
| `get_author_context(author_id_or_url, ...)` | `GET /md/render/author/{author_id}` | `GET /api/v1/context/author/{author_id}` |
| `get_venue_context(venue_key_or_url, year)` | `GET /md/render/venue/{vkey}` or `GET /md/render/venue/{vkey}/{year}` | `GET /api/v1/context/venue/{vkey}` or `GET /api/v1/context/venue/{vkey}/{year}` |
| `get_institution_context(institution_key_or_url)` | `GET /md/render/institution/{ikey}` | `GET /api/v1/context/institution/{ikey}` |

For id-or-URL arguments, pass either the raw id returned by search or the corresponding page URL. Relative page links in returned markdown are normalized to absolute URLs under the configured `LACUNA_SITE_URL`.

Author endpoints can be very large in public mode. `get_author`, `get_author_context`, and `get_author_impact` therefore slice large `papers`, `impact_clusters`, and `levels.cluster` arrays by default with a limit of 50 and a maximum requested limit of 200. Responses include `*_total`, `*_returned`, `*_truncated`, and `truncation` metadata. Pass offsets to page through those arrays, or set `full=true` to return upstream arrays unsliced.

Search requests are capped at 50 results per call, and direction-paper page requests are capped at 100 results per call.

## Install

From the supplied artifact or local checkout:

```bash
cd <path-to-lacuna-research-mcp>
uv sync --extra dev
uv run lacuna-research-mcp
```

With pip:

```bash
cd <path-to-lacuna-research-mcp>
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -U pip
python -m pip install -e .
lacuna-research-mcp
```

## Environment Variables

- `LACUNA_SITE_URL`
  Defaults to `http://34.8.208.118`
- `LACUNA_MCP_REVIEWER_MODE`
  Defaults to `1` when `LACUNA_SITE_URL` is the reviewer IP; otherwise defaults to `0`
- `LACUNA_MCP_TIMEOUT`
  Defaults to `30`
- `LACUNA_MCP_USER_AGENT`
  Defaults to the package name and version

## Codex Config Snippet

Add this to your Codex MCP config:

```toml
[mcp_servers.lacuna_research]
command = "uv"
args = ["--directory", "/path/to/lacuna-research-mcp", "run", "lacuna-research-mcp"]

[mcp_servers.lacuna_research.env]
LACUNA_SITE_URL = "http://34.8.208.118"
LACUNA_MCP_REVIEWER_MODE = "1"
```

## Claude Code Config Snippet

Add this under the top-level `mcpServers` object in `~/.claude.json`:

```json
"lacuna-research": {
  "type": "stdio",
  "command": "uv",
  "args": [
    "--directory",
    "/path/to/lacuna-research-mcp",
    "run",
    "lacuna-research-mcp"
  ],
  "env": {
    "LACUNA_SITE_URL": "http://34.8.208.118",
    "LACUNA_MCP_REVIEWER_MODE": "1"
  }
}
```

## First Use

After connecting the server, call:

1. `search_hypotheses(query="LLM jailbreak defense", limit=10)`
2. `search_lacuna(query="prompt injection", search_type="papers", limit=10)`
3. `get_hypothesis(hypothesis_id_or_url="8a0e96a771242126")`
4. `get_paper_context(artifact_id_or_url="art_79c57fbfec094f26b79c422cf08fed34")`
5. `get_direction_context(cluster_id_or_url=25108)`

## Notes

- Search type aliases are normalized client-side, so `papers`, `directions`, and `hypotheses` are accepted.
- Most detail tools accept either the id returned by search or the corresponding page URL.
- Reviewer mode intentionally exposes text-first page content rather than the full public JSON API.
