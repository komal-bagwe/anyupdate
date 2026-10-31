"""Word lists, aliases and thresholds for the validation step (validation/validate.py).

Everything is matched case-insensitively. Edit here; the rules in validate.py read these lists.
"""

# 1. Company normalization
# Suffixes stripped from the end of a company name (longest first, repeated, with any "," or
# space before them): "Acme, Inc." -> "Acme", "Infosys Pvt Ltd" -> "Infosys"
COMPANY_SUFFIXES = ["pvt ltd", "corporation", "corp", "inc.", "inc", "ltd", "llc", "co."]
# Aliases: lowercase name -> (company, org). Checked before and after the suffixes are stripped.
# An org given here is set only when the experience has no org of its own.
COMPANY_ALIASES = {
    "facebook": ("Meta", None),
    "meta platforms": ("Meta", None),
    "google llc": ("Google", None),
    "amazon web services": ("Amazon", "AWS"),
    "aws": ("Amazon", "AWS"),
}

# 2. Unnamed companies (dropped, reason "unnamed company")
UNNAMED_PREFIXES = ["a ", "an ", "the "]
# A company made only of these words is unnamed ("small startup", "big tech company", "no-name firm")
GENERIC_COMPANY_WORDS = [
    "startup", "company", "firm", "place", "employer", "organization", "business", "agency", "client",
    "no-name", "small", "big", "large", "larger", "random", "local", "tech", "nice", "really", "stealth", "smaller", "hyperscale", "another", "popular", "podcast"
]

# 4. Intern fix
INTERN_WORDS = ["intern", "internship"]  # whole words in role (plural "interns" too)
INTERN_LEVEL = "Intern"  # level set when role mentions an intern word and level is null

# 7. Flags (kept, never dropped)
WAITING_OUTCOMES = ["Ghosted", "No update reported"]  # days_waited only makes sense with these
DAYS_MIN = 0  # a numeric days value outside [DAYS_MIN, DAYS_MAX] is flagged days_out_of_range
DAYS_MAX = 365
ODD_COMPANY_MAX_CHARS = 40  # longer company names are flagged odd_company
ODD_COMPANY_MAX_WORDS = 5  # so are names with more words, and names written all in lowercase

# Prints
DROP_EXAMPLES = 5  # example companies printed per drop reason
TOP_COMPANIES = 15  # companies listed by kept experiences
