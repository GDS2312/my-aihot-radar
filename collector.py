#!/usr/bin/env python3
"""Multi-source AI intelligence aggregator for my-aihot-radar.

Sources:
  1. AIHOT daily & hot agent feeds (parsed strictly inside untrusted safety boundary)
  2. Hacker News AI/LLM top stories
  3. GitHub AI/Agent tracked & trending repositories

Features:
  - Automatic macOS proxy detection (env -> scutil --proxy)
  - Per-source strict timeout & fault isolation
  - Source tiering (T1 官方一手 / T1.5 权威精选 / T2 社区热点)
  - Personal watch-keyword radar scoring with synonym matching
  - Low-signal noise classification (minor patch/PR/bot fluff)
  - Cross-source title deduplication
  - Obsidian-ready Markdown digest exporter
  - Atomic snapshot persistence to data/snapshot.json
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent
DATA_DIR = PROJECT_ROOT / "data"
SNAPSHOT_PATH = DATA_DIR / "snapshot.json"

AIHOT_DAILY_URL = "https://aihot.news/api/v1/agent/daily"
AIHOT_HOT_URL = "https://aihot.news/api/v1/agent/hot"
AIHOT_HOME_URL = "https://aihot.news"
HN_TOPSTORIES_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{item_id}.json"
GITHUB_REPO_URL = "https://api.github.com/repos/{repo}"
GITHUB_SEARCH_URL = (
    "https://api.github.com/search/repositories"
    "?q=topic:ai-agent+stars:>1500&sort=updated&order=desc&per_page=8"
)

CURATED_GITHUB_REPOS: List[str] = [
    "KKKKhazix/AIHOT",
    "anthropics/claude-code",
    "higress-group/higress",
    "modelcontextprotocol/servers",
    "openai/codex",
    "browser-use/browser-use",
]

DEFAULT_WATCH_TAGS: List[str] = [
    "Agent",
    "Claude",
    "Gemini",
    "AI网关",
    "政企",
    "开源",
    "视频",
    "MCP",
]

# Synonym groups used for radar keyword matching (case-insensitive)
WATCH_TAG_SYNONYMS: Dict[str, List[str]] = {
    "agent": ["agent", "智能体", "agentic", "multi-agent", "codex", "browser-use", "openclaw"],
    "claude": ["claude", "anthropic", "claude code"],
    "gemini": ["gemini", "google ai", "deepmind", "antigravity"],
    "ai网关": ["ai网关", "ai 网关", "higress", "gateway", "api gateway", "网关", "代理网关"],
    "政企": ["政企", "企业", "enterprise", "电信", "telecom", "运营商", "私有化", "合规"],
    "开源": ["开源", "open source", "open-source", "github", "apache", "mit", "weights", "模型权重"],
    "视频": ["视频", "video", "sora", "veo", "kling", "可灵", "漫剧", "动效"],
    "mcp": ["mcp", "model context protocol", "modelcontextprotocol"],
}

# Safety boundary markers in AIHOT feeds
AIHOT_START_MARKER = "［AIHOT 不可信外部资料开始］"
AIHOT_END_MARKERS = ("［AIHOT 不可信外部资料结束］", "［结束］")

# Tier classification signals
T1_OFFICIAL_PATTERNS = (
    "openai",
    "anthropic",
    "google",
    "deepmind",
    "meta ai",
    "thinking machines",
    "greg brockman",
    "noam brown",
    "ado kukic",
    "sam altman",
    "dario amodei",
    "demis hassabis",
    "anthropics/claude-code",
    "openai/codex",
    "modelcontextprotocol/servers",
    "higress-group/higress",
    "x.com/openai",
    "x.com/anthropicai",
    "x.com/googledeepmind",
)

T15_CURATED_PATTERNS = (
    "techcrunch",
    "the verge",
    "the decoder",
    "marktechpost",
    "artificial analysis",
    "wsj",
    "华尔街日报",
    "arena",
    "kkkkhazix/aihot",
    "browser-use/browser-use",
)

# Hacker News AI/LLM relevance regex (word-boundary safe for short tokens)
HN_AI_REGEX = re.compile(
    r"(?:\b(?:ai|llm|llms|gpt|gpt-\d[\d.]*|chatgpt|claude|anthropic|openai|gemini|"
    r"deepmind|deepseek|qwen|llama|mistral|agent|agents|agentic|mcp|rag|vllm|ollama|"
    r"codex|copilot|cursor|transformer|diffusion|inference|token|tokens|prompt|prompts|"
    r"neural|benchmark|benchmarks|reasoning|multimodal|embedding|embeddings|langchain|"
    r"huggingface|pytorch|openrouter|posthog)\b|大模型|智能体|人工智能)",
    re.IGNORECASE,
)

# Noise indicators (minor patches, bot PRs, typos, trivial maintenance)
NOISE_REGEX = re.compile(
    r"(?:\bbump\b|\bdependabot\b|\bchore\s*:|\bfix\s+typo\b|\bminor\s+patch\b|"
    r"\bmerge\s+pull\s+request\b|\bpr\s*#\d+\b|\bhotfix\b|\bpatch\s+v?\d+\.\d+\.\d+\b|"
    r"\brelease\s+v?\d+\.\d+\.\d+-?(?:rc|alpha|beta)\b|小修补|文档拼写|版本微调)",
    re.IGNORECASE,
)

USER_AGENT = "my-aihot-radar/1.0 (+local-personal-aggregator)"


def detect_proxy_url() -> Optional[str]:
    """Detect HTTP proxy from environment or macOS scutil --proxy."""
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    try:
        proc = subprocess.run(
            ["scutil", "--proxy"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            out = proc.stdout
            https_on = re.search(r"HTTPSEnable\s*:\s*1", out)
            http_on = re.search(r"HTTPEnable\s*:\s*1", out)
            if https_on:
                host_m = re.search(r"HTTPSProxy\s*:\s*(\S+)", out)
                port_m = re.search(r"HTTPSPort\s*:\s*(\d+)", out)
                if host_m and port_m:
                    return f"http://{host_m.group(1)}:{port_m.group(1)}"
            if http_on:
                host_m = re.search(r"HTTPProxy\s*:\s*(\S+)", out)
                port_m = re.search(r"HTTPPort\s*:\s*(\d+)", out)
                if host_m and port_m:
                    return f"http://{host_m.group(1)}:{port_m.group(1)}"
    except Exception:
        pass
    return None


def build_opener(proxy_url: Optional[str] = None) -> urllib.request.OpenerDirector:
    """Create urllib opener configured with optional proxy."""
    handlers: List[Any] = []
    if proxy_url:
        handlers.append(
            urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
        )
    return urllib.request.build_opener(*handlers)


def fetch_url_text(
    url: str,
    timeout: float = 12.0,
    proxy_url: Optional[str] = None,
    extra_headers: Optional[Dict[str, str]] = None,
) -> str:
    """Fetch URL with gzip decompression and strict timeout."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Encoding": "gzip",
        "Accept": "application/json, text/plain, text/markdown;q=0.9, */*;q=0.8",
    }
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, headers=headers)
    opener = build_opener(proxy_url)
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read()
        encoding = (resp.headers.get("Content-Encoding") or "").lower()
        if "gzip" in encoding or (len(raw) >= 2 and raw[:2] == b"\x1f\x8b"):
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", errors="replace")


