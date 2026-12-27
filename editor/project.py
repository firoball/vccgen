"""Combines the text grammar with the regular expressions and code of the configuration file.

Entries are matched by identity: tokens by name, rules by left side and symbols. The order of
the configuration has priority over the order of the grammar.
"""
import difflib
import hashlib
import io
import os
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from .grammar import Grammar
from .regex import escape, samples

IGNORE = "IGNORE"
TOKEN_COLOR = "#E1FFFF"
RULE_COLOR = "#FFE1FF"
CODE_INDENT = " " * 20
CODE_END = " " * 16
IGNORE_PATTERN = r"\s+"


class ProjectError(Exception):
    pass


class Entry:
    """A token or rule. 'data' holds what the configuration stores for it, None if there is nothing."""

    def __init__(self, key, data=None):
        self.key = key
        self.data = data


def escape_xml(text, attribute=False):
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    if attribute:
        text = text.replace('"', "&quot;").replace("\n", "&#10;").replace("\t", "&#9;")
    return text.replace("\r", "&#13;")


def write_element(out, element, depth):
    """Writes element in the layout used by VCC."""
    indent = "    " * depth
    attributes = "".join(f' {k}="{escape_xml(v, True)}"' for k, v in element.attrib.items())
    if len(element):
        out.write(f"{indent}<{element.tag}{attributes}>\n")
        for child in element:
            write_element(out, child, depth + 1)
        out.write(f"{indent}</{element.tag}>\n")
    elif element.text:
        out.write(f"{indent}<{element.tag}{attributes}>{escape_xml(element.text)}</{element.tag}>\n")
    else:
        out.write(f"{indent}<{element.tag}{attributes}/>\n")


def code_to_editor(stored):
    lines = stored.split("\n")[1:-1]
    margin = min((len(l) - len(l.lstrip(" ")) for l in lines if l.strip()), default=0)
    return "\n".join(l[margin:] for l in lines)


def code_to_file(text):
    lines = [CODE_INDENT + l if l.strip() else "" for l in text.split("\n")]
    return "\n" + "\n".join(lines) + "\n" + CODE_END


def rule_text(key):
    return f"{key[0]} -> {' '.join(key[1]) or 'EPSILON'}"


def insert_after_predecessor(items, item, order):
    """Inserts item behind its closest predecessor of 'order' which is in items."""
    position = order.index(item)
    for previous in reversed(order[:position]):
        if previous in items:
            items.insert(items.index(previous) + 1, item)
            return
    items.insert(0, item)


def grouped(keys):
    groups = {}
    for key in keys:
        groups.setdefault(key[0], []).append(key)
    return groups


def first_tokens(keys, literals):
    return list(dict.fromkeys(s for _, symbols in keys for s in symbols if s in literals))


def merge(wanted, stored):
    """'wanted' with the other keys of 'stored' inserted behind their predecessors."""
    merged = list(wanted)
    for key in stored:
        if key not in merged:
            insert_after_predecessor(merged, key, stored)
    return merged


