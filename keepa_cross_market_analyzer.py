#!/usr/bin/env python3
"""Find ASINs with strong foreign demand and weak foreign supply.

This is a heuristic cross-market Keepa analyzer. It does not guarantee that
Amazon will source a product from a US third-party seller, but it flags ASINs
that look like good candidates:

- foreign marketplace demand is strong
- foreign marketplace supply is thin
- the same ASIN exists in the US marketplace with more supply

Usage:
    python3 keepa_cross_market_analyzer.py
    python3 keepa_cross_market_analyzer.py /path/to/*.csv
    python3 keepa_cross_market_analyzer.py usa.csv india.csv italy.csv --top 25
    python3 keepa_cross_market_analyzer.py *.csv --csv output.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from datetime import datetime
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Dict, Iterable, List, Optional


US_MARKET_ALIASES = {
    "com": "US",
    "usa": "US",
    "us": "US",
    "amazon.com": "US",
    "ca": "CA",
    "uk": "UK",
    "co.uk": "UK",
    "de": "DE",
    "fr": "FR",
    "it": "IT",
    "es": "ES",
    "in": "IN",
    "jp": "JP",
    "co.jp": "JP",
    "au": "AU",
    "mx": "MX",
    "com.mx": "MX",
    "nl": "NL",
    "se": "SE",
    "pl": "PL",
    "be": "BE",
    "tr": "TR",
    "sg": "SG",
    "ae": "AE",
    "sa": "SA",
    "br": "BR",
    "com.br": "BR",
}

LOCALE_TO_CURRENCY = {
    "com": "USD",
    "ca": "CAD",
    "de": "EUR",
    "fr": "EUR",
    "it": "EUR",
    "in": "INR",
    "co.jp": "JPY",
    "jp": "JPY",
    "com.mx": "MXN",
    "mx": "MXN",
    "co.uk": "GBP",
    "uk": "GBP",
    "com.br": "BRL",
    "br": "BRL",
}

ECB_DAILY_XML_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"

DEFAULT_ECB_RATES = {
    "EUR": 1.0,
    "USD": 1.1640,
    "JPY": 186.08,
    "DKK": 7.4743,
    "GBP": 0.86433,
    "BRL": 5.8897,
    "CAD": 1.6159,
    "INR": 110.5215,
    "MXN": 20.1029,
}


def parse_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text == "-":
        return None

    text = text.replace("\u200b", "").replace("\xa0", "").strip()
    text = text.replace("%", "").replace(",", "")
    text = text.replace("₹", "").replace("€", "").replace("$", "").replace("£", "")

    digits = []
    for char in text:
        if char.isdigit() or char in ".-":
            digits.append(char)
    cleaned = "".join(digits)
    if not cleaned or cleaned in {"-", ".", "-."}:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_int(value: Any) -> Optional[int]:
    parsed = parse_float(value)
    if parsed is None:
        return None
    return int(parsed)


def normalize_market(label: Optional[str], filename: str) -> str:
    candidate = (label or "").strip().lower()
    if candidate in US_MARKET_ALIASES:
        return US_MARKET_ALIASES[candidate]

    stem = Path(filename).stem.lower()
    for token in stem.replace("-", "_").split("_"):
        if token in US_MARKET_ALIASES:
            return US_MARKET_ALIASES[token]
    return (label or stem).upper()


def infer_currency_code(locale: Optional[str], filename: str) -> Optional[str]:
    candidate = (locale or "").strip().lower()
    if candidate in LOCALE_TO_CURRENCY:
        return LOCALE_TO_CURRENCY[candidate]

    stem = Path(filename).stem.lower()
    for token in stem.replace("-", "_").split("_"):
        if token in LOCALE_TO_CURRENCY:
            return LOCALE_TO_CURRENCY[token]
    return None


def first_non_empty(row: Dict[str, str], keys: Iterable[str]) -> Optional[str]:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip() and str(value).strip() != "-":
            return str(value).strip()
    return None


def cap(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def load_exchange_rates() -> Dict[str, float]:
    rates = dict(DEFAULT_ECB_RATES)
    try:
        with urllib.request.urlopen(ECB_DAILY_XML_URL, timeout=10) as response:
            xml_text = response.read()
        root = ET.fromstring(xml_text)
        for cube in root.findall(".//{*}Cube[@currency]"):
            currency = cube.attrib.get("currency")
            rate = cube.attrib.get("rate")
            if not currency or not rate:
                continue
            try:
                rates[currency] = float(rate)
            except ValueError:
                continue
        rates["EUR"] = 1.0
    except (urllib.error.URLError, TimeoutError, ET.ParseError, ValueError, OSError):
        pass
    return rates


def convert_to_usd(amount: Optional[float], currency_code: Optional[str], rates: Dict[str, float]) -> Optional[float]:
    if amount is None or not currency_code:
        return None
    currency_rate = rates.get(currency_code)
    usd_rate = rates.get("USD")
    if currency_rate is None or usd_rate is None or currency_rate <= 0 or usd_rate <= 0:
        return None
    return amount * usd_rate / currency_rate


def pick_number(*values: Optional[int]) -> Optional[int]:
    for value in values:
        if value is not None:
            return value
    return None


def score_rank(rank: Optional[int]) -> float:
    if rank is None or rank <= 0:
        return 0.0
    # 1 -> 1.0, 10k -> ~0.33, 100k -> ~0.17, 1M -> 0.0
    return cap(1.0 - (math.log10(rank) / 6.0))


def score_monthly_bought(bought: Optional[int]) -> float:
    if bought is None or bought <= 0:
        return 0.0
    return cap(bought / 1000.0)


def score_reviews(review_count: Optional[int]) -> float:
    if review_count is None or review_count <= 0:
        return 0.0
    return cap(review_count / 10000.0)


def score_supply_light(offer_count: Optional[int], winner_count: Optional[int], stock: Optional[int]) -> float:
    parts: List[float] = []

    if offer_count is not None:
        parts.append(1.0 - cap(offer_count / 40.0))
    if winner_count is not None:
        parts.append(1.0 - cap(winner_count / 10.0))
    if stock is not None:
        parts.append(1.0 - cap(stock / 10.0))

    if not parts:
        return 0.0
    return sum(parts) / len(parts)


def score_us_supply(offer_count: Optional[int], fba_offer_count: Optional[int], fbm_offer_count: Optional[int]) -> float:
    parts: List[float] = []
    if offer_count is not None:
        parts.append(cap(offer_count / 20.0))
    if fba_offer_count is not None:
        parts.append(cap(fba_offer_count / 10.0))
    if fbm_offer_count is not None:
        parts.append(cap(fbm_offer_count / 10.0))
    if not parts:
        return 0.0
    return sum(parts) / len(parts)


@dataclass
class MarketRow:
    asin: str
    market: str
    locale: Optional[str]
    currency_code: Optional[str]
    title: str
    raw: Dict[str, str]
    rank_current: Optional[int]
    rank_avg_90d: Optional[int]
    monthly_bought: Optional[int]
    review_count: Optional[int]
    total_offer_count: Optional[int]
    new_offer_count: Optional[int]
    new_fba_offer_count: Optional[int]
    new_fbm_offer_count: Optional[int]
    amazon_current: Optional[str]
    amazon_stock: Optional[int]
    buy_box_stock: Optional[int]
    winner_count_90d: Optional[int]
    price_source: Optional[str]
    price_local: Optional[float]

    @property
    def demand_score(self) -> float:
        demand = (
            0.55 * score_rank(self.rank_current or self.rank_avg_90d)
            + 0.25 * score_monthly_bought(self.monthly_bought)
            + 0.20 * score_reviews(self.review_count)
        )
        return cap(demand)

    @property
    def supply_score(self) -> float:
        offer_basis = self.total_offer_count
        if offer_basis is None:
            offer_basis = self.new_offer_count
        scarcity = score_supply_light(offer_basis, self.winner_count_90d, pick_number(self.buy_box_stock, self.amazon_stock))
        if self.amazon_current:
            scarcity *= 0.85
        return cap(scarcity)

    @property
    def us_supply_score(self) -> float:
        return score_us_supply(self.total_offer_count, self.new_fba_offer_count, self.new_fbm_offer_count)

    @property
    def is_us_market(self) -> bool:
        return self.market == "US"

    def summary(self) -> str:
        parts = [self.market, self.asin]
        if self.title:
            parts.append(self.title)
        return " | ".join(parts)


def read_market_file(path: Path) -> List[MarketRow]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)

    if not rows:
        return []

    first_row = rows[0]
    locale_value = first_non_empty(first_row, ["Locale"])
    market = normalize_market(locale_value, path.name)
    currency_code = infer_currency_code(locale_value, path.name)
    parsed: List[MarketRow] = []

    for row in rows:
        asin = first_non_empty(row, ["ASIN"])
        if not asin:
            continue
        price_source, price_local = extract_price_fields(row)
        parsed.append(
            MarketRow(
                asin=asin,
                market=market,
                locale=locale_value,
                currency_code=currency_code,
                title=first_non_empty(row, ["Title"]) or "",
                raw=row,
                rank_current=parse_int(row.get("Sales Rank: Current")),
                rank_avg_90d=parse_int(row.get("Sales Rank: 90 days avg.")),
                monthly_bought=parse_int(row.get("Monthly Sales Trends: Bought in past month")),
                review_count=parse_int(row.get("Reviews: Rating Count")),
                total_offer_count=parse_int(row.get("Total Offer Count")),
                new_offer_count=parse_int(row.get("New Offer Count: Current")),
                new_fba_offer_count=parse_int(row.get("New FBA Offer Count: Current")),
                new_fbm_offer_count=parse_int(row.get("New FBM Offer Count: Current")),
                amazon_current=first_non_empty(row, ["Amazon: Current"]),
                amazon_stock=parse_int(row.get("Amazon: Stock")),
                buy_box_stock=parse_int(row.get("Buy Box: Stock")),
                winner_count_90d=parse_int(row.get("Buy Box: Winner Count 90 days")),
                price_source=price_source,
                price_local=price_local,
            )
        )

    return parsed


def extract_price_fields(row: Dict[str, str]) -> tuple[Optional[str], Optional[float]]:
    for field_name in ("Buy Box: Current", "New: Current", "Amazon: Current", "Used: Current"):
        value = first_non_empty(row, [field_name])
        if value:
            return field_name, parse_float(value)
    return None, None


def opportunity_reason(foreign: MarketRow, us_row: Optional[MarketRow]) -> List[str]:
    reasons: List[str] = []
    rank_value = foreign.rank_current or foreign.rank_avg_90d
    if rank_value is not None:
        reasons.append(f"{foreign.market} rank {rank_value}")
    if foreign.monthly_bought is not None and foreign.monthly_bought > 0:
        reasons.append(f"{foreign.monthly_bought} bought in the past month")
    if foreign.review_count is not None and foreign.review_count > 0:
        reasons.append(f"{foreign.review_count} reviews")

    offer_basis = foreign.total_offer_count if foreign.total_offer_count is not None else foreign.new_offer_count
    if offer_basis is not None:
        reasons.append(f"{offer_basis} total/new offers")
    if foreign.winner_count_90d is not None:
        reasons.append(f"{foreign.winner_count_90d} winners in 90 days")

    if foreign.amazon_current:
        reasons.append(f"Amazon is present in {foreign.market}")
    else:
        reasons.append(f"Amazon is not currently on the listing in {foreign.market}")

    if us_row is not None:
        us_offers = us_row.total_offer_count if us_row.total_offer_count is not None else us_row.new_offer_count
        if us_offers is not None and offer_basis is not None:
            if us_offers > offer_basis:
                reasons.append(f"US supply is higher ({us_offers} vs {offer_basis} offers)")
            else:
                reasons.append(f"US offers are not higher ({us_offers} vs {offer_basis})")
        elif us_offers is not None:
            reasons.append(f"US supply exists ({us_offers} offers)")

        if us_row.new_fba_offer_count is not None or us_row.new_fbm_offer_count is not None:
            reasons.append(
                "US mix: "
                f"{us_row.new_fba_offer_count or 0} FBA / {us_row.new_fbm_offer_count or 0} FBM"
            )
    else:
        reasons.append("No US row found for this ASIN")

    return reasons


def analyze(rows: List[MarketRow], rates: Dict[str, float]) -> List[Dict[str, Any]]:
    grouped: Dict[str, List[MarketRow]] = defaultdict(list)
    for row in rows:
        grouped[row.asin].append(row)

    results: List[Dict[str, Any]] = []
    for asin, asin_rows in grouped.items():
        us_row = next((row for row in asin_rows if row.is_us_market), None)
        foreign_rows = [row for row in asin_rows if not row.is_us_market]
        if not foreign_rows:
            continue
        if us_row is None:
            continue

        best_foreign = max(foreign_rows, key=lambda row: (row.demand_score * row.supply_score, row.demand_score))
        highest_price_foreign = None
        priced_foreign_rows = [row for row in foreign_rows if convert_to_usd(row.price_local, row.currency_code, rates) is not None]
        if priced_foreign_rows:
            highest_price_foreign = max(
                priced_foreign_rows,
                key=lambda row: (
                    convert_to_usd(row.price_local, row.currency_code, rates) or -1.0,
                    row.demand_score,
                    row.supply_score,
                ),
            )
        us_supply = us_row.us_supply_score
        foreign_demand = best_foreign.demand_score
        foreign_scarcity = best_foreign.supply_score
        us_price_usd = convert_to_usd(us_row.price_local, us_row.currency_code, rates)
        highest_foreign_price_usd = (
            convert_to_usd(highest_price_foreign.price_local, highest_price_foreign.currency_code, rates)
            if highest_price_foreign is not None
            else None
        )

        us_offers = pick_number(us_row.total_offer_count, us_row.new_offer_count) or 0
        foreign_offers = pick_number(best_foreign.total_offer_count, best_foreign.new_offer_count) or 0

        cross_market_gap = cap((us_offers + 1.0) / (foreign_offers + 1.0) / 5.0)
        opportunity_score = cap(foreign_demand * foreign_scarcity * (0.5 + us_supply / 2.0) * (0.5 + cross_market_gap / 2.0))
        usd_spread = None
        if us_price_usd is not None and highest_foreign_price_usd is not None:
            usd_spread = highest_foreign_price_usd - us_price_usd

        results.append(
            {
                "asin": asin,
                "title": best_foreign.title or us_row.title,
                "best_market": best_foreign.market,
                "us_market": us_row.market,
                "opportunity_score": round(opportunity_score, 4),
                "foreign_demand_score": round(foreign_demand, 4),
                "foreign_supply_scarcity_score": round(foreign_scarcity, 4),
                "us_supply_score": round(us_supply, 4),
                "foreign_rank": best_foreign.rank_current or best_foreign.rank_avg_90d or "",
                "foreign_monthly_bought": "" if best_foreign.monthly_bought is None else best_foreign.monthly_bought,
                "foreign_review_count": "" if best_foreign.review_count is None else best_foreign.review_count,
                "foreign_total_offer_count": "" if best_foreign.total_offer_count is None else best_foreign.total_offer_count,
                "foreign_new_offer_count": "" if best_foreign.new_offer_count is None else best_foreign.new_offer_count,
                "foreign_new_fba_offer_count": "" if best_foreign.new_fba_offer_count is None else best_foreign.new_fba_offer_count,
                "foreign_new_fbm_offer_count": "" if best_foreign.new_fbm_offer_count is None else best_foreign.new_fbm_offer_count,
                "foreign_amazon_current": best_foreign.amazon_current or "",
                "us_total_offer_count": "" if us_row.total_offer_count is None else us_row.total_offer_count,
                "us_new_offer_count": "" if us_row.new_offer_count is None else us_row.new_offer_count,
                "us_new_fba_offer_count": "" if us_row.new_fba_offer_count is None else us_row.new_fba_offer_count,
                "us_new_fbm_offer_count": "" if us_row.new_fbm_offer_count is None else us_row.new_fbm_offer_count,
                "us_amazon_current": us_row.amazon_current or "",
                "us_price_local": "" if us_row.price_local is None else round(us_row.price_local, 2),
                "us_price_usd": "" if us_price_usd is None else round(us_price_usd, 2),
                "highest_foreign_price_market": "" if highest_price_foreign is None else highest_price_foreign.market,
                "highest_foreign_price_local": "" if highest_price_foreign is None or highest_price_foreign.price_local is None else round(highest_price_foreign.price_local, 2),
                "highest_foreign_price_usd": "" if highest_foreign_price_usd is None else round(highest_foreign_price_usd, 2),
                "usd_spread": "" if usd_spread is None else round(usd_spread, 2),
                "reasons": " | ".join(opportunity_reason(best_foreign, us_row)),
            }
        )

    results.sort(key=lambda item: (item["opportunity_score"], item["foreign_demand_score"], item["foreign_supply_scarcity_score"]), reverse=True)
    return results


def write_csv(results: List[Dict[str, Any]], output: Optional[Path]) -> None:
    if output is None:
        handle = sys.stdout
        close_handle = False
    else:
        handle = output.open("w", encoding="utf-8", newline="")
        close_handle = True

    try:
        if not results:
            return
        writer = csv.DictWriter(handle, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)
    finally:
        if close_handle:
            handle.close()


def format_table(results: List[Dict[str, Any]], limit: int) -> str:
    if not results:
        return "No ASINs met the cross-market filters."

    rows = results[:limit]
    headers = [
        "ASIN",
        "Market",
        "Score",
        "Demand",
        "Scarcity",
        "US supply",
        "US USD",
        "Top FX Mkt",
        "Top FX USD",
        "Spread",
        "Foreign rank",
        "Foreign offers",
        "US offers",
        "Title",
    ]

    data: List[List[str]] = []
    for item in rows:
        data.append(
            [
                str(item["asin"]),
                str(item["best_market"]),
                f'{item["opportunity_score"]:.4f}',
                f'{item["foreign_demand_score"]:.4f}',
                f'{item["foreign_supply_scarcity_score"]:.4f}',
                f'{item["us_supply_score"]:.4f}',
                str(item["us_price_usd"]),
                str(item["highest_foreign_price_market"]),
                str(item["highest_foreign_price_usd"]),
                str(item["usd_spread"]),
                str(item["foreign_rank"]),
                str(item["foreign_total_offer_count"] if item["foreign_total_offer_count"] != "" else item["foreign_new_offer_count"]),
                str(item["us_total_offer_count"] if item["us_total_offer_count"] != "" else item["us_new_offer_count"]),
                str(item["title"]),
            ]
        )

    widths = [len(header) for header in headers]
    for row in data:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))

    lines = []
    header_line = "  ".join(header.ljust(widths[index]) for index, header in enumerate(headers))
    lines.append(header_line)
    lines.append("  ".join("-" * width for width in widths))
    for row in data:
        lines.append("  ".join(cell.ljust(widths[index]) for index, cell in enumerate(row)))
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Find ASINs with strong foreign demand and weak foreign supply using Keepa ProductFinder exports."
    )
    parser.add_argument("files", nargs="*", help="One or more Keepa CSV exports. Defaults to ./ASINs/*.csv.")
    parser.add_argument("--input-dir", type=Path, default=Path("ASINs"), help="Directory to scan when no files are provided.")
    parser.add_argument("--top", type=int, default=25, help="How many results to print in text mode.")
    parser.add_argument("--min-score", type=float, default=0.15, help="Minimum opportunity score to include.")
    parser.add_argument("--csv", dest="csv_output", type=Path, help="Write machine-readable CSV to this file.")
    parser.add_argument("--json", dest="json_output", type=Path, help="Write JSON to this file.")
    return parser.parse_args()


def collect_input_paths(file_args: List[str], input_dir: Path) -> List[Path]:
    if file_args:
        return [Path(file_arg).expanduser() for file_arg in file_args]

    if not input_dir.exists():
        return []

    return sorted(path for path in input_dir.iterdir() if path.is_file() and path.suffix.lower() == ".csv")


def default_results_path(output_dir: Path, suffix: str = ".csv") -> Path:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return output_dir / f"keepa_cross_market_results_{timestamp}{suffix}"


def main() -> int:
    args = parse_args()
    all_rows: List[MarketRow] = []
    input_paths = collect_input_paths(args.files, args.input_dir)
    if not input_paths:
        print(
            f"No CSV files found. Provide files explicitly or place Keepa exports in {args.input_dir.resolve()}",
            file=sys.stderr,
        )
        return 2

    for path in input_paths:
        if not path.exists():
            print(f"Missing file: {path}", file=sys.stderr)
            return 2
        all_rows.extend(read_market_file(path))

    exchange_rates = load_exchange_rates()
    results = [row for row in analyze(all_rows, exchange_rates) if row["opportunity_score"] >= args.min_score]

    auto_csv_output = args.csv_output
    if auto_csv_output is None and args.json_output is None:
        results_dir = Path("results")
        results_dir.mkdir(parents=True, exist_ok=True)
        auto_csv_output = default_results_path(results_dir)

    if auto_csv_output:
        write_csv(results, auto_csv_output)

    if args.json_output:
        args.json_output.write_text(json.dumps(results, indent=2), encoding="utf-8")

    if auto_csv_output and args.csv_output is None and args.json_output is None:
        print(format_table(results, args.top))
        print(f"\nSaved to {auto_csv_output}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
