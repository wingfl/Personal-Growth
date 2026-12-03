"""联网检索（只用标准库）。

分析层需要知道「这个岗位在市场上到底要求什么」：本机已有的招聘样本只有几十条，
不足以代表市场。这里抓公开网页的标题与摘要，交给模型自己去判断，而不是替模型下结论。

后端可切换（环境变量 GROWTH_SEARCH_BACKEND）：
- so（默认）：360 搜索结果页，直接解析 HTML，国内直连可用；
- ddgs：本机 `ddgs api` 起的 HTTP 服务（GROWTH_DDGS_URL，默认 http://127.0.0.1:4479）；
- searxng：自建 SearXNG 的 JSON 接口（GROWTH_SEARXNG_URL，默认 http://127.0.0.1:8080）。
指定的后端拿不到结果时回退到 so，分析不会因为换后端而中断。

设计原则与其它接入层一致：
- 只用标准库（urllib + re + json），不引第三方依赖；
- 任何失败（超时、结构变化、被拦）都返回空列表，绝不抛给调用方；
- 只取标题/摘要/链接，不落原始 HTML，不进档案库，只进当次分析简报。
"""
import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
DEFAULT_TIMEOUT = 8
DEFAULT_LIMIT = 6
BACKENDS = ("so", "ddgs", "searxng")

_TAGS = re.compile(r"<[^>]+>")
# 明显没信息量的结果（聚合站、视频、问答旧帖）：留在简报里只会带偏模型
_NOISE = ("短视频", "高清在线观看", "大全", "视频大全", "图片大全")
_SPACES = re.compile(r"\s+")


def _clean(text, limit=220):
    text = _TAGS.sub("", text or "")
    text = html.unescape(text)
    text = _SPACES.sub(" ", text).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def _fetch(url, timeout):
    request = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "ignore")


def _parse(page, limit):
    """从 360 结果页抽 {title, summary, url}；结构变了就返回空，不猜。"""
    out = []
    for block in re.findall(r'<li class="res-list.*?</li>', page, re.S):
        head = re.search(r'<h3[^>]*>.*?<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not head:
            continue
        url = html.unescape(head.group(1))
        title = _clean(head.group(2), 80)
        summary = ""
        for pattern in (r'class="res-desc"[^>]*>(.*?)</p>', r'<p[^>]*>(.*?)</p>'):
            found = re.search(pattern, block, re.S)
            if found:
                summary = _clean(found.group(1))
                break
        if title and summary:
            out.append({"title": title, "summary": summary, "url": url})
        if len(out) >= limit:
            break
    return out


def _parse_json(payload, limit):
    """兼容 ddgs / searxng 两种 JSON：结果列表在 results，字段名各家不同。"""
    if isinstance(payload, dict):
        rows = payload.get("results")
        if rows is None:
            rows = payload.get("data") or payload.get("items")
    else:
        rows = payload
    if not isinstance(rows, list):
        return []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = _clean(row.get("title") or row.get("heading"), 80)
        summary = _clean(row.get("body") or row.get("content") or row.get("snippet")
                         or row.get("summary") or "", 220)
        url = str(row.get("href") or row.get("url") or row.get("link") or "")
        if title and summary:
            out.append({"title": title, "summary": summary, "url": url})
        if len(out) >= limit:
            break
    return out


def _base(env, default):
    return (os.environ.get(env, default) or default).rstrip("/")


def _so(query, limit, timeout):
    url = "https://www.so.com/s?q=" + urllib.parse.quote(query)
    return _parse(_fetch(url, timeout), limit)


def _ddgs(query, limit, timeout):
    """本机跑 `pip install ddgs[api]` 后 `ddgs api`（默认 4479 端口）即有 JSON 接口。"""
    url = "%s/search?q=%s&max_results=%d" % (
        _base("GROWTH_DDGS_URL", "http://127.0.0.1:4479"),
        urllib.parse.quote(query), limit)
    return _parse_json(json.loads(_fetch(url, timeout)), limit)


def _searxng(query, limit, timeout):
    url = "%s/search?q=%s&format=json&language=zh-CN" % (
        _base("GROWTH_SEARXNG_URL", "http://127.0.0.1:8080"),
        urllib.parse.quote(query))
    return _parse_json(json.loads(_fetch(url, timeout)), limit)


_BACKEND_FUNCS = {"so": _so, "ddgs": _ddgs, "searxng": _searxng}


def backend_order(backend=None):
    """先试用户指定的后端，拿不到再回退 so。"""
    want = (backend or os.environ.get("GROWTH_SEARCH_BACKEND", "so") or "so").strip().lower()
    if want not in _BACKEND_FUNCS:
        want = "so"
    return [want] if want == "so" else [want, "so"]


def _useful(row):
    """标题够长、摘要够实质、不是聚合站噪音，才算一条能用的参考。"""
    title = row.get("title") or ""
    summary = row.get("summary") or ""
    if len(title) < 8 or len(summary) < 40:
        return False
    return not any(word in title for word in _NOISE)


def search(query, limit=DEFAULT_LIMIT, timeout=DEFAULT_TIMEOUT, backend=None):
    """返回 [{title, summary, url}]；所有后端都失败返回 []。"""
    query = (query or "").strip()
    if not query:
        return []
    for name in backend_order(backend):
        try:
            rows = _BACKEND_FUNCS[name](query, limit, timeout)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError,
                ValueError, UnicodeDecodeError):
            continue
        rows = [row for row in rows if _useful(row)]
        if rows:
            return rows[:limit]
    return []


def search_many(queries, limit_each=4, timeout=DEFAULT_TIMEOUT, backend=None):
    """多条查询合并去重，总共最多 limit_each*len(queries) 条。"""
    seen, out = set(), []
    for query in queries or []:
        for row in search(query, limit=limit_each, timeout=timeout, backend=backend):
            key = row["title"][:40]
            if key in seen:
                continue
            seen.add(key)
            row["query"] = query
            out.append(row)
    return out


def capability_queries(tag, focus=(), limit=4):
    """检索词：问这个岗位「卡什么」，而不是笼统搜岗位名。

    focus 是模板里权重最高的几个维度名（用户研究/数据分析之类），
    带进去能问出更具体的门槛；不带也不影响。
    """
    tag = str(tag or "").strip()
    if not tag:
        return []
    out = ["%s 核心能力" % tag, "%s 岗位职责 能力要求" % tag,
           "%s 面试 重点考察" % tag]
    for name in focus or ():
        name = str(name or "").strip()
        if name:
            out.append("%s %s 要求" % (tag, name))
    return list(dict.fromkeys(out))[:limit]
