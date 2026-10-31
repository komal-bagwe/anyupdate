"""Models, prompt and scoring settings for the filter-step bake-off (eval/bakeoff.py, eval/score.py)."""

# Gemini disabled: free tier quota too low (about 20 requests/day). Kept for reference.
# # gemini-3.8-flash hit 503 overload and then its free-tier daily quota on 2026-10-28, and
# # gemini-2.5-flash is closed to new users, so this is the next newest non-lite Flash model
# # (gemini-3.7-flash requests count against the gemini-3.8-flash quota)
# GEMINI_MODEL = "gemini-3.7-flash"
# GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# Vercel AI Gateway (OpenAI-compatible Chat Completions endpoint); key AI_GATEWAY_API_KEY in .env
# https://vercel.com/docs/ai-gateway/sdks-and-apis/openai-chat-completions
VERCEL_MODEL = "openai/gpt-oss-120b"
VERCEL_URL = "https://ai-gateway.vercel.sh/v1/chat/completions"
# Pin every request to Groq, the provider behind the Groq baseline (45 of 47 on the gold set), so
# results stay comparable to it. "groq" is the slug in Vercel's endpoint list for openai/gpt-oss-120b
# (checked 2026-10-28, https://ai-gateway.vercel.sh/v1/models/openai/gpt-oss-120b/endpoints): full
# 131,072-token context, structured output supported. Per Vercel's docs, `only` restricts routing *and
# fallbacks* to the listed providers and the request fails if none is available, so with one provider
# there is no fallback (the gateway has no separate allow_fallbacks switch).
# https://vercel.com/docs/ai-gateway/models-and-providers/provider-filtering-and-ordering
# VERCEL_PROVIDERS = ["groq"]
# VERCEL_PROVIDER_OPTIONS = {"gateway": {"only": VERCEL_PROVIDERS, "order": VERCEL_PROVIDERS}}
VERCEL_MAX_TOKENS = 2000  # output cap on every request (reasoning + JSON answer)

# USD per million tokens, used for cost when a response doesn't report one, and for estimates:
# Groq's price on Vercel AI Gateway for gpt-oss-120b ($0.15 in, $0.60 out, checked 2026-10-28; the
# gateway adds no markup). The gateway's reported cost (providerMetadata.gateway.cost) is used when present.
PRICES_PER_M = {
    "vercel": {"input": 0.15, "output": 0.60},
}

TEMPERATURE = 0
MAX_INPUT_CHARS = 30_000  # after cleanup; longer posts are cut and flagged
CHARS_PER_TOKEN = 4  # rough estimate for --dry-run
REQUEST_TIMEOUT = 120  # seconds, hard wall-clock limit per request (even if bytes keep trickling in)
CONNECT_TIMEOUT = 10  # seconds to open the connection (counts toward REQUEST_TIMEOUT)
MAX_RATE_LIMIT_RETRIES = 6
MAX_RETRY_WAIT = 300  # seconds; a longer requested wait (e.g. a used-up daily quota) is recorded as an error for that post, which is retried on the next run
MAX_JSON_RETRIES = 1  # invalid JSON: retry once, then record the error
# Gemini disabled: free tier quota too low (about 20 requests/day). Kept for reference.
# REQUEST_PAUSE = {"gemini": 7, "groq": 3}  # seconds between posts, to stay under free-tier rate limits
REQUEST_PAUSE = {"vercel": 1}  # seconds between posts in the bake-off, to stay under rate limits
# A 403 counts as a billing error (stops the run, like any 402) when its error text has one of these
BILLING_ERROR_WORDS = ["credit", "billing", "payment", "customer_verification", "free tier", "free-tier", "insufficient_funds"]

# Full model filter run (filtering/model_filter.py)
MODEL_FILTER_MODEL = "vercel"
MODEL_FILTER_WORKERS = 1  # posts in flight at once (--workers, up to MODEL_FILTER_MAX_WORKERS)
MODEL_FILTER_MAX_WORKERS = 4
MODEL_FILTER_PROGRESS_EVERY = 25  # posts between progress lines
MODEL_CONTEXT_TOKENS = 131_072  # gpt-oss-120b context; --dry-run flags posts estimated to exceed it
SPOTCHECK_SEED = 42
SPOTCHECK_COUNT = 20
SPOTCHECK_CHARS = 1500  # characters of cleaned text shown per spot-check drop

FILTER_PROMPT = """You review a web page or forum comment and decide whether it contains a real job interview experience for a dataset of company interview timelines.

Set keep to true only if ALL of these hold:
1. It describes an interview experience that actually happened, to the author or someone they know. Opinions, advice, hypotheticals, general complaints, and questions about interviews that have not happened yet do not count.
A post written as a question still counts if the interview already happened. For example, "I did the tech screen a week ago and heard nothing, is this a reject?" counts, even with no final outcome yet. "I have an interview next week, any tips?" does not.
2. At least one specific company is named in the text as the employer the person interviewed with. Job boards (for example applying "on LinkedIn"), subreddit names, website names, and companies that only appear in lists of related posts do not count.
3. It mentions an outcome (offer, rejection, ghosted or no response, still waiting, candidate withdrew) or what the interview rounds involved.

Experiences written in comments count if they meet all three rules.
Ignore site menus, ads, sign-in prompts, and "related posts" or "more posts you may like" sections.

companies: the companies that meet rule 2 for a qualifying experience. Use [] if none.
has_outcome_or_rounds: whether rule 3 holds.
confidence: high, medium, or low.
reason: one short sentence explaining the decision."""

