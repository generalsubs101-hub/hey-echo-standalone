"""Web lookup for brains without a built-in search (Gemini, Ollama, others): free Bing search + page reading.
Claude uses Anthropic's own web search tool instead."""
import html
import re

import requests

def real_url(u):
    """Bing wraps links as /ck/a?...&u=a1<base64>; unwrap to the real address."""
    import base64
    m = re.search(r"[?&]u=a1([^&]+)", u)
    if not m:
        return u
    b = m.group(1)
    try:
        return base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)).decode()
    except Exception:
        return u


UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HeyEcho/1.0"}


def search(query, n=6):
    """Bing results page (free, no key): titles, links and snippets."""
    r = requests.get("https://www.bing.com/search", params={"q": query, "setlang": "en"}, headers=UA, timeout=20)
    r.raise_for_status()
    clean = lambda s: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()
    out = []
    for block in r.text.split('<li class="b_algo"')[1:]:   # one chunk per result (results nest their own lists)
        a = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        p = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        if a:
            out.append(f"- {clean(a.group(2))}\n  {real_url(html.unescape(a.group(1)))}\n  {clean(p.group(1)) if p else ''}")
        if len(out) >= n:
            break
    return "\n".join(out) or "no results"


def read_page(url, limit=6000):
    r = requests.get(url, headers=UA, timeout=20)
    r.raise_for_status()
    t = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", r.text)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit] or "empty page"
