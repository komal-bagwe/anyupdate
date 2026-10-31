"""Settings for the production extraction run (extraction/run.py, extraction/client.py).

The answer schema is EXTRACT_SCHEMA in config/models.py (the single schema, shared with the
extraction test). The system prompt is extraction/rules.md (path in config/paths.py).
"""

EXTRACTION_MODEL = "google/gemini-2.5-flash"  # on Vercel AI Gateway
EXTRACTION_URL = "https://ai-gateway.vercel.sh/v1/chat/completions"  # OpenAI-compatible chat endpoint
EXTRACTION_KEY_NAME = "AI_GATEWAY_API_KEY"  # in .env at the repo root
EXTRACTION_MAX_TOKENS = 8000  # one post can hold many experiences
EXTRACTION_TEMPERATURE = 0
EXTRACTION_SCHEMA_NAME = "interview_experiences"

# Gemini 2.5 Flash on Vercel AI Gateway, USD per million tokens (checked 2026-10-30). Used for the
# estimated cost when a response doesn't report its own cost (the gateway usually does).
EXTRACTION_PRICES_PER_M = {"input": 0.30, "output": 2.50}

# Requests
EXTRACTION_REQUEST_TIMEOUT = 120  # seconds, hard wall-clock limit per request (even if bytes keep trickling in)
EXTRACTION_CONNECT_TIMEOUT = 10  # seconds to open the connection (counts toward the limit)
EXTRACTION_RETRY_STATUSES = [429, 500, 502, 503, 504]  # wait and retry
EXTRACTION_MAX_RETRIES = 6  # per post, for the statuses above
EXTRACTION_MAX_RETRY_WAIT = 300  # seconds; a longer requested wait is recorded as an error (retried next run)
EXTRACTION_MAX_JSON_RETRIES = 1  # invalid or empty JSON: retry once, then record the error
# A 403 is a billing error (stops the whole run, like any 402) when its error text has one of these
EXTRACTION_BILLING_WORDS = ["credit", "billing", "payment", "customer_verification", "free tier", "free-tier",
                            "insufficient_funds"]
# An HTTP 400 whose error text has one of these counts as the gateway rejecting the schema
EXTRACTION_SCHEMA_ERROR_WORDS = ["schema", "additionalproperties", "response_format", "nullable", "json"]

EXTRACTION_PROGRESS_EVERY = 25  # posts between progress lines
