# Publishr

[![publishr-mcp MCP server](https://glama.ai/mcp/servers/CancelYourSaas/publishr-mcp/badges/score.svg)](https://glama.ai/mcp/servers/CancelYourSaas/publishr-mcp)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-cancelyoursaas-publishr-mcp-544ff56f/badge.svg)](https://www.tensorblock.co/mcp/servers/github-cancelyoursaas-publishr-mcp-544ff56f)


Publishr: write, score and publish SEO articles from Claude. It is a free MCP server.

- Write: a battle-tested article prompt, or a one-call writer for any OpenAI-compatible LLM (OpenAI, DeepSeek).
- Score: an on-page SEO scorer (0-100 with plain-language fixes) and a free local AI-writing check.
- Publish: WordPress, Ghost, Notion, Shopify, HubSpot and any webhook. Drafts by default. All outbound requests go
  through an SSRF guard (private, loopback and carrier-grade NAT addresses are refused, redirects are re-validated).

## Install

You need [uv](https://docs.astral.sh/uv/) (it runs the Python server) and Node 18 or newer.

```
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
# Windows
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Then add the server to Claude Code:

```
claude mcp add publishr -- npx -y @cancelyoursaas/publishr-mcp
```

The first start installs the Python dependencies (a few seconds to a minute); later starts are instant.
No PyPI package is involved: the npm package bundles the Python source and runs it with `uvx`.

With environment variables (all optional):

```
claude mcp add publishr \
  -e PUBLISHR_LLM_API_KEY=sk-... \
  -e PUBLISHR_LLM_BASE_URL=https://api.deepseek.com \
  -e PUBLISHR_LLM_MODEL=deepseek-chat \
  -e WP_SITE_URL=https://yoursite.com \
  -e WP_USERNAME=editor \
  -e WP_APP_PASSWORD='xxxx xxxx xxxx xxxx' \
  -- npx -y @cancelyoursaas/publishr-mcp
```

No LLM key is needed for the default flow: `article_brief` hands the writing brief to your host model.
`write_article` needs `PUBLISHR_LLM_API_KEY` (an OpenAI key, or a key for any OpenAI-compatible provider
together with `PUBLISHR_LLM_BASE_URL`). `PUBLISHR_LLM_MODEL` is optional. It drafts the article, rewrites
sentences that read as AI-written, and removes outbound links that point at pages that don't exist.
Set `PUBLISHR_DATAFORSEO_LOGIN` and `PUBLISHR_DATAFORSEO_PASSWORD` (your DataForSEO API login) to ground each
article in live Google results: the top pages, their sections and "People also ask" (about $0.002 per article).
Publishing needs the credentials of the platform you use (see below). Scoring and the AI-writing check need nothing.

Optional: set `PUBLISHR_DETECT=1` to let `ai_check(use_models=True)` run local detector models
(torch and transformers, a large download on first start).

## Python install

```
uv tool install .          # or: pip install .
```

This gives the `publishr-mcp` command.

## Tools

| Tool | What it does |
|------|--------------|
| `article_brief` | Full writing prompt plus next steps, so the host model writes the article, then scores and checks it. No key. |
| `write_article` | Writes and scores an article with your own LLM key (`PUBLISHR_LLM_*`). |
| `score_article` | On-page SEO score, factor scores and issues for an HTML article. |
| `ai_check` | AI-writing checklist; `use_models=True` adds local detector scores (needs `PUBLISHR_DETECT=1`). |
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

## Develop

```
uv venv && uv pip install -e '.[dev]'
uv run pytest -q
```

## Install as a Claude plugin

The `plugin/` folder is a Claude plugin bundle (`plugin/.claude-plugin/plugin.json` and `plugin/.mcp.json`). Installing it registers this server as `publishr`, started with `npx -y @cancelyoursaas/publishr-mcp@0.1.3`. The version is pinned to the release the plugin was published with. It needs uv and Node 18+ (see Install).

The plugin folder is not part of the npm package and adds no hooks, commands or settings of its own.

What it runs and contacts. The plugin runs the npm package above; on first start uv installs the Python dependencies from PyPI. Scoring and the AI-writing check run locally; with `PUBLISHR_DETECT=1` the optional model check downloads about 1.7 GB of models from Hugging Face. The server contacts only what you configure, and only when a tool is called: `publish_article` and `wordpress_publish` send the article (title, HTML, images, categories and tags) to your WordPress, Ghost, Notion, Shopify, HubSpot or webhook endpoint with the credentials you set in environment variables or pass as tool arguments, and save a draft unless you ask for `publish`; images referenced in the article are fetched from their URLs; `write_article` sends its prompt to the OpenAI-compatible endpoint in `PUBLISHR_LLM_BASE_URL` (default api.openai.com) and needs `PUBLISHR_LLM_API_KEY`; it then requests each outbound link in the draft once to drop dead ones, and with the DataForSEO variables set it sends the keyword to api.dataforseo.com and fetches up to five of the top-ranking pages to read their headings. The server keeps no data of its own on disk and has no telemetry.

## Try it on Glama

[publishr-mcp on Glama](https://glama.ai/mcp/servers/CancelYourSaas/publishr-mcp) lists every tool this server exposes with its quality score, and you can test it online in the [MCP Inspector](https://glama.ai/mcp/inspector) before installing.

## License

[MIT](LICENSE). Free to use, change and share.