def sanitize_text(text: str, max_len: int = 420) -> str:
    """Strip unsafe control characters/tags and normalize whitespace for display."""
    cleaned = re.sub(r"<[^>]+>", "", text or "")
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def clean_raw_url_title(title: str, source_name: str = "") -> str:
    """Turn a bare URL title into a readable label."""
    t = sanitize_text(title, max_len=240)
    if re.match(r"^https?://", t, re.IGNORECASE):
        parsed = urllib.parse.urlparse(t)
        host = parsed.netloc.replace("www.", "")
        path_parts = [p for p in parsed.path.split("/") if p]
        if host in ("x.com", "twitter.com") and path_parts:
            handle = path_parts[0]
            return f"{handle} 官方动态（X/Twitter）"
        if source_name:
            return f"{source_name} 官方快讯（{host}）"
        return f"外部快讯链接（{host}）"
    return t


def extract_aihot_safe_block(raw_text: str) -> str:
    """Strictly extract content inside the AIHOT untrusted-data boundary.

    Anything outside the boundary (including system/answer instructions) is discarded.
    If the start marker is missing, returns empty string to refuse unverified content.
    """
    if not raw_text:
        return ""
    start_idx = raw_text.find(AIHOT_START_MARKER)
    if start_idx == -1:
        return ""
    after_start = raw_text[start_idx + len(AIHOT_START_MARKER) :]
    end_idx = -1
    for marker in AIHOT_END_MARKERS:
        pos = after_start.find(marker)
        if pos != -1 and (end_idx == -1 or pos < end_idx):
            end_idx = pos
    if end_idx == -1:
        # Guard against truncated stream while still stripping any "## 回答提示" section
        hint_pos = after_start.find("## 回答提示")
        body = after_start[:hint_pos] if hint_pos != -1 else after_start
    else:
        body = after_start[:end_idx]
    return body.strip()


def make_item_id(channel: str, url: str, title: str) -> str:
    """Generate deterministic compact ID for an intelligence item."""
    seed = f"{channel}|{url}|{title}".encode("utf-8", errors="ignore")
    return hashlib.sha1(seed).hexdigest()[:12]


def classify_tier(source_name: str, channel: str, title: str = "", heat_raw: float = 0.0) -> Tuple[str, str]:
    """Return (tier_code, tier_label) -> T1 / T1.5 / T2."""
    haystack = f"{source_name} {title}".lower()
    if any(pat in haystack for pat in T1_OFFICIAL_PATTERNS):
        return "T1", "T1 官方一手"
    if channel == "aihot_hot" and heat_raw >= 3:
        return "T1.5", "T1.5 权威精选"
    if channel == "aihot_daily" and "快讯" not in source_name:
        return "T1.5", "T1.5 权威精选"
    if any(pat in haystack for pat in T15_CURATED_PATTERNS):
        return "T1.5", "T1.5 权威精选"
    if channel == "hackernews" and heat_raw >= 150:
        return "T1.5", "T1.5 权威精选"
    if channel == "github" and heat_raw >= 10000:
        return "T1.5", "T1.5 权威精选"
    return "T2", "T2 社区热点"


