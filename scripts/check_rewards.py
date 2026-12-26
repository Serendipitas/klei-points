#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
科雷点别错过 · 每日新链接检查脚本（GitHub Actions 用，纯标准库）

做什么：
  抓取几个公开来源，提取 accounts.klei.com/link/<code> 形式的奖励链接，
  与 data/rewards.json 现有条目对比，只把「新 code」追加进去。

设计原则（精细版）：
  - 宁缺毋滥：code 严格校验（长度/字符集/占位符/截断），假链接不入库。
  - 永不崩溃：任何来源失败（网络/限流/解析）只记日志、跳过，退出码恒为 0，
    这样 Actions 不会因为某个站抽风就整天标红。
  - 只在有新增时写文件：无新增不改 rewards.json，Actions 也就不会产生空提交。
  - 幂等：重复运行结果一致（按 code 去重，大小写敏感——Klei code 区分大小写）。

用法：
  python3 scripts/check_rewards.py            # 正常运行（有新增才写文件）
  python3 scripts/check_rewards.py --dry-run  # 只报告，不写文件
  python3 scripts/check_rewards.py --offline  # 不联网，仅校验现有数据（测试用）
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT / "data" / "rewards.json"
SOURCES_FILE = ROOT / "data" / "sources.json"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
TIMEOUT = 20  # 秒；单来源超时不拖垮整轮

# ---------------------------------------------------------------------------
# code 提取与校验
# ---------------------------------------------------------------------------
# Klei 链接形如 https://accounts.klei.com/link/HappyHolidays2026
# code 字符集：字母数字、连字符、下划线；也可能是 UUID（36 位含连字符）。
# 注意：klei.gg/<code> 是营销短链（跳 Steam 特卖/商店），不是奖励链接，不能抓
LINK_RE = re.compile(r"accounts\.klei\.com/link/([A-Za-z0-9][A-Za-z0-9\-_]{2,80})")
CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-_]{2,80}$")
# 占位符/示例/截断残留：这些不是真 code
BAD_CODES = {
    "xxx", "xxxx", "code", "yourcode", "example", "placeholder",
    "link", "reward", "rewards", "null", "undefined", "test",
    # klei.gg 短链里的非奖励路径
    "currentupdate", "discord", "twitter", "youtube", "twitch",
    "steam", "newsletter", "shop", "store", "support", "forums",
}
# 形如 "abc..." 的截断、纯数字短串、连续重复字符，多为误抓
def is_valid_code(code: str) -> bool:
    """判断一个 code 是否像真的 Klei 奖励码。"""
    if not code or not CODE_RE.match(code):
        return False
    low = code.lower()
    if low in BAD_CODES:
        return False
    if len(code) < 4:                      # 太短，多半是截断
        return False
    if code.isdigit():                     # 纯数字不是奖励码
        return False
    if len(set(low)) <= 2 and len(code) >= 6:   # aaaaaa / ababab 式占位
        return False
    if code.endswith("-") or code.endswith("_"):
        return False
    return True


def extract_codes(text: str) -> list[str]:
    """从任意文本/HTML 中提取合法 code（保序去重）。"""
    if not text:
        return []
    # 先反转义 HTML 实体、去掉 URL 编码残留，避免 &amp; 之类干扰
    text = html.unescape(text)
    seen: dict[str, None] = {}
    for m in LINK_RE.finditer(text):
        code = m.group(1).rstrip("-_")
        if is_valid_code(code):
            seen.setdefault(code, None)
    return list(seen)


# ---------------------------------------------------------------------------
# 上下文解析：尽量猜 kind / amount / title，猜不到就留空，绝不编造
# ---------------------------------------------------------------------------
AMOUNT_PATTERNS = [
    # 1,000 Klei Points / 1000 points / 1000 科雷点
    (re.compile(r"([\d,]{2,7})\s*(?:klei\s*)?(?:points?|科雷点)", re.I), "points"),
    (re.compile(r"(?:points?|科雷点)\D{0,12}?([\d,]{2,7})", re.I), "points"),
    # 450 spools / 450 线轴
    (re.compile(r"([\d,]{2,7})\s*(?:spools?|线轴)", re.I), "spools"),
    (re.compile(r"(?:spools?|线轴)\D{0,12}?([\d,]{2,7})", re.I), "spools"),
]


def parse_amount_kind(context: str) -> tuple[str, int | None]:
    """从 code 附近的上下文里解析 (kind, amount)；解析不到返回 ('points', None)。"""
    if not context:
        return "points", None
    for pat, kind in AMOUNT_PATTERNS:
        m = pat.search(context)
        if m:
            try:
                amount = int(m.group(1).replace(",", ""))
            except ValueError:
                continue
            if 10 <= amount <= 100_000:    # 合理区间，过滤年份/日期误抓
                return kind, amount
    # 没数字时看关键词定 kind
    if re.search(r"spool|线轴", context, re.I):
        return "spools", None
    return "points", None


