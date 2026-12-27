"""Static checks of grammar, tokens and code, and the conflict report of pyacc."""
import difflib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from vccgen import MARKER, build_pyacc, yacc_source

from .project import IGNORE, code_to_editor, rule_text
from .regex import compile_tokens, samples


def problem(severity, message, rule=None, token=None, orphan=False, line=None):
    if line is None:
        found = re.match(r"line (\d+)", message)
        line = int(found.group(1)) if found else None
    return {"severity": severity, "message": message, "rule": rule, "token": token, "orphan": orphan,
            "line": line}


def check_mismatches(project):
    found = [problem("mismatch", f"new token {e.key}: not configured yet", token=e.key)
             for e in project.tokens if e.data is None]
    found += [problem("mismatch", f"new rule {rule_text(e.key)}: not configured yet", rule=e.key)
              for e in project.rules if e.data is None]
    found += [problem("mismatch", f"orphaned token {e.key}: configured, but not in the grammar", token=e.key, orphan=True)
              for e in project.orphan_tokens]
    found += [problem("mismatch", f"orphaned rule {rule_text(e.key)}: configured, but not in the grammar",
                      rule=e.key, orphan=True) for e in project.orphan_rules]
    return found


def check_file(project):
    """Consistency of the configuration file itself."""
    found = []
    wanted = {e.key for e in project.rules}
    for kind, key, _ in project.duplicates:
        name = key if kind == "token" else rule_text(key)
        found.append(problem("error", f"{kind} {name} is configured more than once, "
                                      "saving keeps the first and logs the others",
                             **{kind: key}))
    for entry in project.rules:
        if entry.data is None:
            continue
        for tag, expected, symbol in zip(entry.data["tags"], project.symbol_tags(entry.key), entry.key[1]):
            if tag != expected:
                found.append(problem("error", f"{rule_text(entry.key)}: {symbol} is configured as "
                                              f"{tag} but is a {expected}, save the rule to correct it",
                                     rule=entry.key))
    # orphaned rules are part of the parser and need their symbols
    tokens = set(project.stored_tokens)
    sides = {key[0] for key in project.stored_rules}
    for key, data in project.stored_rules.items():
        if key in wanted:
            continue
        for tag, symbol in zip(data["tags"], key[1]):
            if symbol not in (tokens if tag == "TOKEN" else sides):
                found.append(problem("error", f"{rule_text(key)}: {symbol} is not configured",
                                     rule=key, orphan=True))
    return found


def check_grammar(project):
    grammar = project.grammar
    found = [problem("error", message) for message in grammar.errors]
    found += [problem("warning", message) for message in grammar.ignored]
    if not grammar.rules:
        return found
    by_lhs = {}
    for rule in grammar.rules:
        by_lhs.setdefault(rule.lhs, []).append(rule)

    reachable, pending = {grammar.start}, [grammar.start]
    while pending:
        for rule in by_lhs.get(pending.pop(), []):
            for symbol in rule.symbols:
                if symbol in by_lhs and symbol not in reachable:
                    reachable.add(symbol)
                    pending.append(symbol)

    productive, changed = set(), True
    while changed:
        changed = False
        for rule in grammar.rules:
            if rule.lhs not in productive and all(
                    s in productive or s not in by_lhs for s in rule.symbols):
                productive.add(rule.lhs)
                changed = True

    for name in grammar.nonterminals:
        key, line = by_lhs[name][0].key, by_lhs[name][0].line
        if name not in reachable:
            found.append(problem("warning", f"{name} cannot be reached from {grammar.start}",
                                 rule=key, line=line))
        if name not in productive:
            found.append(problem("error", f"{name} never ends: every alternative needs itself",
                                 rule=key, line=line))

    for entry in project.tokens:
        if entry.data is None and entry.key != IGNORE:
            close = difflib.get_close_matches(entry.key, grammar.nonterminals, 1, 0.8)
            if close:
                line = next((r.line for r in grammar.rules if entry.key in r.symbols), None)
                found.append(problem("warning", f"new token {entry.key}: did you mean the rule {close[0]}?",
                                     token=entry.key, line=line))
    if project.previous_start:
        found.append(problem("warning", f"start rule is now {grammar.start} (was {project.previous_start}), "
                                        "it is written first"))
    return found