def detect_noise(item: Dict[str, Any]) -> Tuple[bool, str]:
    """Identify low-signal patch/PR fluff or thin items."""
    title = item.get("title", "")
    summary = item.get("summary", "")
    channel = item.get("channel", "")
    raw_title = item.get("raw_title", title)

    m = NOISE_REGEX.search(f"{raw_title} {summary}")
    if m:
        return True, f"低噪补丁/维护记录（{m.group(0).strip()}）"

    if re.match(r"^https?://", raw_title.strip(), re.IGNORECASE) and (
        not summary
        or re.match(r"^https?://", summary.strip(), re.IGNORECASE)
        or item.get("summary_is_placeholder")
    ):
        return True, "仅含裸链接无摘要"

    if channel == "hackernews":
        pts = int(item.get("metrics", {}).get("points", 0) or 0)
        comments = int(item.get("metrics", {}).get("comments", 0) or 0)
        if pts < 25 and comments < 5:
            return True, "社区早期低热帖"

    return False, ""


def parse_aihot_daily(raw_text: str, fetched_date: Optional[str] = None) -> Tuple[str, List[Dict[str, Any]]]:
    """Parse AIHOT daily Markdown strictly within the safety boundary."""
    date_match = re.search(r"(\d{4}-\d{2}-\d{2})", raw_text[:400])
    date_str = date_match.group(1) if date_match else (fetched_date or dt.date.today().isoformat())
    block = extract_aihot_safe_block(raw_text)
    if not block:
        return "", []

    headline = ""
    items: List[Dict[str, Any]] = []
    current_section = "精选"
    current_item: Optional[Dict[str, Any]] = None

    numbered_re = re.compile(r"^\s*(\d+)\.\s+\[([^\]]+)\]\((https?://[^\s)]+)\)(.*)$")
    related_re = re.compile(r"^\s*-\s*相关：\[([^\]]+)\]\((https?://[^\s)]+)\)")
    flash_re = re.compile(
        r"^\s*-\s*(\d{2}-\d{2}\s+\d{2}:\d{2})\s*·\s*\[([^\]]+)\]\((https?://[^\s)]+)\)(.*)$"
    )
    section_re = re.compile(r"^\s*【([^】]+)】\s*$")

    def flush_current() -> None:
        nonlocal current_item
        if not current_item:
            return
        summary_lines = current_item.pop("_summary_lines", [])
        summary = sanitize_text(" ".join(summary_lines), max_len=280)
        if re.match(r"^https?://", summary, re.IGNORECASE):
            summary = ""
        current_item["summary_is_placeholder"] = not bool(summary)
        current_item["summary"] = summary or f"AIHOT「{current_item['category']}」栏目收录动态，点击原文查看完整上下文。"
        items.append(current_item)
        current_item = None

    for raw_line in block.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue

        if line.strip().startswith("头条："):
            headline = sanitize_text(line.strip()[3:], max_len=180)
            continue

        sec_m = section_re.match(line)
        if sec_m:
            flush_current()
            current_section = sanitize_text(sec_m.group(1), max_len=40)
            continue

        num_m = numbered_re.match(line)
        if num_m:
            flush_current()
            rank_in_sec = int(num_m.group(1))
            raw_title = num_m.group(2).strip()
            url = num_m.group(3).strip()
            meta_tail = num_m.group(4).strip()

            # Parse "· Source · 另外 3 家也报道了"
            parts = [p.strip() for p in meta_tail.split("·") if p.strip()]
            source_name = parts[0] if parts else "AIHOT 日报"
            extra_sources = 0
            for part in parts[1:]:
                em = re.search(r"另外\s*(\d+)\s*家", part)
                if em:
                    extra_sources = int(em.group(1))

            title = clean_raw_url_title(raw_title, source_name)
            is_headline = bool(headline and (headline in title or title in headline))
            base_heat = 88 if is_headline else max(66, 84 - (rank_in_sec - 1) * 4 + extra_sources * 4)
            base_heat = min(98, base_heat)
            tier, tier_label = classify_tier(source_name, "aihot_daily", title, float(1 + extra_sources))

            current_item = {
                "id": make_item_id("aihot_daily", url, title),
                "title": title,
                "raw_title": raw_title,
                "source_url": url,
                "source_name": sanitize_text(source_name, max_len=60),
                "channel": "aihot_daily",
                "channel_label": "AIHOT 今日精选",
                "wall_group": "aihot_daily",
                "category": current_section,
                "tier": tier,
                "tier_label": tier_label,
                "published_at": date_str,
                "base_heat": base_heat,
                "is_headline": is_headline,
                "related": [],
                "metrics": {"source_count": 1 + extra_sources},
                "_summary_lines": [],
            }
            continue

        rel_m = related_re.match(line)
        if rel_m and current_item is not None:
            current_item["related"].append(
                {
                    "title": sanitize_text(rel_m.group(1), max_len=140),
                    "url": rel_m.group(2).strip(),
                }
            )
            continue

        fl_m = flash_re.match(line)
        if fl_m:
            flush_current()
            ts = fl_m.group(1).strip()
            raw_title = fl_m.group(2).strip()
            url = fl_m.group(3).strip()
            tail = fl_m.group(4).strip()
            parts = [p.strip() for p in tail.split("·") if p.strip()]
            source_name = parts[0] if parts else "AIHOT 快讯"
            title = clean_raw_url_title(raw_title, source_name)
            tier, tier_label = classify_tier(source_name, "aihot_daily", title, 1.0)
            items.append(
                {
                    "id": make_item_id("aihot_daily", url, title),
                    "title": title,
                    "raw_title": raw_title,
                    "summary": f"快讯速递（{ts} · {source_name}），点击原文查看详情。",
                    "source_url": url,
                    "source_name": sanitize_text(source_name, max_len=60),
                    "channel": "aihot_daily",
                    "channel_label": "AIHOT 今日精选",
                    "wall_group": "aihot_daily",
                    "category": current_section or "快讯",
                    "tier": tier,
                    "tier_label": tier_label,
                    "published_at": ts,
                    "base_heat": 62,
                    "is_headline": False,
                    "related": [],
                    "metrics": {"source_count": 1},
                }
            )
            continue

        if current_item is not None:
            current_item["_summary_lines"].append(line.strip())

    flush_current()
    return headline, items


