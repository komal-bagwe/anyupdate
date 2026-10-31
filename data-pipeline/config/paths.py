"""File and folder paths used by the pipeline, relative to this file's location."""

from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = PIPELINE_DIR.parent
ENV_FILE = REPO_ROOT / ".env"

DATA_DIR = PIPELINE_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
FILTERED_DIR = DATA_DIR / "filtered"
EXTRACTED_DIR = DATA_DIR / "extracted"
STATE_DIR = DATA_DIR / "state"  # progress and failed-request files used to resume runs

# Hacker News collector
HN_MATCHED_FILE = RAW_DIR / "hn_matched_posts.json"
HN_THREAD_ROWS_FILE = RAW_DIR / "hn_thread_rows.json"  # Phase 2 (disabled)
HN_THREAD_PROGRESS_FILE = STATE_DIR / "hn_thread_progress.json"  # Phase 2 (disabled)

# Tavily collector
TAVILY_RESULTS_FILE = RAW_DIR / "tavily_results.jsonl"
TAVILY_POSTS_FILE = RAW_DIR / "tavily_posts.jsonl"
TAVILY_PROGRESS_FILE = STATE_DIR / "tavily_progress.json"
TAVILY_FAILED_FILE = STATE_DIR / "tavily_failed.json"
TAVILY_EXTRACT_TEST_FILE = RAW_DIR / "tavily_extract_test.jsonl"
TAVILY_FETCHED_FILE = RAW_DIR / "tavily_fetched.jsonl"
TAVILY_FETCH_PROGRESS_FILE = STATE_DIR / "tavily_fetch_progress.json"

# Normalize step (filtering/normalize.py)
NORMALIZE_HN_INPUT = HN_MATCHED_FILE
NORMALIZE_TAVILY_INPUT = TAVILY_POSTS_FILE
NORMALIZED_FILE = FILTERED_DIR / "normalized.jsonl"

# Rule filter (filtering/rules.py)
RULES_INPUT = NORMALIZED_FILE
RULE_KEPT_FILE = FILTERED_DIR / "rule_kept.jsonl"
RULE_DROPPED_FILE = FILTERED_DIR / "rule_dropped.jsonl"

# Merge step (filtering/merge.py): fetched full pages into the kept rows
MERGE_ROWS_INPUT = RULE_KEPT_FILE
MERGE_FETCHED_INPUT = TAVILY_FETCHED_FILE
MERGED_FILE = FILTERED_DIR / "merged.jsonl"

# Second rule run (filtering/rules.py with --input/--kept/--dropped) on the merged rows
FINAL_KEPT_FILE = FILTERED_DIR / "final_kept.jsonl"  # input for the model step
FINAL_DROPPED_FILE = FILTERED_DIR / "final_dropped.jsonl"

# Eval (committed to git, outside data/)
EVAL_DIR = PIPELINE_DIR / "eval"
GOLD_SET_FILE = EVAL_DIR / "gold_set.jsonl"
BAKEOFF_INPUT = FINAL_KEPT_FILE
BAKEOFF_RESULTS_DIR = EVAL_DIR / "results"  # <model>.jsonl per model
SCORE_REPORT_FILE = EVAL_DIR / "score_report.md"

# Full model filter run (filtering/model_filter.py)
MODEL_FILTER_INPUT = FINAL_KEPT_FILE
MODEL_FILTER_RESULTS_FILE = STATE_DIR / "model_filter_results.jsonl"  # append-only answers, used to resume
MODEL_KEPT_FILE = FILTERED_DIR / "model_kept.jsonl"
MODEL_DROPPED_FILE = FILTERED_DIR / "model_dropped.jsonl"
SPOTCHECK_DROPS_FILE = FILTERED_DIR / "spotcheck_drops.md"

# Extraction gold-set candidates (eval/pick_extraction_candidates.py)
EXTRACTION_CANDIDATES_INPUT = MODEL_KEPT_FILE
EXTRACTION_CANDIDATES_FILE = EVAL_DIR / "extraction_candidates.md"
EXTRACTION_CANDIDATES_IDS_FILE = EVAL_DIR / "extraction_candidates_ids.txt"

# Noise removal and person splitting (filtering/clean_noise.py), between the model filter and extraction
CLEAN_NOISE_INPUT = MODEL_KEPT_FILE  # read only, never modified
CLEAN_KEPT_FILE = FILTERED_DIR / "clean_kept.jsonl"  # + text_clean, clean_flags, segments, text_model

# Production extraction (extraction/run.py)
EXTRACTION_INPUT = CLEAN_KEPT_FILE  # each row's text_model is the user message
EXTRACTION_RULES_PROD = PIPELINE_DIR / "extraction" / "rules.md"  # the system prompt (eval/extraction_rules.md is the eval copy)
EXTRACTED_FILE = EXTRACTED_DIR / "extracted.jsonl"  # append-only, one line per attempt, used to resume

# Validation (validation/validate.py): rebuilt from EXTRACTED_FILE on every run
VALIDATED_DIR = DATA_DIR / "validated"
VALIDATED_FILE = VALIDATED_DIR / "experiences.jsonl"  # kept experiences
VALIDATION_DROPPED_FILE = VALIDATED_DIR / "dropped.jsonl"
VALIDATION_REVIEW_FILE = VALIDATED_DIR / "review.md"  # flagged records, grouped by flag
# Gold-set files in eval/, cleaned only when passed with --input/--output/--md (production code never reads eval/)
EXTRACTION_CANDIDATES_JSONL = EVAL_DIR / "extraction_candidates.jsonl"  # the 15 rows, unchanged
EXTRACTION_CANDIDATES_CLEAN_FILE = EVAL_DIR / "extraction_candidates_clean.jsonl"
EXTRACTION_CANDIDATES_CLEAN_MD = EVAL_DIR / "extraction_candidates_clean.md"

# Extraction test (eval/extract_bakeoff.py, eval/extract_score.py)
EXTRACT_INPUT = EXTRACTION_CANDIDATES_CLEAN_FILE  # rows with text_model (filtering/clean_noise.py)
EXTRACTION_RULES_FILE = EVAL_DIR / "extraction_rules.md"  # the system prompt
EXTRACTION_GOLD_FILE = EVAL_DIR / "extraction_gold.jsonl"


def extract_results_file(model):
    """eval/results/extract_<model>.jsonl, one file per extraction model option (--model)."""
    return BAKEOFF_RESULTS_DIR / f"extract_{model}.jsonl"


def extract_score_report_file(model):
    """eval/extract_score_report_<model>.md"""
    return EVAL_DIR / f"extract_score_report_{model}.md"
