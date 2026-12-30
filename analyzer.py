import json
import random
from collections import Counter

import numpy as np
import pandas as pd
from scipy.stats import chisquare, false_discovery_control

from db import get_conn


def load_draws(lottery_key: str) -> pd.DataFrame:
    """Load draws sorted chronologically (oldest -> newest)."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT draw_number, draw_date, special_symbol, numbers_json
            FROM draws
            WHERE lottery_key = ?
            ORDER BY draw_number ASC
            """,
            (lottery_key,),
        ).fetchall()

    if not rows:
        return pd.DataFrame()

    records = [
        {
            "draw_number": r["draw_number"],
            "draw_date": r["draw_date"],
            "special_symbol": r["special_symbol"],
            "numbers": json.loads(r["numbers_json"]),
        }
        for r in rows
    ]
    return pd.DataFrame(records)


def validate_draws(df: pd.DataFrame, cfg: dict) -> dict:
    """Check for missing draw numbers, wrong lengths, out-of-range values, and duplicates."""
    if df.empty:
        return {
            "total": 0,
            "date_range": "N/A",
            "draw_range": "N/A",
            "missing_draws": [],
            "invalid_rows": 0,
            "duplicate_draws": 0,
        }

    nums_seq = df["draw_number"].tolist()
    expected = set(range(min(nums_seq), max(nums_seq) + 1))
    missing = sorted(expected - set(nums_seq))

    invalid = 0
    for nums in df["numbers"]:
        if len(nums) != cfg["num_count"]:
            invalid += 1
        elif any(n < cfg["min_num"] or n > cfg["max_num"] for n in nums):
            invalid += 1
        elif cfg["format_type"] == "pool" and len(set(nums)) != len(nums):
            invalid += 1

    return {
        "total": len(df),
        "date_range": f"{df['draw_date'].min()} to {df['draw_date'].max()}",
        "draw_range": f"{min(nums_seq)} – {max(nums_seq)}",
        "missing_draws": missing,
        "invalid_rows": invalid,
        "duplicate_draws": int(df["draw_number"].duplicated().sum()),
    }


def compute_frequencies(df: pd.DataFrame, cfg: dict) -> tuple[pd.Series, pd.Series]:
    """Return (number_counts, letter_counts) over the full range."""
    num_range = range(cfg["min_num"], cfg["max_num"] + 1)
    all_nums = [n for row in df["numbers"] for n in row]
    num_counter = Counter(all_nums)
    num_counts = pd.Series({n: num_counter.get(n, 0) for n in num_range})

    if cfg.get("symbol_type") == "none":
        letter_counts = pd.Series(dtype=int)
    else:
        letter_counts = df["special_symbol"].dropna().value_counts().sort_index()

    return num_counts, letter_counts


