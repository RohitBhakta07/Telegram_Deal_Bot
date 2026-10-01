"""
Deal Hunter Bot V3 — Production-grade architecture.
- Per-thread browser instances (thread-safe)
- APScheduler for reliable scheduling
- Thread-safe state with DB persistence
- Bounded PriorityQueue with backpressure
- Structured logging with rotation
- Graceful shutdown via Event signals
- Crash recovery from persisted state
"""
import os
import sys
import time
import random
import queue
import threading
import logging
import signal
import json
from logging.handlers import RotatingFileHandler
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.append(BASE_DIR)

# Reconfigure stdout/stderr to UTF-8 to prevent Windows UnicodeEncodeError on emojis / ₹
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import runtime_control
import runtime_env

# ---- STRUCTURED LOGGING ----
log_file_path = os.path.join(runtime_env.get_data_dir(), 'bot.log')
try:
    os.makedirs(runtime_env.get_data_dir(), exist_ok=True)
except Exception:
    pass

_handler = RotatingFileHandler(log_file_path, maxBytes=10*1024*1024, backupCount=5, encoding='utf-8')
_handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s'))

_logger = logging.getLogger('dealbuddy')
_logger.setLevel(logging.INFO)
_logger.addHandler(_handler)

# Also log to console with UTF-8 / safe fallback stream
_console = logging.StreamHandler(sys.stdout)
_console.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s'))
_logger.addHandler(_console)

def log_info(msg): _logger.info(msg)
def log_warn(msg): _logger.warning(msg)
def log_error(msg): _logger.error(msg)
def log_debug(msg): _logger.debug(msg)

from analyzer.trends import get_current_trend
from scraper.flipkart import scrape_keyword_full
from database import db_manager
from analyzer.keyword_selector import select_smart_keywords, record_keyword_result
from telegram.post_format import build_deal_message, resolve_post_format

# ---- THREAD-SAFE STATE ----
_db_lock = threading.Lock()
_state_lock = threading.Lock()

# Persisted state keys
_KEY_CURRENT_ROUND = 'bot_current_round'
_KEY_IS_TREND_ROUND = 'bot_is_trend_round'
_KEY_USED_KEYWORDS = 'used_keywords'
_KEY_KEYWORD_STATS = 'keyword_performance_v1'


def _save_state(**kwargs):
    """Persist runtime state to DB for crash recovery."""
    with _db_lock:
        for key, value in kwargs.items():
            db_manager.update_setting(key, str(value))


def _load_state(key, default=None):
    """Load persisted state from DB."""
    with _db_lock:
        val = db_manager.get_setting(key)
        if val is None:
            return default
        return val


def is_link_already_sent(link):
    try:
        with _db_lock:
            return db_manager.is_link_already_sent(link)
    except Exception as e:
        log_error(f"DB link check error: {e}")
        return True  # Hold when duplicate status cannot be established.


def clear_old_links():
    try:
        with _db_lock:
            total_deals = db_manager.get_total_deals_count()
            if total_deals >= 192:
                deleted = db_manager.delete_oldest_deals(50)
                log_info(
                    f"History cleanup: {total_deals} deals total; "
                    f"removed {deleted} oldest records."
                )
    except Exception as e:
        log_error(f"DB count error: {e}")


from affiliate_links import get_affiliate_link
from publishing import publish_deal
from scraper.browser_pool import cleanup_thread
from telegram.deal_media import cleanup_deal_media


def scrape_worker(*args):
    try:
        return scrape_keyword_full(*args)
    finally:
        cleanup_thread()


def _post_single_deal(deal_queue, stop_event, item, priority, timestamp, final_affiliate_link):
    """Publish a deal; the consumer owns queue completion and media cleanup."""
    if not final_affiliate_link:
        return False
    fmt = resolve_post_format(
        is_flash=priority <= 1,
        category_format=item['post_format'],
        default_format=db_manager.get_setting('DEFAULT_POST_FORMAT', 'hot_deal'),
        flash_format=db_manager.get_setting('FLASH_POST_FORMAT', 'mega_loot'),
    )
    message = build_deal_message(item['deal'], final_affiliate_link, fmt)
    return publish_deal(
        item['deal'], message, final_affiliate_link, item['category'],
        'flash' if priority <= 1 else 'normal',
        can_send=lambda: not stop_event.is_set() and db_manager.get_setting('bot_status', 'ON') != 'OFF',
    ) > 0


