"""Tell from two job titles whether the second one is a step up."""

import re

# Titles that say manager, chief or president without leading people or a company.
PLAIN = re.compile(
    r"\b(?:account|product|project|program(?:me)?|community|office|case|success"
    r"|partner(?:ship)?s?|content|social media) manager\b"
    r"|\blead (?:generation|gen)\b"
)
LEVELS = [
    (6, r"chief of staff"),
    (7, r"vice president|[se]?vp|avp"),
    (8, r"chief|c[efotimrps]o|ciso|president|founder|co-?founder|managing director"),
    (6, r"head|director|general manager|gm"),
    (5, r"manager|lead|supervisor"),
    (4, r"principal|staff"),
    (3, r"senior|sr"),
    (1, r"junior|jr|trainee|graduate|apprentice"),
    (0, r"intern|internship|working student"),
]
LEVELS = [(level, re.compile(rf"\b(?:{words})\b")) for level, words in LEVELS]
ABOVE = re.compile(r"\b(?:senior|sr|executive|group|global|[se]vp)\b")
BELOW = re.compile(r"\b(?:assistant|associate|deputy|junior|jr|avp)\b")


def rank(title):
    text = PLAIN.sub(" ", title.casefold().replace(".", ""))
    # An assistant to the CEO is not one.
    text = re.split(r"\bto (?:the )?", text)[0]
    level = next((level for level, words in LEVELS if words.search(text)), 2)
    step = 0
    if level >= 5 or level == 2:
        step = bool(ABOVE.search(text)) - bool(BELOW.search(text))
    return level, step


def is_promotion(old, new):
    return rank(new) > rank(old)
