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


def parse_nlb_row(text: str, num_count: int) -> dict | None:
    """
    Example NLB row text:
      '4659 Wednesday December 30, 2026 K 05 32 52 64 MORE'
    """
    m = re.search(
        r"\b(\d{3,5})\s+(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+"
        r"([A-Za-z]+\s+\d{1,2},\s+\d{4})\s+([A-Z])\s+([\d\s]+)",
        text,
    )
    if not m:
        return None
    draw_no = int(m.group(1))
    draw_date = datetime.strptime(m.group(2), "%B %d, %Y").strftime("%Y-%m-%d")
    letter = m.group(3)
    nums = [int(x) for x in m.group(4).split()][:num_count]
    if len(nums) != num_count:
        return None
    return {
        "draw_number": draw_no,
        "draw_date": draw_date,
        "special_symbol": letter,
        "numbers": nums,
    }


def scrape_nlb(session: requests.Session, lottery_key: str) -> list[dict]:
    cfg = LOTTERIES[lottery_key]
    html = fetch_nlb_html(session, cfg["url"])
    soup = BeautifulSoup(html, "html.parser")

    results = []
    for tr in soup.select("table tr"):
        txt = " ".join(tr.get_text(" ", strip=True).split())
        parsed = parse_nlb_row(txt, cfg["num_count"])
        if parsed:
            results.append(parsed)

    unique = {d["draw_number"]: d for d in results}
    return sorted(unique.values(), key=lambda x: x["draw_number"], reverse=True)


def run_all() -> None:
    init_db()
    session = make_session()
    for key, cfg in LOTTERIES.items():
        if cfg["board"] != "NLB":
            continue
        print(f"Scraping {cfg['display_name']} ({cfg['board']})...")
        try:
            draws = scrape_nlb(session, key)
            added = save_draws(key, cfg["board"], draws)
            print(f"  Parsed {len(draws)} draws, inserted {added} new.")
        except Exception as exc:
            print(f"  ERROR on {key}: {exc}")
        time.sleep(1.5)


if __name__ == "__main__":
    run_all()