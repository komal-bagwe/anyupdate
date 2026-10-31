"""Word lists and thresholds for the rule-based filter (filtering/rules.py).

All terms match case-insensitively as whole words or phrases.
"""

# Rule 1: too_short
MIN_TEXT_CHARS = 80

# Rule 3: job_ad
JOB_AD_PHRASES = [
    "we're hiring",
    "we are hiring",
    "apply here",
    "apply at",
    "visa sponsorship available",
]
# Matched as "| <word> |" with any spacing around the pipes
JOB_AD_PIPE_WORDS = ["Remote", "Onsite", "Full-time"]

# Rule 4: no_interview_word (a row needs at least one)
INTERVIEW_WORDS = [
    "interview", "onsite", "on-site", "OA", "online assessment", "recruiter",
    "phone screen", "round", "hiring manager", "offer", "take-home",
    "hackerrank", "codesignal",
]

# Rule 5: no_outcome_or_round_content (rows with full text, i.e. is_snippet false;
# a row needs an outcome or round content word)
OUTCOME_WORDS = [
    "offer", "rejected", "rejection", "ghosted", "accepted", "declined",
    "turned down", "didn't move forward", "moving forward", "got the job",
    "hired", "passed", "failed", "withdrew",
]
ROUND_CONTENT_WORDS = [
    "leetcode", "DSA", "data structures", "algorithms", "system design",
    "behavioral", "coding round", "take-home", "pair programming", "hackerrank",
    "codesignal", "leadership principles", "graphs", "dynamic programming", "DP",
]
# Reported as a signal only; never keeps a row on its own
TIMING_WORDS = [
    "days", "weeks", "months", "heard back", "still waiting", "never heard",
    "radio silence", "followed up",
]

# Spot check printed at the end
SPOT_CHECK_SEED = 42
SPOT_CHECK_KEPT = 5
SPOT_CHECK_DROPPED_PER_REASON = 3
SPOT_CHECK_CHARS = 250
