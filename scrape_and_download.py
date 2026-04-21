#!/usr/bin/env python3
"""
scrape_and_download.py
----------------------
Unified script: scrapes video URLs from the Fitch portal and
immediately downloads each video — no CDN-link expiry risk.

Folder structure mirrors the existing PDF layout:
  fitch_library/
  └── EPS - Ethical and Professional Standards/
      ├── Topic Workshop/
      │   └── *.mp4
      ├── Module 01 - .../
      │   └── *.mp4

Key features:
  • Checks disk BEFORE clicking — skips videos already downloaded
  • URL is captured → download starts immediately (no expiry gap)
  • Saves a rolling video_links.json so you have a full log
  • Graceful Ctrl-C: saves progress and exits cleanly
  • Verbose output so you always know what is happening
  • Designed for 1000+ videos with minimal memory footprint

Usage:
    python3 scrape_and_download.py [--out fitch_library] [--retry 2]
"""

import getpass
import json
import re
import sys
import time
import argparse
import shutil
from datetime import datetime
from pathlib import Path
from collections import OrderedDict
from typing import Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.common.action_chains import ActionChains

# ─────────────────────────────────────────────────────────────────────────────
LOGIN_URL    = "https://portal.fitchexamprep.com/login/"
LIBRARY_URL  = "https://portal.fitchexamprep.com/library/"
OUTPUT_JSON  = "video_links.json"
DEFAULT_OUT  = "fitch_library"
SCROLL_PAUSE = 1.0
PLAY_WAIT    = 12        # seconds to wait for Brightcove CDN URL
CHUNK_SIZE   = 524288    # 512 KB
DELAY_AFTER  = 0.5       # seconds between videos
# ─────────────────────────────────────────────────────────────────────────────

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}

