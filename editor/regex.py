"""Regular expression helpers, based on Python's regex engine."""
import re

try:
    from re import _parser as regex_parser
except ImportError:  # Python < 3.11
    import sre_parse as regex_parser

SPECIAL = set("\\.^$*+?{}[]|()")
LIMIT = 200


def escape(text):
    """Escapes text so that the expression is valid for Python and .NET."""
    return "".join("\\" + c if c in SPECIAL else c for c in text)


def _expand(sequence):
    """Some strings matched by a parsed expression: all branches, the shortest repetitions."""
    results = [""]
    for operation, value in sequence:
        kind = str(operation)
        if kind == "LITERAL":
            options = [chr(value)]
        elif kind == "IN":
            options = []
            for item, argument in value:
                if str(item) == "LITERAL":
                    options.append(chr(argument))
                elif str(item) == "RANGE":
                    options.append(chr(argument[0]))
                elif str(item) == "CATEGORY":
                    options.append({"CATEGORY_DIGIT": "1", "CATEGORY_SPACE": " ",
                                    "CATEGORY_WORD": "a"}.get(str(argument), "a"))
                else:
                    options = ["a"]
                    break
        elif kind == "SUBPATTERN":
            options = _expand(value[3])
        elif kind == "BRANCH":
            options = [text for branch in value[1] for text in _expand(branch)]
        elif kind in ("MAX_REPEAT", "MIN_REPEAT"):
            minimum, _, repeated = value
            options = [""]
            for _ in range(min(minimum, 3)):
                options = [a + b for a in options for b in _expand(repeated)][:LIMIT]
        elif kind in ("ANY", "NOT_LITERAL"):
            options = ["a"]
        else:
            options = [""]
        results = [a + b for a in results for b in options][:LIMIT]
    return results


def samples(pattern):
    """Strings which pattern matches completely."""
    try:
        compiled = re.compile(pattern)
        candidates = _expand(regex_parser.parse(pattern))
    except (re.error, RecursionError, OverflowError):
        return []
    return [text for text in dict.fromkeys(candidates) if text and compiled.fullmatch(text)]


def compile_tokens(tokens, ignore_case=False):
    """[(name, pattern)] -> ([(name, compiled)], {name: error})"""
    compiled, errors = [], {}
    for name, pattern in tokens:
        if not pattern:
            continue
        try:
            compiled.append((name, re.compile(pattern, re.IGNORECASE if ignore_case else 0)))
        except (re.error, RecursionError, OverflowError) as error:
            errors[name] = str(error)
    return compiled, errors


def scan(tokens, text, ignore_case=False, limit=2000):
    """Tokenizes text: the longest match wins, the first token in the list wins a tie."""
    compiled, _ = compile_tokens(tokens, ignore_case)
    found, position = [], 0
    while position < len(text) and len(found) < limit:
        matches = []
        for name, expression in compiled:
            match = expression.match(text, position)
            if match and match.end() > position:
                matches.append((name, match.end() - position))
        if not matches:
            return found, position
        winner, length = max(matches, key=lambda item: item[1])
        found.append({
            "token": winner,
            "start": position,
            "text": text[position:position + length],
            "others": [{"token": n, "length": size} for n, size in matches if n != winner],
        })
        position += length
    return found, None
