import argparse
import hashlib
import json
import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv
from pymongo import MongoClient, UpdateOne
from pymongo.errors import ServerSelectionTimeoutError

API_BASE_URL = "https://api.hgnicepayapi.com/api/webapi"

COLOR_MAP = {
    "0": "red/violet",
    "1": "green",
    "2": "red",
    "3": "green",
    "4": "red",
    "5": "green/violet",
    "6": "red",
    "7": "green",
    "8": "red",
    "9": "green",
}

UTC_PLUS_6 = timezone(timedelta(hours=6))


def configure_logging():
    """Configure daily file + console logging for mini_scraper."""
    log_dir = Path(__file__).resolve().parent / "output" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    today_name = f"mini_scraper_{datetime.now().strftime('%Y-%m-%d')}.log"
    log_file = log_dir / today_name

    for existing in log_dir.glob("mini_scraper_*.log"):
        if existing.name != today_name:
            try:
                existing.unlink()
            except OSError:
                pass

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers.clear()

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root_logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    root_logger.addHandler(console_handler)


def connect_to_mongo(mongo_uri, max_attempts=3):
    """Connect to MongoDB Atlas and return (client, collection), or (None, None) on failure."""
    if not mongo_uri:
        logging.critical("ERROR: MONGO_URI not found in .env file.")
        return None, None

    for attempt in range(1, max_attempts + 1):
        client = None
        try:
            client = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)
            client.admin.command("ping")
            db = client["Restless_Gambler"]
            collection = db["Wingo_Dataset"]
            logging.info("Connected to MongoDB successfully.")
            return client, collection
        except ServerSelectionTimeoutError:
            logging.error(f"Failed to connect to MongoDB. Attempt {attempt}/{max_attempts}")
            if client is not None:
                client.close()
            if attempt < max_attempts:
                time.sleep(2)

    return None, None


def sign_payload(payload):
    """Attach random, MD5 signature, and timestamp to a request payload."""
    data = dict(payload)
    data.pop("signature", None)
    data.pop("timestamp", None)
    data.setdefault("language", 0)
    data["random"] = uuid.uuid4().hex

    excluded = {"signature", "track", "xosoBettingData"}
    filtered = {
        k: (0 if data[k] == 0 else data[k])
        for k in sorted(data.keys())
        if data[k] is not None and data[k] != "" and k not in excluded
    }
    raw = json.dumps(filtered, separators=(",", ":"), ensure_ascii=False)
    data["signature"] = hashlib.md5(raw.encode("utf-8")).hexdigest().upper()
    data["timestamp"] = int(time.time())
    return data


def create_http_session():
    """Create a requests.Session configured for the hgnice API."""
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
        ),
        "Origin": "https://hgnice.bet",
        "Referer": "https://hgnice.bet/",
        "Content-Type": "application/json;charset=UTF-8",
    })
    return session


def api_login(session, phone_number, password, max_retries=3):
    """Authenticate via the webapi Login endpoint and set the session Authorization header."""
    username = phone_number if phone_number.startswith("880") else f"880{phone_number}"

    for attempt in range(1, max_retries + 1):
        try:
            logging.info(f"Attempting API login (Attempt {attempt}/{max_retries})...")
            body = sign_payload({
                "username": username,
                "pwd": password,
                "phonetype": 0,
                "logintype": "mobile",
                "packId": "",
                "deviceId": uuid.uuid4().hex,
                "pixelId": "",
                "fbcId": "",
                "fbc": "",
                "fbp": "",
                "adId": "",
            })
            resp = session.post(f"{API_BASE_URL}/Login", json=body, timeout=15)
            resp.raise_for_status()
            payload = resp.json()

            if payload.get("code") != 0:
                raise RuntimeError(f"API login error code={payload.get('code')}: {payload.get('msg')}")

            data = payload.get("data") or {}
            token = data.get("token")
            token_header = data.get("tokenHeader") or "Bearer "
            if not token:
                raise RuntimeError("Login succeeded but no token returned.")

            session.headers["Authorization"] = f"{token_header}{token}"
            logging.info("API login successful.")
            return True
        except Exception as e:
            logging.error(f"API login failed: {e}")
            if attempt < max_retries:
                time.sleep(2)

    return False


