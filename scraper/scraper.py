import argparse
import logging
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient, UpdateOne
from pymongo.errors import ServerSelectionTimeoutError
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

try:
    from . import dom_helpers
except ImportError:
    import dom_helpers

COLOR_MAP = {
    '0': 'red/violet', '1': 'green', '2': 'red', '3': 'green', '4': 'red',
    '5': 'green/violet', '6': 'red', '7': 'green', '8': 'red', '9': 'green'
}

UTC_PLUS_6 = timezone(timedelta(hours=6))


def configure_logging():
    """Configure daily file + console logging and prune older scraper log files."""
    log_dir = Path(__file__).resolve().parent / "output" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    today_name = f"scraper_{datetime.now().strftime('%Y-%m-%d')}.log"
    log_file = log_dir / today_name

    for existing in log_dir.glob("scraper_*.log"):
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
        logging.critical("❌ ERROR: MONGO_URI not found in .env file.")
        return None, None

    for attempt in range(1, max_attempts + 1):
        client = None
        try:
            client = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)
            client.admin.command('ping')
            db = client['Restless_Gambler']
            collection = db['Wingo_Dataset']
            logging.info("✅ Connected to MongoDB successfully.")
            return client, collection
        except ServerSelectionTimeoutError:
            logging.error(f"❌ ERROR: Failed to connect to MongoDB. Attempt {attempt}")
            if client is not None:
                client.close()
            if attempt < max_attempts:
                time.sleep(2)

    return None, None


def get_valid_period_prefix(records):
    """Return the longest leading prefix of records with contiguous period numbers."""
    if len(records) < 2:
        return records

    for index in range(len(records) - 1):
        current_period = records[index]['period']
        next_period = records[index + 1]['period']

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


def drop_duplicate_periods(records):
    """Remove duplicate period entries while preserving order."""
    if not records:
        return records

    deduped_records = []
    seen_periods = set()
    duplicate_count = 0

    for record in records:
        period = record.get('period')
        if not period:
            continue

        if period in seen_periods:
            duplicate_count += 1
            continue

        seen_periods.add(period)
        deduped_records.append(record)

    if duplicate_count:
        logging.warning(
            "Dropped %s duplicate period rows before validation.",
            duplicate_count,
        )

    return deduped_records


def perform_login(driver, wait, phone_number, password, max_retries=3):
    """Log into hgnice.bet using semantic field/button discovery without positional XPaths."""
    driver.get("https://hgnice.bet/#/login")
    time.sleep(3)

    for attempt in range(1, max_retries + 1):
        try:
            logging.info(f"Attempting login (Attempt {attempt}/{max_retries})")
            elements = wait.until(lambda d: d.execute_script(dom_helpers.LOGIN_ELEMENTS_SCRIPT))
            phone_field = elements["phoneInput"]
            password_field = elements["passwordInput"]
            login_button = elements["loginButton"]

            phone_field.clear()
            phone_field.send_keys(phone_number)
            password_field.clear()
            password_field.send_keys(password)

            if not dom_helpers.click_element(driver, login_button):
                raise RuntimeError("Login button found, but click failed.")

            logging.info("Login successful")
            return True
        except Exception as e:
            logging.error(f"Login failed: {e}")
            if attempt < max_retries:
                driver.refresh()
                time.sleep(4)

    return False


