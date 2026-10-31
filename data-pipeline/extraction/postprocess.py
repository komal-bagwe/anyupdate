"""Post-processing for extraction answers ({"experiences": null or [...]}).

Production code, used by the full extraction run (extraction/run.py) and by the extraction test.
Imports nothing from eval/. Prints nothing; it returns counts of what it changed so callers can
report them.
"""

import copy
import re

NULL_WORDS = {"", "null", "none"}
EXPERIENCE_TEXT_FIELDS = ("person", "company", "org", "role", "level", "country", "how_applied", "outcome")
ROUND_TEXT_FIELDS = ("stage", "days_until_heard_back", "days_waited")
DAYS_FIELDS = ("days_until_heard_back", "days_waited")
DIGIT = re.compile(r"\d")



def null_text(value):
    """True for "", "null", "none" in any capitalization."""
    return isinstance(value, str) and value.strip().lower() in NULL_WORDS

def is_number(value):
    try:
        float(str(value).strip())
        return True
    except ValueError:
        return False


def postprocess(answer):
    """Clean one model answer. Returns (new answer, counts); the input is not changed.

    Steps, in order:
    a. experiences null or an empty list: return experiences null and stop
    b. focus, every round: a non-empty string becomes a one-item list ("LeetCode hard" ->
       ["LeetCode hard"]); a list stays as it is; null or an empty string is left as it is
    c. days_until_heard_back / days_waited: a value that is not a number and contains no digit
       becomes null ("No reverts yet!" -> null; "interview on 29th, still waiting" stays)
    d. delete rounds whose stage is null or empty, then renumber the remaining rounds 1, 2, 3...
    e. delete experiences left with no rounds
    f. no experiences left: return experiences null
    outcome is never used or changed.
    counts: rounds_removed, experiences_removed, focus_wrapped, days_nulled.
    """
    counts = {"rounds_removed": 0, "experiences_removed": 0, "focus_wrapped": 0, "days_nulled": 0, "nulls_fixed": 0}
    experiences = (answer or {}).get("experiences")
    if not experiences:  # a
        return {"experiences": None}, counts

    kept = []
    for experience in copy.deepcopy(experiences):
        for field in EXPERIENCE_TEXT_FIELDS:  #  "null" -> real None
            if null_text(experience.get(field)):
                experience[field] = None
                counts["nulls_fixed"] += 1
        rounds = experience.get("rounds") or []
        for round_ in rounds:
            focus = round_.get("focus")  # b
            if isinstance(focus, str) and focus.strip():
                round_["focus"] = [focus]
                counts["focus_wrapped"] += 1
            for field in DAYS_FIELDS:  # c
                value = round_.get(field)
                if value is not None and not is_number(value) and not DIGIT.search(str(value)):
                    round_[field] = None
                    counts["days_nulled"] += 1
        with_stage = [r for r in rounds if (r.get("stage") or "").strip()]  # d
        counts["rounds_removed"] += len(rounds) - len(with_stage)
        for order, round_ in enumerate(with_stage, 1):
            round_["order"] = order
        if not with_stage:  # e
            counts["experiences_removed"] += 1
            continue
        experience["rounds"] = with_stage
        kept.append(experience)
    return {"experiences": kept or None}, counts  # f