class Project:
    def __init__(self, grammar_path, xml_path, create=False, text=None):
        """'create' accepts a missing grammar, for a new project. 'text' replaces its content."""
        self.grammar_path = Path(grammar_path)
        self.xml_path = Path(xml_path)
        self.log_path = self.xml_path.with_suffix(".log")
        self.log = []
        if not create and not self.grammar_path.exists():
            raise ProjectError(f"grammar not found: {self.grammar_path}")
        grammar_bytes = self.grammar_path.read_bytes() if self.grammar_path.exists() else b""
        xml_bytes = self.xml_path.read_bytes() if self.xml_path.exists() else b""
        names = f"{self.grammar_path}\0{self.xml_path}\0".encode("utf-8", "surrogateescape")
        self.version = hashlib.sha1(names + grammar_bytes + b"\0" + xml_bytes).hexdigest()
        try:
            self.text = grammar_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            self.text = grammar_bytes.decode("latin-1")
        if text is not None:
            self.text = text
        self.grammar = Grammar(self.text)
        self.crlf = b"\r\n" in xml_bytes
        self._read_xml(xml_bytes)
        self._match_tokens()
        self._match_rules()

    # reading

    def _read_xml(self, data):
        if data:
            try:
                self.root = ET.fromstring(data)
            except ET.ParseError as error:
                raise ProjectError(f"{self.xml_path.name}: {error}")
        else:
            self.root = ET.Element("VCC")
            ET.SubElement(self.root, "CODETYPE", value="C#")
            ET.SubElement(self.root, "PARSERTYPE", value="LALR(1)")
        for tag in ("SCANNER", "GLOBALCODE", "RULES"):
            if self.root.find(tag) is None:
                ET.SubElement(self.root, tag)

        self.stored_tokens, self.stored_rules, self.rule_colors = {}, {}, {}
        self.duplicates = []            # (kind, key, content) of entries listed more than once
        for element in self.root.find("SCANNER"):
            name = element.get("token")
            if name in self.stored_tokens:
                self.duplicates.append(("token", name, element.get("value", "")))
            else:
                self.stored_tokens[name] = dict(element.attrib)
        for rule in self.root.find("RULES"):
            name = rule.get("name")
            self.rule_colors.setdefault(name, rule.get("color", RULE_COLOR))
            for side in rule.findall("RIGHTSIDE"):
                symbols = [s for s in side if s.tag != "CODE"]
                key = name, tuple(s.get("name") for s in symbols)
                data = {"tags": [s.tag for s in symbols], "code": side.findtext("CODE") or ""}
                if key in self.stored_rules:
                    self.duplicates.append(("rule", key, code_to_editor(data["code"])))
                else:
                    self.stored_rules[key] = data

    def _match_tokens(self):
        wanted = self.grammar.tokens
        order = [n for n in self.stored_tokens if n in wanted]
        missing = [n for n in wanted if n not in self.stored_tokens]
        for name in missing:
            self._place_token(order, name)
        self.tokens = [Entry(n, self.stored_tokens.get(n)) for n in order]
        self.tokens.append(Entry(IGNORE, self.stored_tokens.get(IGNORE)))
        self.orphan_tokens = [Entry(n, d) for n, d in self.stored_tokens.items()
                              if n not in wanted and n != IGNORE]

    def _place_token(self, order, name):
        """Suggested position of a new token: literals before expressions matching them, others last."""
        text = self.grammar.literal_text.get(name)
        if text is not None:
            # a literal must precede every expression which matches it as well
            for position, other in enumerate(order):
                data = self.stored_tokens.get(other)
                if data and self._matches(data.get("value", ""), text):
                    order.insert(position, name)
                    return
        if text is None:
            order.append(name)
        else:
            insert_after_predecessor(order, name, list(self.grammar.tokens))

    @staticmethod
    def _matches(pattern, text):
        import re
        try:
            return bool(pattern) and re.fullmatch(pattern, text) is not None
        except (re.error, RecursionError, OverflowError):
            return False

    @property
    def fixed_start(self):
        """The start rule, unknown while the grammar has errors."""
        return None if self.grammar.errors else self.grammar.start

    def _match_rules(self):
        grammar_keys = [r.key for r in self.grammar.rules]
        wanted = set(grammar_keys)
        stored = [k for k in self.stored_rules if k in wanted]
        # the configuration may list a rule under one name more than once
        groups = grouped(stored)
        names = list(groups)
        for key in grammar_keys:
            if key in self.stored_rules:
                continue
            lhs = key[0]
            if lhs not in groups:
                groups[lhs] = []
                insert_after_predecessor(names, lhs, self.grammar.nonterminals)
            insert_after_predecessor(groups[lhs], key, [k for k in grammar_keys if k[0] == lhs])
        start = self.fixed_start
        if start in names:
            names.remove(start)
            names.insert(0, start)
        self.rules = [Entry(k, self.stored_rules.get(k)) for n in names for k in groups[n]]
        self.orphan_rules = [Entry(k, d) for k, d in self.stored_rules.items() if k not in wanted]
        xml_first = next(iter(self.stored_rules), (None,))[0]
        self.previous_start = xml_first if start and xml_first not in (None, start) else None

    # status and order

    def entry(self, entries, key, kind):
        for entry in entries:
            if entry.key == key:
                return entry
        raise ProjectError(f"unknown {kind}: {key}")

    def mismatches(self):
        return {
            "new_tokens": [e.key for e in self.tokens if e.data is None],
            "new_rules": [rule_text(e.key) for e in self.rules if e.data is None],
            "orphan_tokens": [e.key for e in self.orphan_tokens],
            "orphan_rules": [rule_text(e.key) for e in self.orphan_rules],
        }

    def order_changes(self, baseline):
        """Differences between an earlier grammar order (rule keys) and the current one."""
        if baseline is None:
            return []
        current = [r.key for r in self.grammar.rules]
        old = [k for k in baseline if k in set(current)]
        new = [k for k in current if k in set(old)]
        changes = []
        old_groups, new_groups = grouped(old), grouped(new)
        if list(old_groups) != list(new_groups):
            changes.append({"kind": "rules", "title": "Order of rules",
                            "old": list(old_groups), "new": list(new_groups)})
        for lhs, keys in new_groups.items():
            if old_groups.get(lhs) != keys:
                changes.append({"kind": "alternatives", "lhs": lhs,
                                "title": f"Order of the alternatives of {lhs}",
                                "old": [rule_text(k) for k in old_groups[lhs]],
                                "new": [rule_text(k) for k in keys]})
        literals = set(self.grammar.literal_text)
        before, after = first_tokens(old, literals), first_tokens(new, literals)
        before = [t for t in before if t in set(after)]
        after = [t for t in after if t in set(before)]
        if before != after:
            changes.append({"kind": "tokens", "title": "Order of literal tokens",
                            "old": before, "new": after})
        return changes

    def adopt_order(self, baseline):
        """Applies the changed parts of the grammar order."""
        changes = self.order_changes(baseline)
        current = [r.key for r in self.grammar.rules]
        entries = {e.key: e for e in self.rules}
        groups = grouped([e.key for e in self.rules])
        names = list(groups)
        for change in changes:
            if change["kind"] == "rules":
                names = [n for n in self.grammar.nonterminals if n in groups]
            elif change["kind"] == "alternatives":
                lhs = change["lhs"]
                groups[lhs] = [k for k in current if k[0] == lhs]
            else:
                # literals exchange their places, other tokens keep theirs
                literals = self.grammar.literal_text
                slots = [i for i, e in enumerate(self.tokens) if e.key in literals]
                moved = sorted((self.tokens[i] for i in slots),
                               key=lambda e: self.grammar.tokens.index(e.key))
                for slot, entry in zip(slots, moved):
                    self.tokens[slot] = entry
        self.rules = [entries[k] for n in names for k in groups[n]]

    # editing

    def symbol_tags(self, key):
        tokens = {e.key for e in self.tokens}
        return ["TOKEN" if s in tokens else "RULE" for s in key[1]]

    def set_code(self, key, text):
        entry = self.entry(self.rules, key, "rule")
        if entry.data is None:
            entry.data = {"tags": [], "code": code_to_file(text)}
        elif code_to_editor(entry.data["code"]) != text:
            entry.data["code"] = code_to_file(text)
        entry.data["tags"] = self.symbol_tags(key)

    def generate_defaults(self):
        """Adds all new rules without code, and all new tokens having a default expression."""
        if self.grammar.errors:
            raise ProjectError("defaults need a valid grammar:\n" + "\n".join(self.grammar.errors))
        for entry in list(self.tokens):
            if entry.data is None and self.default_pattern(entry.key):
                self.set_token(entry.key, self.default_pattern(entry.key))
        for entry in self.rules:
            if entry.data is None:
                self.set_code(entry.key, "")

    def set_token(self, name, pattern, before=None):
        entry = self.entry(self.tokens, name, "token")
        if not pattern:
            raise ProjectError("the regular expression must not be empty")
        new = entry.data is None
        if new:
            entry.data = {"value": pattern, "token": name, "color": TOKEN_COLOR}
        else:
            entry.data["value"] = pattern
        if before:
            self.move_token(name, before)
        elif new and name != IGNORE and name not in self.grammar.literal_text:
            self._move_ahead_of_shadow(entry)

    def _move_ahead_of_shadow(self, entry):
        """Moves a token which could never win in front of the first token taking its matches."""
        found = samples(entry.data["value"])
        earlier = [e for e in self.tokens[:self.tokens.index(entry)] if e.data]
        takers = []
        for sample in found:
            taker = next((i for i, e in enumerate(earlier)
                          if self._matches(e.data["value"], sample)), None)
            if taker is None:
                return
            takers.append(taker)
        if takers:
            self.move_token(entry.key, earlier[min(takers)].key)

    def move_token(self, name, before):
        entry = self.entry(self.tokens, name, "token")
        if name == IGNORE:
            raise ProjectError("IGNORE is always the last token")
        if name == before:
            return
        self.tokens.remove(entry)
        position = self.tokens.index(self.entry(self.tokens, before, "token"))
        self.tokens.insert(position, entry)

    def move_rules(self, lhs, before=None):
        """Moves all alternatives of a nonterminal in front of another one, or to the end."""
        groups = grouped([e.key for e in self.rules])
        names = list(groups)
        if lhs not in groups or before is not None and before not in groups:
            raise ProjectError("unknown rule")
        if self.grammar.start in (lhs, before):
            raise ProjectError("the start rule is always first")
        if lhs == before:
            return
        names.remove(lhs)
        names.insert(len(names) if before is None else names.index(before), lhs)
        self._reorder([k for n in names for k in groups[n]])

    def move_alternative(self, key, before=None):
        """Moves an alternative in front of another one of its nonterminal, or behind the last."""
        groups = grouped([e.key for e in self.rules])
        keys = groups.get(key[0], [])
        if key not in keys or before is not None and before not in keys:
            raise ProjectError("unknown rule")
        if key == before:
            return
        keys.remove(key)
        keys.insert(len(keys) if before is None else keys.index(before), key)
        self._reorder([k for group in groups.values() for k in group])

    def _reorder(self, keys):
        entries = {e.key: e for e in self.rules}
        self.rules = [entries[k] for k in keys]

    def default_pattern(self, name):
        if name == IGNORE:
            return IGNORE_PATTERN
        text = self.grammar.literal_text.get(name)
        return escape(text) if text is not None else ""

    def suggestions(self):
        """Orphaned entries which look like the former version of a new one."""
        found = []
        for orphan in self.orphan_rules:
            for entry in self.rules:
                if entry.data is not None and code_to_editor(entry.data["code"]).strip():
                    continue
                similar = difflib.SequenceMatcher(None, orphan.key[1], entry.key[1]).ratio()
                same_side = orphan.key[0] == entry.key[0]
                if entry.data is None and (same_side and similar >= 0.5 or similar == 1):
                    found.append({"kind": "rule", "orphan": orphan.key, "target": entry.key,
                                  "score": similar + same_side})
        for orphan in self.orphan_tokens:
            pattern = orphan.data.get("value", "")
            for entry in self.tokens:
                if entry.data is not None:
                    continue
                similar = difflib.SequenceMatcher(None, orphan.key, entry.key).ratio()
                text = self.grammar.literal_text.get(entry.key)
                if similar >= 0.7 or text is not None and self._matches(pattern, text):
                    found.append({"kind": "token", "orphan": orphan.key, "target": entry.key,
                                  "score": similar})
        return sorted(found, key=lambda s: -s["score"])

    def reassign(self, kind, orphan_key, target_key):
        """Moves the content of an orphaned entry to another entry."""
        orphans, entries = ((self.orphan_rules, self.rules) if kind == "rule"
                            else (self.orphan_tokens, self.tokens))
        orphan = self.entry(orphans, orphan_key, "orphaned " + kind)
        target = self.entry(entries, target_key, kind)
        if kind == "rule":
            if target.data and code_to_editor(target.data["code"]).strip():
                self._log("replaced", kind, target.key, code_to_editor(target.data["code"]))
            self.set_code(target.key, code_to_editor(orphan.data["code"]))
            target.data["code"] = orphan.data["code"]
        else:
            if target.data:
                self._log("replaced", kind, target.key, target.data.get("value", ""))
            self.set_token(target.key, orphan.data.get("value", ""))
        self._log("moved to " + self._title(kind, target.key), kind, orphan.key, self._content(kind, orphan.data))
        orphans.remove(orphan)

    def delete_orphan(self, kind, key):
        orphans = self.orphan_rules if kind == "rule" else self.orphan_tokens
        orphan = self.entry(orphans, key, "orphaned " + kind)
        self._log("deleted", kind, key, self._content(kind, orphan.data))
        orphans.remove(orphan)

    @staticmethod
    def _title(kind, key):
        return rule_text(key) if kind == "rule" else key

    @staticmethod
    def _content(kind, data):
        return code_to_editor(data["code"]) if kind == "rule" else data.get("value", "")

    def _log(self, action, kind, key, content):
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        self.log.append(f"=== {stamp} {kind} {self._title(kind, key)}: {action}\n{content}\n\n")

    @property
    def global_code(self):
        return code_to_editor(self.root.findtext("GLOBALCODE") or "")

    def set_global_code(self, text):
        if text != self.global_code:
            self.root.find("GLOBALCODE").text = code_to_file(text)

    # writing

    def _rules_in_file_order(self):
        """Rules to write: orphaned ones stay at their place, the start rule stays first."""
        written = {e.key: e for e in self.rules + self.orphan_rules if e.data is not None}
        stored = list(self.stored_rules)
        groups = grouped([e.key for e in self.rules if e.key in written])
        names = merge(groups, list(dict.fromkeys(k[0] for k in stored if k in written)))
        for name in names:
            earlier = [k for k in stored if k[0] == name and k in written]
            groups[name] = merge(groups.get(name, []), earlier)
        if self.fixed_start in names:
            names.remove(self.fixed_start)
            names.insert(0, self.fixed_start)
        return [written[k] for n in names for k in groups[n]]

    def _tokens_in_file_order(self):
        written = {e.key: e for e in self.tokens + self.orphan_tokens if e.data is not None}
        order = merge([e.key for e in self.tokens if e.key in written],
                      [n for n in self.stored_tokens if n in written])
        if IGNORE in order:
            order.remove(IGNORE)
            order.append(IGNORE)
        return [written[n] for n in order]

    def xml(self):
        scanner = self.root.find("SCANNER")
        rules = self.root.find("RULES")
        for element in (scanner, rules):
            element.clear()
        for entry in self._tokens_in_file_order():
            ET.SubElement(scanner, "READ", entry.data)
        current = None
        for entry in self._rules_in_file_order():
            lhs, symbols = entry.key
            if current is None or current.get("name") != lhs:
                current = ET.SubElement(rules, "RULE", name=lhs,
                                        color=self.rule_colors.get(lhs, RULE_COLOR))
            side = ET.SubElement(current, "RIGHTSIDE")
            for tag, symbol in zip(entry.data["tags"], symbols):
                ET.SubElement(side, tag, name=symbol)
            ET.SubElement(side, "CODE").text = entry.data["code"]

        out = io.StringIO()
        out.write('<?xml version="1.0" encoding="utf-8"?>\n')
        write_element(out, self.root, 0)
        text = out.getvalue()
        return (text.replace("\n", "\r\n") if self.crlf else text).encode("utf-8")

    def save(self):
        """Writes the configuration. Removed content is appended to the log file first."""
        data = self.xml()
        for kind, key, content in self.duplicates:
            self._log("duplicate removed", kind, key, content)
        if self.log:
            with self.log_path.open("a", encoding="utf-8") as log:
                log.write("".join(self.log))
            self.log, self.duplicates = [], []
        write_file(self.xml_path, data)


def write_file(path, data):
    """Replaces the file in one step."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        if path.exists():
            os.chmod(temporary, path.stat().st_mode)
        else:
            os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
