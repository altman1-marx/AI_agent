#!/usr/bin/env python3
"""Search Shanghai jobs that match a resume profile and salary rules.

The script uses public search result pages plus best-effort page fetching.
Chinese recruiting sites often use anti-bot controls, so the output keeps
source URLs and snippets even when a detail page cannot be fully parsed.
"""

from __future__ import annotations

import argparse
import base64
import csv
import datetime as dt
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)


@dataclass
class Job:
    title: str
    company: str
    url: str
    source: str
    snippet: str = ""
    location: str = ""
    salary_text: str = ""
    company_type: str = "private"
    match_score: int = 0
    matched_keywords: list[str] = field(default_factory=list)
    salary_min_k: float | None = None
    salary_max_k: float | None = None
    passed_salary_rule: bool = False
    notes: str = ""


class SearchError(RuntimeError):
    pass


def load_config(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def fetch_url(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def strip_tags(value: str) -> str:
    value = re.sub(r"<script[\s\S]*?</script>", " ", value, flags=re.I)
    value = re.sub(r"<style[\s\S]*?</style>", " ", value, flags=re.I)
    value = re.sub(r"<[^>]+>", " ", value)
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def clean_link(url: str) -> str:
    if url.startswith("//"):
        url = "https:" + url
    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.query)
    if "uddg" in qs and qs["uddg"]:
        return qs["uddg"][0]
    if "u" in qs and qs["u"]:
        value = qs["u"][0]
        if value.startswith("a1"):
            encoded = value[2:]
            padding = "=" * (-len(encoded) % 4)
            try:
                return base64.urlsafe_b64decode(encoded + padding).decode("utf-8", errors="replace")
            except Exception:
                return value
        return value
    if parsed.netloc.endswith("bing.com") and parsed.path.startswith("/ck/a"):
        return url
    return url


def duckduckgo_search(query: str, count: int) -> list[tuple[str, str, str]]:
    params = urllib.parse.urlencode({"q": query})
    url = f"https://duckduckgo.com/html/?{params}"
    try:
        page = fetch_url(url)
    except Exception as exc:
        raise SearchError(f"DuckDuckGo search failed for query: {query}: {exc}") from exc

    results: list[tuple[str, str, str]] = []
    blocks = re.findall(r"<div class=\"result results_links[\s\S]*?</div>\s*</div>", page, flags=re.I)
    if not blocks:
        blocks = re.findall(r"<a rel=\"nofollow\" class=\"result__a\"[\s\S]*?</a>[\s\S]*?(?=<a rel=\"nofollow\" class=\"result__a\"|</body>)", page, flags=re.I)
    for block in blocks:
        link_match = re.search(r"<a[^>]+class=\"result__a\"[^>]+href=\"([^\"]+)\"[^>]*>([\s\S]*?)</a>", block, re.I)
        if not link_match:
            continue
        link = clean_link(html.unescape(link_match.group(1)))
        title = strip_tags(link_match.group(2))
        snippet_match = re.search(r"<a[^>]+class=\"result__snippet\"[^>]*>([\s\S]*?)</a>", block, re.I)
        if not snippet_match:
            snippet_match = re.search(r"<div[^>]+class=\"result__snippet\"[^>]*>([\s\S]*?)</div>", block, re.I)
        snippet = strip_tags(snippet_match.group(1)) if snippet_match else ""
        if title and link:
            results.append((title, link, snippet))
            if len(results) >= count:
                break
    return results


def bing_search(query: str, count: int) -> list[tuple[str, str, str]]:
    params = urllib.parse.urlencode({"q": query, "count": count, "setlang": "zh-CN"})
    url = f"https://www.bing.com/search?{params}"
    try:
        page = fetch_url(url)
    except Exception as exc:
        raise SearchError(f"Bing search failed for query: {query}: {exc}") from exc

    results: list[tuple[str, str, str]] = []
    blocks = re.findall(r"<li class=\"b_algo\"[\s\S]*?</li>", page, flags=re.I)
    for block in blocks:
        link_match = re.search(r"<h2[^>]*>\s*<a[^>]+href=\"([^\"]+)\"[^>]*>([\s\S]*?)</a>", block, re.I)
        if not link_match:
            continue
        link = clean_link(html.unescape(link_match.group(1)))
        title = strip_tags(link_match.group(2))
        snippet_match = re.search(r"<p[^>]*>([\s\S]*?)</p>", block, re.I)
        snippet = strip_tags(snippet_match.group(1)) if snippet_match else ""
        if title and link:
            results.append((title, link, snippet))
    return results


def search_web(query: str, count: int, engine: str) -> list[tuple[str, str, str]]:
    engines = ["duckduckgo", "bing"] if engine == "auto" else [engine]
    last_error: SearchError | None = None
    for name in engines:
        try:
            if name == "duckduckgo":
                results = duckduckgo_search(query, count)
            elif name == "bing":
                results = bing_search(query, count)
            else:
                raise SearchError(f"Unsupported search engine: {name}")
            if results:
                return results
        except SearchError as exc:
            last_error = exc
    if last_error:
        raise last_error
    return []


def build_queries(config: dict, max_queries: int) -> list[str]:
    location = config["location"]
    roles = config["target_roles"]
    sites = config["job_sites"]
    extras = " ".join(config.get("query_extra_terms", []))
    queries: list[str] = []
    for role in roles:
        queries.append(f"{location} {role} {extras}")
        for site in sites:
            queries.append(f"site:{site} {location} {role} 招聘 薪资")
    return queries[:max_queries]


def source_from_url(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    host = host.replace("www.", "").replace("m.", "")
    return host or "unknown"


def guess_company(title: str, snippet: str) -> str:
    text = f"{title} {snippet}"
    patterns = [
        r"at\s+([^|-]+)",
        r"招聘[：: ]*([^|，, -]+)",
        r"([^|，, -]{2,20})(?:招聘|急招|直聘)",
        r"([^|，, -]{2,20})(?:数据|风控|算法|机器学习)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            company = match.group(1).strip()
            company = re.sub(r"^(上海|北京|深圳|广州)", "", company)
            if 2 <= len(company) <= 30:
                return company
    return "待确认"


def infer_company_type(company: str, text: str, overrides: dict[str, str]) -> str:
    for key, value in overrides.items():
        if key.lower() in f"{company} {text}".lower():
            return value
    if re.search(r"外企|欧美|日企|跨国|foreign|global|inc\.|ltd\.", text, re.I):
        return "foreign"
    if re.search(r"国企|央企|事业单位|研究所|大学|医院|政府", text):
        return "state_or_institution"
    return "private"


def parse_salary(text: str) -> tuple[str, float | None, float | None]:
    normalized = text.replace("Ｋ", "K").replace("ｋ", "K").replace("－", "-").replace("—", "-")
    patterns = [
        r"(\d+(?:\.\d+)?)\s*[-~到至]\s*(\d+(?:\.\d+)?)\s*[Kk]",
        r"(\d+(?:\.\d+)?)\s*[Kk]\s*[-~到至]\s*(\d+(?:\.\d+)?)\s*[Kk]",
        r"(\d+(?:\.\d+)?)\s*万\s*[-~到至]\s*(\d+(?:\.\d+)?)\s*万",
        r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*千",
        r"月薪\s*(\d+(?:\.\d+)?)\s*万",
    ]
    for pattern in patterns:
        match = re.search(pattern, normalized, re.I)
        if not match:
            continue
        if "万" in match.group(0):
            low = float(match.group(1)) * 10
            high = float(match.group(2)) * 10 if match.lastindex and match.lastindex >= 2 else low
        elif "千" in match.group(0):
            low = float(match.group(1))
            high = float(match.group(2))
        else:
            low = float(match.group(1))
            high = float(match.group(2))
        return match.group(0), low, high

    single = re.search(r"(\d+(?:\.\d+)?)\s*[Kk]\+?", normalized)
    if single:
        value = float(single.group(1))
        return single.group(0), value, None
    return "", None, None


def score_job(text: str, keywords: Iterable[str]) -> tuple[int, list[str]]:
    matched: list[str] = []
    text_lower = text.lower()
    for keyword in keywords:
        if keyword.lower() in text_lower:
            matched.append(keyword)
    return len(matched), matched


def passes_salary(job: Job, rules: dict) -> bool:
    if job.salary_min_k is None:
        return False
    threshold = rules["private_min_k"]
    if job.company_type in {"foreign", "state", "institution", "state_or_institution"}:
        threshold = rules["foreign_state_institution_min_k"]
    return job.salary_min_k >= threshold or (job.salary_max_k is not None and job.salary_max_k >= threshold)


def enrich_job(title: str, url: str, snippet: str, config: dict, fetch_details: bool) -> Job:
    detail_text = ""
    notes = ""
    if fetch_details:
        try:
            page = fetch_url(url, timeout=12)
            detail_text = strip_tags(page)
            time.sleep(0.2)
        except Exception as exc:
            notes = f"详情页抓取失败，已保留搜索摘要：{exc.__class__.__name__}"
    all_text = f"{title} {snippet} {detail_text}"
    salary_text, low, high = parse_salary(all_text)
    company = guess_company(title, snippet)
    company_type = infer_company_type(company, all_text, config.get("company_type_overrides", {}))
    score, matched = score_job(all_text, config["skill_keywords"])
    location = config["location"] if config["location"] in all_text else ""
    job = Job(
        title=title,
        company=company,
        url=url,
        source=source_from_url(url),
        snippet=snippet,
        location=location,
        salary_text=salary_text,
        company_type=company_type,
        match_score=score,
        matched_keywords=matched,
        salary_min_k=low,
        salary_max_k=high,
        notes=notes,
    )
    job.passed_salary_rule = passes_salary(job, config["salary_rules"])
    return job


def collect_jobs(config: dict, max_queries: int, per_query: int, fetch_details: bool, engine: str) -> list[Job]:
    seen: set[str] = set()
    jobs: list[Job] = []
    for index, query in enumerate(build_queries(config, max_queries), 1):
        print(f"[{index}/{max_queries}] {query}", file=sys.stderr)
        try:
            results = search_web(query, per_query, engine)
        except SearchError as exc:
            print(f"  warning: {exc}", file=sys.stderr)
            continue
        for title, url, snippet in results:
            if url in seen:
                continue
            seen.add(url)
            job = enrich_job(title, url, snippet, config, fetch_details=fetch_details)
            jobs.append(job)
        time.sleep(0.6)
    jobs.sort(key=lambda j: (j.passed_salary_rule, j.match_score, j.salary_min_k or 0), reverse=True)
    return jobs


def write_markdown(path: Path, jobs: list[Job], config: dict) -> None:
    today = dt.date.today().isoformat()
    lines = [
        f"# 上海岗位自动搜索清单 - {config['candidate_name']}",
        "",
        f"生成日期：{today}",
        "",
        "## 筛选规则",
        "",
        f"- 地点：{config['location']}",
        f"- 私企薪资门槛：{config['salary_rules']['private_min_k']}K/月以上",
        f"- 国企、外企、事业单位薪资门槛：{config['salary_rules']['foreign_state_institution_min_k']}K/月以上",
        "- 说明：招聘网站页面可能存在反爬或动态渲染，无法抓取详情时会保留搜索摘要和原始链接。",
        "",
        "## 符合薪资规则或高度疑似符合的岗位",
        "",
        "| 序号 | 岗位 | 公司 | 性质 | 薪资 | 匹配分 | 关键词 | 来源 | 链接 | 备注 |",
        "|---:|---|---|---|---|---:|---|---|---|---|",
    ]
    selected = [j for j in jobs if j.passed_salary_rule]
    if not selected:
        lines.append("| - | 暂无自动确认符合薪资规则的岗位 | - | - | - | - | - | - | - | 可增加查询数量或手动打开候选链接确认 |")
    for idx, job in enumerate(selected, 1):
        lines.append(job_to_md_row(idx, job))

    lines.extend([
        "",
        "## 候选岗位（需人工确认薪资或详情）",
        "",
        "| 序号 | 岗位 | 公司 | 性质 | 薪资 | 匹配分 | 关键词 | 来源 | 链接 | 备注 |",
        "|---:|---|---|---|---|---:|---|---|---|---|",
    ])
    candidates = [j for j in jobs if not j.passed_salary_rule][:80]
    if not candidates:
        lines.append("| - | 暂无候选岗位 | - | - | - | - | - | - | - | - |")
    for idx, job in enumerate(candidates, 1):
        lines.append(job_to_md_row(idx, job))

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def escape_cell(value: str) -> str:
    value = value.replace("\n", " ").replace("|", "\\|")
    return value.strip()


def job_to_md_row(idx: int, job: Job) -> str:
    keywords = ", ".join(job.matched_keywords[:8])
    salary = job.salary_text or "待确认"
    notes = job.notes or job.snippet[:90]
    return (
        f"| {idx} | {escape_cell(job.title)} | {escape_cell(job.company)} | "
        f"{job.company_type} | {escape_cell(salary)} | {job.match_score} | "
        f"{escape_cell(keywords)} | {escape_cell(job.source)} | "
        f"[打开]({job.url}) | {escape_cell(notes)} |"
    )


def write_csv(path: Path, jobs: list[Job]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "title",
            "company",
            "company_type",
            "location",
            "salary_text",
            "salary_min_k",
            "salary_max_k",
            "passed_salary_rule",
            "match_score",
            "matched_keywords",
            "source",
            "url",
            "snippet",
            "notes",
        ])
        for job in jobs:
            writer.writerow([
                job.title,
                job.company,
                job.company_type,
                job.location,
                job.salary_text,
                job.salary_min_k,
                job.salary_max_k,
                job.passed_salary_rule,
                job.match_score,
                ";".join(job.matched_keywords),
                job.source,
                job.url,
                job.snippet,
                job.notes,
            ])


def main() -> int:
    parser = argparse.ArgumentParser(description="Search matching Shanghai jobs and generate reports.")
    parser.add_argument("--config", default="config.json", help="Path to config.json")
    parser.add_argument("--max-queries", type=int, default=48, help="Number of generated search queries to run")
    parser.add_argument("--per-query", type=int, default=8, help="Search results per query")
    parser.add_argument("--no-fetch-details", action="store_true", help="Do not open result pages; use snippets only")
    parser.add_argument("--engine", default="auto", choices=["auto", "duckduckgo", "bing"], help="Search engine")
    args = parser.parse_args()

    config_path = Path(args.config).resolve()
    config = load_config(config_path)
    output_dir = Path(config["output_dir"])
    output_dir.mkdir(parents=True, exist_ok=True)

    today = dt.date.today().isoformat()
    jobs = collect_jobs(
        config=config,
        max_queries=args.max_queries,
        per_query=args.per_query,
        fetch_details=not args.no_fetch_details,
        engine=args.engine,
    )

    md_path = output_dir / f"shanghai_jobs_auto_{today}.md"
    csv_path = output_dir / f"shanghai_jobs_auto_{today}.csv"
    write_markdown(md_path, jobs, config)
    write_csv(csv_path, jobs)

    print(f"Markdown: {md_path}")
    print(f"CSV: {csv_path}")
    print(f"Jobs collected: {len(jobs)}")
    print(f"Passed salary rule: {sum(1 for job in jobs if job.passed_salary_rule)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