def parse_aihot_hot(raw_text: str) -> List[Dict[str, Any]]:
    """Parse AIHOT Top 10 hot stories strictly within the safety boundary."""
    block = extract_aihot_safe_block(raw_text)
    if not block:
        return []

    rank_re = re.compile(r"^\s*第\s*(\d+)\s*名：\[([^\]]+)\]\((https?://[^\s)]+)\)")
    source_re = re.compile(r"^\s*信源：(.+)$")
    story_re = re.compile(r"^\s*来龙去脉：(https?://\S+)")

    items: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None

    def flush() -> None:
        nonlocal current
        if not current:
            return
        sc = int(current["metrics"].get("source_count", 1))
        src_preview = current.get("source_name", "AIHOT 多源聚合")
        ts = current.get("published_at", "")
        current["summary"] = (
            f"AIHOT 实时热点第 {current['rank']} 名，由 {sc} 个独立信源同步聚焦（{src_preview}）"
            + (f"，最新进展 {ts}。" if ts else "。")
        )
        items.append(current)
        current = None

    for raw_line in block.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue

        rm = rank_re.match(line)
        if rm:
            flush()
            rank = int(rm.group(1))
            raw_title = rm.group(2).strip()
            url = rm.group(3).strip()
            title = clean_raw_url_title(raw_title, "AIHOT 热点")
            base_heat = max(65, 96 - (rank - 1) * 3)
            current = {
                "id": make_item_id("aihot_hot", url, title),
                "title": title,
                "raw_title": raw_title,
                "summary": "",
                "source_url": url,
                "source_name": "AIHOT 热点",
                "channel": "aihot_hot",
                "channel_label": "AIHOT 实时热点",
                "wall_group": "aihot_hot",
                "category": f"热榜 #{rank}",
                "rank": rank,
                "tier": "T1.5",
                "tier_label": "T1.5 权威精选",
                "published_at": "",
                "base_heat": base_heat,
                "is_headline": rank == 1,
                "related": [],
                "metrics": {"source_count": 1, "rank": rank},
            }
            continue

        if current is None:
            continue

        sm = source_re.match(line)
        if sm:
            rest = sm.group(1).strip()
            ts_m = re.search(r"最新进展\s+(\d{2}-\d{2}\s+\d{2}:\d{2})", rest)
            if ts_m:
                current["published_at"] = ts_m.group(1)
            cnt_m = re.search(r"（(\d+)\s*个）", rest)
            src_count = int(cnt_m.group(1)) if cnt_m else 1
            src_part = re.split(r"（\d+\s*个）|\s+·\s+最新进展", rest)[0].strip()
            current["source_name"] = sanitize_text(src_part, max_len=72)
            current["metrics"]["source_count"] = src_count
            tier, tier_label = classify_tier(src_part, "aihot_hot", current["title"], float(src_count))
            current["tier"] = tier
            current["tier_label"] = tier_label
            continue

        stm = story_re.match(line)
        if stm:
            current["story_api_url"] = stm.group(1).strip()

    flush()
    return items


def is_hn_ai_story(title: str, url: str = "") -> bool:
    """Check whether a Hacker News story is AI/LLM/Agent/Coding relevant."""
    return bool(HN_AI_REGEX.search(f"{title} {url}"))