def fetch_wingo_history(
    session,
    total_pages=5,
    page_size=100,
    type_id=30,
    stop_at_periods=None,
):
    """Fetch paginated WinGo history records from GetNoaverageEmerdList."""
    all_records = []
    seen_periods = set()
    overlap_skipped = 0
    stop_set = stop_at_periods or set()

    for page_no in range(1, total_pages + 1):
        logging.info(f"Fetching page {page_no}/{total_pages} (pageSize={page_size})...")
        body = sign_payload({
            "pageSize": page_size,
            "pageNo": page_no,
            "typeId": type_id,
        })
        resp = session.post(f"{API_BASE_URL}/GetNoaverageEmerdList", json=body, timeout=15)
        resp.raise_for_status()
        payload = resp.json()

        if payload.get("code") != 0:
            raise RuntimeError(
                f"History API error on page {page_no}: code={payload.get('code')} msg={payload.get('msg')}"
            )

        rows = (payload.get("data") or {}).get("list") or []
        if not rows:
            logging.info(f"No rows returned on page {page_no}; stopping.")
            break

        scraped_at = datetime.now(UTC_PLUS_6).isoformat(timespec="milliseconds")
        hit_existing = False

        for row in rows:
            period = str(row.get("issueNumber", "")).strip()
            number = str(row.get("number", "")).strip()
            if not period or not number:
                continue

            if period in stop_set:
                hit_existing = True
                break

            if period in seen_periods:
                overlap_skipped += 1
                continue
            seen_periods.add(period)

            all_records.append({
                "_id": period,
                "period": period,
                "number": number,
                "color": COLOR_MAP.get(number, "unknown"),
                "scraped_at": scraped_at,
            })

        if hit_existing:
            logging.info(f"Reached already-stored period on page {page_no}; stopping early.")
            break

    if overlap_skipped:
        logging.info(f"Skipped {overlap_skipped} overlapping page-boundary row(s).")
    logging.info(f"Finished fetching pages. Collected {len(all_records)} unique rows.")
    return all_records


def drop_duplicate_periods(records):
    """Remove duplicate period entries while preserving order."""
    if not records:
        return records

    deduped_records = []
    seen_periods = set()
    duplicate_count = 0

    for record in records:
        period = record.get("period")
        if not period:
            continue
        if period in seen_periods:
            duplicate_count += 1
            continue
        seen_periods.add(period)
        deduped_records.append(record)

    if duplicate_count:
        logging.warning(f"Dropped {duplicate_count} duplicate period rows before validation.")

    return deduped_records


def get_valid_period_prefix(records):
    """Return the longest leading prefix of records with contiguous period numbers."""
    if len(records) < 2:
        return records

    for index in range(len(records) - 1):
        current_period = records[index]["period"]
        next_period = records[index + 1]["period"]

        try:
            current_last4 = int(current_period[-4:])
            next_last4 = int(next_period[-4:])
        except ValueError:
            logging.error(f"Invalid period format at index {index}: {current_period} -> {next_period}")
            return records[:index + 1]

        difference = current_last4 - next_last4
        if difference not in (1, 2879, -2879):
            logging.error(
                "Period validation failed at index %s: %s -> %s (last4 diff=%s)",
                index,
                current_period,
                next_period,
                difference,
            )
            return records[:index + 1]

    return records


def upsert_records_to_mongo(wingo_collection, records):
    """Bulk-upsert scraped records into MongoDB."""
    if not records:
        logging.info("No records to upload to MongoDB.")
        return

    logging.info(f"Uploading {len(records)} records to MongoDB...")
    operations = [
        UpdateOne({"_id": record["_id"]}, {"$set": record}, upsert=True)
        for record in records
    ]
    result = wingo_collection.bulk_write(operations, ordered=False)
    logging.info(
        f"Task Finished. Added {result.upserted_count} new records "
        f"(updated {result.modified_count} existing)."
    )