def context_around(text: str, code: str, radius: int = 220) -> str:
    """取 code 首次出现位置前后的文本片段，供解析 amount/title。"""
    idx = text.find(code)
    if idx < 0:
        return ""
    start = max(0, idx - radius)
    snippet = text[start: idx + len(code) + radius]
    snippet = re.sub(r"<[^>]+>", " ", snippet)          # 去 HTML 标签
    return re.sub(r"\s+", " ", html.unescape(snippet)).strip()


def guess_title(context: str, code: str) -> str:
    """标题：优先用上下文里像标题的短句，否则用 code 本身（不编造活动名）。"""
    # 形如 "Winter's Feast ... link/xxx" 时取 code 前最近的实词短语太不可靠，
    # 故只做保守处理：上下文含中文标题段时截取，否则回退 code。
    m = re.search(r"([\u4e00-\u9fff][\u4e00-\u9fffA-Za-z0-9 ·\-]{2,24})", context or "")
    if m and "科雷" not in m.group(1):
        return m.group(1).strip()
    return code


# ---------------------------------------------------------------------------
# 抓取层：每个来源独立失败、独立日志
# ---------------------------------------------------------------------------
def fetch(url: str, accept: str = "text/html,application/json") -> str | None:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT, "Accept": accept,
        "Accept-Language": "en,zh-CN;q=0.8",
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            return resp.read().decode(charset, errors="replace")
    except urllib.error.HTTPError as e:
        log(f"  ! HTTP {e.code} {url}（跳过）")
    except Exception as e:  # URLError / timeout / ssl 等，统一跳过
        log(f"  ! 抓取失败 {url}: {type(e).__name__}: {e}（跳过）")
    return None


def default_sources() -> list[dict]:
    """内置来源。可在 data/sources.json 里覆盖/追加（见 README）。"""
    return [
        {"name": "Klei 官方论坛", "type": "html",
         "url": "https://forums.kleientertainment.com/forum/65-dont-starve-together/"},
        # maxlength=0 = 全文（截断会把文末的奖励链接切掉，实测如此）；count=30 覆盖约半年
        {"name": "Steam 新闻 DST(322330)", "type": "steam",
         "url": "https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=322330&count=30&maxlength=0"},
        {"name": "Steam 新闻 DS(219740)", "type": "steam",
         "url": "https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=219740&count=20&maxlength=0"},
        {"name": "Steam 新闻 ONI(457140)", "type": "steam",
         "url": "https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=457140&count=20&maxlength=0"},
        # reddit.com 新版接口对脚本 403/429，old.reddit 可抓
        {"name": "Reddit r/dontstarve 搜索", "type": "html",
         "url": "https://old.reddit.com/r/dontstarve/search?q=klei+points+link&restrict_sr=on&sort=new"},
        {"name": "Reddit r/dontstarve 新帖", "type": "html",
         "url": "https://old.reddit.com/r/dontstarve/new/"},
        # Klei 官方 Bluesky（公开 API，无需登录）：特卖/活动类奖励常先发在这里
        {"name": "Klei 官方 Bluesky", "type": "html",
         "url": "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?actor=kleientertainment.bsky.social&limit=50"},
        # 社区汇总的当前有效链接表（只列现行链接，不含历史过期码）
        {"name": "GameMall 当前奖励汇总", "type": "html",
         "url": "https://www.gamemall.org/en/games/wiki-library/dont-starve/klei-rewards-f03ab8604741"},
        # Steam 社区指南（只列当前有效链接的那份；另一份混有上百条历史过期码，不接）
        {"name": "Steam 社区指南·当前链接", "type": "html",
         "url": "https://steamcommunity.com/sharedfiles/filedetails/?id=2815985329"},
        # 巴哈姆特饥荒版（本地实测 403，Actions 环境可能可达，抓不到自动跳过）
        {"name": "巴哈姆特饥荒版", "type": "html",
         "url": "https://forum.gamer.com.tw/B.php?bsn=23632"},
    ]


def load_sources() -> list[dict]:
    sources = default_sources()
    if SOURCES_FILE.exists():
        try:
            extra = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
            if isinstance(extra, list):
                sources += [s for s in extra if isinstance(s, dict) and s.get("url")]
                log(f"已加载自定义来源 {len(extra)} 个（data/sources.json）")
        except Exception as e:
            log(f"! sources.json 解析失败，忽略：{e}")
    return sources