def close_popups(driver, max_popups=10, initial_wait=6.0, inter_popup_wait=2.0):
    """Detect visible dialogs/overlays/popups and click their close buttons without explicit XPaths."""
    logging.info("Checking and closing popups...")
    closed_count = 0
    deadline = time.monotonic() + initial_wait
    loading_deadline = time.monotonic() + 15.0

    while closed_count < max_popups:
        detection = driver.execute_script(dom_helpers.POPUP_DETECTION_SCRIPT) or {}
        popup = detection.get("popup")
        is_loading = bool(detection.get("isLoading"))
        on_login_page = "/login" in (driver.current_url or "").lower()

        if not popup:
            now = time.monotonic()
            if now < deadline or ((is_loading or on_login_page) and now < loading_deadline):
                time.sleep(0.4)
                continue
            break

        close_candidates = detection.get("closeCandidates") or []
        popup_desc = f"<{detection.get('popupTag', 'div')} class='{detection.get('popupClass', '')}'>"
        logging.info(f"Detected popup/overlay {popup_desc} with {len(close_candidates)} close candidate(s).")

        dismissed = False
        for candidate in close_candidates:
            if dom_helpers.click_element(driver, candidate):
                time.sleep(0.6)
                if not dom_helpers.is_element_still_visible(driver, popup):
                    dismissed = True
                    closed_count += 1
                    logging.info(f"Closed popup #{closed_count}.")
                    break

        if not dismissed:
            try:
                driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
                time.sleep(0.6)
                if not dom_helpers.is_element_still_visible(driver, popup):
                    dismissed = True
                    closed_count += 1
                    logging.info(f"Closed popup #{closed_count} via Escape key.")
            except Exception:
                pass

        if not dismissed:
            logging.warning(f"Could not dismiss popup {popup_desc}; stopping popup cleanup.")
            break

        deadline = time.monotonic() + inter_popup_wait

    if closed_count == 0:
        logging.info("No popups detected.")
    else:
        logging.info(f"Finished closing {closed_count} popup(s).")


def go_to_wingo_page(driver, wait):
    """Locate and click the WinGo game entry button."""
    logging.info("Navigating to WinGo page...")
    wingo_btn = wait.until(lambda d: d.execute_script(dom_helpers.WINGO_BUTTON_SCRIPT))
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", wingo_btn)
    time.sleep(0.3)
    if not dom_helpers.click_element(driver, wingo_btn):
        raise RuntimeError("Found WinGo button, but failed to click it.")
    time.sleep(3)
    logging.info("Reached WinGo page.")


