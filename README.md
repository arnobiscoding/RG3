# RG3 - Restless Gambler 3

A fun learning project to collect Wingo draw data, analyze patterns with statistics, and experiment with ML models for number prediction research.

## Project Vision

This repository is focused on three steps:

1. Collect clean historical Wingo data automatically.
2. Build statistical insights and feature engineering pipelines.
3. Train and evaluate ML models to explore predictive signals.

Note: This project is for learning and experimentation. Random systems may not be reliably predictable in real-world settings.

## Current Status

- Two scraping implementations are available, both validating period continuity and bulk-upserting into MongoDB (`Restless_Gambler.Wingo_Dataset`):
  - `scraper/mini_scraper.py` (**recommended**): Fast, browserless `requests`-based scraper (fetches 500 rows in ~4 seconds).
  - `scraper/scraper.py`: Selenium-based browser scraper with dynamic popup dismissal, clock sync, and `.history` table parsing.
- Both scrapers support `--debug-txt` (or `SAVE_DEBUG_TXT=true`) to save formatted `.txt` dumps under `scraper/output/debug/`.

## Repository Structure

```text
RG3/
  requirements.txt
  README.md
  scraper/
    mini_scraper.py
    scraper.py
    dom_helpers.py
    output/
      logs/
      debug/
```

## Requirements

- Python 3.10+
- Internet connection
- A valid login for the target Wingo site
- MongoDB URI (`MONGO_URI` in `.env`)
- Google Chrome installed (only required for `scraper/scraper.py`, not `scraper/mini_scraper.py`)

## Installation

From the repository root:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## Environment Variables

Create a `.env` file in the project root (`RG3/.env`) with:

```env
PHONE_NUMBER=your_phone_number
PASSWORD=your_password
MONGO_URI=your_mongodb_connection_string
```

`MONGO_URI` is required for both `mini_scraper.py` and `scraper.py`. Optional flags `SAVE_DEBUG_TXT=true` and `HEADLESS=true` are also supported.

Never commit real secrets. Keep only placeholder values in `.env.example`.

## Run the Scrapers

From the repository root:

```bash
# Fast API scraper (default: 5 pages x 100 rows = 500 rows)
python scraper/mini_scraper.py

# Incremental API run with debug .txt dump
python scraper/mini_scraper.py --until-existing --debug-txt
```

Or using the Selenium browser scraper:

```bash
# Headless browser run (default: 15 pages x 10 rows = 150 rows)
python scraper/scraper.py --headless

# Custom page count with debug .txt dump
python scraper/scraper.py --headless --pages 5 --debug-txt
```

## Data Fields

Each scraped record includes:

- `period`
- `number`
- `color`
- `scraped_at`

The scraper also validates sequence continuity before saving/uploading records.

## ML and Statistics Plan

Planned next steps:

1. Add dataset export utilities (CSV/Parquet).
2. Add EDA notebooks for frequency, streaks, transitions, and rolling-window behavior.
3. Build baseline models:
   - Markov transition baseline
   - Logistic regression / tree-based classifiers
   - Sequence models for short-term context
4. Add evaluation framework with walk-forward validation.
5. Track experiments and compare model performance over time.

## Safety and Responsible Use

- Do not commit credentials or sensitive `.env` files.
- Use this project responsibly and in line with local laws and platform terms.
- Treat outputs as educational signals, not guaranteed outcomes.

## Contributing

Improvements are welcome:

- Better selectors and scraper robustness
- Data cleaning and feature engineering
- Stronger validation and backtesting pipelines
- Model comparison and reporting

---

Built as a learning playground for data engineering, statistics, and machine learning on time-series style game data.