RECENT_DAYS = 60  # 只看最近 60 天的内容：更早的码大概率已过期，别当新链接加进来


def _is_recent(epoch_seconds) -> bool:
    try:
        ts = float(epoch_seconds)
    except (TypeError, ValueError):
        return True  # 没日期信息时不误杀
    cutoff = dt.datetime.now(dt.timezone.utc).timestamp() - RECENT_DAYS * 86400
    return ts >= cutoff


def source_text(src: dict) -> str:
    """按来源类型把响应整理成可提取 code 的纯文本（带日期的来源做时效过滤）。"""
    raw = fetch(src["url"])
    if not raw:
        return ""
    kind = src.get("type", "html")
    try:
        if kind == "steam":
            items = json.loads(raw).get("appnews", {}).get("newsitems", [])
            items = [i for i in items if _is_recent(i.get("date"))]
            log(f"  Steam 新闻最近 {RECENT_DAYS} 天内 {len(items)} 条")
            return "\n".join(f"{i.get('title','')}\n{i.get('contents','')}" for i in items)
        if kind == "reddit":
            posts = json.loads(raw).get("data", {}).get("children", [])
            parts = []
            for p in posts:
                d = p.get("data", {})
                if not _is_recent(d.get("created_utc")):
                    continue
                parts.append(f"{d.get('title','')}\n{d.get('selftext','')}\n{d.get('url','')}")
            return "\n".join(parts)
    except Exception as e:
        log(f"  ! {src.get('name')} 解析失败：{e}（按原文提取）")
    return raw


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def log(msg: str) -> None:
    print(msg, flush=True)


def load_rewards() -> dict:
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    if not isinstance(data.get("rewards"), list):
        raise ValueError("rewards.json 结构异常：缺少 rewards 数组")
    return data


def find_new(existing_codes: set[str], found: list[dict]) -> list[dict]:
    """found: [{code, context, source}] -> 只保留新 code（保序去重）。"""
    new, seen = [], set()
    for item in found:
        code = item["code"]
        if code in existing_codes or code in seen:
            continue
        seen.add(code)
        new.append(item)
    return new


def build_entry(item: dict, today: str) -> dict:
    kind, amount = parse_amount_kind(item.get("context", ""))
    return {
        "code": item["code"],
        "title": guess_title(item.get("context", ""), item["code"]),
        "kind": kind,
        "amount": amount,
        "url": f"https://accounts.klei.com/link/{item['code']}",
        "note": "",
        "source": item.get("source", "自动检查"),
        "discoveredAt": today,
        "deadlineDate": None,       # 脚本不猜截止日，避免误过期
        "claimed": False,
        "claimedAt": None,
        "expired": False,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="检查新的科雷点链接")
    ap.add_argument("--dry-run", action="store_true", help="只报告，不写文件")
    ap.add_argument("--offline", action="store_true", help="不联网，仅校验现有数据")
    args = ap.parse_args(argv)

    today = dt.date.today().isoformat()
    log(f"== 科雷点检查 {today} {'(dry-run)' if args.dry_run else ''} ==")
    try:
        data = load_rewards()
    except Exception as e:
        log(f"! 读取 rewards.json 失败：{e}（不修改任何文件）")
        return 0
    existing = {r["code"] for r in data["rewards"] if r.get("code")}
    log(f"现有条目 {len(data['rewards'])} 条")

    if args.offline:
        bad = [c for c in existing if not is_valid_code(c) and not c.startswith("findersfeast")]
        log(f"离线校验完成；疑似异常 code: {bad or '无'}")
        return 0

    found: list[dict] = []
    for src in load_sources():
        log(f"- 来源：{src.get('name', src['url'])}")
        text = source_text(src)
        codes = extract_codes(text)
        log(f"  提取到合法 code {len(codes)} 个")
        for code in codes:
            found.append({"code": code,
                          "context": context_around(text, code),
                          "source": src.get("name", "自动检查")})

    new_items = find_new(existing, found)
    if not new_items:
        log("没有新链接，文件不改动。")
        return 0

    entries = [build_entry(it, today) for it in new_items]
    for e in entries:
        log(f"+ 新增 {e['code']} kind={e['kind']} amount={e['amount']} 来源={e['source']}")
    if args.dry_run:
        log(f"dry-run：本应新增 {len(entries)} 条，未写文件。")
        return 0

    data["rewards"] = entries + data["rewards"]   # 新条目放前面
    data["updatedAt"] = today
    DATA_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    log(f"已写入 {DATA_FILE}，新增 {len(entries)} 条。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
