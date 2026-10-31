"""Settings for picking extraction gold-set candidates (eval/pick_extraction_candidates.py)."""

SEED = 42

# Posts picked per source_domain, then MULTI_COMPANY_COUNT more from any domain (15 in total)
DOMAIN_QUOTAS = {
    "reddit.com": 4,
    "leetcode.com": 3,
    "medium.com": 3,
    "news.ycombinator.com": 2,
    "linkedin.com": 1,
}
MULTI_COMPANY_COUNT = 2
MULTI_COMPANY_MIN = 2  # the filter model listed at least this many companies

# Weekday rule test: try to include at least this many posts with a weekday name near an interview word
MIN_WEEKDAY_POSTS = 2
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WEEKDAY_CONTEXT_WORDS = ["interview", "interviews", "interviewed", "onsite", "on-site", "offer", "heard back"]
WEEKDAY_WINDOW_CHARS = 100  # a context word must appear within this many characters of the weekday