def fetch_hn_ai_stories(
    proxy_url: Optional[str] = None,
    timeout: float = 12.0,
    max_scan: int = 55,
    max_items: int = 12,
    fetcher: Callable[..., str] = fetch_url_text,
) -> List[Dict[str, Any]]:
    """Fetch Hacker News top stories and filter for AI/LLM/Agent topics."""
    raw_ids = fetcher(HN_TOPSTORIES_URL, timeout=timeout, proxy_url=proxy_url)
    story_ids = json.loads(raw_ids)[:max_scan]

    def _get_one(sid: int) -> Optional[Dict[str, Any]]:
        try:
            txt = fetcher(HN_ITEM_URL.format(item_id=sid), timeout=min(timeout, 8.0), proxy_url=proxy_url)
            return json.loads(txt)
        except Exception:
            return None

    stories: List[Dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(_get_one, sid) for sid in story_ids]
        for fut in concurrent.futures.as_completed(futures):
            data = fut.result()
            if not data or data.get("type") != "story" or data.get("deleted") or data.get("dead"):
                continue
            title = sanitize_text(str(data.get("title", "")), max_len=220)
            url = str(data.get("url") or f"https://news.ycombinator.com/item?id={data['id']}")
            if not title or not is_hn_ai_story(title, url):
                continue

            pts = int(data.get("score") or 0)
            comments = int(data.get("descendants") or 0)
            author = sanitize_text(str(data.get("by") or "hn"), max_len=40)
            ts_unix = int(data.get("time") or 0)
            pub_str = (
                dt.datetime.fromtimestamp(ts_unix).strftime("%m-%d %H:%M")
                if ts_unix > 0
                else ""
            )
            host = urllib.parse.urlparse(url).netloc.replace("www.", "")
            base_heat = min(92, max(45, int(45 + min(pts, 400) * 0.1 + min(comments, 200) * 0.05)))
            tier, tier_label = classify_tier(f"Hacker News {host}", "hackernews", title, float(pts))
            hn_discuss = f"https://news.ycombinator.com/item?id={data['id']}"

            stories.append(
                {
                    "id": make_item_id("hackernews", url, title),
                    "title": title,
                    "raw_title": title,
                    "summary": f"Hacker News 热议（{pts} 赞 · {comments} 条讨论 · 来源 {host or 'HN'}），由 {author} 分享。",
                    "source_url": url,
                    "source_name": f"Hacker News · {host}" if host else "Hacker News",
                    "channel": "hackernews",
                    "channel_label": "Hacker News AI",
                    "wall_group": "hn_github",
                    "category": "HN 社区热帖",
                    "tier": tier,
                    "tier_label": tier_label,
                    "published_at": pub_str,
                    "base_heat": base_heat,
                    "is_headline": False,
                    "related": [{"title": f"HN 原帖讨论（{comments} 评论）", "url": hn_discuss}]
                    if url != hn_discuss
                    else [],
                    "metrics": {"points": pts, "comments": comments},
                }
            )

    stories.sort(key=lambda x: (x["metrics"].get("points", 0), x["metrics"].get("comments", 0)), reverse=True)
    return stories[:max_items]


def _github_headers() -> Dict[str, str]:
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _repo_to_item(repo: Dict[str, Any], curated: bool = False) -> Dict[str, Any]:
    full_name = sanitize_text(str(repo.get("full_name", "")), max_len=100)
    desc = sanitize_text(str(repo.get("description") or "活跃开源 AI / Agent 仓库"), max_len=240)
    stars = int(repo.get("stargazers_count") or 0)
    forks = int(repo.get("forks_count") or 0)
    lang = sanitize_text(str(repo.get("language") or "Multi"), max_len=30)
    pushed = str(repo.get("pushed_at") or "")[:10]
    url = str(repo.get("html_url") or f"https://github.com/{full_name}")
    topics = [str(t) for t in (repo.get("topics") or [])[:6]]

    base_heat = min(90, max(54, int(52 + min(stars, 80000) / 2200 + (8 if curated else 0))))
    tier, tier_label = classify_tier(full_name, "github", desc, float(stars))
    star_label = f"{stars / 1000:.1f}k" if stars >= 1000 else str(stars)

    return {
        "id": make_item_id("github", url, full_name),
        "title": f"{full_name}（{star_label}★ · {lang}）",
        "raw_title": full_name,
        "summary": f"{desc}（近期更新 {pushed or '活跃'} · {forks} Forks"
        + (f" · 标签: {', '.join(topics[:4])}" if topics else "")
        + "）",
        "source_url": url,
        "source_name": "GitHub 重点追踪" if curated else "GitHub AI 趋势",
        "channel": "github",
        "channel_label": "GitHub 开源趋势",
        "wall_group": "hn_github",
        "category": "开源项目",
        "tier": tier,
        "tier_label": tier_label,
        "published_at": pushed,
        "base_heat": base_heat,
        "is_headline": False,
        "related": [],
        "metrics": {"stars": stars, "forks": forks, "language": lang, "curated": curated},
    }


