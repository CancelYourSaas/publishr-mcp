# passiveranker-mcp

SEO article writing, scoring and blog publishing, extracted from PassiveRanker as a reusable
Python package (`passiveranker_core`) and an MCP server (`passiveranker_mcp`).

- Write: a battle-tested article prompt, or a one-call writer for any OpenAI-compatible LLM (OpenAI, DeepSeek).
- Score: an on-page SEO scorer (0-100 with plain-language fixes) and a free local AI-writing check.
- Publish: WordPress, Ghost, Notion, Shopify, HubSpot and any webhook. Drafts by default. All outbound requests go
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
| `publish_article` | Publishes to `wordpress`, `ghost`, `notion`, `shopify`, `hubspot` or `webhook`. Draft unless `status="publish"`. |
| `test_connection` | Checks the credentials for a platform without publishing. |
| `wordpress_test_connection` | Alias of `test_connection` for WordPress. |
| `wordpress_publish` | Alias of `publish_article` for WordPress, with categories and tags by name. |

## Publishing platforms

Set the environment variables for the platform you use. You can also pass `site_url`, `secret` and `target_id` as tool arguments, but then no variable is read. Tool arguments land in the conversation transcript, so prefer the variables.

| Platform | Environment variables | Drafts |
|----------|-----------------------|--------|
| WordPress | `WP_SITE_URL`, `WP_USERNAME`, `WP_APP_PASSWORD` | Yes |
| Ghost | `GHOST_ADMIN_URL`, `GHOST_ADMIN_API_KEY` (`id:secret`) | Yes |
| Notion | `NOTION_TOKEN`, `NOTION_DATABASE_ID` | No. A page is created in the database. |
| Shopify | `SHOPIFY_STORE_DOMAIN`, `SHOPIFY_ACCESS_TOKEN`, optional `SHOPIFY_BLOG_ID` | Yes (unpublished) |
| HubSpot | `HUBSPOT_ACCESS_TOKEN`, optional `HUBSPOT_CONTENT_GROUP_ID` | Yes. Needs Content Hub. |
| Webhook | `PUBLISH_WEBHOOK_URL`, optional `PUBLISH_WEBHOOK_SECRET` | The endpoint decides. It receives `status`. |

The webhook platform posts JSON to your own endpoint or to Zapier, Make or n8n. That covers Webflow, Framer, Wix, Squarespace, Next.js and custom CMSes: pass those names as `platform` too. `nextjs` and `customcms` get the custom CMS payload. The secret is sent as a Bearer token and an `X-API-Key` header. `test_connection` for a webhook only checks that the URL is public, because it cannot probe without posting.

Credentials are all-or-nothing: either all the tool arguments or all the variables, never mixed.

The default model is `deepseek-chat` when the base URL is DeepSeek, otherwise `gpt-4o`.
Set `WORDPRESS_VERIFY_SSL=0` only for local test sites with self-signed certificates.

## All-Access

This tool is part of All-Access. Every tool needs a key (`CYS1...`): `article_brief`, `write_article`, `score_article`,
`ai_check`, `test_connection`, `publish_article` and the `wordpress_*` aliases.

Add a key with `passiveranker-mcp login <key>` (for a uv checkout: `uv run passiveranker-mcp login <key>`), which stores it in
`~/.config/cancelyoursaas/licence` (mode 0600). Or set the `CANCELYOURSAAS_KEY` env var, which wins over the file.
Keys are verified offline. `passiveranker-mcp licence` shows the current status. Without a key, a gated tool refuses with a message
saying how to get one: https://cancelyoursaas.com/#pricing

## Develop

```
uv venv && uv pip install -e '.[dev]'
uv run pytest -q
```
