# passiveranker-mcp

SEO article writing, scoring and WordPress publishing, extracted from PassiveRanker as a reusable
Python package (`passiveranker_core`) and an MCP server (`passiveranker_mcp`).

- Write: a battle-tested article prompt, or a one-call writer for any OpenAI-compatible LLM (OpenAI, DeepSeek).
- Score: an on-page SEO scorer (0-100 with plain-language fixes) and a free local AI-writing check.
- Publish: WordPress REST API with Application Passwords. Drafts by default. All outbound requests go
  through an SSRF guard (private, loopback and carrier-grade NAT addresses are refused, redirects are re-validated).

## Install

```
uv tool install .          # or: pip install .
pip install '.[detect]'    # optional: local AI detector models (torch, transformers; large download)
```

## Claude Code setup

```
claude mcp add passiveranker -- passiveranker-mcp
```

With environment variables (all optional):

```
claude mcp add passiveranker \
  -e PASSIVERANKER_LLM_API_KEY=sk-... \
  -e PASSIVERANKER_LLM_BASE_URL=https://api.deepseek.com \
  -e PASSIVERANKER_LLM_MODEL=deepseek-chat \
  -e WP_SITE_URL=https://yoursite.com \
  -e WP_USERNAME=editor \
  -e WP_APP_PASSWORD='xxxx xxxx xxxx xxxx' \
  -- passiveranker-mcp
```

No LLM key is needed for the default flow: `article_brief` hands the writing brief to your host model.

## Tools

| Tool | What it does |
|------|--------------|
| `article_brief` | Full writing prompt plus next steps, so the host model writes the article, then scores and checks it. No key. |
| `write_article` | Writes and scores an article with your own LLM key (`PASSIVERANKER_LLM_*`). |
| `score_article` | On-page SEO score, factor scores and issues for an HTML article. |
| `ai_check` | AI-writing checklist; `use_models=True` adds local detector scores (needs the `detect` extra). |
| `wordpress_test_connection` | Verifies site URL and Application Password. |
| `wordpress_publish` | Creates a post (draft unless `status` says otherwise), with categories and tags by name. |

Prefer the `WP_*` environment variables over passing `app_password` as a tool argument: tool arguments land in the conversation transcript. Credentials are all-or-nothing: either all three tool arguments or all three variables, never mixed.

The default model is `deepseek-chat` when the base URL is DeepSeek, otherwise `gpt-4o`.
Set `WORDPRESS_VERIFY_SSL=0` only for local test sites with self-signed certificates.

## Develop

```
uv venv && uv pip install -e '.[dev]'
uv run pytest -q
```