DIVIDER      = "=" * 70
THIN_DIVIDER = "-" * 70


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def safe_name(text: str, max_len: int = 80) -> str:
    text = text.strip()
    text = re.sub(r'[\\/*?:"<>|]', " ", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text[:max_len]


def sizeof_fmt(num: float) -> str:
    for unit in ["B", "KB", "MB", "GB"]:
        if num < 1024.0:
            return f"{num:.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} TB"


def folder_for_video(base_dir: Path, video: dict) -> Path:
    """Return the destination folder for a given video dict."""
    code        = safe_name(video.get("code", ""))
    title       = safe_name(video.get("topic", "Unknown"))
    topic_label = f"{code} - {title}" if code else title

    mod_num  = video.get("module_number", "").strip()
    mod_name = safe_name(video.get("module_name", "misc"))

    if not mod_num or mod_name == "_misc":
        subfolder = "Topic Workshop"
    else:
        num_str   = f"{int(mod_num):02d}" if mod_num.isdigit() else mod_num
        subfolder = f"Module {num_str} - {mod_name}"

    return base_dir / topic_label / subfolder


def dest_path_for_video(base_dir: Path, video: dict, url: str = "") -> Path:
    """Return the full file path where this video will be saved."""
    folder     = folder_for_video(base_dir, video)
    title_safe = safe_name(video.get("title", "video"))

    ext = ".mp4"
    if url:
        url_basename = url.split("?")[0].split("/")[-1]
        if re.search(r'\.(mp4|m4v|mov|webm)$', url_basename, re.I):
            ext = Path(url_basename).suffix

    return folder / (title_safe + ext)


def video_already_on_disk(base_dir: Path, video: dict) -> Optional[Path]:
    """
    Check whether this video already exists on disk.
    Checks .mp4 first (most common), then other variants.
    Returns the Path if found, else None.
    """
    folder     = folder_for_video(base_dir, video)
    title_safe = safe_name(video.get("title", "video"))

    for ext in [".mp4", ".m4v", ".mov", ".webm"]:
        p = folder / (title_safe + ext)
        if p.exists() and p.stat().st_size > 0:
            return p
    return None


# ─────────────────────────────────────────────────────────────────────────────
# JSON progress tracker
# ─────────────────────────────────────────────────────────────────────────────

class ProgressLog:
    """
    Keeps a running video_links.json that mirrors what has been downloaded.
    Uses the same structured format as the original scraper output.
    """

    def __init__(self, path: str = OUTPUT_JSON):
        self.path   = Path(path)
        self.videos = []   # flat list of dicts

    def load_existing(self) -> set:
        """
        Load an existing JSON file and return a set of (topic, module_number, title)
        keys for videos that already have a URL recorded.
        """
        keys = set()
        if not self.path.exists():
            print(f"[INFO] No existing {self.path} — will create fresh log.")
            return keys

        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)

            for topic in data:
                for module in topic.get("modules", []):
                    for item in module.get("items", []):
                        if item.get("url"):
                            key = (
                                topic["topic"],
                                module["module_number"],
                                item["title"]
                            )
                            keys.add(key)
                            self.videos.append({
                                "topic":         topic["topic"],
                                "code":          topic.get("code", ""),
                                "module_number": module["module_number"],
                                "module_name":   module["module_name"],
                                "title":         item["title"],
                                "ref_id":        item.get("ref_id", ""),
                                "url":           item["url"],
                                "captured_at":   item.get("captured_at", "")
                            })

            print(f"[INFO] Loaded {len(keys)} previously recorded videos from {self.path}.")
        except Exception as exc:
            print(f"[WARN] Could not load {self.path}: {exc} — starting fresh.")

        return keys

    def add(self, video: dict, url: str):
        """Record a newly downloaded video and flush to disk."""
        entry = {
            "topic":         video["topic"],
            "code":          video.get("code", ""),
            "module_number": video["module_number"],
            "module_name":   video["module_name"],
            "title":         video["title"],
            "ref_id":        video.get("ref_id", ""),
            "url":           url,
            "captured_at":   datetime.now().isoformat()
        }
        self.videos.append(entry)
        self._flush()

    def _flush(self):
        """Write structured JSON to disk atomically."""
        structured = self._build_structured()
        tmp = str(self.path) + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(structured, f, indent=2, ensure_ascii=False)
            Path(tmp).replace(self.path)
        except Exception as exc:
            print(f"[WARN] Could not save progress log: {exc}")

    def _build_structured(self):
        topics = OrderedDict()
        for v in self.videos:
            tkey = (v["topic"], v["code"])
            mkey = (v["module_number"], v["module_name"])
            topics.setdefault(tkey, OrderedDict()).setdefault(mkey, []).append({
                "type":        "video",
                "title":       v["title"],
                "ref_id":      v["ref_id"],
                "url":         v["url"],
                "captured_at": v.get("captured_at", "")
            })
        return [
            {
                "topic": t, "code": c,
                "modules": [
                    {"module_number": mn, "module_name": mname, "items": items}
                    for (mn, mname), items in mods.items()
                ]
            }
            for (t, c), mods in topics.items()
        ]


# ─────────────────────────────────────────────────────────────────────────────
# Downloader
# ─────────────────────────────────────────────────────────────────────────────

def make_session(retries: int = 2) -> requests.Session:
    sess  = requests.Session()
    retry = Retry(
        total=retries,
        backoff_factor=1.5,
        status_forcelist=[429, 500, 502, 503, 504],
    )
    sess.mount("https://", HTTPAdapter(max_retries=retry))
    sess.mount("http://",  HTTPAdapter(max_retries=retry))
    sess.headers.update(HEADERS)
    return sess