def wait_for_clock_and_read_rows(driver, wait, total_pages=15, clock_timeout=90):
    """Pre-navigate to page 2, wait for clock sync, ensure page 1, and scrape history pages."""
    def get_current_page_number():
        nodes = driver.find_elements(By.CSS_SELECTOR, ".history .record-foot-page, .record-foot-page")
        if not nodes:
            return None
        text = nodes[0].text.strip()
        if "/" not in text:
            return None
        try:
            return int(text.split("/", 1)[0].strip())
        except ValueError:
            return None

    def get_first_visible_period():
        rows = driver.execute_script(dom_helpers.READ_HISTORY_ROWS_SCRIPT) or []
        return rows[0]["period"] if rows else ""

    pre_sync_page1_first = ""
    # Move to page 2 while waiting for the clock so a round reset is clearly reflected.
    try:
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".history .record-foot-next, .record-foot-next")))
        if get_current_page_number() == 1:
            pre_sync_page1_first = get_first_visible_period()
        if get_current_page_number() != 2:
            logging.info("Navigating to page 2 before waiting for clock sync...")
            next_btn = driver.find_element(By.CSS_SELECTOR, ".history .record-foot-next, .record-foot-next")
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", next_btn)
            dom_helpers.click_element(driver, next_btn)
            WebDriverWait(driver, 6).until(lambda _d: get_current_page_number() == 2)
            logging.info("Now on page 2; waiting for clock sync.")
    except Exception as e:
        logging.warning(f"Could not pre-navigate to page 2 before clock sync: {e}")

    logging.info("Waiting for clock sync (00:00)...")
    clock_deadline = time.monotonic() + clock_timeout
    prev_seconds = None

    while True:
        time_str = driver.execute_script(dom_helpers.CLOCK_READ_SCRIPT)
        if time_str:
            if time_str == "00:00":
                break
            try:
                mins, secs = map(int, time_str.split(":"))
                curr_seconds = mins * 60 + secs
                if prev_seconds is not None and prev_seconds <= 2 and curr_seconds > prev_seconds + 5:
                    logging.info(f"Detected clock rollover ({prev_seconds}s -> {time_str}); synced.")
                    break
                prev_seconds = curr_seconds
            except ValueError:
                pass

        if time.monotonic() >= clock_deadline:
            logging.warning("Timed out waiting for clock sync; continuing with row reads.")
            break
        time.sleep(0.25)

    time.sleep(2)

    current_page_num = get_current_page_number()
    if current_page_num != 1:
        logging.info(f"Page is at {current_page_num} after clock sync; navigating back to page 1...")
        for _ in range(max(1, (current_page_num or 2) - 1)):
            if get_current_page_number() == 1:
                break
            prev_btn = driver.find_element(By.CSS_SELECTOR, ".history .record-foot-previous, .record-foot-previous")
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", prev_btn)
            dom_helpers.click_element(driver, prev_btn)
            try:
                WebDriverWait(driver, 6).until(lambda _d: get_current_page_number() == 1)
                break
            except Exception:
                continue
    else:
        logging.info("Page automatically reset to page 1 after clock sync.")

    if pre_sync_page1_first:
        try:
            WebDriverWait(driver, 8).until(
                lambda _d: (latest := get_first_visible_period()) and latest != pre_sync_page1_first
            )
            logging.info(f"Page 1 updated with new period: {pre_sync_page1_first} -> {get_first_visible_period()}.")
        except Exception:
            logging.warning(f"Page 1 top period is still {pre_sync_page1_first} after clock sync; continuing.")

    logging.info("Clock synced. Starting row reads.")

    all_records = []
    previous_page_first_period = None

    def read_current_page_records():
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".history .record-body, .record-body")))
        raw_rows = driver.execute_script(dom_helpers.READ_HISTORY_ROWS_SCRIPT) or []
        scraped_at = datetime.now(UTC_PLUS_6).isoformat(timespec='milliseconds')
        return [
            {
                '_id': row['period'],
                'period': row['period'],
                'number': row['number'],
                'color': COLOR_MAP.get(row['number'], 'unknown'),
                'scraped_at': scraped_at,
            }
            for row in raw_rows
        ]

    for current_page in range(1, total_pages + 1):
        logging.info(f"Reading page {current_page}/{total_pages}...")

        page_records = []
        for attempt in range(1, 4):
            candidate_records = read_current_page_records()
            if not candidate_records:
                logging.warning(
                    "No rows found on page %s (attempt %s/3). Retrying...",
                    current_page,
                    attempt,
                )
                time.sleep(0.6)
                continue

            current_first_period = candidate_records[0]['period']
            if previous_page_first_period and current_first_period == previous_page_first_period:
                logging.warning(
                    "Page %s appears unchanged after navigation (attempt %s/3). Retrying read...",
                    current_page,
                    attempt,
                )
                time.sleep(0.8)
                continue

            page_records = candidate_records
            break

        if not page_records:
            page_records = read_current_page_records()
            if page_records and previous_page_first_period and page_records[0]['period'] == previous_page_first_period:
                logging.warning(
                    "Page %s still appears unchanged after retries; continuing with captured rows.",
                    current_page,
                )

        all_records.extend(page_records)
        if page_records:
            previous_page_first_period = page_records[0]['period']

        if current_page < total_pages:
            next_btn = driver.find_element(By.CSS_SELECTOR, ".history .record-foot-next, .record-foot-next")
            if "disabled" in (next_btn.get_attribute("class") or "").split():
                logging.info("Reached final available history page; stopping pagination.")
                break

            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", next_btn)
            dom_helpers.click_element(driver, next_btn)
            if previous_page_first_period:
                try:
                    WebDriverWait(driver, 6).until(
                        lambda _driver: (
                            get_current_page_number() == current_page + 1
                            and (new_first := get_first_visible_period())
                            and new_first != previous_page_first_period
                        )
                    )
                except Exception:
                    logging.warning(
                        "Timed out waiting for page %s -> %s transition; continuing with retry logic.",
                        current_page,
                        current_page + 1,
                    )

    logging.info(f"Finished reading pages. Collected {len(all_records)} total rows.")
    return all_records


def upsert_records_to_mongo(wingo_collection, records):
    """Bulk-upsert scraped records into MongoDB."""
    if not records:
        logging.info("No records to upload to MongoDB.")
        return

    logging.info(f"Uploading {len(records)} records to MongoDB...")
    operations = [
        UpdateOne({'_id': record['_id']}, {'$set': record}, upsert=True)
        for record in records
    ]
    result = wingo_collection.bulk_write(operations, ordered=False)
    logging.info(
        f"✅ Task Finished. Added {result.upserted_count} new records "
        f"(updated {result.modified_count} existing)."
    )


