#!/usr/bin/env python3
"""Local web app for searching an uploaded ConsumerProducts workbook."""

from __future__ import annotations

import json
import csv
import gzip
import os
import re
import ssl
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from openpyxl import load_workbook

try:
    import certifi
except ImportError:
    certifi = None


ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "web"
PORT = int(os.getenv("PORT", "8765"))
HOST = os.getenv("HOST", "127.0.0.1")
KEEPA_DOMAIN = os.getenv("KEEPA_DOMAIN", "1")
KEEPA_BATCH_SIZE = int(os.getenv("KEEPA_BATCH_SIZE", "10"))
DATA_DIR = ROOT / "data"
STATE_PATH = DATA_DIR / "app_state.json"

HEADERS = {
    "category": "Category -",
    "upc": "Upc+Chk Digit",
    "product_id": "Product ID",
    "brand": "Brand",
    "title": "Title",
    "map": "Map Price Amt",
    "msrp": "MSRP",
    "sale_price": "Sale Price",
    "qav": "QAV",
    "image": "Link to Image",
}

MIDDLETON_HEADERS = {
    "product_id": "ItemID",
    "title": "ShortDesc",
    "msrp": "MSRP",
    "category": "Product Type",
    "status": "Status",
    "street_date": "Street Date",
    "upc": "UPC",
    "availability": "MIDDLETON",
}

SKU_HEADERS = {
    "product_id": "Item No.",
    "title": "Name",
    "availability": "Availability",
    "upc": "UPC",
    "map": "Map",
    "price_per_piece": "Price Per Piece",
    "original_price_per_piece": "Original Price Per Piece",
    "sale_price_per_piece": "Sale Price Per Piece",
    "image": "Image",
    "brand": "Company",
    "category": "Product Type",
}

WEBAMI_HEADERS = {
    "upc": "UPC",
    "title": "Item Name",
    "msrp": "MSRP",
}

STATE = {"rows": [], "filename": None, "sheet": None, "pending_ids": []}
STATE_LOCK = threading.RLock()
JOBS = {}


class KeepaRateLimitError(RuntimeError):
    retry_seconds = 60


def apply_cached_rows(rows):
    cache = {}
    if STATE_PATH.is_file():
        try:
            saved = json.loads(STATE_PATH.read_text())
            cache = saved.get("keepa_cache") or {}
        except (OSError, ValueError):
            cache = {}
    for row in rows:
        identifier = find_keepa_identifier(row)
        if identifier in cache:
            row["keepa"] = cache[identifier]
    return rows


def save_state():
    with STATE_LOCK:
        DATA_DIR.mkdir(exist_ok=True)
        cache = {}
        for row in STATE["rows"]:
            identifier = find_keepa_identifier(row)
            if identifier and row.get("keepa"):
                cache[identifier] = row["keepa"]
        payload = {
            "filename": STATE["filename"],
            "rows": STATE["rows"],
            "pending_ids": STATE.get("pending_ids", []),
            "keepa_cache": cache,
        }
        temporary = STATE_PATH.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload))
        temporary.replace(STATE_PATH)


def load_saved_state():
    if not STATE_PATH.is_file():
        return
    try:
        saved = json.loads(STATE_PATH.read_text())
    except (OSError, ValueError):
        return
    rows = saved.get("rows") or []
    for row in rows:
        if row.get("quantity_unknown") and not row.get("brand") and row.get("upc"):
            alternate = individual_upc(row["upc"])
            if alternate and alternate != row.get("keepa_upc"):
                row["keepa_upc"] = alternate
                row["keepa"] = None
    STATE.update({
        "rows": apply_cached_rows(rows),
        "filename": saved.get("filename"),
        "sheet": None,
        "pending_ids": saved.get("pending_ids") or [],
    })


