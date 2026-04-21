#!/usr/bin/env python3
"""
scrape_library.py
-----------------
Logs into https://portal.fitchexamprep.com/library/ using Selenium,
scrolls the full page to trigger lazy loading, then extracts all
PDF and Video items organised by Topic Workshop > Module.

Output: library_links.json

Usage:
    python3 scrape_library.py
    (you will be prompted for your username and password)
"""

import sys
import json
import time
import getpass
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# ─────────────────────────────────────────────────────────────────────────────
LOGIN_URL   = "https://portal.fitchexamprep.com/login/"
LIBRARY_URL = "https://portal.fitchexamprep.com/library/"
OUTPUT_FILE = "library_links.json"
SCROLL_PAUSE = 1.5   # seconds between scrolls
# ─────────────────────────────────────────────────────────────────────────────


def find_chromedriver() -> str:
    """Find the system chromedriver that matches the installed Chromium."""
    import shutil
    candidates = [
        "/usr/bin/chromedriver",
        "/usr/lib/chromium/chromedriver",
        "/usr/lib/chromium-browser/chromedriver",
        "/snap/bin/chromium.chromedriver",
    ]
    for p in candidates:
        if Path(p).exists():
            return p
    found = shutil.which("chromedriver")
    if found:
        return found
    raise FileNotFoundError(
        "chromedriver not found.\n"
        "Fix:  sudo apt install chromium-driver"
    )


def build_driver(headless: bool = False) -> webdriver.Chrome:
    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1400,900")
    opts.add_experimental_option("excludeSwitches", ["enable-logging"])

    # Point Selenium at the system Chromium binary
    for cp in ["/usr/bin/chromium", "/usr/bin/chromium-browser", "/snap/bin/chromium"]:
        if Path(cp).exists():
            opts.binary_location = cp
            break

    driver_path = find_chromedriver()
    print(f"[*] Using chromedriver: {driver_path}")
    service = Service(executable_path=driver_path)
    return webdriver.Chrome(service=service, options=opts)


def login(driver: webdriver.Chrome, username: str, password: str):
    print("[*] Navigating to login page …")
    driver.get(LOGIN_URL)
    wait = WebDriverWait(driver, 20)

    # Fill username
    user_field = wait.until(EC.presence_of_element_located(
        (By.CSS_SELECTOR, "input[name='username']")
    ))
    user_field.clear()
    user_field.send_keys(username)

    # Fill password
    pass_field = driver.find_element(By.CSS_SELECTOR, "input[type='password']")
    pass_field.clear()
    pass_field.send_keys(password)

    # Submit
    pass_field.submit()
    time.sleep(3)

    if "login" in driver.current_url.lower():
        print("[!] Login may have failed — still on login page.")
        print("    Current URL:", driver.current_url)
        sys.exit(1)
    print("[+] Login successful.")


def scroll_to_bottom(driver: webdriver.Chrome):
    """Scroll page incrementally until no new content loads."""
    print("[*] Scrolling page to load all content …")
    last_height = driver.execute_script("return document.body.scrollHeight")
    steps = 0
    while True:
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(SCROLL_PAUSE)
        new_height = driver.execute_script("return document.body.scrollHeight")
        steps += 1
        if new_height == last_height:
            # One more nudge just in case
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            time.sleep(SCROLL_PAUSE * 1.5)
            final_height = driver.execute_script("return document.body.scrollHeight")
            if final_height == new_height:
                break
        last_height = new_height
    print(f"[+] Finished scrolling ({steps} scroll steps).")


