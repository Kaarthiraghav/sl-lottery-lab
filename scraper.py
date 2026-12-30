import re
import time
from datetime import datetime

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from config import LOTTERIES
from db import init_db, save_draws

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    )
}


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(HEADERS)
    retries = Retry(total=3, backoff_factor=1.5, status_forcelist=[429, 500, 502, 503, 504])
    session.mount("https://", HTTPAdapter(max_retries=retries))
    return session


def fetch_nlb_html(session: requests.Session, url: str) -> str:
    """Fetch NLB page, automatically solving the simple JS `human` cookie reload."""
    resp = session.get(url, timeout=20)
    resp.raise_for_status()
    m = re.search(r"setCookie\(\s*'([^']+)'\s*,\s*'([^']+)'", resp.text)
    if m:
        session.cookies.set(m.group(1), m.group(2), domain="www.nlb.lk", path="/")
        resp = session.get(url, timeout=20)
        resp.raise_for_status()
    return resp.text


def parse_nlb_row(text: str, num_count: int, symbol_type: str = "letter") -> dict | None:
    base = (
        r"\b(\d{1,5})\s+(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+"
        r"([A-Za-z]+\s+\d{1,2},\s+\d{4})\s+"
    )
    if symbol_type == "letter":
        m = re.search(base + r"([A-Z])\s+([\d\s]+)", text)
        if not m:
            return None
        symbol, nums_str = m.group(3), m.group(4)
    elif symbol_type == "zodiac":
        m = re.search(base + r"([A-Za-z]+)\s+([\d\s]+)", text)
        if not m:
            return None
        symbol, nums_str = m.group(3).upper(), m.group(4)
    elif symbol_type == "trailing_letter":
        m = re.search(base + r"((?:\d+\s+){" + str(num_count) + r"})([A-Z])\b", text)
        if not m:
            return None
        nums_str, symbol = m.group(3), m.group(4)
    else:
        m = re.search(base + r"(?:[A-Za-z]+\s+)?([\d\s]+)", text)
        if not m:
            return None
        symbol, nums_str = None, m.group(3)

    draw_no = int(m.group(1))
    draw_date = datetime.strptime(m.group(2), "%B %d, %Y").strftime("%Y-%m-%d")
    nums = [int(x) for x in nums_str.split()][:num_count]
    if len(nums) != num_count:
        return None
    return {
        "draw_number": draw_no,
        "draw_date": draw_date,
        "special_symbol": symbol,
        "numbers": nums,
    }


def scrape_nlb(session: requests.Session, lottery_key: str) -> list[dict]:
    cfg = LOTTERIES[lottery_key]
    html = fetch_nlb_html(session, cfg["url"])
    soup = BeautifulSoup(html, "html.parser")

    results = []
    for tr in soup.select("table tr"):
        txt = " ".join(tr.get_text(" ", strip=True).split())
        parsed = parse_nlb_row(txt, cfg["num_count"], cfg["symbol_type"])
        if parsed:
            results.append(parsed)

    unique = {d["draw_number"]: d for d in results}
    return sorted(unique.values(), key=lambda x: x["draw_number"], reverse=True)


def parse_dlb_text(text: str, num_count: int, symbol_type: str = "letter") -> list[dict]:
    """Parse concatenated DLB pagination text for both lettered and no-letter games."""
    if symbol_type == "letter":
        pattern = re.compile(
            r"\b(\d{1,5})\s*\|?\s*(\d{4}-[A-Za-z]{3}-\d{2})\s+\w+\s+([A-Z])\s+((?:\d{1,2}\s+){"
            + str(num_count)
            + r"})"
        )
    else:
        pattern = re.compile(
            r"\b(\d{1,5})\s*\|?\s*(\d{4}-[A-Za-z]{3}-\d{2})\s+\w+\s+((?:\d{1,2}\s+){"
            + str(num_count)
            + r"})"
        )

    draws = []
    for m in pattern.finditer(text + " "):
        draw_no = int(m.group(1))
        draw_date = datetime.strptime(m.group(2), "%Y-%b-%d").strftime("%Y-%m-%d")
        if symbol_type == "letter":
            symbol = m.group(3)
            nums = [int(x) for x in m.group(4).split()]
        else:
            symbol = None
            nums = [int(x) for x in m.group(3).split()]
        if len(nums) == num_count:
            draws.append(
                {
                    "draw_number": draw_no,
                    "draw_date": draw_date,
                    "special_symbol": symbol,
                    "numbers": nums,
                }
            )
    return draws


def scrape_dlb(session: requests.Session, lottery_key: str) -> list[dict]:
    cfg = LOTTERIES[lottery_key]
    lottery_id = cfg["lottery_id"]
    max_pages = cfg.get("max_pages", 10)

    home = session.get(cfg["url"], timeout=20)
    home.raise_for_status()
    soup_home = BeautifulSoup(home.text, "html.parser")
    res_id_el = soup_home.select_one(f"#resultID{lottery_id}")
    res_id = res_id_el["value"] if res_id_el else ""

    all_draws: dict[int, dict] = {}
    for page_id in range(max_pages):
        resp = session.post(
            "https://www.dlb.lk/result/pagination_re",
            data={
                "pageId": page_id,
                "resultID": res_id,
                "lotteryID": lottery_id,
                "lastsegment": "1",
            },
            headers={
                "Referer": cfg["url"],
                "X-Requested-With": "XMLHttpRequest",
            },
            timeout=20,
        )
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        plain = " ".join(soup.get_text(" ", strip=True).split())
        page_draws = parse_dlb_text(plain, cfg["num_count"], cfg["symbol_type"])
        if not page_draws:
            break
        before = len(all_draws)
        for d in page_draws:
            all_draws[d["draw_number"]] = d
        if len(all_draws) == before:
            break
        time.sleep(0.8)

    return sorted(all_draws.values(), key=lambda x: x["draw_number"], reverse=True)


def run_all() -> None:
    init_db()
    session = make_session()
    for key, cfg in LOTTERIES.items():
        print(f"Scraping {cfg['display_name']} ({cfg['board']})...")
        try:
            if cfg["board"] == "NLB":
                draws = scrape_nlb(session, key)
            else:
                draws = scrape_dlb(session, key)
            added = save_draws(key, cfg["board"], draws)
            print(f"  Parsed {len(draws)} draws, inserted {added} new.")
        except Exception as exc:
            print(f"  ERROR on {key}: {exc}")
        time.sleep(1.5)


if __name__ == "__main__":
    run_all()