def clean(value):
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def number(value):
    if value in (None, "", "-"):
        return None
    try:
        return float(str(value).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return None


def individual_upc(value):
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) != 14:
        return None
    if not digits.startswith("10"):
        return None
    base = digits[2:13]
    total = sum(int(digit) * (3 if index % 2 == 0 else 1) for index, digit in enumerate(base))
    return f"{base}{(10 - total % 10) % 10}"
    try:
        return float(str(value).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return None


def load_rows(path):
    if path.suffix.lower() in {".tsv", ".txt"}:
        rows = []
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle, delimiter="\t")
            values = list(reader)
        if not values:
            return rows
        source_headers = [str(value or "").strip() for value in values[0]]
        indexes = {name: source_headers.index(header) for name, header in WEBAMI_HEADERS.items() if header in source_headers}
        if not {"upc", "title", "msrp"}.issubset(indexes):
            return rows
        for source in values[1:]:
            title = clean(source[indexes["title"]]) if indexes["title"] < len(source) else ""
            upc = clean(source[indexes["upc"]]) if indexes["upc"] < len(source) else ""
            if not title and not upc:
                continue
            rows.append({
                "id": len(rows),
                "sheet": path.stem,
                "category": "",
                "upc": upc or None,
                "keepa_upc": None,
                "product_id": upc or None,
                "brand": "",
                "title": title or "",
                "qav": 1,
                "quantity_unknown": True,
                "sale_price": number(source[indexes["msrp"]]) if indexes["msrp"] < len(source) else None,
                "msrp": number(source[indexes["msrp"]]) if indexes["msrp"] < len(source) else None,
                "map_price": None,
                "image": None,
                "keepa": None,
            })
        return rows
    workbook = load_workbook(path, read_only=True, data_only=True)
    rows = []
    for sheet in workbook.worksheets:
        header_row = None
        indexes = {}
        middleton = False
        sku_format = False
        for candidate in sheet.iter_rows(max_row=20, values_only=True):
            source_headers = [str(value or "").replace("\n", " ").strip() for value in candidate]
            standard_indexes = {name: source_headers.index(header) for name, header in HEADERS.items() if header in source_headers}
            middleton_indexes = {name: source_headers.index(header) for name, header in MIDDLETON_HEADERS.items() if name != "availability" and header in source_headers}
            sku_indexes = {name: source_headers.index(header) for name, header in SKU_HEADERS.items() if header in source_headers}
            upc_index = middleton_indexes.get("upc")
            warehouse_indexes = [index for index, header in enumerate(source_headers) if upc_index is not None and index > upc_index and header]
            if warehouse_indexes:
                middleton_indexes["availability"] = warehouse_indexes[-1]
            if {"title", "brand", "qav"}.issubset(standard_indexes):
                header_row = candidate
                indexes = standard_indexes
                break
            if {"title", "product_id", "availability", "upc", "brand"}.issubset(sku_indexes):
                header_row = candidate
                indexes = sku_indexes
                sku_format = True
                break
            if {"title", "upc", "availability"}.issubset(middleton_indexes):
                header_row = candidate
                indexes = middleton_indexes
                middleton = True
                break
        if header_row is None:
            continue
        header_index = next(index for index, candidate in enumerate(sheet.iter_rows(max_row=20, values_only=True)) if candidate == header_row)
        for values in sheet.iter_rows(min_row=header_index + 2, values_only=True):
            title = clean(values[indexes["title"]])
            brand = "" if middleton else clean(values[indexes["brand"]])
            if not title and not brand:
                continue
            available = str(values[indexes["availability"]] or "").strip().lower() == "in stock" if sku_format else None
            qav = 1 if middleton else 1 if sku_format and available else 0 if sku_format else number(values[indexes["qav"]])
            sale_price = (
                number(values[indexes["sale_price_per_piece"]])
                if sku_format and number(values[indexes["sale_price_per_piece"]]) is not None
                else number(values[indexes["price_per_piece"]])
                if sku_format and number(values[indexes["price_per_piece"]]) is not None
                else number(values[indexes["original_price_per_piece"]])
                if sku_format
                else number(values[indexes["sale_price"]])
                if "sale_price" in indexes
                else number(values[indexes["msrp"]])
                if "msrp" in indexes
                else None
            )
            msrp = (
                number(values[indexes["original_price_per_piece"]])
                if sku_format and number(values[indexes["original_price_per_piece"]]) is not None
                else number(values[indexes["price_per_piece"]])
                if sku_format
                else number(values[indexes["msrp"]])
                if "msrp" in indexes
                else None
            )
            rows.append({
                "id": len(rows),
                "sheet": sheet.title,
                "category": clean(values[indexes.get("category", 0)]),
                "upc": clean(values[indexes.get("upc")]) if "upc" in indexes else None,
                "keepa_upc": individual_upc(values[indexes["upc"]]) if (middleton or sku_format) and "upc" in indexes else None,
                "product_id": clean(values[indexes.get("product_id")]) if "product_id" in indexes else None,
                "brand": brand or "",
                "title": title or "",
                "qav": qav,
                "quantity_unknown": middleton or (sku_format and available),
                "sale_price": sale_price,
                "msrp": msrp,
                "map_price": number(values[indexes["map"]]) if "map" in indexes else None,
                "image": clean(values[indexes["image"]]) if "image" in indexes else None,
                "keepa": None,
            })
    return rows