def download_video(sess: requests.Session, url: str, dest: Path) -> bool:
    """Stream-download a video to dest. Returns True on success."""
    if dest.exists() and dest.stat().st_size > 0:
        print(f"    [SKIP] File already exists on disk ({sizeof_fmt(dest.stat().st_size)})")
        return True

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")

    print(f"  Streaming to disk: {dest.name}")

    try:
        with sess.get(url, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            total      = int(resp.headers.get("content-length", 0))
            downloaded = 0

            with open(tmp, "wb") as f:
                for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total:
                            pct = downloaded / total * 100
                            bar = "#" * int(pct / 5)
                            print(
                                f"\r    [{bar:<20}] {pct:5.1f}%  "
                                f"{sizeof_fmt(downloaded)} / {sizeof_fmt(total)}   ",
                                end="", flush=True
                            )
        print()   # newline after progress bar
        tmp.rename(dest)
        print(f"     Saved  ({sizeof_fmt(dest.stat().st_size)})")
        return True

    except requests.exceptions.RequestException as exc:
        print(f"\n    [ERROR] Network error: {exc}")
    except Exception as exc:
        print(f"\n    [ERROR] Unexpected: {exc}")

    if tmp.exists():
        tmp.unlink()
    return False


# ─────────────────────────────────────────────────────────────────────────────
# Selenium helpers
# ─────────────────────────────────────────────────────────────────────────────

def find_chromedriver() -> str:
    for p in [
        "/usr/bin/chromedriver",
        "/usr/lib/chromium/chromedriver",
        "/usr/lib/chromium-browser/chromedriver",
        "/snap/bin/chromium.chromedriver",
    ]:
        if Path(p).exists():
            return p
    found = shutil.which("chromedriver")
    if found:
        return found
    raise FileNotFoundError(
        "chromedriver not found. Install with: sudo apt install chromium-driver"
    )


def make_driver() -> webdriver.Chrome:
    opts = Options()
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1600,960")
    opts.add_experimental_option("excludeSwitches", ["enable-logging"])

    for cp in ["/usr/bin/chromium", "/usr/bin/chromium-browser", "/snap/bin/chromium"]:
        if Path(cp).exists():
            opts.binary_location = cp
            break

    drv_path = find_chromedriver()
    print(f"[INFO] Using chromedriver: {drv_path}")
    return webdriver.Chrome(service=Service(executable_path=drv_path), options=opts)


def do_login(driver, username: str, password: str):
    print("[INFO] Navigating to login page …")
    driver.get(LOGIN_URL)
    wait = WebDriverWait(driver, 20)

    uf = wait.until(EC.presence_of_element_located(
        (By.CSS_SELECTOR, "input[name='username'],input[name='email'],input[type='email']")
    ))
    uf.clear(); uf.send_keys(username)

    pf = driver.find_element(By.CSS_SELECTOR, "input[type='password']")
    pf.clear(); pf.send_keys(password)
    pf.submit()

    time.sleep(3)
    if "login" in driver.current_url.lower():
        print("[FATAL] Login failed — check credentials.")
        sys.exit(1)
    print("[INFO] Login successful.")


def scroll_full_page(driver):
    print("[INFO] Scrolling page to load all dynamic content …")
    last = driver.execute_script("return document.body.scrollHeight")
    while True:
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(SCROLL_PAUSE)
        new = driver.execute_script("return document.body.scrollHeight")
        if new == last:
            time.sleep(SCROLL_PAUSE)
            if driver.execute_script("return document.body.scrollHeight") == new:
                break
        last = new
    print("[INFO] Page fully loaded (no more scroll expansion).")


def collect_video_metadata(driver) -> list:
    """Walk the DOM and build a flat list of video metadata dicts."""
    print("[INFO] Parsing DOM for video elements …")

    videos          = []
    current_topic   = ("Unknown", "")
    current_module  = ("", "")

    elements = driver.find_elements(
        By.CSS_SELECTOR, ".library-item-header, .col-xs-9, .video-box"
    )

    for el in elements:
        classes = el.get_attribute("class") or ""

        if "library-item-header" in classes:
            text = el.text.strip().replace("Topic Workshops:", "").strip()
            code = ""
            try:
                bubble = el.find_element(By.CSS_SELECTOR, ".library-item-bubble")
                code   = bubble.text.strip()
                text   = text.replace(code, "").strip()
            except Exception:
                pass
            current_topic  = (text, code)
            current_module = ("", "")

        elif "col-xs-9" in classes:
            mod_num, mod_name = "", el.text.strip()
            try:
                mod_num  = (el.find_element(By.TAG_NAME, "strong")
                              .text.strip().rstrip(":").replace("Module", "").strip())
                mod_name = el.find_element(By.CSS_SELECTOR, ".library-item-name").text.strip()
            except Exception:
                pass
            current_module = (mod_num, mod_name)

        elif "video-box" in classes:
            title  = el.get_attribute("title") or ""
            ref_id = el.get_attribute("data-ref-id") or ""
            try:
                title = el.find_element(By.CSS_SELECTOR, ".col-sm-10").text.strip() or title
            except Exception:
                pass

            videos.append({
                "index":         len(videos),
                "topic":         current_topic[0],
                "code":          current_topic[1],
                "module_number": current_module[0],
                "module_name":   current_module[1],
                "title":         title,
                "ref_id":        ref_id,
            })

    print(f"[INFO] Found {len(videos)} video elements in DOM.")
    return videos


def safe_click(driver, element) -> bool:
    driver.execute_script(
        "arguments[0].scrollIntoView({behavior:'instant',block:'center'});", element
    )
    time.sleep(0.3)
    try:
        WebDriverWait(driver, 3).until(EC.element_to_be_clickable(element))
        element.click()
        return True
    except Exception:
        pass
    try:
        ActionChains(driver).move_to_element(element).pause(0.2).click().perform()
        return True
    except Exception:
        pass
    try:
        driver.execute_script("arguments[0].click();", element)
        return True
    except Exception:
        return False


def play_video(driver) -> bool:
    for selector in [
        ".vjs-big-play-button",
        "button.vjs-play-control",
        "[aria-label='Play Video']",
        "[aria-label='Play']",
        ".vjs-play-control",
    ]:
        try:
            btn = WebDriverWait(driver, 5).until(
                EC.element_to_be_clickable((By.CSS_SELECTOR, selector))
            )
            driver.execute_script("arguments[0].click();", btn)
            return True
        except Exception:
            continue
    return False


def get_download_url(driver) -> Optional[str]:
    """Poll the Brightcove download control for a CDN URL."""
    deadline = time.time() + PLAY_WAIT
    while time.time() < deadline:
        try:
            links = driver.find_elements(By.CSS_SELECTOR, ".vjs-download-control a")
            for a in links:
                href = a.get_attribute("href") or ""
                if "brightcovecdn.com" in href and ".mp4" in href:
                    return href
        except Exception:
            pass
        time.sleep(0.5)
    return None


def close_modal(driver):
    try:
        driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
        time.sleep(0.3)
        return
    except Exception:
        pass
    for selector in [".modal .close", ".close-btn", "[data-dismiss='modal']",
                     "button.close", ".modal-close"]:
        try:
            btn = driver.find_element(By.CSS_SELECTOR, selector)
            if btn.is_displayed():
                btn.click()
                time.sleep(0.3)
                return
        except Exception:
            pass


def find_video_element(driver, video: dict):
    ref_id = video.get("ref_id", "")
    title  = video.get("title", "")

    if ref_id:
        try:
            return driver.find_element(
                By.CSS_SELECTOR, f'.video-box[data-ref-id="{ref_id}"]'
            )
        except Exception:
            pass

    for box in driver.find_elements(By.CSS_SELECTOR, ".video-box"):
        try:
            if box.find_element(By.CSS_SELECTOR, ".col-sm-10").text.strip() == title:
                return box
        except Exception:
            continue
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Resume prompt
# ─────────────────────────────────────────────────────────────────────────────

def ask_resume_position(videos: list, base_dir: Path) -> int:
    total      = len(videos)
    on_disk    = sum(1 for v in videos if video_already_on_disk(base_dir, v))

    print(DIVIDER)
    print("  RESUME OPTIONS")
    print(DIVIDER)
    print(f"  Total videos discovered : {total}")
    print(f"  Already on disk         : {on_disk}")
    print(f"  Effectively remaining   : {total - on_disk}")
    print()
    print("  1. Start from beginning (already-downloaded videos will be skipped automatically)")
    print("  2. Enter a custom start index")
    print("  3. Find and start from the first video NOT yet on disk")
    print(DIVIDER)

    while True:
        choice = input("  Your choice (1-3): ").strip()
        if choice == "1":
            return 0
        elif choice == "2":
            try:
                idx = int(input(f"  Enter start index (1–{total}): ")) - 1
                if 0 <= idx < total:
                    return idx
                print(f"  Must be between 1 and {total}.")
            except ValueError:
                print("  Please enter a valid number.")
        elif choice == "3":
            for i, v in enumerate(videos):
                if not video_already_on_disk(base_dir, v):
                    print(f"  → First missing video is #{i+1}: {v['title'][:60]}")
                    return i
            print("  All videos are already on disk — nothing to do!")
            return total
        else:
            print("  Invalid choice. Please enter 1, 2, or 3.")


# ─────────────────────────────────────────────────────────────────────────────
# Main orchestrator
# ─────────────────────────────────────────────────────────────────────────────

def run(username: str, password: str, base_dir: Path, retries: int):
    print(DIVIDER)
    print("  Fitch Exam Prep — Scrape & Download (Unified)")
    print(f"  Output folder : {base_dir.resolve()}")
    print(f"  Started at    : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(DIVIDER)

    # ── Load existing JSON log ──────────────────────────────────────────────
    log = ProgressLog(OUTPUT_JSON)
    log.load_existing()

    # ── Start browser ───────────────────────────────────────────────────────
    print("\n[INFO] Launching Chrome browser …")
    driver = make_driver()
    sess   = make_session(retries=retries)

    try:
        do_login(driver, username, password)

        print(f"\n[INFO] Navigating to library: {LIBRARY_URL}")
        driver.get(LIBRARY_URL)
        WebDriverWait(driver, 30).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, ".library-item-header"))
        )
        time.sleep(2)

        scroll_full_page(driver)
        videos = collect_video_metadata(driver)

        if not videos:
            print("[FATAL] No videos found in DOM. Exiting.")
            return

        base_dir.mkdir(parents=True, exist_ok=True)

        # ── Pre-scan disk ────────────────────────────────────────────────────
        print("\n[INFO] Scanning disk for already-downloaded videos …")
        already_on_disk = sum(1 for v in videos if video_already_on_disk(base_dir, v))
        print(f"[INFO] {already_on_disk} / {len(videos)} videos already present on disk.")

        # ── Ask resume position ──────────────────────────────────────────────
        start_index = ask_resume_position(videos, base_dir)

        if start_index >= len(videos):
            print("\n[INFO] Nothing left to do. All videos are already on disk.")
            return

        # ── Stats ────────────────────────────────────────────────────────────
        stats = {"downloaded": 0, "skipped_disk": 0, "url_failed": 0, "dl_failed": 0}
        total = len(videos)

        print(f"\n[INFO] Starting from video #{start_index + 1} of {total}")
        print(f"[INFO] Saving videos under: {base_dir.resolve()}")
        print(DIVIDER)

        # ── Main loop ────────────────────────────────────────────────────────
        for idx in range(start_index, total):
            video = videos[idx]
            label = f"[{idx+1}/{total}]"

            print(f"\n{THIN_DIVIDER}")
            print(f"{label} TOPIC   : {video['topic'][:60]}")
            print(f"{label} MODULE  : {video['module_number']} — {video['module_name'][:50]}")
            print(f"{label} VIDEO   : {video['title'][:65]}")

            # ── 1. Check disk first ─────────────────────────────────────────
            existing = video_already_on_disk(base_dir, video)
            if existing:
                print(f"{label} [SKIP] Already on disk → {existing.name}  ({sizeof_fmt(existing.stat().st_size)})")
                stats["skipped_disk"] += 1
                continue

            # ── 2. Find and click the video element ─────────────────────────
            print(f"{label} [CLICK] Locating and opening video player …")
            element = find_video_element(driver, video)
            if not element:
                print(f"{label} [WARN] Video element not found in DOM — skipping.")
                stats["url_failed"] += 1
                continue

            if not safe_click(driver, element):
                print(f"{label} [WARN] Could not click video element — skipping.")
                stats["url_failed"] += 1
                continue

            # ── 3. Wait for player and trigger play ─────────────────────────
            print(f"{label} [PLAY] Waiting for player to load and clicking play …")
            time.sleep(1.5)
            played = play_video(driver)
            if played:
                print(f"{label} [PLAY] Play button clicked successfully.")
            else:
                print(f"{label} [PLAY] Could not find play button — will still attempt URL capture.")

            # ── 4. Extract CDN URL ───────────────────────────────────────────
            print(f"{label} [URL] Polling for Brightcove CDN link (up to {PLAY_WAIT}s) …")
            url = get_download_url(driver)

            if not url:
                print(f"{label} [FAIL] No CDN URL appeared after {PLAY_WAIT}s — skipping this video.")
                close_modal(driver)
                stats["url_failed"] += 1
                time.sleep(DELAY_AFTER)
                continue

            print(f"{label} [URL]  CDN URL captured successfully.")

            # ── 5. Close modal immediately ───────────────────────────────────
            close_modal(driver)
            time.sleep(0.3)

            # ── 6. Download right now while URL is still fresh ───────────────
            dest = dest_path_for_video(base_dir, video, url)
            print(f"{label} [DL] Saving to: {dest.relative_to(base_dir)}")

            ok = download_video(sess, url, dest)

            if ok:
                log.add(video, url)
                stats["downloaded"] += 1
                remaining = total - idx - 1
                print(
                    f"{label}  Done.  "
                    f"Session total: {stats['downloaded']} downloaded | "
                    f"~{remaining} remaining"
                )
            else:
                stats["dl_failed"] += 1
                print(f"{label}  Download failed — will need to retry next run.")

            time.sleep(DELAY_AFTER)

        # ── Final summary ────────────────────────────────────────────────────
        print(f"\n{DIVIDER}")
        print("  SESSION COMPLETE")
        print(DIVIDER)
        print(f"   Downloaded this session : {stats['downloaded']}")
        print(f"  — Skipped (on disk)       : {stats['skipped_disk']}")
        print(f"   URL capture failed      : {stats['url_failed']}")
        print(f"   Download failed         : {stats['dl_failed']}")
        print(f"  Progress log saved to     : {OUTPUT_JSON}")
        print(f"  Videos saved under        : {base_dir.resolve()}")
        print(f"  Finished at               : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print(DIVIDER)

        if stats["url_failed"] or stats["dl_failed"]:
            print("\n[TIP] Re-run this script to retry any failures.")
            print("      Already-downloaded videos will be skipped automatically.")

    except KeyboardInterrupt:
        print(f"\n\n[!] Interrupted by user (Ctrl-C).")
        print(f"    Progress has been saved to {OUTPUT_JSON}.")
        print(f"    Re-run the script to continue — completed videos will be skipped.")

    except Exception as exc:
        import traceback
        print(f"\n[ERROR] Unexpected error: {exc}")
        traceback.print_exc()
        print(f"[INFO] Progress saved to {OUTPUT_JSON} — re-run to continue.")

    finally:
        print("\n[INFO] Closing browser …")
        try:
            driver.quit()
        except Exception:
            pass
        print("[INFO] Done.")


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Fitch Exam Prep — scrape + download videos in one pass"
    )
    parser.add_argument("--out",   default=DEFAULT_OUT,
                        help=f"Root output folder (default: {DEFAULT_OUT})")
    parser.add_argument("--retry", type=int, default=2,
                        help="Download retry attempts on failure (default: 2)")
    args = parser.parse_args()

    USERNAME = input("What is your Fitch username: ")
    PASSWORD = getpass.getpass(prompt="Enter your password: ")  

    run(
        username = USERNAME,
        password = PASSWORD,
        base_dir = Path(args.out),
        retries  = args.retry,
    )


if __name__ == "__main__":
    main()