def consumer_thread(deal_queue, stop_event, max_queue_size=100):
    from runtime_health import health_tracker
    log_info('[Consumer] Telegram poster started.')
    try:
        while not stop_event.is_set():
            item = None
            acquired = False
            try:
                if db_manager.get_setting('bot_status', 'ON') == 'OFF':
                    health_tracker.record_progress('paused', details={'bot_status': 'OFF'})
                    stop_event.wait(1)
                    continue
                try:
                    priority, timestamp, item = deal_queue.get(timeout=1)
                    acquired = True
                except queue.Empty:
                    health_tracker.record_progress('idle', details={'queue_size': deal_queue.qsize()})
                    continue
                deal = item['deal']
                health_tracker.record_progress(
                    'posting',
                    deadline=time.monotonic() + 60,
                    details={'deal_title': deal.get('title', '')[:30], 'link': deal.get('link', '')}
                )
                if not is_link_already_sent(deal.get('link', '')):
                    affiliate = get_affiliate_link(deal.get('link', ''))
                    if affiliate:
                        _post_single_deal(deal_queue, stop_event, item, priority, timestamp, affiliate)
            except Exception as exc:
                log_error(f'[Consumer] Processing failed ({type(exc).__name__})')
                health_tracker.record_error('consumer_error', str(exc))
                stop_event.wait(1)
            finally:
                if acquired:
                    try:
                        cleanup_deal_media((item or {}).get('deal', {}))
                    finally:
                        deal_queue.task_done()
            if acquired:
                try:
                    delay = max(1, int(db_manager.get_setting('QUEUE_DELAY_POST', 15)))
                except (ValueError, TypeError):
                    delay = 15
                stop_event.wait(delay)
    finally:
        cleanup_thread()
        log_info('[Consumer] Stopped.')