def find_keepa_identifier(row):
    value = row.get("upc") or row.get("keepa_upc") or row.get("product_id")
    if not value:
        return None
    return re.sub(r"[^0-9A-Za-z]", "", str(value))


def keepa_value(value, divisor=1):
    if value in (None, -1, -2):
        return None
    try:
        return value / divisor
    except (TypeError, ValueError):
        return None


def latest_offer_values(offer):
    price = shipping = stock = None
    offer_csv = offer.get("offerCSV") or []
    if len(offer_csv) >= 2:
        price = keepa_value(offer_csv[-2], 100)
        shipping = keepa_value(offer_csv[-1], 100)
    stock_csv = offer.get("stockCSV") or []
    if stock_csv:
        stock = stock_csv[-1]
    return price, shipping, stock
def keepa_metrics(asin, product):
    stats = product.get("stats") or {}
    current = stats.get("current") or []
    # Keepa CSV types: BUY_BOX=18, NEW=1. Stats current prices are cents.
    amazon_price = keepa_value(current[0] if len(current) > 0 else None, 100)
    buy_box_price = keepa_value(current[18] if len(current) > 18 else None, 100)
    offers = product.get("offers") or []
    seller_ids = {offer.get("sellerId") for offer in offers if offer.get("sellerId")}
    offer_indexes = product.get("liveOffersOrder") or list(range(len(offers)))
    seller_offers = []
    for index in offer_indexes:
        if index >= len(offers):
            continue
        offer = offers[index]
        price, shipping, stock = latest_offer_values(offer)
        seller_offers.append({
            "seller_id": offer.get("sellerId"),
            "is_amazon": bool(offer.get("isAmazon")),
            "price": price,
            "shipping": shipping,
            "quantity": stock,
            "condition": offer.get("condition"),
            "is_fba": bool(offer.get("isFBA")),
            "is_prime": bool(offer.get("isPrime")),
        })
    sellers = stats.get("totalOfferCount")
    third_party_prices = [
        offer["price"] + (offer["shipping"] or 0)
        for offer in seller_offers
        if not offer["is_amazon"] and offer["price"] is not None
    ]
    if amazon_price is None and third_party_prices:
        resolved_price = min(third_party_prices)
        price_source = "third_party"
    else:
        resolved_price = buy_box_price or amazon_price
        price_source = "amazon"
    return {
        "asin": asin,
        "ean": next(iter(product.get("eanList") or []), product.get("ean")),
        "upc": next(iter(product.get("upcList") or []), product.get("upc")),
        "amazon_price": resolved_price,
        "price_source": price_source if resolved_price is not None else None,
        "monthly_sold": product.get("monthlySold") or stats.get("monthlySold"),
        "sellers": sellers if sellers not in (None, -1, -2) else (len(seller_ids) or None),
        "amazon_seller": any(offer.get("isAmazon") for offer in offers),
        "offers": seller_offers,
        "title": product.get("title"),
        "url": f"https://www.amazon.com/dp/{asin}",
        "updated": True,
    }