def run_uniformity_tests(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Run Chi-square goodness-of-fit tests and apply Benjamini-Hochberg FDR correction."""
    tests = []

    # 1. Special symbol (letter) uniformity
    if cfg.get("symbol_type") != "none":
        letters = sorted(df["special_symbol"].dropna().unique())
        if len(letters) > 1:
            l_counts = df["special_symbol"].value_counts().reindex(letters, fill_value=0)
            stat, p = chisquare(l_counts.values)
            tests.append({"Target": "Special Letter", "Statistic": round(float(stat), 4), "p_value": float(p)})

    # 2. Numbers uniformity
    if cfg["format_type"] == "pool":
        num_counts, _ = compute_frequencies(df, cfg)
        stat, p = chisquare(num_counts.values)
        tests.append({"Target": "Number Pool (Overall)", "Statistic": round(float(stat), 4), "p_value": float(p)})
    else:
        # Position-wise tests for digit games
        for pos in range(cfg["num_count"]):
            col = [row[pos] for row in df["numbers"]]
            c = Counter(col)
            obs = [c.get(d, 0) for d in range(cfg["min_num"], cfg["max_num"] + 1)]
            stat, p = chisquare(obs)
            tests.append({"Target": f"Digit Position {pos + 1}", "Statistic": round(float(stat), 4), "p_value": float(p)})

    res = pd.DataFrame(tests)
    if not res.empty:
        res["p_adj_fdr"] = false_discovery_control(res["p_value"].values, method="bh")
        res["Significant (FDR<0.05)"] = res["p_adj_fdr"] < 0.05
    return res


def suggest_ticket(
    history_df: pd.DataFrame, cfg: dict, strategy: str, rng: random.Random
) -> tuple[str, list[int]]:
    """Generate a single valid ticket using only `history_df`."""
    num_range = list(range(cfg["min_num"], cfg["max_num"] + 1))
    num_counts, letter_counts = compute_frequencies(history_df, cfg)

    # Letter / special symbol selection (guarded for symbol_type == 'none')
    if cfg.get("symbol_type") == "none" or letter_counts.empty:
        letter = "-"
    else:
        letters = sorted(letter_counts.index.tolist())
        if strategy == "Random":
            letter = rng.choice(letters)
        elif strategy == "Hot":
            letter = letter_counts.idxmax()
        elif strategy == "Cold":
            letter = letter_counts.idxmin()
        else:
            l_weights = [int(letter_counts.get(l, 0)) + 1 for l in letters]
            letter = rng.choices(letters, weights=l_weights, k=1)[0]

    # Number selection
    if strategy == "Random":
        if cfg["format_type"] == "pool":
            nums = sorted(rng.sample(num_range, cfg["num_count"]))
        else:
            nums = [rng.choice(num_range) for _ in range(cfg["num_count"])]
        return letter, nums

    if strategy == "Hot":
        if cfg["format_type"] == "pool":
            top_nums = num_counts.sort_values(ascending=False).index.tolist()[: cfg["num_count"]]
            nums = sorted(top_nums)
        else:
            nums = []
            for pos in range(cfg["num_count"]):
                c = Counter(row[pos] for row in history_df["numbers"])
                nums.append(c.most_common(1)[0][0])
        return letter, nums

    if strategy == "Cold":
        if cfg["format_type"] == "pool":
            bot_nums = num_counts.sort_values(ascending=True).index.tolist()[: cfg["num_count"]]
            nums = sorted(bot_nums)
        else:
            nums = []
            for pos in range(cfg["num_count"]):
                c = Counter(row[pos] for row in history_df["numbers"])
                least = min(num_range, key=lambda d: c.get(d, 0))
                nums.append(least)
        return letter, nums

    # Frequency-Weighted sampling (smoothed +1 so unseen numbers still have a chance)
    if cfg["format_type"] == "pool":
        n_weights = np.array([num_counts.get(n, 0) + 1 for n in num_range], dtype=float)
        probs = n_weights / n_weights.sum()
        chosen = np.random.default_rng(rng.randint(0, 10**9)).choice(
            num_range, size=cfg["num_count"], replace=False, p=probs
        )
        nums = sorted(int(x) for x in chosen)
    else:
        nums = []
        for pos in range(cfg["num_count"]):
            c = Counter(row[pos] for row in history_df["numbers"])
            w = [c.get(d, 0) + 1 for d in num_range]
            nums.append(rng.choices(num_range, weights=w, k=1)[0])
    return letter, nums


def backtest_strategies(
    df: pd.DataFrame, cfg: dict, min_history: int = 60, seed: int = 42
) -> pd.DataFrame:
    """Walk-forward backtest: predict each draw using ONLY strictly earlier draws."""
    strategies = ["Random", "Hot", "Cold", "Frequency-Weighted"]
    records = {s: {"num_matches": [], "letter_matches": []} for s in strategies}
    rng = random.Random(seed)
    has_symbol = cfg.get("symbol_type") != "none"

    if len(df) <= min_history:
        return pd.DataFrame()

    for idx in range(min_history, len(df)):
        past = df.iloc[:idx]
        actual_letter = df.iloc[idx]["special_symbol"]
        actual_nums = df.iloc[idx]["numbers"]

        for s in strategies:
            pred_letter, pred_nums = suggest_ticket(past, cfg, s, rng)
            if cfg["format_type"] == "pool":
                matches = len(set(pred_nums) & set(actual_nums))
            else:
                matches = sum(1 for a, b in zip(pred_nums, actual_nums) if a == b)
            records[s]["num_matches"].append(matches)
            if has_symbol:
                records[s]["letter_matches"].append(int(pred_letter == actual_letter))

    summary = []
    for s in strategies:
        nm = records[s]["num_matches"]
        lm = records[s]["letter_matches"]
        row = {
            "Strategy": s,
            "Draws Tested": len(nm),
            "Avg Number Matches": round(float(np.mean(nm)), 4),
            "Best Match": int(np.max(nm)),
        }
        if has_symbol and lm:
            row["Letter Hit Rate (%)"] = round(float(np.mean(lm)) * 100, 2)
        else:
            row["Letter Hit Rate (%)"] = "N/A"
        summary.append(row)
    return pd.DataFrame(summary)