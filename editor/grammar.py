"""Reads the plain text grammar.

    % comment
    Lhs -> symbol symbol | symbol
         | EPSILON

The left side of the first rule is the start symbol. Symbols which never appear on a left side
are tokens.
"""
import re

EPSILON = "EPSILON"
ARROW = "->"
# a comment starts with % at the beginning of a line, or with whitespace, % and a letter
INLINE_COMMENT = re.compile(r"\s%(?=[A-Za-z]).*$")
NAME = re.compile(r"[A-Za-z_]\w*$")
# '|' directly next to a word separates alternatives
SEPARATOR = re.compile(r"(?<=\w)\|(?![|=])|(?<!\|)\|(?=\w)")
MISSPELLED = re.compile(r"\W*(epsilon|\u03b5)\W*", re.IGNORECASE)


def token_name(symbol):
    """Token name as used in the configuration; characters other than letters and digits become CharNN."""
    return "".join(c if c.isascii() and c.isalnum() else f"Char{ord(c)}" for c in symbol)


def is_literal(symbol):
    """True for tokens standing for their own text: punctuation and upper case words."""
    return not NAME.match(symbol) or symbol.isupper()


class Rule:
    """One alternative of a nonterminal."""

    def __init__(self, lhs, symbols, line):
        self.lhs = lhs
        self.written = symbols          # as written in the grammar
        self.symbols = ()               # names as used in the configuration
        self.line = line

    @property
    def key(self):
        return self.lhs, self.symbols


class Grammar:
    def __init__(self, text):
        self.errors = []
        self.ignored = []               # lines which are neither rule nor comment
        self.comments = {}              # nonterminal -> comment lines preceding its rules
        alternatives, comments, lhs = [], [], None

        for number, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if line.startswith("%"):
                comments.append(line[1:].strip())
                continue
            line = INLINE_COMMENT.sub("", line).strip()
            if not line:
                continue
            words = SEPARATOR.sub(" | ", line).split()
            if len(words) > 1 and words[1] == ARROW:
                lhs, words = words[0], words[2:]
                if not NAME.match(lhs):
                    self.errors.append(f"line {number}: invalid rule name '{lhs}'")
            elif words[0] == "|" and lhs:
                words = words[1:]
            else:
                self.ignored.append(f"line {number} ignored, not a rule or comment: {line}")
                continue
            if comments:
                self.comments.setdefault(lhs, []).extend(comments)
                comments = []
            current = []
            for word in words + ["|"]:
                if word != "|":
                    current.append(word)
                    continue
                for index, symbol in enumerate(current):
                    if symbol != EPSILON and symbol[0] != "'" and MISSPELLED.fullmatch(symbol):
                        self.errors.append(f"line {number}: '{symbol}' is not understood, "
                                           f"did you mean {EPSILON}?")
                        current[index] = EPSILON
                if not current:
                    self.errors.append(f"line {number}: empty alternative, write {EPSILON}")
                elif EPSILON in current and len(current) > 1:
                    self.errors.append(f"line {number}: {EPSILON} cannot be combined with symbols")
                else:
                    alternatives.append(Rule(lhs, [s for s in current if s != EPSILON], number))
                current = []
        self.trailing_comments = comments

        self.nonterminals = list(dict.fromkeys(rule.lhs for rule in alternatives))
        self.start = self.nonterminals[0] if self.nonterminals else None
        known = set(self.nonterminals)

        def name(symbol):
            if symbol in known:
                return symbol
            if len(symbol) > 2 and symbol[0] == symbol[-1] == "'":
                symbol = symbol[1:-1]
            return token_name(symbol)

        self.literal_text = {}          # token name -> text, for literals
        self.spelled = {}               # token name -> spelling in the grammar
        self.tokens = []                # token names in order of first appearance
        self.rules = []                 # grouped by nonterminal, in order of the grammar
        seen = set()
        for lhs in self.nonterminals:
            for rule in (r for r in alternatives if r.lhs == lhs):
                rule.symbols = tuple(name(s) for s in rule.written)
                if rule.key in seen:
                    self.errors.append(f"line {rule.line}: duplicate alternative of {lhs}")
                    continue
                seen.add(rule.key)
                self.rules.append(rule)
                for symbol, resolved in zip(rule.written, rule.symbols):
                    if symbol in known:
                        continue
                    if resolved not in self.tokens:
                        self.tokens.append(resolved)
                    quoted = len(symbol) > 2 and symbol[0] == symbol[-1] == "'"
                    text_of = symbol[1:-1] if quoted else symbol
                    self.spelled.setdefault(resolved, text_of)
                    if is_literal(text_of):
                        self.literal_text[resolved] = text_of
        if "IGNORE" in self.tokens or "IGNORE" in known:
            self.errors.append("IGNORE is reserved and cannot be used in the grammar")
        if not alternatives:
            self.errors.append("the grammar contains no rules")