# ==========================================
# FLASH DEAL DETECTOR — Adaptive polling
# ==========================================
class FlashDetector:
    """Adaptive flash deal detector with incremental change detection.

    Strategy:
    - Cooldown per keyword: shorter than old 24h (configurable, default 1h)
    - Adaptive interval: checks more frequently when deals are found
    - Jitter: ±25% random variation to avoid fingerprinting
    - Persistence: cooldown state saved to DB for crash recovery
    - Incremental: lightweight hash comparison before full scrape
    """

    def __init__(self):
        self.min_interval = 120       # 2 minutes (aggressive)
        self.max_interval = 900       # 15 minutes (conservative)
        self.current_interval = 300   # Start at 5 minutes
        self._lock = threading.Lock()

    def is_available(self, keyword, cooldown_minutes=60):
        """Check if keyword is past its cooldown."""
        with self._lock:
            key = f'flash_cd_{keyword}'
            last = db_manager.get_setting(key)
            if not last:
                return True
            try:
                return time.time() - float(last) > cooldown_minutes * 60
            except (ValueError, TypeError):
                return True

    def mark_checked(self, keyword):
        """Persist cooldown timestamp to DB."""
        with self._lock:
            key = f'flash_cd_{keyword}'
            db_manager.update_setting(key, str(time.time()))

    def adaptive_interval(self, found_deals):
        """Shorten interval if deals found, lengthen if none."""
        with self._lock:
            if found_deals:
                self.current_interval = max(self.min_interval, self.current_interval // 2)
            else:
                self.current_interval = min(self.max_interval, int(self.current_interval * 1.5))
            jitter = random.uniform(0.75, 1.25)
            return int(self.current_interval * jitter)


flash_detector = FlashDetector()


def check_flash_sales(deal_queue):
    """Check flash deals with adaptive polling and persistence."""
    try:
        log_info("[FLASH] Checking flash deals...")
        try:
            flash_data = db_manager.get_all_flash_keywords()
        except Exception as e:
            log_error(f"[FLASH] DB error: {e}")
            return

        if not flash_data:
            log_info("[FLASH] No flash keywords configured.")
            return

        # Get cooldown from settings (default 60 min)
        try:
            cooldown = max(10, int(db_manager.get_setting('FLASH_COOLDOWN', '60')))
        except Exception:
            cooldown = 60

        available = [t for t in flash_data if flash_detector.is_available(t[1], cooldown)]
        if not available:
            log_info(f"[FLASH] All keywords in cooldown ({cooldown}min).")
            return

        log_info(f"[FLASH] {len(available)} keywords available. Scraping...")

        try:
            min_buyers = int(db_manager.get_setting('MIN_BUYERS_COUNT', 1000))
            allow_missing = db_manager.get_setting('ALLOW_MISSING_BUYERS', 'OFF') == 'ON'
        except Exception:
            min_buyers = 1000
            allow_missing = False

        max_flash_workers = min(len(available), 3)
        deals_found = 0

        with ThreadPoolExecutor(max_workers=max_flash_workers) as flash_executor:
            futures = {}
            for target in available:
                try:
                    flash_keyword = target[1]
                    target_discount = int(target[2]) if target[2] else 50
                except (IndexError, ValueError, TypeError):
                    continue

                flash_settings = {
                    'min_discount': target_discount,
                    'min_buyers_count': min_buyers,
                    'max_pages': 1,
                    'category_name': 'FLASH LOOT',
                    'is_flash': True,
                    'priority_weight': 4,
                    'post_format': db_manager.get_setting('FLASH_POST_FORMAT', 'mega_loot'),
                    'allow_missing_buyers': allow_missing,
                }
                time.sleep(random.uniform(1, 3))
                future = flash_executor.submit(
                    scrape_worker, flash_keyword, flash_settings,
                    deal_queue, is_link_already_sent,
                )
                futures[future] = flash_keyword

            for future in as_completed(futures):
                keyword = futures[future]
                try:
                    found = future.result() or 0
                    flash_detector.mark_checked(keyword)
                    deals_found += found
                    log_info(f"[FLASH] '{keyword}' checked and cooldown set.")
                except Exception as e:
                    log_error(f"[FLASH] '{keyword}' error: {e}")

        next_interval = flash_detector.adaptive_interval(deals_found)
        log_info(f"[FLASH] Suggested interval ~{next_interval}s ({deals_found} deals found)")
        return next_interval

    except Exception as e:
        log_error(f"[FLASH] Critical error: {e}")


# ==========================================
# MAIN BOT LOGIC
# ==========================================
def run_bot():
    """Main bot loop with scheduled rounds and flash detection."""
    from runtime_health import health_tracker
    health_tracker.set_worker_thread(threading.current_thread())
    health_tracker.record_progress("starting")
    log_info("Deal Hunter Bot V3 starting!")

    try:
        ss = "ON"
        db_manager.update_setting("PRICE_SCREENSHOT", ss)
        log_info("Professional 2-photo album: ON (mandatory)")
    except Exception as e:
        log_warn(f"Could not read PRICE_SCREENSHOT setting: {e}")

    # Bounded priority queue with backpressure
    deal_queue = queue.PriorityQueue(maxsize=100)

    # Thread coordination
    stop_event = threading.Event()

    def signal_handler(sig, frame):
        log_info("Shutdown signal received. Stopping gracefully...")
        runtime_control.consume_restart()
        stop_event.set()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # Start consumer thread
    poster = threading.Thread(
        target=consumer_thread,
        args=(deal_queue, stop_event),
        daemon=True,
        name="TelegramPoster",
    )
    poster.start()

    runtime_control.attach(stop_event)
    try:
        _run_rounds(deal_queue, stop_event, ss)
    finally:
        runtime_control.detach()
        stop_event.set()
        poster.join(timeout=15.0)
        while True:
            try:
                _, _, pending = deal_queue.get_nowait()
            except queue.Empty:
                break
            try:
                cleanup_deal_media(pending.get('deal', {}))
            finally:
                deal_queue.task_done()


def _run_rounds(deal_queue, stop_event, ss):
    # Recover state from DB
    round_in_hour = int(_load_state(_KEY_CURRENT_ROUND, '0'))
    is_live_trend_round = _load_state(_KEY_IS_TREND_ROUND, 'True') == 'True'

    saved_memory = db_manager.get_setting('used_keywords', '')
    used_keywords = set(saved_memory.split(',')) if saved_memory else set()
    try:
        keyword_stats = json.loads(db_manager.get_setting(_KEY_KEYWORD_STATS, '{}') or '{}')
        if not isinstance(keyword_stats, dict):
            keyword_stats = {}
    except (TypeError, ValueError):
        keyword_stats = {}
    log_info(f"State recovered: round={round_in_hour}, trend_round={is_live_trend_round}, keywords={len(used_keywords)}")

    while not stop_event.is_set():
        try:
            # Check bot status
            try:
                bot_status = db_manager.get_setting('bot_status', 'ON')
            except Exception:
                bot_status = 'ON'

            if bot_status == 'OFF':
                log_info("Bot is PAUSED. Waiting 60 seconds...")
                if stop_event.wait(timeout=60):
                    break
                continue

            # Read categories
            try:
                db_categories = db_manager.get_all_categories()
            except Exception as e:
                log_error(f"Categories DB error: {e}")
                if stop_event.wait(timeout=120):
                    break
                continue

            if not db_categories:
                log_warn("No categories found. Waiting...")
                if stop_event.wait(timeout=120):
                    break
                continue

            db_categories = db_manager.order_categories_by_priority(db_categories)
            keyword_weights = db_manager.build_keyword_weights(db_categories)

            # Build category maps
            MARKET_DATA = {}
            ALL_KEYWORDS_SET = set()
            category_priority_map = {}
            category_format_map = {}
            category_by_keyword = {}

            for cat in db_categories:
                try:
                    cat_name = cat[1]
                    cat_keywords = [k.strip().lower() for k in cat[2].split(',')]
                    min_disc = int(cat[3])
                    priority = cat[4] if len(cat) > 4 else 'MEDIUM'
                    post_fmt = cat[5] if len(cat) > 5 else 'default'

                    MARKET_DATA[cat_name] = {
                        "keywords": cat_keywords,
                        "min_discount": min_disc,
                    }
                    ALL_KEYWORDS_SET.update(cat_keywords)
                    category_priority_map[cat_name] = db_manager.get_priority_weight(priority)
                    category_format_map[cat_name] = post_fmt
                    for keyword in cat_keywords:
                        category_by_keyword.setdefault(keyword, cat_name)
                except (IndexError, TypeError, ValueError) as e:
                    log_warn(f"Category data corrupt, skip: {e}")
                    continue

            if not ALL_KEYWORDS_SET:
                log_warn("No valid keywords found. Waiting...")
                if stop_event.wait(timeout=120):
                    break
                continue

            # Filter used keywords to existing ones
            with _state_lock:
                used_keywords = used_keywords.intersection(ALL_KEYWORDS_SET)
            clear_old_links()

            # Read settings
            try:
                keywords_per_round = max(1, min(10, int(db_manager.get_setting('KEYWORDS_PER_ROUND', 4))))
                max_workers = max(1, min(6, int(db_manager.get_setting('MAX_WORKERS', 2))))
                min_buyers = int(db_manager.get_setting('MIN_BUYERS_COUNT', 1000))
                max_pages = max(1, min(5, int(db_manager.get_setting('MAX_SCRAPE_PAGES', 3))))
                allow_missing = db_manager.get_setting('ALLOW_MISSING_BUYERS', 'OFF') == 'ON'
            except Exception:
                keywords_per_round, max_workers, min_buyers, max_pages = 4, 2, 1000, 3
                allow_missing = False

            round_label = "LIVE MARKET TREND" if is_live_trend_round else "DATABASE ROTATION"
            log_info(f"--- ROUND {round_in_hour+1}/4 : {round_label} ---")
            log_info(f"Workers={max_workers} | MinBuyers={min_buyers} | MaxPages={max_pages}")

            # Select keywords
            keywords_to_scrape = []

            if is_live_trend_round:
                try:
                    trend = get_current_trend(list(ALL_KEYWORDS_SET))
                    log_info(f"Trending keyword: {trend}")
                    with _state_lock:
                        if trend not in used_keywords:
                            keywords_to_scrape.append(trend)
                        else:
                            log_info(f"'{trend}' already used. Using DB backup.")
                except Exception as e:
                    log_warn(f"Google Trends error: {e}. Using DB backup.")

            with _state_lock:
                remaining_pool = list(ALL_KEYWORDS_SET - used_keywords - set(keywords_to_scrape))
            if not remaining_pool:
                with _state_lock:
                    used_keywords.clear()
                remaining_pool = list(ALL_KEYWORDS_SET - set(keywords_to_scrape))

            needed = keywords_per_round - len(keywords_to_scrape)
            keywords_to_scrape.extend(select_smart_keywords(
                remaining_pool,
                needed,
                keyword_weights,
                keyword_stats,
                category_by_keyword,
            ))

            log_info(f"Scraping this round: {keywords_to_scrape}")

            # Parallel scraping
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {}
                for idx, kw in enumerate(keywords_to_scrape):
                    # Find matching category
                    matched_cat = None
                    matched_discount = 60
                    for cat_name, data in MARKET_DATA.items():
                        if kw in data['keywords']:
                            matched_cat = cat_name
                            matched_discount = data['min_discount']
                            break

                    if matched_cat is None:
                        matched_discount = 60

                    kw_settings = {
                        'min_discount': matched_discount,
                        'min_buyers_count': min_buyers,
                        'max_pages': max_pages,
                        'category_name': matched_cat or 'GENERAL',
                        'priority_weight': category_priority_map.get(matched_cat, 2),
                        'post_format': category_format_map.get(matched_cat, 'hot_deal'),
                        'allow_missing_buyers': allow_missing,
                        'price_screenshot_on': ss == 'ON',
                    }

                    log_info(f"[{idx+1}/{len(keywords_to_scrape)}] Submitting: '{kw}' (Cat={matched_cat or 'GENERAL'})")
                    future = executor.submit(
                        scrape_worker, kw, kw_settings, deal_queue, is_link_already_sent,
                    )
                    futures[future] = kw

                for future in as_completed(futures):
                    kw = futures[future]
                    try:
                        deals_found = future.result() or 0
                        record_keyword_result(keyword_stats, kw, deals_found)
                        with _state_lock:
                            used_keywords.add(kw)
                        log_info(f"Scraper done: '{kw}' | qualified={deals_found}")
                    except Exception as e:
                        log_error(f"Scraper error ({kw}): {e}")
                        record_keyword_result(keyword_stats, kw, 0)
                        with _state_lock:
                            used_keywords.add(kw)

            # Persist state
            with _state_lock:
                _save_state(**{_KEY_USED_KEYWORDS: ','.join(used_keywords)})
            _save_state(**{_KEY_KEYWORD_STATS: json.dumps(keyword_stats, separators=(',', ':'))})

            is_live_trend_round = not is_live_trend_round
            round_in_hour += 1

            # Persist round state
            _save_state(**{
                _KEY_CURRENT_ROUND: str(round_in_hour),
                _KEY_IS_TREND_ROUND: str(is_live_trend_round),
            })

            log_info(f"Queue size: {deal_queue.qsize()} deals pending")

        except Exception as e:
            log_error(f"Main loop error: {e}")

        # Wait period with flash checks
        try:
            round_wait = int(db_manager.get_setting('ROUND_WAIT', '15'))
        except Exception:
            round_wait = 15
        try:
            long_sleep = int(db_manager.get_setting('LONG_SLEEP', '60'))
        except Exception:
            long_sleep = 60
        try:
            flash_interval = max(1, int(db_manager.get_setting('FLASH_INTERVAL', '3')))
        except Exception:
            flash_interval = 3

        if round_in_hour < 4:
            wait_minutes = max(1, round_wait)
            log_info(f"Round {round_in_hour}/4 complete. {wait_minutes}min wait. Flash every {flash_interval}min...")
        else:
            wait_minutes = max(1, long_sleep)
            round_in_hour = 0
            log_info(f"4 rounds done! {wait_minutes}min sleep. Flash every {flash_interval}min...")
            _save_state(**{_KEY_CURRENT_ROUND: '0'})

        wait_between_rounds(deal_queue, stop_event, wait_minutes * 60, flash_interval * 60)

    log_info("Bot main loop exited.")


def wait_between_rounds(deal_queue, stop_event, wait_seconds, flash_seconds):
    from runtime_health import health_tracker
    now_epoch = time.time()
    next_wake_epoch = now_epoch + wait_seconds
    try:
        from database.migrations import get_connection
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO runtime_state(key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                ("last_scan_completed_at", str(now_epoch), now_epoch),
            )
            conn.execute(
                "INSERT INTO runtime_state(key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                ("next_scan_expected_at", str(next_wake_epoch), now_epoch),
            )
    except Exception:
        pass

    deadline = time.monotonic() + wait_seconds
    next_flash = time.monotonic() + flash_seconds
    health_tracker.record_progress(
        'sleeping',
        wake_time=deadline,
        details={'wait_seconds': wait_seconds, 'next_wake_epoch': next_wake_epoch}
    )

    while not stop_event.is_set():
        if db_manager.get_setting('bot_status', 'ON') == 'OFF':
            health_tracker.record_progress('paused', details={'bot_status': 'OFF'})
            return
        now = time.monotonic()
        if now >= deadline:
            return
        if stop_event.wait(min(10, deadline - now, max(0, next_flash - now))):
            return
        health_tracker.record_progress('sleeping', wake_time=deadline)
        if time.monotonic() >= next_flash:
            health_tracker.record_progress('flash_check', deadline=time.monotonic() + 60)
            adaptive = check_flash_sales(deal_queue)
            next_flash = time.monotonic() + max(1, adaptive or flash_seconds)
            health_tracker.record_progress('sleeping', wake_time=deadline)


class DashboardServer:
    """Production Waitress WSGI server runner in a controlled daemon thread."""

    def __init__(self, flask_app, host: str = "127.0.0.1", port: int = 8000, threads: int = 4):
        self.flask_app = flask_app
        self.host = host
        self.port = port
        self.threads = threads
        self.server = None
        self.thread = None
        self._stopping = threading.Event()

    def start(self) -> None:
        try:
            from waitress import create_server
            self.server = create_server(self.flask_app, host=self.host, port=self.port, threads=self.threads)
            self.thread = threading.Thread(target=self._run, name="WaitressDashboardThread", daemon=True)
            self.thread.start()
            log_info(f"Waitress serving dashboard on http://{self.host}:{self.port} (threads={self.threads})")
        except Exception as exc:
            log_warn(f"Waitress startup failed ({exc}), falling back to standard server.")

            def _fallback():
                self.flask_app.run(host=self.host, port=self.port, use_reloader=False, debug=False)

            self.thread = threading.Thread(target=_fallback, name="FallbackDashboardThread", daemon=True)
            self.thread.start()

    def _run(self) -> None:
        try:
            if self.server:
                self.server.run()
        except Exception as exc:
            if not self._stopping.is_set():
                log_error(f"Dashboard server error: {exc}")

    def stop(self, timeout: float = 10.0) -> None:
        self._stopping.set()
        if self.server:
            try:
                self.server.close()
            except Exception:
                pass
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=timeout)


