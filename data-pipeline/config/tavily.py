"""Settings for the Tavily collector."""

COMPANIES = [
    "Google", "Microsoft", "Netflix", "Amazon", "Anthropic", "OpenAI", "DoorDash",
    "Meta", "Apple", "Nvidia", "Salesforce", "Oracle", "Adobe", "Uber", "Intel",
    "Qualcomm", "Cisco", "LinkedIn", "Stripe", "Bloomberg", "Capital One",
    "JPMorgan", "Goldman Sachs", "Walmart Global Tech", "IBM",
]

COMPANY_TEMPLATES = [
    "{company} interview experience timeline",
    "{company} onsite heard back offer",
]

GENERIC_QUERIES = [
    "OA to offer timeline",
    "ghosted after final round interview",
    "new grad offer timeline 2025",
    "heard back after onsite how long",
    "phone screen no response for weeks",
    "rejected after onsite interview timeline",
    "still waiting to hear back after interview",
    "internship interview timeline offer",
    "recruiter ghosted after interview",
    "how long did it take to get an offer",
]

MAIN_DOMAINS = ["reddit.com", "medium.com", "leetcode.com"]
LINKEDIN_DOMAIN = "linkedin.com"  # test source: generic queries only

SEARCH_DEPTH = "basic"
MAX_RESULTS = 20
REQUEST_PAUSE = 1  # seconds before every request
MAX_RETRIES = 3

# Extract test (collectors/tavily_extract_test.py)
EXTRACT_TEST_DOMAINS = ["reddit.com", "medium.com", "leetcode.com", "linkedin.com"]
EXTRACT_TEST_PER_DOMAIN = 3
EXTRACT_TEST_SEED = 42
EXTRACT_TEST_DEPTHS = ["basic", "advanced"]
EXTRACT_TEST_TIMEOUT = 60  # seconds per extract call
EXTRACT_TEST_PREVIEW_CHARS = 400

# Fetch step (collectors/tavily_fetch.py): full page content for snippet-only rows
FETCH_ORDER = ["reddit.com", "leetcode.com", "medium.com", "linkedin.com"]  # one domain at a time
FETCH_DEPTH = {
    "reddit.com": "advanced",
    "leetcode.com": "advanced",
    "medium.com": "advanced",
    "linkedin.com": "basic",
}
FETCH_BATCH_SIZE = 20  # URLs per extract call
FETCH_CREDITS_PER_5_URLS = {"basic": 1, "advanced": 2}  # worst case, rounded up per batch
CREDIT_BUDGET = 780  # cumulative across runs
FETCH_TIMEOUT = 60  # seconds per extract call
FETCH_PREVIEW_CHARS = 300
