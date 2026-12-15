from unittest.mock import MagicMock, patch

from passiveranker_core.writer.research import fetch_serp_dataforseo


def _post(tag):
    resp = MagicMock()
    resp.json.return_value = {"tasks": [{"status_code": 20000, "result": [{"items": []}]}], "cost": 0}
    with patch("passiveranker_core.writer.research.requests.post", return_value=resp) as post:
        fetch_serp_dataforseo("water heater repair", login="l", password="p", tag=tag)
    return post.call_args.kwargs["json"][0]


def test_tag_sent_when_given():
    assert _post("passiveranker")["tag"] == "passiveranker"


def test_no_tag_by_default():
    assert "tag" not in _post("")
