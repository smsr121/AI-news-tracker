"""AI 관련성 판정.

왜 필요한가 (2026-09-11 실측):
  HN Algolia 는 본문까지 검색하므로 제목에 AI 가 없어도 결과에 들어온다.
  쿼리가 "AI" / "model" 같은 흔한 단어라 더 심하다. 실제로 들어온 것들:

      921pt  Nitter and XCancel resume service   (X 스크래핑 도구)
      711pt  LibreOffice breaks download records (오피스 SW)
      637pt  A/I shuts down                      (이탈리아 인터넷 서비스)
      504pt  AirPods 5                           (이어폰)
      443pt  No Man's Sky Cosmos                 (게임)
      429pt  bzip3                               (압축 라이브러리)

  이것들이 단독 돌파 규칙을 타고 그대로 발행될 뻔했다.

블로그 클래스에도 쓸 수 있다 — Simon Willison 이 AI 외 주제도 많이 쓴다.
"""

import re
from urllib.parse import urlsplit

# 이 단어가 제목에 있으면 AI 관련으로 본다.
# 너무 넓히면 잡음이 다시 들어오고, 너무 좁히면 새 용어를 놓친다.
TERMS = {
    # 일반
    "ai", "a.i", "artificial intelligence", "machine learning", "ml",
    "deep learning", "neural", "neural net", "transformer", "llm", "llms",
    "language model", "foundation model", "frontier model", "multimodal",
    "inference", "fine-tune", "fine-tuning", "pretraining", "rlhf",
    "embedding", "embeddings", "diffusion model", "agentic", "agent", "agents",
    "chatbot", "copilot", "prompt", "prompting", "rag", "benchmark",
    "alignment", "superintelligence", "agi", "hallucination", "token",
    "gpu", "tpu", "training run", "open-weight", "open weights", "quantization",
    # 조직
    "openai", "anthropic", "deepmind", "google ai", "meta ai", "mistral",
    "deepseek", "cohere", "stability ai", "hugging face", "huggingface",
    "nvidia", "xai", "perplexity", "midjourney", "runway", "groq", "cerebras",
    # 제품·모델
    "chatgpt", "gpt", "claude", "gemini", "llama", "qwen", "grok", "sora",
    "dall-e", "stable diffusion", "codex", "copilot", "o1", "o3",
}

# 이 도메인에서 온 것은 제목과 무관하게 AI 관련으로 본다.
DOMAINS = {
    "openai.com", "anthropic.com", "deepmind.google", "ai.meta.com",
    "mistral.ai", "huggingface.co", "arxiv.org", "deepseek.com",
    "research.google", "blogs.nvidia.com", "stability.ai", "cohere.com",
}

# 제목에 이 단어가 있으면 AI 단어가 있어도 제외한다.
# "declaring it has no AI" 처럼 AI 를 부정하는 맥락을 걸러낸다.
NEGATIVE = {"no ai", "without ai", "ai-free", "anti-ai"}

# 이 접두사로 시작하는 HN 글은 사건이 아니라 토론·질문이다.
# 2026-09-13 실측: "Ask HN: Can we please limit the AI news flood?" 가 824점으로
# 단독 돌파 규칙(hn_points >= 700)을 타고 발행 판정됐다. AI 뉴스가 많다는
# 불평 스레드지 보고서를 쓸 사건이 아니다.
# Show HN 은 실제 출시가 많아 남긴다. Launch HN 도 마찬가지.
META_PREFIXES = ("ask hn:", "tell hn:", "poll:")

_WORD = re.compile(r"[a-z0-9][a-z0-9.\-+]*")


def is_relevant(title, url=None):
    """제목이나 도메인이 AI 관련인가."""
    t = (title or "").lower()

    if t.startswith(META_PREFIXES):
        return False

    for neg in NEGATIVE:
        if neg in t:
            return False

    if url:
        host = urlsplit(url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        if host in DOMAINS or any(host.endswith("." + d) for d in DOMAINS):
            return True

    # 여러 단어로 된 용어는 부분 문자열로 본다
    for term in TERMS:
        if " " in term or "-" in term:
            if term in t:
                return True

    # 한 단어짜리는 토큰 단위로 정확히 본다.
    # "A/I shuts down" 의 "a/i" 나 "bzip3" 가 우연히 걸리지 않게.
    words = set(_WORD.findall(t))
    return bool(words & {x for x in TERMS if " " not in x and "-" not in x})


def filter_items(items):
    """(관련 항목, 제외된 수) 를 돌려준다."""
    keep = [i for i in items if is_relevant(i.title, i.url)]
    return keep, len(items) - len(keep)