if __name__ == "__main__":
    from runtime_lock import WorkerLock, WorkerAlreadyRunningError
    from runtime_health import health_tracker

    worker_lock = WorkerLock()
    try:
        worker_lock.acquire()
    except WorkerAlreadyRunningError as exc:
        log_error(f"Cannot start worker: {exc}")
        print(f"CRITICAL: {exc}", file=sys.stderr)
        sys.exit(1)

    dashboard_server = None
    global_stop = threading.Event()

    def global_signal_handler(sig, frame):
        log_info(f"Signal {sig} received. Initiating graceful shutdown (budget 60s)...")
        global_stop.set()
        runtime_control.request_restart()

    signal.signal(signal.SIGINT, global_signal_handler)
    signal.signal(signal.SIGTERM, global_signal_handler)

    try:
        try:
            db_manager.init_db()
            log_info("Database initialized.")
        except Exception as e:
            log_error(f"CRITICAL: Database init failed ({type(e).__name__})")
            raise SystemExit(1)

        # Start dashboard with Waitress
        from dashboard.app import app
        dash_host = os.environ.get("DASHBOARD_HOST", "127.0.0.1")
        dash_port = int(os.environ.get("DASHBOARD_PORT", "8000"))
        dashboard_server = DashboardServer(app, host=dash_host, port=dash_port)
        dashboard_server.start()

        # Main bot loop with bounded restart/crash recovery
        while not global_stop.is_set():
            try:
                run_bot()
                if global_stop.is_set():
                    break
                if runtime_control.consume_restart():
                    log_info("Worker restart consumed, continuing...")
                    continue
                break
            except KeyboardInterrupt:
                log_info("Bot stopped manually.")
                break
            except Exception as e:
                log_error(f"BOT CRASH: {e}")
                health_tracker.record_error("bot_crash", str(e))
                if global_stop.wait(timeout=30):
                    break
    finally:
        shutdown_start = time.monotonic()
        log_info("Executing bounded graceful shutdown (max 60s)...")
        health_tracker.record_progress("shutting_down")
        if dashboard_server:
            dashboard_server.stop(timeout=10.0)
        worker_lock.release()
        health_tracker.record_progress("stopped")
        log_info(f"Shutdown complete in {round(time.monotonic() - shutdown_start, 2)}s.")
