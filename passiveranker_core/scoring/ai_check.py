"""Free, local AI-writing check for an article (HTML or plain text).

1. Checklist: tells from Wikipedia "Signs of AI writing" / blader/humanizer (MIT).
2. Detectors (optional `detect` extra): desklib/ai-text-detector-v1.01 (DeBERTa-v3-large,
   top of the RAID benchmark) and fakespot-ai/roberta-base-ai-text-detection-v1, run on CPU.
   Enable with PUBLISHR_DETECT=1 in the server environment (~1.7 GB model download).
"""
import html
import re
import statistics

AI_WORDS = """actually additionally bolstered crucial delve enduring enhance
garner highlight interplay intricate intricacies key landscape meticulous meticulously pivotal
quietly robust showcase tapestry testament underscore underscores valuable vibrant seamless
seamlessly elevate unlock leverage navigate realm moreover furthermore comprehensive
game-changer empower foster streamline""".split()
AI_PHRASES = [
    "align with", "deep dive",
    "stands as a testament", "plays a key role", "plays a crucial role", "reflects a broader",
    "setting the stage for", "evolving landscape", "indelible mark", "the future looks bright",
    "it's important to note", "it is important to note", "it's worth noting", "in today's",
    "in conclusion", "whether you're", "when it comes to", "in the world of", "rich", "profound",
    "commitment to", "nestled", "in the heart of", "groundbreaking", "renowned", "diverse array",
    "breathtaking", "must-have", "stunning", "i hope this helps", "let me know", "here is a",
    "certainly!", "great question", "let's dive", "dive into", "ultimately", "the bottom line",
]
NOT_X_BUT_Y = re.compile(r"\bnot (just|only|merely)\b[^.]{0,80}\bbut\b|\bisn't (just|only)\b|\bit's not\b[^.]{0,60}\bit's\b", re.I)
TRIAD = re.compile(r"\b\w+(?: \w+)?, \w+(?: \w+)?,? and \w+", re.I)


def to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)</(p|h[1-6]|li|div|tr)>|<br\s*/?>", ".\n", raw)
    return re.sub(r"[ \t]+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw))).strip()


def checklist(text: str) -> dict:
    low = text.lower()
    words = re.findall(r"[a-z'’-]+", low)
    n = max(len(words), 1)
    sents = [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if len(s.split()) >= 3]
    lens = [len(s.split()) for s in sents]
    openers = [s.split()[0].lower().strip(",:;") for s in sents]
    word_hits = {w: c for w in AI_WORDS if (c := len(re.findall(rf"\b{re.escape(w)}\b", low)))}
    phrase_hits = {p: c for p in AI_PHRASES if (c := len(re.findall(rf"\b{re.escape(p)}", low)))}
    top_opener = max(set(openers), key=openers.count) if openers else ""
    return {
        "words": n,
        "ai_words_per_1k": round(1000 * sum(word_hits.values()) / n, 1),
        "ai_words": dict(sorted(word_hits.items(), key=lambda kv: -kv[1])),
        "ai_phrases": phrase_hits,
        "em_dashes_per_1k": round(1000 * text.count("\u2014") / n, 1),
        "not_x_but_y": len(NOT_X_BUT_Y.findall(text)),
        "triads_per_1k": round(1000 * len(TRIAD.findall(text)) / n, 1),
        # burstiness: humans mix short and long sentences; AI text is even. <0.4 reads as AI.
        "sentence_len_cv": round(statistics.pstdev(lens) / statistics.mean(lens), 2) if lens else 0,
        "top_opener": f"{top_opener} ({openers.count(top_opener)}/{len(openers)})",
    }



def _require_detect():
    try:
        import torch
        import transformers
    except ImportError as exc:
        raise RuntimeError(
            "AI detector models need the 'detect' extra: set PUBLISHR_DETECT=1 in the server environment and restart"
        ) from exc
    return torch, transformers


def model_score(text: str) -> list:
    torch, transformers = _require_detect()
    nn = torch.nn
    AutoConfig, AutoModel, AutoTokenizer, PreTrainedModel = (
        transformers.AutoConfig, transformers.AutoModel, transformers.AutoTokenizer, transformers.PreTrainedModel,
    )

    class Desklib(PreTrainedModel):  # architecture from the model card
        config_class = AutoConfig

        def __init__(self, config):
            super().__init__(config)
            self.model = AutoModel.from_config(config)
            self.classifier = nn.Linear(config.hidden_size, 1)
            self.post_init()

        def forward(self, input_ids, attention_mask):
            h = self.model(input_ids, attention_mask=attention_mask)[0]
            m = attention_mask.unsqueeze(-1).float()
            return self.classifier((h * m).sum(1) / m.sum(1).clamp(min=1e-9))

    name = "desklib/ai-text-detector-v1.01"
    tok, model = AutoTokenizer.from_pretrained(name), Desklib.from_pretrained(name).eval()
    words = text.split()
    # fixed 400-word chunks (fits the 768-token window); overlap if edges matter
    chunks = [" ".join(words[i:i + 400]) for i in range(0, len(words), 400)]
    chunks = [c for c in chunks if len(c.split()) >= 80] or [text]
    out = []
    with torch.no_grad():
        for c in chunks:
            enc = tok(c, truncation=True, max_length=768, return_tensors="pt")
            out.append(round(torch.sigmoid(model(enc["input_ids"], enc["attention_mask"])).item(), 3))
    return out


def fakespot_score(text: str) -> list:
    """Second opinion: fakespot-ai/roberta-base-ai-text-detection-v1 (Apache-2.0). P(AI) per chunk."""
    pipeline = _require_detect()[1].pipeline
    p = pipeline("text-classification", model="fakespot-ai/roberta-base-ai-text-detection-v1",
                 truncation=True, max_length=512)
    words = text.split()
    chunks = [" ".join(words[i:i + 300]) for i in range(0, len(words), 300)]
    return [round(r["score"] if r["label"] == "AI" else 1 - r["score"], 3) for r in p(chunks)]