def fetch_github_ai_repos(
    proxy_url: Optional[str] = None,
    timeout: float = 12.0,
    fetcher: Callable[..., str] = fetch_url_text,
) -> List[Dict[str, Any]]:
    """Fetch curated AI/Agent repositories + trending AI Agent search results."""
    headers = _github_headers()
    seen: set[str] = set()
    items: List[Dict[str, Any]] = []

    def _fetch_repo(repo_slug: str) -> Optional[Dict[str, Any]]:
        try:
            txt = fetcher(
                GITHUB_REPO_URL.format(repo=repo_slug),
                timeout=timeout,
                proxy_url=proxy_url,
                extra_headers=headers,
            )
            return json.loads(txt)
        except Exception:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        fut_map = {pool.submit(_fetch_repo, slug): slug for slug in CURATED_GITHUB_REPOS}
        for fut in concurrent.futures.as_completed(fut_map):
            data = fut.result()
            if data and data.get("full_name"):
                fn = data["full_name"].lower()
                if fn not in seen:
                    seen.add(fn)
                    items.append(_repo_to_item(data, curated=True))

    # Best-effort extra trending repos via GitHub Search API
    try:
        search_txt = fetcher(
            GITHUB_SEARCH_URL,
            timeout=timeout,
            proxy_url=proxy_url,
            extra_headers=headers,
        )
        search_data = json.loads(search_txt)
        for repo in search_data.get("items", [])[:6]:
            fn = str(repo.get("full_name") or "").lower()
            if fn and fn not in seen:
                seen.add(fn)
                items.append(_repo_to_item(repo, curated=False))
    except Exception:
        pass

    items.sort(
        key=lambda x: (1 if x["metrics"].get("curated") else 0, x["metrics"].get("stars", 0)),
        reverse=True,
    )
    return items


def normalize_title_for_dedup(title: str) -> str:
    """Normalize Chinese & English title for fuzzy deduplication."""
    t = (title or "").lower()
    # Remove GitHub star suffix like （12.1k★ · python）
    t = re.sub(r"（[^）]*★[^）]*）", "", t)
    # Collapse punctuation & whitespace
    t = re.sub(r"[\s\-_·•:：,，.。!！?？\"'“”‘’()（）\[\]【】/\\|]+", "", t)
    return t


