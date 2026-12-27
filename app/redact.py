"""Hide values before text is stored or sent to the model.

Two cleaners, because SQL and ordinary sentences use quotes differently.
"""

import re

# --- SQL -------------------------------------------------------------------
# The text is read once, left to right. Each thing found is one of these four:
SQL_PARTS = re.compile(
    r"""
    (?P<comment> --[^\n]* | /\*.*?(?:\*/|\Z) )

    | (?P<value>
          \$(?P<tag>(?:[^\W\d]\w*)?)\$ .*? (?:\$(?P=tag)\$|\Z)   # $$dollar quoted$$
        | \b[Ee]' (?:''|\\.|[^'\\])* (?:'|\\?\Z)                 # E'with backslashes'
        | ' (?:''|[^'])* (?:'|\Z) )                              # 'normal', even cut off

    | (?P<name> "(?:""|[^"])*" | [^\W\d][\w$]* )                 # table and column names

    | (?P<number> \$\d+ | \d[\w.]* )                             # $1 and 42
    """,
    re.VERBOSE | re.DOTALL,
)


def _replace_sql_part(part: re.Match) -> str:
    if part["name"]:
        return part["name"]  # names are not secrets
    if part["comment"]:
        return " "           # comments are untrusted text: drop them
    return "?"


def remove_literals(sql: str) -> str:
    """Replace every value in SQL with ? and drop comments."""
    return SQL_PARTS.sub(_replace_sql_part, sql).strip()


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


def clean_text(text: str) -> str:
    """Replace emails, numbers and quoted words in a sentence with ?."""
    # shortcut: a name typed without quotes stays; hiding names needs a language model.
    return PRIVATE_PARTS.sub("?", text).strip()
