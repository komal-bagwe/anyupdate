"""Settings for the Hacker News (Algolia) collector."""

SEARCH_URL = "https://hn.algolia.com/api/v1/search"
ITEM_URL = "https://hn.algolia.com/api/v1/items/{}"
HN_LINK = "https://news.ycombinator.com/item?id={}"
SINCE = 1672531200  # Jan 1, 2023 UTC

PHRASES = [
    "interview ghosted",
    "heard back interview",
    "no response interview",
    "onsite interview",
    "final round interview",
    "recruiter ghosted",
    "interview offer weeks",
    "interview rejection",
    "interview process took",
    "waiting after interview",
    "phone screen",
    "hiring process weeks",
    "received OA",
    "online assessment",
    "recruiter response",
    "referral",
]

REQUEST_PAUSE = 5  # seconds between every request
MAX_RETRIES = 3
