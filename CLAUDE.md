# passiveranker-mcp

This repo is the source of truth for the writing, scoring and publishing logic shared with
/home/chris/projects/PassiveRanker. Improvements go here first; PassiveRanker consumes this package.

- `passiveranker_core` must stay free of SaaS concerns: no DB, auth, billing, scheduling or Flask.
- `passiveranker_core/safe_url.py` is the SSRF guard. Do not weaken or simplify it, and route every
  outbound request in publishers through `safe_request`.
- The article prompt text in `writer/prompt.py` is the product; change it deliberately and update tests.
- House rules: no em dash or en dash in anything you write (use the unicode escape for U+2014 and U+2013 in detector code
  and LLM prompts that must mention them), minimal code, no config for constants.
- Tests: `uv run pytest -q` (LLM and HTTP are mocked, no network). Python 3.12, `uv` for the venv.