def write_debug_records_txt(records, valid_count):
    """Write collected records to a human-readable, column-aligned .txt file for debugging."""
    debug_dir = Path(__file__).resolve().parent / "output" / "debug"
    debug_dir.mkdir(parents=True, exist_ok=True)

    now_local = datetime.now(UTC_PLUS_6)
    file_path = debug_dir / f"mini_records_{now_local.strftime('%Y-%m-%d_%H-%M-%S')}.txt"

    idx_width = max(3, len(str(len(records))))
    period_width = max(17, max((len(str(r.get("period", ""))) for r in records), default=0))
    number_width = max(6, max((len(str(r.get("number", ""))) for r in records), default=0))
    color_width = max(12, max((len(str(r.get("color", ""))) for r in records), default=0))
    valid_width = 5

    header = (
        f"{'#':<{idx_width}}   "
        f"{'Period':<{period_width}}   "
        f"{'Number':<{number_width}}   "
        f"{'Color':<{color_width}}   "
        f"{'Valid':<{valid_width}}   "
        f"Scraped At"
    )
    divider = (
        f"{'-' * idx_width}   "
        f"{'-' * period_width}   "
        f"{'-' * number_width}   "
        f"{'-' * color_width}   "
        f"{'-' * valid_width}   "
        f"{'-' * 29}"
    )

    lines = [
        "=" * len(divider),
        "WinGo Mini Scraper Debug Dump",
        f"Generated At : {now_local.isoformat(timespec='milliseconds')}",
        f"Total Rows   : {len(records)}",
        f"Valid Prefix : {valid_count}",
        "=" * len(divider),
        "",
        header,
        divider,
    ]

    for idx, record in enumerate(records, start=1):
        is_valid = "YES" if idx <= valid_count else "NO"
        lines.append(
            f"{idx:<{idx_width}}   "
            f"{str(record.get('period', '')):<{period_width}}   "
            f"{str(record.get('number', '')):<{number_width}}   "
            f"{str(record.get('color', '')):<{color_width}}   "
            f"{is_valid:<{valid_width}}   "
            f"{str(record.get('scraped_at', ''))}"
        )

    file_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logging.info(f"Saved debug records file: {file_path}")
    return file_path


def run_mini_scraper(save_debug_txt=False, total_pages=5, page_size=100, until_existing=False):
    """Run the fast requests-based WinGo scrape -> validate -> MongoDB upsert cycle."""
    phone_number = os.environ.get("PHONE_NUMBER")
    password = os.environ.get("PASSWORD")
    mongo_uri = os.environ.get("MONGO_URI")

    if not phone_number or not password:
        logging.critical("ERROR: Missing PHONE_NUMBER or PASSWORD in .env file.")
        return

    mongo_client, wingo_collection = connect_to_mongo(mongo_uri)
    if wingo_collection is None:
        logging.error("Run skipped: MongoDB connection is not available.")
        return

    session = create_http_session()

    try:
        if not api_login(session, phone_number, password):
            return

        stop_at_periods = set()
        if until_existing:
            latest_docs = list(
                wingo_collection.find({}, {"_id": 1}).sort("_id", -1).limit(5)
            )
            stop_at_periods = {doc["_id"] for doc in latest_docs if doc.get("_id")}
            if stop_at_periods:
                logging.info(
                    f"Incremental mode enabled; will stop at stored period {latest_docs[0]['_id']}."
                )

        all_records = fetch_wingo_history(
            session,
            total_pages=total_pages,
            page_size=page_size,
            stop_at_periods=stop_at_periods,
        )
        all_records = drop_duplicate_periods(all_records)

        if until_existing and not all_records:
            logging.info("No new records found since the latest stored period.")
            return

        logging.info("Validating period sequence...")
        valid_records = get_valid_period_prefix(all_records)

        if save_debug_txt:
            write_debug_records_txt(all_records, len(valid_records))

        if not valid_records:
            logging.error("Validation failed at the start. Mongo upload was skipped.")
            return

        if len(valid_records) < len(all_records):
            logging.warning(
                "Validation failed mid-sequence. Uploading only valid prefix: %s/%s records.",
                len(valid_records),
                len(all_records),
            )
        else:
            logging.info("Validation passed for all collected records.")

        upsert_records_to_mongo(wingo_collection, valid_records)
    except Exception as e:
        logging.error(f"Mini Scraper Task Failed: {e}")
    finally:
        session.close()
        mongo_client.close()


def parse_args():
    """Parse CLI options for mini_scraper."""
    parser = argparse.ArgumentParser(description="Fast requests-based WinGo scraper.")
    parser.add_argument(
        "--debug-txt",
        action="store_true",
        help="Save a formatted .txt dump of scraped records to scraper/output/debug/.",
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=5,
        help="Number of history pages to fetch (default: 5).",
    )
    parser.add_argument(
        "--page-size",
        type=int,
        default=100,
        help="Rows per page to request, max 100 (default: 100).",
    )
    parser.add_argument(
        "--until-existing",
        action="store_true",
        help="Stop pagination once an already-stored period is reached.",
    )
    return parser.parse_args()


def _env_flag(name):
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


if __name__ == "__main__":
    load_dotenv()
    configure_logging()
    args = parse_args()

    logging.info("=" * 72)
    logging.info("Mini scraper run started")
    try:
        run_mini_scraper(
            save_debug_txt=args.debug_txt or _env_flag("SAVE_DEBUG_TXT"),
            total_pages=args.pages,
            page_size=args.page_size,
            until_existing=args.until_existing,
        )
    finally:
        logging.info("Mini scraper run finished")
        logging.info("=" * 72)