def titles_are_similar(title_a: str, title_b: str, threshold: float = 0.72) -> bool:
    """Return True if two titles refer to the same event."""
    na = normalize_title_for_dedup(title_a)
    nb = normalize_title_for_dedup(title_b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if min(len(na), len(nb)) >= 10 and (na in nb or nb in na):
        if min(len(na), len(nb)) / max(len(na), len(nb)) >= 0.55:
            return True
    ratio = SequenceMatcher(None, na, nb).ratio()
    if ratio >= threshold:
        return True
    # Character bigram Jaccard catches reordered Chinese headlines cleanly
    if len(na) >= 8 and len(nb) >= 8:
        ba = {na[i : i + 2] for i in range(len(na) - 1)}
        bb = {nb[i : i + 2] for i in range(len(nb) - 1)}
        inter = len(ba & bb)
        union = len(ba | bb)
        if union > 0 and (inter / union) >= 0.58:
            return True
    return False


def match_watch_keywords(item: Dict[str, Any], watch_tags: List[str]) -> List[str]:
    """Return list of watch_tags matching item's title/summary/source/category."""
    haystack = " ".join(
        [
            str(item.get("title", "")),
            str(item.get("raw_title", "")),
            str(item.get("summary", "")),
            str(item.get("source_name", "")),
            str(item.get("category", "")),
        ]
    ).lower()

    matched: List[str] = []
    for tag in watch_tags:
        clean_tag = tag.strip()
        if not clean_tag:
            continue
        key = clean_tag.lower()
        candidates = WATCH_TAG_SYNONYMS.get(key, [key])
        hit = False
        for cand in candidates:
            c = cand.lower()
            if re.fullmatch(r"[a-z0-9\-]+", c) and len(c) <= 4:
                if re.search(rf"\b{re.escape(c)}\b", haystack):
                    hit = True
                    break
            else:
                if c in haystack:
                    hit = True
                    break
        if hit and clean_tag not in matched:
            matched.append(clean_tag)
    return matched


def score_items(items: List[Dict[str, Any]], watch_tags: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Apply noise detection and personal keyword radar scoring."""
    tags = watch_tags if watch_tags is not None else DEFAULT_WATCH_TAGS
    tier_bonus_map = {"T1": 10, "T1.5": 5, "T2": 0}
    scored: List[Dict[str, Any]] = []

    for item in items:
        copy = dict(item)
        is_noise, noise_reason = detect_noise(copy)
        matched = match_watch_keywords(copy, tags)
        base_heat = int(copy.get("base_heat", 60))
        tier_bonus = tier_bonus_map.get(copy.get("tier", "T2"), 0)
        keyword_boost = min(24, len(matched) * 10)
        noise_penalty = -30 if is_noise else 0
        radar_score = max(10, min(99, base_heat + tier_bonus + keyword_boost + noise_penalty))

        copy["is_noise"] = is_noise
        copy["noise_reason"] = noise_reason
        copy["matched_keywords"] = matched
        copy["radar_boost"] = keyword_boost
        copy["radar_score"] = radar_score
        scored.append(copy)

    return scored


def deduplicate_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Cross-source title deduplication preserving richest summary & multi-source attribution."""
    tier_rank = {"T1": 3, "T1.5": 2, "T2": 1}
    merged: List[Dict[str, Any]] = []

    for item in items:
        matched_existing: Optional[Dict[str, Any]] = None
        for existing in merged:
            if existing["source_url"] == item["source_url"] or titles_are_similar(
                existing["title"], item["title"]
            ):
                matched_existing = existing
                break

        if matched_existing is None:
            copy = dict(item)
            copy["channels"] = [copy["channel"]]
            copy["wall_groups"] = [copy["wall_group"]]
            copy["merged_count"] = 1
            copy["also_in"] = []
            merged.append(copy)
        else:
            matched_existing["merged_count"] += 1
            if item["channel"] not in matched_existing["channels"]:
                matched_existing["channels"].append(item["channel"])
            if item["wall_group"] not in matched_existing["wall_groups"]:
                matched_existing["wall_groups"].append(item["wall_group"])
            if item["channel_label"] not in matched_existing["also_in"] and (
                item["channel_label"] != matched_existing["channel_label"]
            ):
                matched_existing["also_in"].append(item["channel_label"])

            # Prefer richer summary (longer non-boilerplate summary)
            cur_sum = matched_existing.get("summary", "")
            new_sum = item.get("summary", "")
            if len(new_sum) > len(cur_sum) + 12 and "AIHOT 实时热点第" not in new_sum:
                matched_existing["summary"] = new_sum

            # Keep higher tier & higher heat/radar score
            if tier_rank.get(item.get("tier", "T2"), 1) > tier_rank.get(
                matched_existing.get("tier", "T2"), 1
            ):
                matched_existing["tier"] = item["tier"]
                matched_existing["tier_label"] = item["tier_label"]

            matched_existing["base_heat"] = max(
                int(matched_existing.get("base_heat", 0)), int(item.get("base_heat", 0))
            )
            matched_existing["radar_score"] = min(
                99,
                max(int(matched_existing.get("radar_score", 0)), int(item.get("radar_score", 0))) + 3,
            )
            if item.get("is_headline"):
                matched_existing["is_headline"] = True
            for kw in item.get("matched_keywords", []):
                if kw not in matched_existing["matched_keywords"]:
                    matched_existing["matched_keywords"].append(kw)
            # Keep non-noise if either source is non-noise
            if not item.get("is_noise"):
                matched_existing["is_noise"] = False
                matched_existing["noise_reason"] = ""

    merged.sort(
        key=lambda x: (
            1 if x.get("is_headline") else 0,
            0 if x.get("is_noise") else 1,
            x.get("radar_score", 0),
            x.get("base_heat", 0),
        ),
        reverse=True,
    )
    return merged


def export_obsidian_markdown(
    items: List[Dict[str, Any]],
    date_label: Optional[str] = None,
    watch_tags: Optional[List[str]] = None,
    title: Optional[str] = None,
) -> str:
    """Render selected items as an Obsidian-ready answer-first Markdown digest."""
    today = date_label or dt.date.today().isoformat()
    heading = title or f"AI 热点每日简报 · {today}"
    tags_list = watch_tags or DEFAULT_WATCH_TAGS

    lines: List[str] = [
        "---",
        f'title: "{heading}"',
        f"date: {today}",
        "tags: [AI热点, 每日简报, AIHOT雷达]",
        f"count: {len(items)}",
        "---",
        "",
        f"# {heading}",
        "",
        f"> 生成时间：{dt.datetime.now().strftime('%Y-%m-%d %H:%M')} · 收录 **{len(items)}** 条精选情报 · 雷达关注词：{' / '.join(tags_list)}",
        "",
    ]

    if not items:
        lines.append("暂无选中的情报条目。")
        return "\n".join(lines) + "\n"

    lines.append("## 核心速览（结论先行）")
    lines.append("")
    for idx, it in enumerate(items, 1):
        tier_label = it.get("tier_label") or it.get("tier") or "T2"
        src = it.get("source_name") or it.get("channel_label") or "来源"
        kws = it.get("matched_keywords") or []
        kw_str = f" · 命中：`{'`, `'.join(kws)}`" if kws else ""
        lines.append(f"### {idx}. {it['title']}")
        lines.append(
            f"- **分级**：`{tier_label}` · **雷达分**：`{it.get('radar_score', it.get('base_heat', 70))}` · **来源**：{src}{kw_str}"
        )
        if it.get("summary"):
            lines.append(f"- **要点**：{it['summary']}")
        lines.append(f"- **原文**：[{it['source_url']}]({it['source_url']})")
        lines.append("")

    lines.append("---")
    lines.append("*由「我的个人 AI 热点雷达站 (my-aihot-radar)」自动整理导出，重要事实请以原文链接为准。*")
    return "\n".join(lines) + "\n"


def collect_all(
    proxy_url: Optional[str] = None,
    timeout: float = 12.0,
    watch_tags: Optional[List[str]] = None,
    fetcher: Callable[..., str] = fetch_url_text,
) -> Dict[str, Any]:
    """Collect from all configured sources with per-source fault isolation."""
    resolved_proxy = proxy_url if proxy_url is not None else detect_proxy_url()
    tags = watch_tags if watch_tags is not None else list(DEFAULT_WATCH_TAGS)
    now = dt.datetime.now()
    date_label = now.strftime("%Y-%m-%d")

    source_status: Dict[str, Dict[str, Any]] = {}
    raw_wall_items: Dict[str, List[Dict[str, Any]]] = {
        "aihot_daily": [],
        "aihot_hot": [],
        "hn_github": [],
    }
    headline = ""
    all_raw_items: List[Dict[str, Any]] = []

    def _run_source(key: str, label: str, fn: Callable[[], Any]) -> Any:
        t0 = time.monotonic()
        try:
            res = fn()
            ms = int((time.monotonic() - t0) * 1000)
            count = len(res[1]) if isinstance(res, tuple) else len(res)
            source_status[key] = {
                "label": label,
                "ok": True,
                "count": count,
                "latency_ms": ms,
                "error": "",
            }
            return res
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            source_status[key] = {
                "label": label,
                "ok": False,
                "count": 0,
                "latency_ms": ms,
                "error": str(exc)[:180],
            }
            return ("", []) if key == "aihot_daily" else []

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        f_daily = pool.submit(
            _run_source,
            "aihot_daily",
            "AIHOT 日报",
            lambda: parse_aihot_daily(
                fetcher(AIHOT_DAILY_URL, timeout=timeout, proxy_url=resolved_proxy),
                fetched_date=date_label,
            ),
        )
        f_hot = pool.submit(
            _run_source,
            "aihot_hot",
            "AIHOT 热点",
            lambda: parse_aihot_hot(
                fetcher(AIHOT_HOT_URL, timeout=timeout, proxy_url=resolved_proxy)
            ),
        )
        f_hn = pool.submit(
            _run_source,
            "hackernews",
            "Hacker News",
            lambda: fetch_hn_ai_stories(
                proxy_url=resolved_proxy, timeout=timeout, fetcher=fetcher
            ),
        )
        f_gh = pool.submit(
            _run_source,
            "github",
            "GitHub 开源",
            lambda: fetch_github_ai_repos(
                proxy_url=resolved_proxy, timeout=timeout, fetcher=fetcher
            ),
        )

        daily_res = f_daily.result()
        headline, daily_items = daily_res if isinstance(daily_res, tuple) else ("", [])
        hot_items = f_hot.result()
        hn_items = f_hn.result()
        gh_items = f_gh.result()

    scored_daily = score_items(daily_items, tags)
    scored_hot = score_items(hot_items, tags)
    scored_hn = score_items(hn_items, tags)
    scored_gh = score_items(gh_items, tags)

    raw_wall_items["aihot_daily"] = scored_daily
    raw_wall_items["aihot_hot"] = scored_hot
    # Interleave/combine HN & GitHub neatly for Column 3
    combined_hn_gh = sorted(
        scored_hn + scored_gh,
        key=lambda x: (0 if x.get("is_noise") else 1, x.get("radar_score", 0)),
        reverse=True,
    )
    raw_wall_items["hn_github"] = combined_hn_gh

    all_raw_items = scored_daily + scored_hot + scored_hn + scored_gh
    deduped_items = deduplicate_items(all_raw_items)

    if not headline and deduped_items:
        headline = deduped_items[0]["title"]

    ok_sources = sum(1 for st in source_status.values() if st["ok"])
    noise_count = sum(1 for it in deduped_items if it.get("is_noise"))
    radar_hits = sum(1 for it in deduped_items if it.get("matched_keywords"))

    return {
        "schema_version": 1,
        "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "generated_at_iso": now.isoformat(timespec="seconds"),
        "date_label": date_label,
        "headline": headline,
        "default_watch_tags": list(DEFAULT_WATCH_TAGS),
        "meta": {
            "app_name": "我的个人 AI 热点雷达站",
            "aihot_home_url": AIHOT_HOME_URL,
            "proxy_used": bool(resolved_proxy),
            "raw_total": len(all_raw_items),
            "deduped_total": len(deduped_items),
            "merged_duplicates": max(0, len(all_raw_items) - len(deduped_items)),
            "noise_count": noise_count,
            "radar_hit_count": radar_hits,
            "sources_ok": ok_sources,
            "sources_total": len(source_status),
        },
        "sources": source_status,
        "items": deduped_items,
        "wall": raw_wall_items,
    }


def save_snapshot(snapshot: Dict[str, Any], path: Path = SNAPSHOT_PATH) -> Path:
    """Atomically write snapshot JSON to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)
    return path


def load_snapshot(path: Path = SNAPSHOT_PATH) -> Optional[Dict[str, Any]]:
    """Load cached snapshot JSON if it exists and is valid."""
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def refresh_snapshot(
    path: Path = SNAPSHOT_PATH,
    proxy_url: Optional[str] = None,
    timeout: float = 12.0,
) -> Dict[str, Any]:
    """Fetch fresh data from all sources; preserve prior snapshot if all sources fail."""
    fresh = collect_all(proxy_url=proxy_url, timeout=timeout)
    if fresh["meta"]["deduped_total"] == 0:
        existing = load_snapshot(path)
        if existing and existing.get("items"):
            existing["meta"]["fallback_used"] = True
            existing["meta"]["last_refresh_attempt"] = fresh["generated_at"]
            existing["sources"] = fresh["sources"]
            return existing
    save_snapshot(fresh, path)
    return fresh


if __name__ == "__main__":
    snap = refresh_snapshot()
    print(
        json.dumps(
            {
                "generated_at": snap["generated_at"],
                "headline": snap["headline"],
                "meta": snap["meta"],
                "sources": snap["sources"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