def extract_library(driver: webdriver.Chrome) -> list:
    """
    Walk the DOM and return a list of topic-workshop dicts:
    [
      {
        "topic": "Ethical and Professional Standards",
        "code":  "EPS",
        "modules": [
          {
            "module_number": "1",
            "module_name": "Code of Ethics …",
            "items": [
              {"type": "pdf",   "title": "Blue Investment Bank …", "url": "https://…"},
              {"type": "video", "title": "Overview of …",          "ref_id": "CFA_…"},
            ]
          }
        ]
      },
      …
    ]
    """
    results = []
    current_topic = {"topic": "Unknown", "code": "", "modules": []}
    current_module = None

    # Grab every relevant element in document order
    elements = driver.find_elements(
        By.CSS_SELECTOR,
        ".library-item-header, .col-xs-9, .download-box, .video-box"
    )

    for el in elements:
        classes = el.get_attribute("class") or ""

        # ── Topic Workshop header ─────────────────────────────────────────
        if "library-item-header" in classes:
            # Save previous topic
            if current_module:
                current_topic["modules"].append(current_module)
                current_module = None
            if current_topic["modules"] or current_topic["topic"] != "Unknown":
                results.append(current_topic)

            topic_text = el.text.strip()
            # Strip "Topic Workshops:" prefix
            topic_text = topic_text.replace("Topic Workshops:", "").strip()

            # Bubble code
            try:
                bubble = el.find_element(By.CSS_SELECTOR, ".library-item-bubble")
                code = bubble.text.strip()
                topic_text = topic_text.replace(code, "").strip()
            except Exception:
                code = ""

            current_topic = {"topic": topic_text, "code": code, "modules": []}
            current_module = None

        # ── Module header ─────────────────────────────────────────────────
        elif "col-xs-9" in classes:
            if current_module is not None:
                current_topic["modules"].append(current_module)

            full_text = el.text.strip()
            # Expect "Module N: Name"
            module_num = ""
            module_name = full_text
            try:
                strong = el.find_element(By.TAG_NAME, "strong")
                num_text = strong.text.strip().rstrip(":")
                module_num = num_text.replace("Module", "").strip()
                span = el.find_element(By.CSS_SELECTOR, ".library-item-name")
                module_name = span.text.strip()
            except Exception:
                pass

            current_module = {
                "module_number": module_num,
                "module_name": module_name,
                "items": []
            }

        # ── PDF download box ──────────────────────────────────────────────
        elif "download-box" in classes:
            try:
                a_tag = el.find_element(By.TAG_NAME, "a")
                href = a_tag.get_attribute("href") or ""
                if href.startswith("//"):
                    href = "https:" + href
                # Title from col-sm-10
                try:
                    title = el.find_element(By.CSS_SELECTOR, ".col-sm-10").text.strip()
                except Exception:
                    title = a_tag.text.strip()

                item = {"type": "pdf", "title": title, "url": href}
                if current_module is not None:
                    current_module["items"].append(item)
                else:
                    # Orphan — attach to a catch-all module
                    orphan = {"module_number": "", "module_name": "_misc", "items": [item]}
                    current_topic["modules"].append(orphan)
            except Exception as exc:
                print(f"  [warn] Could not parse download-box: {exc}")

        # ── Video box ─────────────────────────────────────────────────────
        elif "video-box" in classes:
            title   = el.get_attribute("title") or ""
            ref_id  = el.get_attribute("data-ref-id") or ""
            try:
                title = el.find_element(By.CSS_SELECTOR, ".col-sm-10").text.strip() or title
            except Exception:
                pass

            item = {"type": "video", "title": title, "ref_id": ref_id}
            if current_module is not None:
                current_module["items"].append(item)

    # Flush last module / topic
    if current_module is not None:
        current_topic["modules"].append(current_module)
    if current_topic["modules"]:
        results.append(current_topic)

    return results


def main():
    print("=" * 60)
    print("  Fitch Exam Prep — Library Scraper")
    print("=" * 60)

    username = input("What is your Fitch username: ")
    password = getpass.getpass(prompt="Enter your password: ")

    print("[*] Starting browser …")
    driver = build_driver(headless=False)   # set True if you prefer no window

    try:
        login(driver, username, password)

        print(f"[*] Loading library: {LIBRARY_URL}")
        driver.get(LIBRARY_URL)
        WebDriverWait(driver, 30).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, ".library-item-header"))
        )
        time.sleep(2)

        scroll_to_bottom(driver)

        print("[*] Extracting content …")
        data = extract_library(driver)

        # Stats
        total_pdfs   = sum(
            1 for t in data for m in t["modules"] for i in m["items"] if i["type"] == "pdf"
        )
        total_videos = sum(
            1 for t in data for m in t["modules"] for i in m["items"] if i["type"] == "video"
        )
        print(f"[+] Found {len(data)} topic workshops, "
              f"{total_pdfs} PDFs, {total_videos} videos.")

        with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

        print(f"[+] Saved → {OUTPUT_FILE}")
        print()
        print("Next step:  python3 download_library.py")

    finally:
        driver.quit()


if __name__ == "__main__":
    main()