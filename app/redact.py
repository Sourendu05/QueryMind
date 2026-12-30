"""Hide values before text is stored or sent to the model.

Two cleaners, because SQL and ordinary sentences use quotes differently.
"""

import re
from datetime import datetime

# --- SQL -------------------------------------------------------------------
# The text is read once, left to right. Each thing found is one of these four:
SQL_PARTS = re.compile(
    r"""
    (?P<comment> --[^\n]* | /\* )   # a /* comment may hold others

    | (?P<value>
          \$(?P<tag>(?:[^\W\d]\w*)?)\$ .*? (?:\$(?P=tag)\$|\Z)   # $$dollar quoted$$
        | \b[Ee]' (?:''|\\.|[^'\\])* (?:'|\\?\Z)                 # E'with backslashes'
        | ' (?:''|[^'])* (?:'|\Z) )                              # 'normal', even cut off

    | (?P<name> "(?:""|[^"])*" | [^\W\d][\w$]* )                 # table and column names

    | (?P<number> \$\d+ | \d[\w.]* )                             # $1 and 42
    """,
    re.VERBOSE | re.DOTALL,
)


COMMENT_MARKS = re.compile(r"/\*|\*/")


def _end_of_comment(sql: str, start: int) -> int:
    """Where the /* comment at `start` ends. PostgreSQL lets comments nest."""
    depth = 0
    for mark in COMMENT_MARKS.finditer(sql, start):
        depth += 1 if mark[0] == "/*" else -1
        if depth == 0:
            return mark.end()
    return len(sql)  # never closed: the rest is all comment


def remove_literals(sql: str) -> str:
    """Replace every value in SQL with ? and drop comments."""
    kept = []
    position = 0
    while part := SQL_PARTS.search(sql, position):
        kept.append(sql[position:part.start()])
        position = part.end()
        if part["name"]:
            kept.append(part["name"])  # names are not secrets
        elif part["comment"]:
            kept.append(" ")           # comments are untrusted text: drop them
            if part["comment"] == "/*":
                position = _end_of_comment(sql, part.start())
        else:
            kept.append("?")
    kept.append(sql[position:])
    return "".join(kept).strip()


def freeze_time(sql: str, moment: datetime) -> str:
    """Replace now() by one fixed moment, so the same query can be repeated. Drops comments."""
    kept = []
    position = 0
    while part := SQL_PARTS.search(sql, position):
        kept.append(sql[position:part.start()])
        position = part.end()
        word = (part["name"] or "").lower()
        call = re.compile(r"\s*\(\s*\)").match(sql, position)
        qualified = sql[:part.start()].rstrip().endswith(".")
        if part["comment"]:
            kept.append(" ")
            if part["comment"] == "/*":
                position = _end_of_comment(sql, part.start())
        elif not qualified and word in ("now", "transaction_timestamp") and call:
            kept.append(f"'{moment.isoformat()}'::timestamptz")
            position = call.end()
        elif not qualified and word == "current_timestamp":
            kept.append(f"'{moment.isoformat()}'::timestamptz")
        else:
            kept.append(part[0])
    kept.append(sql[position:])
    return "".join(kept).strip()


# --- sentences typed by people ----------------------------------------------
# An apostrophe inside a word (customer's) is not a quote.
PRIVATE_PARTS = re.compile(
    r"""
    [\w.+'-]+ @ [\w-]+ (?:\.[\w-]+)+                 # email address
    | (?<!\w)' (?:[^'\n]|'(?=\w))* (?:'(?!\w)|$)     # 'quoted words'
    | "[^"\n]* (?:"|$)                               # "quoted words"
    | \b\d[\w.]*                                     # numbers
    """,
    re.VERBOSE | re.MULTILINE,
)


# The same things for a question about the data, where each value is still needed later:
# whole dates and numbers such as 2026-12-31 and 5,000.50 are one value.
ASKED_VALUES = re.compile(
    r"""
    (?P<email> [\w.+'-]+ @ [\w-]+ (?:\.[\w-]+)+ )
    | (?<!\w)' (?P<single> (?:[^'\n]|'(?=\w))+ ) '(?!\w)
    | " (?P<double> [^"\n]+ ) "
    | (?P<date> \b\d{4}-\d\d-\d\d\b )
    | (?P<number> (?<![\w.])-?\d+(?:,\d{3})*(?:\.\d+)?\w* | \b\d\w* )
    """,
    re.VERBOSE,
)


def hide_values(text: str) -> tuple[str, list[str]]:
    """Replace each value by [value1], [value2] ... and return the values in that order."""
    values = []

    def hide(found: re.Match) -> str:
        values.append(next(part for part in found.groups() if part is not None).strip())
        return f"[value{len(values)}]"

    return ASKED_VALUES.sub(hide, text), values


def clean_text(text: str) -> str:
    """Replace emails, numbers and quoted words in a sentence with ?."""
    # shortcut: a name typed without quotes stays; hiding names needs a language model.
    return PRIVATE_PARTS.sub("?", text).strip()