def write_debug_records_txt(records, valid_count):
    """Write collected records to a human-readable, column-aligned .txt file for debugging."""
    debug_dir = Path(__file__).resolve().parent / "output" / "debug"
    debug_dir.mkdir(parents=True, exist_ok=True)

    now_local = datetime.now(UTC_PLUS_6)
    file_path = debug_dir / f"records_{now_local.strftime('%Y-%m-%d_%H-%M-%S')}.txt"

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
        "WinGo Scraper Debug Dump",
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


def save_failure_screenshot(driver):
    """Capture a screenshot on unexpected failure to aid debugging."""
    try:
        debug_dir = Path(__file__).resolve().parent / "output" / "debug"
        debug_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(UTC_PLUS_6).strftime("%Y-%m-%d_%H-%M-%S")
        screenshot_path = debug_dir / f"failure_{ts}.png"
        driver.save_screenshot(str(screenshot_path))
        logging.info(f"Saved failure screenshot: {screenshot_path} (URL: {driver.current_url})")
    except Exception as screenshot_err:
        logging.warning(f"Could not save failure screenshot: {screenshot_err}")


def run_scraper_task(save_debug_txt=False, headless=False, total_pages=15, clock_timeout=90):
    """Run a full login -> popup cleanup -> WinGo scrape -> validate -> MongoDB upsert cycle."""
    phone_number = os.environ.get('PHONE_NUMBER')
    password = os.environ.get('PASSWORD')
    mongo_uri = os.environ.get('MONGO_URI')

    if not phone_number or not password:
        logging.critical("ERROR: Missing PHONE_NUMBER or PASSWORD in .env file.")
        return

    mongo_client, wingo_collection = connect_to_mongo(mongo_uri)
    if wingo_collection is None:
        logging.error("Run skipped: MongoDB connection is not available.")
        return

    chrome_options = Options()
    if headless:
        chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--mute-audio")
    chrome_options.add_argument("--log-level=3")
    chrome_options.add_argument("--disable-logging")
    chrome_options.add_argument("--disable-background-networking")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
    chrome_options.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
    )

    driver = None

    try:
        logging.info("Initializing local WebDriver...")
        service = Service(ChromeDriverManager().install(), log_output=subprocess.DEVNULL)
        driver = webdriver.Chrome(service=service, options=chrome_options)
        wait = WebDriverWait(driver, 15)

        if not perform_login(driver, wait, phone_number, password):
            return

        close_popups(driver)
        go_to_wingo_page(driver, wait)
        all_records = wait_for_clock_and_read_rows(
            driver,
            wait,
            total_pages=total_pages,
            clock_timeout=clock_timeout,
        )

        all_records = drop_duplicate_periods(all_records)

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
        logging.error(f"❌ Scraper Task Failed: {e}")
        if driver is not None:
            save_failure_screenshot(driver)
    finally:
        if driver is not None:
            driver.quit()
        if mongo_client is not None:
            mongo_client.close()


def parse_args():
    """Parse CLI options for the WinGo scraper."""
    parser = argparse.ArgumentParser(description="Run the WinGo scraper.")
    parser.add_argument(
        "--debug-txt",
        action="store_true",
        help="Save a formatted .txt dump of scraped records to scraper/output/debug/.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run Chrome in headless mode.",
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=15,
        help="Number of history pages to scrape (default: 15).",
    )
    parser.add_argument(
        "--clock-timeout",
        type=int,
        default=90,
        help="Maximum seconds to wait for clock sync (default: 90).",
    )
    return parser.parse_args()


def _env_flag(name):
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


if __name__ == "__main__":
    load_dotenv()
    configure_logging()
    args = parse_args()

    logging.info("=" * 72)
    logging.info("Run started")
    try:
        run_scraper_task(
            save_debug_txt=args.debug_txt or _env_flag("SAVE_DEBUG_TXT"),
            headless=args.headless or _env_flag("HEADLESS"),
            total_pages=args.pages,
            clock_timeout=args.clock_timeout,
        )
    finally:
        logging.info("Run finished")
        logging.info("=" * 72)
