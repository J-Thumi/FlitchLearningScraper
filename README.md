# Fitch Exam Prep, Library Scraper & Downloader

A set of Python scripts that log into [Fitch Exam Prep](https://portal.fitchexamprep.com), scrape the study library, and download all PDF notes and video lessons to your local machine in a clean, organised folder structure.

---

## Table of Contents

- [What This Does](#what-this-does)
- [How It Works](#how-it-works)
  - [Script Overview](#script-overview)
  - [Architecture & Flow](#architecture--flow)
  - [Output Folder Structure](#output-folder-structure)
- [Prerequisites](#prerequisites)
- [Installation & Setup](#installation--setup)
- [Usage](#usage)
  - [Quick Start, PDFs only (two-step)](#quick-start--pdfs-only-two-step)
  - [Quick Start, Videos (unified one-step)](#quick-start--videos-unified-one-step)
  - [Command-line Options](#command-line-options)
- [Resuming & Re-running](#resuming--re-running)
- [Output Files](#output-files)
- [Troubleshooting](#troubleshooting)
- [Developer Notes](#developer-notes)
  - [Code Structure](#code-structure)
  - [Key Constants & Tuning](#key-constants--tuning)
  - [Extending the Scraper](#extending-the-scraper)
  - [Known Limitations](#known-limitations)

---

## What This Does

The Fitch Exam Prep portal hosts hundreds of study PDFs and video lectures organised by topic and module. There is no built-in bulk-download feature. These scripts automate the process of:

1. **Logging in** to the portal with your credentials.
2. **Scraping** the library page to discover every PDF and video, structured by topic workshop and module number.
3. **Downloading PDFs** directly from their public URLs into a mirrored folder tree.
4. **Downloading videos** by automating a browser to open each video player, capturing the short-lived Brightcove CDN stream URL, and immediately downloading the MP4 before the link expires.

Everything is saved locally so you can study offline.

---

## How It Works

### Script Overview

| File | Purpose |
|---|---|
| `scrape_pdf.py` | Logs in via Selenium, scrolls the library page, extracts metadata for all PDFs and videos, and saves it to `library_links.json`. |
| `download_pdf.py` | Reads `library_links.json` and downloads all PDF files. Videos are skipped (only a `VIDEO_LIST.txt` reference file is written per module). |
| `scrape_and_download.py` | **Unified script.** Logs in, scrapes the library, then immediately scrapes and downloads each video one-by-one. Handles CDN link expiry by downloading the moment a URL is captured. |
| `requirements.txt` | Python package dependencies. |

### Architecture & Flow

#### PDF Pipeline (two-step)

```
scrape_pdf.py
│
├─ Selenium: login → load library page → scroll to bottom (triggers lazy-load)
├─ DOM walk: finds .library-item-header, .col-xs-9, .download-box, .video-box
├─ Builds structured data: Topics → Modules → Items (PDFs & Videos)
└─ Writes library_links.json
         │
         ▼
download_pdf.py
│
├─ Reads library_links.json
├─ For each topic → module → PDF item:
│     Creates the folder (e.g. fitch_library/EPS - .../Module 01 - .../)
│     urllib.request.urlopen → saves .pdf file
│     Skips files that already exist on disk
└─ Writes VIDEO_LIST.txt inside each module folder (videos not downloaded here)
```

#### Video Pipeline (unified one-step)

```
scrape_and_download.py
│
├─ Selenium: login → load library page → scroll to bottom
├─ collect_video_metadata(): walks DOM, returns flat list of all video dicts
├─ For each video:
│     1. Check if file already exists on disk → SKIP if yes
│     2. find_video_element(): locates the matching .video-box in DOM
│     3. safe_click(): clicks to open the Brightcove player modal
│     4. play_video(): clicks the play button inside the modal
│     5. get_download_url(): polls <video> / <source> tags for the CDN URL
│              (polls every 0.5 s for up to PLAY_WAIT=12 s)
│     6. close_modal(): dismisses the player immediately
│     7. download_video(): streams MP4 in 512 KB chunks via requests
│     8. ProgressLog.add(): appends entry to video_links.json
└─ Prints session summary: downloaded / skipped / failed counts
```

### Output Folder Structure

```
fitch_library/
├── EPS - Ethical and Professional Standards/
│   ├── Topic Workshop/
│   │   ├── Blue Investment Bank Case Study.pdf
│   │   ├── Blue Investment Bank Case Study.mp4
│   │   └── VIDEO_LIST.txt
│   ├── Module 01 - Code of Ethics and Standards of Professional Conduct/
│   │   ├── CFAII EPS LM01 2025.pdf
│   │   ├── Overview of Ethics.mp4
│   │   └── VIDEO_LIST.txt
│   └── Module 02 - .../
│       └── …
├── QM - Quantitative Methods/
│   └── …
└── …
```

- PDFs are named after their URL filename where possible, otherwise after their title.
- Videos are named after their title with a `.mp4` extension.
- `VIDEO_LIST.txt` (written by `download_pdf.py`) lists video titles and Brightcove ref-IDs for reference.
- `video_links.json` (written by `scrape_and_download.py`) is a rolling log of every video URL captured during the session.
- `library_links.json` (written by `scrape_pdf.py`) contains the full structured metadata of the library.

---

## Prerequisites

### System Requirements

- **Python 3.8+**
- **Google Chrome** or **Chromium** browser installed
- **ChromeDriver** matching your Chrome version

### Installing Chrome & ChromeDriver

**Ubuntu / Debian:**
```bash
sudo apt update
sudo apt install chromium-browser chromium-driver
```

**macOS (with Homebrew):**
```bash
brew install --cask google-chrome
brew install chromedriver
```

**Windows:**
1. Download [Chrome](https://www.google.com/chrome/) and install it.
2. Check your Chrome version at `chrome://settings/help`.
3. Download the matching [ChromeDriver](https://chromedriver.chromium.org/downloads) and add it to your `PATH`.

> **Version matching:** ChromeDriver and Chrome must be the same major version (e.g. both version 124). Mismatches will cause a `SessionNotCreatedException` error.

### Python Packages

```
selenium
requests
```

Listed in `requirements.txt`.

---

## Installation & Setup

**1. Clone or download the repository**
```bash
git clone https://github.com/J-Thumi/FlitchLearningScraper
cd FlitchLearningScraper
```

**2. Create and activate a virtual environment (recommended)**
```bash
python3 -m venv venv
source venv/bin/activate        # Linux / macOS
venv\Scripts\activate           # Windows
```

**3. Install dependencies**
```bash
pip install -r requirements.txt
```

**4. Set your credentials**

Your username and password are currently hardcoded in `scrape_pdf.py` and `scrape_and_download.py`. Before running, open each file and update these lines:

In `scrape_pdf.py` (inside `main()`):
```python
username = "YOUR_USERNAME"
password = "YOUR_PASSWORD"
```

In `scrape_and_download.py` (inside `main()`):
```python
USERNAME = "YOUR_USERNAME"
PASSWORD = "YOUR_PASSWORD"
```

> **Security note:** Avoid committing credentials to version control. Consider using environment variables instead, see the [Developer Notes](#developer-notes) section for a pattern.

---

## Usage

### Quick Start, PDFs only (two-step)

**Step 1:** Scrape the library and generate the links file.
```bash
python3 scrape_pdf.py
```
This opens a browser window, logs in, and saves `library_links.json` in the current directory.

**Step 2:** Download all PDFs.
```bash
python3 download_pdf.py
```
PDFs are saved under `fitch_library/` by default.

You can also specify a custom JSON file or output folder:
```bash
python3 download_pdf.py --json library_links.json --out my_downloads
```

---

### Quick Start, Videos (unified one-step)

```bash
python3 scrape_and_download.py
```

This opens a browser window, scrapes the library, then goes through every video sequentially, opening the player, capturing the CDN URL, and downloading the MP4 immediately. You will be prompted to choose a start position if a previous session was interrupted.

Custom output folder and retry count:
```bash
python3 scrape_and_download.py --out my_downloads --retry 3
```

---

### Command-line Options

**`download_pdf.py`**

| Flag | Default | Description |
|---|---|---|
| `--json` | `library_links.json` | Path to the JSON file produced by `scrape_pdf.py` |
| `--out` | `fitch_library` | Root folder where PDFs will be saved |

**`scrape_and_download.py`**

| Flag | Default | Description |
|---|---|---|
| `--out` | `fitch_library` | Root folder where MP4s will be saved |
| `--retry` | `2` | Number of retry attempts for failed downloads |

---

## Resuming & Re-running

All three scripts are **idempotent**, safe to re-run at any time.

- **`download_pdf.py`** skips any PDF file that already exists on disk.
- **`scrape_and_download.py`** checks for the file on disk before clicking each video. It also asks you at startup where to resume:
  - *From the beginning*, re-checks everything, skipping files already on disk.
  - *From a specific video number*, useful if you know where it stopped.
  - *From the first missing video*, automatically finds the first gap and starts there.

If the script is interrupted with `Ctrl-C`, progress is saved to `video_links.json` and you can re-run without losing completed downloads.

---

## Output Files

| File | Created by | Description |
|---|---|---|
| `library_links.json` | `scrape_pdf.py` | Full structured metadata: topics, modules, PDF URLs, video ref-IDs |
| `video_links.json` | `scrape_and_download.py` | Rolling log of every video CDN URL captured, with timestamps |
| `fitch_library/` | `download_pdf.py` / `scrape_and_download.py` | All downloaded PDFs and MP4s in a mirrored folder tree |
| `VIDEO_LIST.txt` (per module) | `download_pdf.py` | Plain-text list of video titles and ref-IDs for each module |

---

## Troubleshooting

**`chromedriver not found`**
Install ChromeDriver: `sudo apt install chromium-driver` (Linux) or `brew install chromedriver` (macOS). Make sure it is on your `PATH`.

**`SessionNotCreatedException: Message: session not created`**
Your Chrome and ChromeDriver versions do not match. Check your Chrome version at `chrome://settings/help` and download the matching ChromeDriver from [chromedriver.chromium.org](https://chromedriver.chromium.org/downloads).

**Login fails / still on login page**
Double-check your username and password in the script. If the portal uses CAPTCHA or two-factor authentication, the script cannot handle it automatically.

**No CDN URL after 12 seconds**
The Brightcove player sometimes takes longer to load on slow connections. Increase `PLAY_WAIT` in `scrape_and_download.py` (e.g. from `12` to `20`). Re-running will skip already-downloaded videos and retry failed ones.

**Download errors / partial files**
Partial/empty files are not written to disk, so re-running is safe. Increase `--retry` to give the downloader more attempts per file.

**Port already in use / browser hangs**
Kill any orphaned Chrome processes (`pkill -f chrome` on Linux/macOS) and re-run the script.

---

## Developer Notes

### Code Structure

```
scrape_pdf.py
├── find_chromedriver()       — locates the system chromedriver binary
├── build_driver()            — creates a configured Selenium Chrome instance
├── login()                   — fills login form and submits
├── scroll_to_bottom()        — scrolls the page to trigger lazy-loaded content
└── extract_library()         — walks the DOM to build the structured data tree

download_pdf.py
├── safe_name()               — sanitises strings for use as file/folder names
├── download_file()           — downloads a single URL to disk via urllib
├── write_video_list()        — writes VIDEO_LIST.txt to a module folder
└── process_topic()           — orchestrates folder creation and downloads per topic

scrape_and_download.py
├── safe_name(), sizeof_fmt() — utility helpers
├── folder_for_video()        — resolves destination folder from video metadata
├── dest_path_for_video()     — resolves full file path for a video
├── video_already_on_disk()   — checks whether an MP4 already exists
├── ProgressLog               — loads/saves video_links.json between sessions
├── make_driver()             — builds the Selenium browser instance
├── make_session()            — builds a requests.Session with retry logic
├── do_login()                — logs into the portal
├── scroll_full_page()        — scrolls the library page fully
├── collect_video_metadata()  — walks DOM, returns flat list of video dicts
├── find_video_element()      — locates a specific video's DOM element
├── safe_click()              — scrolls to element and clicks it safely
├── play_video()              — clicks the play button in the modal
├── get_download_url()        — polls for the Brightcove CDN URL
├── close_modal()             — dismisses the video player modal
├── download_video()          — streams the MP4 in chunks to disk
├── ask_resume_position()     — interactive prompt for choosing start index
└── run()                     — main orchestrator tying all steps together
```

### Key Constants & Tuning

These constants at the top of each script can be adjusted for your environment and connection speed:

| Constant | File | Default | Effect |
|---|---|---|---|
| `SCROLL_PAUSE` | both | `1.0–1.5 s` | Pause between scroll steps; increase on slow connections |
| `PLAY_WAIT` | `scrape_and_download.py` | `12 s` | Max seconds to wait for Brightcove CDN URL to appear |
| `CHUNK_SIZE` | `scrape_and_download.py` | `524288` (512 KB) | Download chunk size; reduce if memory is constrained |
| `DELAY_AFTER` | `scrape_and_download.py` | `0.5 s` | Pause between videos; increase to be more polite to the server |
| `DELAY_SECONDS` | `download_pdf.py` | `0.8 s` | Pause between PDF downloads |

### Extending the Scraper

**Using environment variables for credentials (recommended):**
```python
import os
USERNAME = os.environ["FITCH_USER"]
PASSWORD = os.environ["FITCH_PASS"]
```
Then run with:
```bash
FITCH_USER=yourname FITCH_PASS=yourpassword python3 scrape_and_download.py
```

**Running headless (no visible browser window):**
In `scrape_pdf.py`, change:
```python
driver = build_driver(headless=False)
```
to:
```python
driver = build_driver(headless=True)
```
In `scrape_and_download.py`, locate `make_driver()` and add `--headless=new` to the Chrome options.

**Adding download progress bars:**
The `download_video()` function in `scrape_and_download.py` iterates over response chunks. You can integrate the `tqdm` library for a progress bar:
```python
from tqdm import tqdm
# wrap the chunk loop:
for chunk in tqdm(response.iter_content(chunk_size=CHUNK_SIZE), unit="KB"):
    ...
```

### Known Limitations

- **Videos are streamed through Brightcove**, an authenticated CDN. The script captures the CDN URL at the moment the player loads, these URLs are time-limited, so the download must start immediately after capture. This is why `scrape_and_download.py` does not separate the scrape and download steps for videos the way the PDF pipeline does.
- **Videos cannot be downloaded from `library_links.json` alone.** The JSON only stores the Brightcove `ref_id`, not a direct URL. Only `scrape_and_download.py` (which drives a live browser session) can resolve the actual stream URL.
- **The script opens one video at a time.** Parallel downloading is not implemented, as simultaneous player sessions on the same account may cause issues.
- **Portal DOM changes will break the scraper.** If Fitch updates their library page structure, the CSS selectors in `extract_library()` / `collect_video_metadata()` will need to be updated to match.