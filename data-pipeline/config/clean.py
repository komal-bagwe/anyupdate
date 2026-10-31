"""Noise-removal markers and patterns per source_domain (filtering/clean_noise.py).

Every pattern is a regex matched against a whole line after trimming spaces (re.fullmatch).
- start: the first matching line starts the kept text (that line is kept).
- end: the first matching line after the start ends the kept text (that line is dropped).
  An entry can also be a [line, next line] pair: both must match on consecutive lines.
- blocks: delete from a start line to an end line. end "blank" means up to (not including)
  the next blank line; otherwise the end line is deleted too. If the end isn't found within
  max_lines, nothing is deleted.
- lines: delete every matching line.
- drop_trailing_pre_start_lines: also delete lines at the very end of the kept text that
  repeat a line from before the start marker (Medium repeats its tag list after the article).
Patterns were checked against the 15 extraction candidates (2026-10-29).
A source_domain with no entry here is left as it is.
"""

HEAVY_CUT_SHARE = 0.9  # flag a row when noise removal deletes more than this share of its characters
FLAG_EXAMPLES = 5  # example ids printed per flag

SITE_RULES = {
    "reddit.com": {
        "start": [r"# .+"],  # the post title, after the subreddit/user header
        "end": [
            r"# People also ask about section",
            r"# More posts you may like",
            r"## Top Posts",
            r"## View Post in",
            [r"Public", r"Anyone can view, post, and comment to this community"],
        ],
        "blocks": [
            {"start": r"Sort by:", "end": r"\* Q&A", "max_lines": 10},  # "Sort by:", "Best", the sort list
            {"start": r".*•\s*Ad", "end": "blank", "max_lines": 10},  # ad: "<advertiser>•Ad" to the next blank line
            {"start": r"AutoModerator", "end": "blank", "max_lines": 40},  # AutoModerator comment
        ],
        "lines": [
            r"Sort by:",
            r"Open comment sort options",
            r"\* (Best|Top|New|Controversial|Old|Q&A)",
            r"Reply Share",
            r"Share",
            r"\d+ more repl(y|ies)",
            r"More replies",
            r"Collapse video player",
            r"\* \* \*",
            r"Be the first to comment",
            r"Nobody's responded to this post yet\. Add your thoughts and get the conversation going\.",
        ],
    },
    "medium.com": {
        "start": [r"# .+"],  # the article title (the tag list before it is dropped)
        "end": [r"## Written by .*", r"## Published in .*", [r"Help", r"Status"]],
        "blocks": [
            {"start": r"## Get .+ stories in your inbox", "end": r"Remember me for faster sign in", "max_lines": 10},
        ],
        "lines": [
            r"Sign up",
            r"Sign in",
            r"Get app",
            r"Open in app",
            r"Write",
            r"Search",
            r"Follow",
            r"Follow writer",
            r"Follow publication",
            r"Listen",
            r"Share",
            r"--",
            r"·",
            r"Top highlight",
            r"Member-only story",
            r"Press enter or click to view image in full size",
            r"\d+(\.\d+)?[KkM]?",  # clap and comment counts
        ],
        "drop_trailing_pre_start_lines": True,
    },
    "leetcode.com": {
        "start": [r"# .+"],  # the post title, after the first Trending list
        "end": [r"Trending", r"Download App.*"],  # the second Trending list, then the footer
        "blocks": [],
        "lines": [
            r".*Updated \d+ hours? ago.*",  # company card
            r"#\S+·[\d.]+k",  # Trending tag line, in case one is left
            r"Read more",
            r"Reply",
            r"Show \d+ Repl(y|ies)",
            r"\d+",  # vote, view and comment counts
            r"Sort by:\s*Best",
            r"Comment",
            r"Comments \(\d+\)",
        ],
    },
    "linkedin.com": {
        "start": [r"# .+"],  # the post title
        "end": [
            r"To view or add a comment, sign in",
            r"## More from this author",
            r"## Explore content categories",
            r"## Sign in to view more content",
        ],
        "blocks": [
            {"start": r"## LinkedIn respects your privacy", "end": r".*Reject to decline.*", "max_lines": 6},
            {"start": r"Agree & Join LinkedIn", "end": r".*User Agreement.*", "max_lines": 4},
        ],
        "lines": [
            r"Report this post",
            r"Report this comment",
            r"Like",
            r"Reply",
            r"Comment",
            r"[\d,]+( [Rr]eactions?)?",
            r"[\d,.]+[KkM]? followers?",
            r"[\d,]+ [Cc]omments?",
        ],
    },
    # news.ycombinator.com: comment text is already clean, no rules
}

# Person splitting (runs after noise removal): split each post into the post and its comments and
# label every block OP or User N. Checked against the 15 extraction candidates (2026-10-29).
SPLIT_SITES = ["reddit.com", "leetcode.com"]  # every other domain stays one block by OP
REDDIT_AUTHOR_LINE = r"u/([\w-]+)"  # header line before the title, in clean(text_plain)
REDDIT_COMMENTS_HEADING = r"# Comments Section"
REDDIT_USERNAME_LINE = r"[\w-]{1,40}|\[deleted\]|\[removed\]"
REDDIT_TIME_LINE = r"•\s*\d+\s*\w+ ago.*"  # "•2y ago", "•1y ago• Edited 9mo ago"
LEETCODE_DATE_LINE = r"[A-Z][a-z]{2} \d{1,2}, \d{4}"  # "Jul 17, 2026"
USERNAME_MAX_CHARS = 40  # a LeetCode comment username line is at most this long
MEDIUM_READ_TIME_LINE = r"\d+ min read"  # the author's name is the line before it
# Names that don't identify a person: each occurrence gets a new User number (compared lowercase)
UNKNOWN_USERNAMES = ["", "[deleted]", "deleted", "[removed]", "anonymous user", "anonymous"]
MIN_SCRUB_NAME_CHARS = 3  # known usernames this long or longer are replaced by their label inside texts
