"""Writes a text grammar from the rules of a configuration file."""
import re
import xml.etree.ElementTree as ET

from .grammar import EPSILON, Grammar, token_name

CHARACTER = re.compile(r"Char(\d+)")


def symbol_text(name, rules):
    """How a symbol of the configuration is written in the grammar."""
    if name in rules:
        return name

    def character(match):
        value = int(match.group(1))
        decoded = chr(value) if value < 0x110000 else ""
        return decoded if decoded and token_name(decoded) == match.group(0) else match.group(0)

    text = CHARACTER.sub(character, name)
    quoted = ("|" in text or text in (EPSILON, "->") or text in rules or text.startswith("%")
              or len(text) > 2 and text[0] == text[-1] == "'")
    return f"'{text}'" if quoted else text


def grammar_from_configuration(xml_path):
    """Returns the grammar text, one line per nonterminal, the start rule first."""
    try:
        root = ET.parse(xml_path).getroot()
    except ET.ParseError as error:
        raise ValueError(f"{xml_path}: {error}")
    alternatives = {}
    for rule in root.iterfind("RULES/RULE"):
        for side in rule.findall("RIGHTSIDE"):
            symbols = tuple(s.get("name") for s in side if s.tag != "CODE")
            sides = alternatives.setdefault(rule.get("name"), [])
            if symbols not in sides:
                sides.append(symbols)
    if not alternatives:
        raise ValueError(f"{xml_path}: no rules to create a grammar from")
    lines = []
    for name, sides in alternatives.items():
        written = [" ".join(symbol_text(s, alternatives) for s in side) or EPSILON for side in sides]
        lines.append(f"{name} -> {' | '.join(written)}")
    text = "\n".join(lines) + "\n"

    # symbols the grammar notation cannot express would silently change the parser
    expected = {(name, side) for name, sides in alternatives.items() for side in sides}
    grammar = Grammar(text)
    if grammar.errors or {r.key for r in grammar.rules} != expected:
        raise ValueError(f"{xml_path}: the rules cannot be written as a text grammar")
    return text