def check_tokens(project):
    found = []
    tokens = [(e.key, e.data["value"]) for e in project.tokens if e.data]
    compiled, errors = compile_tokens(tokens)
    for name, error in errors.items():
        found.append(problem("error", f"{name}: invalid regular expression: {error}", token=name))
    expressions = dict(compiled)
    order = [name for name, _ in compiled]
    for position, name in enumerate(order):
        if expressions[name].match(""):
            found.append(problem("warning", f"{name} matches empty text", token=name))
        if name == IGNORE:
            continue
        text = project.grammar.literal_text.get(name)
        texts = [text] if text is not None and expressions[name].fullmatch(text) else samples(expressions[name].pattern)
        lost = []
        for sample in texts:
            for other in order[:position]:
                if expressions[other].fullmatch(sample):
                    lost.append((sample, other))
                    break
        if lost:
            sample, other = lost[0]
            never = len(lost) == len(texts)
            detail = "never wins" if never else "loses some matches"
            found.append(problem("warning" if never else "info",
                                 f"{name} {detail}: '{sample}' is taken by {other}, which comes first",
                                 token=name))
    return found


def check_code(project):
    found = []
    for entry in project.rules:
        if entry.data is None:
            continue
        for number in sorted({int(n) for n in re.findall(r"\$(\d+)", code_to_editor(entry.data["code"]))}):
            if not 1 <= number <= len(entry.key[1]):
                found.append(problem("error", f"{rule_text(entry.key)}: ${number} does not exist",
                                     rule=entry.key))
    return found


def check(project):
    """All checks which need no external program."""
    return (check_mismatches(project) + check_file(project) + check_grammar(project)
            + check_tokens(project) + check_code(project))


def integrity(project, config_path):
    """All checks including the parser conflicts. Returns the findings and pyacc's report."""
    found = check(project)
    report = conflicts(project, config_path)
    if not report["checked"]:
        reason = " ".join(report["output"].split())
        found.append(problem("info", f"parser conflicts not checked: {reason}"))
    elif report["failed"]:
        found.append(problem("error", "pyacc failed: " + " ".join(report["output"].split())))
    else:
        for line in report["output"].splitlines():
            if re.match(r"\d+ (\S+ conflicts|rules never reduced)", line):
                found.append(problem("warning", "pyacc: " + line))
    return found, report


class _Yacc:
    """The parts of the grammar pyacc needs, in the order the parser is built."""

    def __init__(self, project):
        self.tokens = [(e.key, None) for e in project.tokens]
        self.rules = [(e.key[0], list(e.key[1]), "") for e in project.rules]


def conflicts(project, config_path):
    """Runs pyacc on the grammar. Returns its messages and the states having conflicts."""
    skipped = {"checked": False, "failed": False, "states": []}
    if project.grammar.errors:
        return {**skipped, "output": "the grammar has errors"}
    try:
        executable, code_template = build_pyacc(config_path)
    except (SystemExit, OSError, KeyError) as error:
        return {**skipped, "output": f"pyacc is not available: {error}"}
    source = yacc_source(_Yacc(project))
    assert source.count(MARKER) >= 2
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        shutil.copy(code_template, work)
        (work / "grammar.y").write_text(source, encoding="ascii", errors="replace")
        try:
            run = subprocess.run([str(executable), "-v", "grammar.y", "grammar.pas"], cwd=work,
                                 text=True, capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as error:
            return {**skipped, "output": str(error)}
        report = work / "grammar.lst"
        listing = report.read_text(encoding="latin-1") if report.exists() else ""
    states = [block.strip() for block in re.split(r"(?m)^(?=state \d+:)", listing)
              if "conflict" in block and block.startswith("state ")]
    return {"checked": True, "failed": run.returncode != 0, "output": (run.stdout + run.stderr).strip(),
            "states": [_name_rules(state, project.rules) for state in states]}


def _name_rules(state, rules):
    """Appends the rules which the conflicts of a state refer to by number."""
    numbers = set()
    for line in state.partition("*** conflicts:")[2].splitlines():
        if re.match(r"\s*(shift|reduce) \d+, reduce \d+ on ", line):
            numbers.update(int(n) for n in re.findall(r"reduce (\d+)", line))
    named = [f"rule {n}: {rule_text(rules[n - 1].key)}" for n in sorted(numbers) if 0 < n <= len(rules)]
    return "\n".join([state, "", *named]) if named else state