# JSON schema for the answer (Groq strict json_schema; converted for Gemini's responseSchema)
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "keep": {"type": "boolean"},
        "companies": {"type": "array", "items": {"type": "string"}},
        "has_outcome_or_rounds": {"type": "boolean"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "reason": {"type": "string"},
    },
    "required": ["keep", "companies", "has_outcome_or_rounds", "confidence", "reason"],
    "additionalProperties": False,
}

# Company aliases for scoring: every name in a group counts as the same company
COMPANY_ALIASES = [
    ["meta", "facebook"],
    ["sap labs", "sap"],
    ["amazon", "aws"],
    ["centro ático (pontificia universidad javeriana)", "centro ático", "pontificia universidad javeriana"],
]

# Extraction test (eval/extract_bakeoff.py, eval/extract_score.py). The system prompt is the full
# text of eval/extraction_rules.md; the schema must match it (fields, outcome list). stage and focus
# are free text. Strict mode: every field required, additionalProperties false at every level.
EXTRACT_MAX_TOKENS = 8000  # one post can hold many experiences
# Extraction model options (--model), all on Vercel AI Gateway with the same key (AI_GATEWAY_API_KEY)
EXTRACT_MODELS = {
    "gpt-oss": "openai/gpt-oss-120b",
    "gemini-flash": "google/gemini-2.5-flash",
    "gemini-flash-lite": "google/gemini-2.5-flash-lite",
}
EXTRACT_DEFAULT_MODEL = "gpt-oss"
EXTRACT_GEMINI_MODELS = ["gemini-flash", "gemini-flash-lite"]  # may need the Gemini-adapted schema
# USD per million tokens on Vercel AI Gateway (https://ai-gateway.vercel.sh/v1/models/<id>/endpoints,
# checked 2026-10-30). Used for the estimated cost when a response doesn't report its own cost.
# gpt-oss: most providers charge this; no provider is pinned, so it ranges $0.10-0.35 in, $0.50-0.75 out.
# Gemini: same price on both providers (google, vertex).
EXTRACT_PRICES_PER_M = {
    "gpt-oss": {"input": 0.15, "output": 0.60},
    "gemini-flash": {"input": 0.30, "output": 2.50},
    "gemini-flash-lite": {"input": 0.10, "output": 0.40},
}
# An HTTP 400 for a Gemini model whose error text has one of these counts as "the gateway rejected
# the strict schema"; the run then switches to the Gemini-adapted copy of EXTRACT_SCHEMA
EXTRACT_SCHEMA_ERROR_WORDS = ["schema", "additionalproperties", "response_format", "nullable", "json"]
EXTRACT_SCHEMA_NAME = "interview_experiences"
EXTRACT_OUTCOMES = ["Offer", "Rejected", "Ghosted", "Withdrew", "No update reported"]  # or null
NULLABLE_STRING = {"type": ["string", "null"]}
EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "experiences": {
            "type": ["array", "null"],  # null when the post has no candidate experience
            "items": {
                "type": "object",
                "properties": {
                    "person": NULLABLE_STRING,  # OP, User N, "User N's friend", "OP's friend"
                    "company": NULLABLE_STRING,
                    "org": NULLABLE_STRING,
                    "role": NULLABLE_STRING,
                    "level": NULLABLE_STRING,
                    "country": NULLABLE_STRING,
                    "how_applied": NULLABLE_STRING,
                    "outcome": {"type": ["string", "null"], "enum": EXTRACT_OUTCOMES + [None]},
                    "rounds": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "order": {"type": "integer"},
                                "stage": NULLABLE_STRING,  # free text, as the post says it
                                "focus": {"type": "array", "items": {"type": "string"}},
                                "days_until_heard_back": NULLABLE_STRING,
                                "days_waited": NULLABLE_STRING,
                            },
                            "required": ["order", "stage", "focus", "days_until_heard_back", "days_waited"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["person", "company", "org", "role", "level", "country", "how_applied",
                             "outcome", "rounds"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["experiences"],
    "additionalProperties": False,
}
# Company matching in extract_score.py: every name in a group counts as the same company
EXTRACT_COMPANY_ALIASES = [
    ["meta", "facebook"],
]
# Trailing company suffixes ignored when matching ("Acme, Inc." = "Acme")
EXTRACT_COMPANY_SUFFIXES = ["llc", "inc", "ltd", "limited", "corp", "corporation"]
# Round alignment for days scoring: gold and model rounds are paired by stage text similarity
# (difflib ratio on lowercased stage) when at least this similar, otherwise by order
EXTRACT_STAGE_MATCH_MIN = 0.5
