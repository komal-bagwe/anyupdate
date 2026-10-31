# data-pipeline

Collects public posts about interview and hiring-process experiences, then (in later stages) filters, extracts, validates and loads them.

## Layout
```
data-pipeline/
  collectors/   source collectors: hn.py (Hacker News via Algolia), tavily.py (Reddit, Medium, LeetCode, LinkedIn via Tavily)
  filtering/    (planned) drop posts that aren't first-hand interview experiences
  extraction/   (planned) pull structured fields out of posts
  validation/   (planned) check extracted data
  loading/      (planned) load data into its destination
  common/       shared helpers
  config/       paths.py (all file paths), hn.py and tavily.py (queries and request settings)
  data/
    raw/        collector output, text kept exactly as fetched
    filtered/
    extracted/
    state/      progress and failed-request files used to resume collector runs
```
Everything in `data/` is git-ignored except the `.gitkeep` files.

## Run
Set up once from the repo root:
```
python3 -m venv .venv
source .venv/bin/activate
pip install -r data-pipeline/requirements.txt
```
Then run each collector from inside `data-pipeline/`:
```
cd data-pipeline
python -m collectors.hn
python -m collectors.tavily --dry-run   # list planned queries, no API calls
python -m collectors.tavily --limit 5   # run only the first 5 pending queries
python -m collectors.tavily
```
The Tavily collector reads `TAVILY_API_KEY` from `.env` at the **repo root** (not inside `data-pipeline/`).