def fetch_seller_names(key, seller_ids):
    seller_ids = sorted(value for value in seller_ids if value)[:100]
    if not seller_ids:
        return {}
    params = {
        "key": key,
        "domain": KEEPA_DOMAIN,
        "seller": ",".join(seller_ids),
    }
    request = urllib.request.Request(
        "https://api.keepa.com/seller?" + urllib.parse.urlencode(params),
        headers={"Accept": "application/json"},
    )
    ssl_context = ssl.create_default_context(cafile=certifi.where()) if certifi else ssl.create_default_context()
    try:
        with urllib.request.urlopen(request, timeout=45, context=ssl_context) as response:
            response_body = response.read()
            if response_body[:2] == b"\x1f\x8b" or response.headers.get("Content-Encoding") == "gzip":
                response_body = gzip.decompress(response_body)
            payload = json.loads(response_body.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise KeepaRateLimitError("Keepa rate/token limit reached") from exc
        raise RuntimeError(f"Keepa HTTP error {exc.code}: {exc.reason}") from exc
    sellers = payload.get("sellers") or {}
    return {seller_id: seller.get("sellerName") or seller_id for seller_id, seller in sellers.items()}


def fetch_keepa_batch(rows, api_key=None, use_alternate=False):
    key = api_key or os.getenv("KEEPA_API_KEY")
    if not key:
        raise RuntimeError("Set KEEPA_API_KEY before loading Keepa data.")
    identifiers = list(dict.fromkeys(
        re.sub(r"[^0-9A-Za-z]", "", str(row.get("keepa_upc"))) if use_alternate and row.get("keepa_upc") else find_keepa_identifier(row)
        for row in rows
        if (row.get("keepa_upc") if use_alternate else find_keepa_identifier(row))
    ))
    if not identifiers:
        return 0
    ssl_context = ssl.create_default_context(cafile=certifi.where()) if certifi else ssl.create_default_context()
    params = {
        "key": key,
        "domain": KEEPA_DOMAIN,
        "code": ",".join(identifiers[:KEEPA_BATCH_SIZE]),
        "stats": "180",
        "offers": "100",
        "stock": "1",
        "only-live-offers": "1",
        "code-limit": "1",
        "buybox": "1",
        "history": "0",
    }
    request = urllib.request.Request(
        "https://api.keepa.com/product?" + urllib.parse.urlencode(params),
        headers={"Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=45, context=ssl_context) as response:
            response_body = response.read()
            if response_body[:2] == b"\x1f\x8b" or response.headers.get("Content-Encoding") == "gzip":
                response_body = gzip.decompress(response_body)
            payload = json.loads(response_body.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise KeepaRateLimitError("Keepa rate/token limit reached") from exc
        raise RuntimeError(f"Keepa HTTP error {exc.code}: {exc.reason}") from exc
    if payload.get("error"):
        error = payload["error"]
        message = error.get("message") if isinstance(error, dict) else str(error)
        if "token" in message.lower() or "rate" in message.lower():
            raise KeepaRateLimitError(message)
        raise RuntimeError(f"Keepa API error: {message}")
    products = payload.get("products") or []
    by_identifier = {}
    for product_index, product in enumerate(products):
        asin = str(product.get("asin"))
        metric = keepa_metrics(asin, product)
        product_codes = [
            *(product.get("upcList") or []),
            *(product.get("eanList") or []),
            product.get("upc"),
            product.get("ean"),
        ]
        for product_code in product_codes:
            normalized = find_keepa_identifier({"upc": product_code})
            if normalized:
                by_identifier[normalized] = metric
                by_identifier[normalized.lstrip("0")] = metric
        if len(identifiers) == 1:
            by_identifier[identifiers[product_index]] = metric
    try:
        seller_names = fetch_seller_names(key, {
            offer.get("seller_id")
            for metric in by_identifier.values()
            for offer in metric.get("offers", [])
        })
    except KeepaRateLimitError:
        seller_names = {}
    matched = 0
    for row in rows:
        identifier = re.sub(r"[^0-9A-Za-z]", "", str(row.get("keepa_upc"))) if use_alternate and row.get("keepa_upc") else find_keepa_identifier(row)
        metric = by_identifier.get(identifier)
        if metric:
            for offer in metric.get("offers", []):
                seller_id = offer.get("seller_id")
                offer["seller_name"] = "Amazon" if offer.get("is_amazon") else seller_names.get(seller_id, seller_id or "Unknown seller")
            row["keepa"] = metric
            matched += 1
    return matched


def keepa_job_summary(job):
    return {
        "id": job["id"],
        "status": job["status"],
        "processed": job["processed"],
        "total": job["total"],
        "matched": job["matched"],
        "retry_at": job.get("retry_at"),
        "error": job.get("error"),
        "version": job.get("version", 0),
    }


def run_keepa_job(job_id, row_ids):
    job = JOBS[job_id]
    identifiers = [row_id for row_id in row_ids if row_id is not None]
    for start in range(0, len(identifiers), KEEPA_BATCH_SIZE):
        batch_ids = identifiers[start:start + KEEPA_BATCH_SIZE]
        batch_loaded = False
        matched = 0
        while True:
            with STATE_LOCK:
                batch_rows = [row for row in STATE["rows"] if row["id"] in batch_ids]
                job["status"] = "loading"
                job["retry_at"] = None
            try:
                if not batch_loaded:
                    matched = fetch_keepa_batch(batch_rows, job.get("api_key"))
                    batch_loaded = True
                    with STATE_LOCK:
                        job["version"] = job.get("version", 0) + 1
                        save_state()
                unresolved_rows = [row for row in batch_rows if not row.get("keepa")]
                for row in unresolved_rows:
                    matched += fetch_keepa_batch([row], job.get("api_key"))
                    with STATE_LOCK:
                        job["version"] = job.get("version", 0) + 1
                        save_state()
                fallback_rows = [row for row in unresolved_rows if not row.get("keepa") and row.get("keepa_upc") and row.get("keepa_upc") != row.get("upc")]
                if fallback_rows:
                    matched += fetch_keepa_batch(fallback_rows, job.get("api_key"), use_alternate=True)
                    with STATE_LOCK:
                        job["version"] = job.get("version", 0) + 1
                        save_state()
                with STATE_LOCK:
                    job["processed"] += len(batch_ids)
                    job["matched"] += matched
                    job["version"] = job.get("version", 0) + 1
                    STATE["pending_ids"] = [value for value in STATE.get("pending_ids", []) if value not in batch_ids]
                    save_state()
                break
            except KeepaRateLimitError as exc:
                with STATE_LOCK:
                    job["status"] = "waiting"
                    job["retry_at"] = time.time() + exc.retry_seconds
                    job["error"] = f"Keepa tokens are empty. Retrying automatically in {exc.retry_seconds} seconds."
                time.sleep(exc.retry_seconds)
            except Exception as exc:
                with STATE_LOCK:
                    job["status"] = "error"
                    job["error"] = str(exc)
                    save_state()
                return
    with STATE_LOCK:
        job["status"] = "complete"
        job["retry_at"] = None
        job["error"] = None
        save_state()


def start_keepa_job(row_ids, api_key=None):
    with STATE_LOCK:
        excluded_ids = {row["id"] for row in STATE["rows"] if row.get("keepa_excluded")}
        row_ids = [row_id for row_id in row_ids if row_id not in excluded_ids]
        active = next((job for job in JOBS.values() if job["status"] in {"loading", "waiting"}), None)
        if active:
            return active
        job_id = uuid.uuid4().hex
        job = {"id": job_id, "status": "queued", "processed": 0, "total": len(row_ids), "matched": 0, "retry_at": None, "error": None, "version": 0, "api_key": api_key}
        JOBS[job_id] = job
        STATE["pending_ids"] = list(dict.fromkeys(row_ids))
        save_state()
    threading.Thread(target=run_keepa_job, args=(job_id, list(row_ids)), daemon=True).start()
    return job


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def send_json(self, data, status=HTTPStatus.OK):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Filename, X-Keepa-Key")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Filename, X-Keepa-Key")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def do_GET(self):
        client_key = self.headers.get("X-Keepa-Key", "").strip()
        if self.path == "/api/status":
            with STATE_LOCK:
                active = next((job for job in JOBS.values() if job["status"] in {"queued", "loading", "waiting"}), None)
                self.send_json({"filename": STATE["filename"], "count": len(STATE["rows"]), "keepa_configured": bool(client_key or os.getenv("KEEPA_API_KEY")), "job": keepa_job_summary(active) if active else None, "pending": len(STATE.get("pending_ids", [])), "pending_ids": STATE.get("pending_ids", [])})
            return
        if self.path == "/api/products":
            with STATE_LOCK:
                self.send_json({"filename": STATE["filename"], "count": len(STATE["rows"]), "rows": STATE["rows"]})
            return
        if self.path.startswith("/api/keepa/status"):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            job_id = (query.get("job") or [""])[0]
            try:
                client_version = int((query.get("version") or ["-1"])[0])
            except ValueError:
                client_version = -1
            with STATE_LOCK:
                job = JOBS.get(job_id)
                if not job:
                    self.send_json({"error": "Keepa job not found"}, HTTPStatus.NOT_FOUND)
                    return
                response = {"job": keepa_job_summary(job)}
                if client_version != job.get("version", 0):
                    response["rows"] = STATE["rows"]
                self.send_json(response)
            return
        path = "/index.html" if self.path in ("/", "") else self.path
        file_path = (STATIC / path.lstrip("/")).resolve()
        if STATIC not in file_path.parents or not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type = "text/html; charset=utf-8" if file_path.suffix == ".html" else "text/css; charset=utf-8" if file_path.suffix == ".css" else "application/javascript; charset=utf-8"
        body = file_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == "/api/upload":
            length = int(self.headers.get("Content-Length", "0"))
            payload = self.rfile.read(length)
            filename = self.headers.get("X-Filename", "uploaded workbook")
            suffix = ".tsv" if filename.lower().endswith((".tsv", ".txt")) else ".xlsx"
            with tempfile.NamedTemporaryFile(suffix=suffix) as handle:
                handle.write(payload)
                handle.flush()
                try:
                    rows = load_rows(handle.name)
                except Exception as exc:
                    self.send_json({"error": f"Could not read workbook: {exc}"}, HTTPStatus.BAD_REQUEST)
                    return
            with STATE_LOCK:
                STATE.update({"rows": apply_cached_rows(rows), "filename": filename, "sheet": None, "pending_ids": []})
                save_state()
            self.send_json({"filename": STATE["filename"], "count": len(rows), "rows": STATE["rows"]})
            return
        if self.path == "/api/keepa":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                request_payload = json.loads(self.rfile.read(length) or b"{}")
                requested_ids = {int(value) for value in request_payload.get("ids", [])}
                with STATE_LOCK:
                    row_ids = [row["id"] for row in STATE["rows"] if row["id"] in requested_ids] or [row["id"] for row in STATE["rows"]]
                    api_key = self.headers.get("X-Keepa-Key", "").strip() or os.getenv("KEEPA_API_KEY")
                    if not api_key:
                        raise RuntimeError("Enter your Keepa API key before loading Keepa data.")
                    job = start_keepa_job(row_ids, api_key)
                self.send_json({"job": keepa_job_summary(job)}, HTTPStatus.ACCEPTED)
            except Exception as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)
            return
        self.send_error(HTTPStatus.NOT_FOUND)


load_saved_state()


if __name__ == "__main__":
    if STATE.get("pending_ids") and os.getenv("KEEPA_API_KEY"):
        start_keepa_job(STATE["pending_ids"])
    print(f"Amazon Buy Trigger running at http://localhost:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
