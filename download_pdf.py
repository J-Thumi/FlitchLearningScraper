#!/usr/bin/env python3
"""
download_library.py
-------------------
Reads library_links.json (produced by scrape_library.py) and downloads
all PDF files into a well-structured folder tree:

  fitch_library/
  └── EPS - Ethical and Professional Standards/
      ├── Topic Workshop/
      │   ├── Blue Investment Bank Case Study.pdf
      │   └── …
      ├── Module 01 - Code of Ethics and Standards of Professional Conduct/
      │   ├── CFAII EPS LM01 2025.pdf
      │   └── …
      └── …

Videos cannot be downloaded directly (they are streamed via an auth-gated
player), so a  VIDEO_LIST.txt  is written inside each module folder listing
the video titles and ref-IDs for reference.

Usage:
    python3 download_library.py [--json library_links.json] [--out fitch_library]
"""

import json
import re
import sys
import time
import argparse
import urllib.request
import urllib.error
from pathlib import Path

# ─────────────────────────────────────────────────────────────────────────────
DEFAULT_JSON   = "library_links.json"
DEFAULT_OUTPUT = "fitch_library"
DELAY_SECONDS  = 0.8   # polite delay between requests
# ─────────────────────────────────────────────────────────────────────────────

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}


def safe_name(text: str, max_len: int = 80) -> str:
    """Strip characters that are invalid in folder/file names."""
    text = text.strip()
    # Replace forbidden chars with space
    text = re.sub(r'[\\/*?:"<>|]', " ", text)
    # Collapse multiple spaces
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text[:max_len]


def download_file(url: str, dest: Path) -> bool:
    """Download url → dest.  Returns True on success."""
    if dest.exists():
        print(f"  [skip] already exists: {dest.name}")
        return True
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=60) as resp:
            dest.write_bytes(resp.read())
        return True
    except urllib.error.HTTPError as e:
        print(f"  [error] HTTP {e.code} — {url}")
    except urllib.error.URLError as e:
        print(f"  [error] URL error — {e.reason} — {url}")
    except Exception as e:
        print(f"  [error] {e} — {url}")
    return False


def write_video_list(folder: Path, videos: list):
    """Write a plain-text list of video titles/ref-IDs."""
    if not videos:
        return
    lines = ["Videos in this module (streamed, not downloadable directly)\n",
             "=" * 60 + "\n"]
    for i, v in enumerate(videos, 1):
        lines.append(f"{i}. {v['title']}\n")
        if v.get("ref_id"):
            lines.append(f"   ref-id: {v['ref_id']}\n")
        lines.append("\n")
    (folder / "VIDEO_LIST.txt").write_text("".join(lines), encoding="utf-8")


def process_topic(topic: dict, base_dir: Path):
    code  = safe_name(topic.get("code", ""))
    title = safe_name(topic.get("topic", "Unknown"))
    topic_label = f"{code} - {title}" if code else title
    topic_dir = base_dir / topic_label
    topic_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*60}")
    print(f"  TOPIC: {topic_label}")
    print(f"{'='*60}")

    for mod in topic.get("modules", []):
        mod_num  = mod.get("module_number", "").strip()
        mod_name = safe_name(mod.get("module_name", "misc"))
        items    = mod.get("items", [])

        if not items:
            continue

        if mod_name == "_misc" or mod_num == "":
            # Items that belong to the Topic Workshop itself (not a numbered module)
            folder = topic_dir / "Topic Workshop"
        else:
            num_str = f"{int(mod_num):02d}" if mod_num.isdigit() else mod_num
            folder = topic_dir / f"Module {num_str} - {mod_name}"

        folder.mkdir(parents=True, exist_ok=True)
        print(f"\n  → {folder.relative_to(base_dir)}")

        pdfs   = [i for i in items if i["type"] == "pdf"]
        videos = [i for i in items if i["type"] == "video"]

        # Write video list
        write_video_list(folder, videos)
        if videos:
            print(f"    [{len(videos)} video(s) listed in VIDEO_LIST.txt]")

        # Download PDFs
        for pdf in pdfs:
            url   = pdf.get("url", "").strip()
            title_safe = safe_name(pdf.get("title", "file"))
            if not url:
                print(f"    [warn] No URL for: {title_safe}")
                continue

            # Make sure URL has a scheme
            if url.startswith("//"):
                url = "https:" + url

            # Derive filename: prefer the filename in the URL, fall back to title
            url_path = url.split("?")[0].split("/")[-1]
            if url_path.lower().endswith(".pdf"):
                filename = url_path
            else:
                filename = title_safe + ".pdf"

            dest = folder / filename
            print(f"    [pdf] {title_safe[:60]}")
            ok = download_file(url, dest)
            if ok:
                print(f"          ✓ saved")
            time.sleep(DELAY_SECONDS)


def main():
    parser = argparse.ArgumentParser(description="Download Fitch library PDFs")
    parser.add_argument("--json", default=DEFAULT_JSON,
                        help=f"Input JSON file (default: {DEFAULT_JSON})")
    parser.add_argument("--out",  default=DEFAULT_OUTPUT,
                        help=f"Output root folder (default: {DEFAULT_OUTPUT})")
    args = parser.parse_args()

    json_path = Path(args.json)
    if not json_path.exists():
        print(f"[error] JSON file not found: {json_path}")
        print("  Run scrape_library.py first to generate it.")
        sys.exit(1)

    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)

    base_dir = Path(args.out)
    base_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    print("  Fitch Exam Prep — Library Downloader")
    print("=" * 60)
    print(f"  JSON  : {json_path}")
    print(f"  Output: {base_dir.resolve()}")

    total_pdfs = sum(
        1 for t in data for m in t["modules"]
        for i in m["items"] if i["type"] == "pdf"
    )
    total_videos = sum(
        1 for t in data for m in t["modules"]
        for i in m["items"] if i["type"] == "video"
    )
    print(f"  PDFs  : {total_pdfs}   Videos (list only): {total_videos}")

    for topic in data:
        process_topic(topic, base_dir)

    print("\n" + "=" * 60)
    print("  Done!")
    print(f"  Files saved in: {base_dir.resolve()}")
    print("=" * 60)


if __name__ == "__main__":
    main()

