#!/usr/bin/env python3
"""Generates a C# parser from a VCC grammar file and a VCC template, using pyacc (TP Yacc)."""
import argparse
import configparser
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
IGNORE = "IGNORE"
MARKER = "%%"


class Grammar:
    def __init__(self, path):
        root = ET.parse(path).getroot()
        # (token name, regex); the order defines token numbers and match priority
        self.tokens = [(t.get("token"), t.get("value")) for t in root.find("SCANNER")]
        self.global_code = (root.findtext("GLOBALCODE") or "").strip()
        # (left side, right side symbols, action code); the order defines rule numbers
        self.rules = []
        for rule in root.find("RULES"):
            for side in rule.findall("RIGHTSIDE"):
                symbols = [s.get("name") for s in side if s.tag != "CODE"]
                self.rules.append((rule.get("name"), symbols, side.findtext("CODE") or ""))


def yacc_source(grammar):
    lines = [f"%token {name}" for name, _ in grammar.tokens if name != IGNORE]
    lines.append(MARKER)
    for lhs, symbols, _ in grammar.rules:
        lines.append(f"{lhs} :")
        lines.extend(f"  {symbol}" for symbol in symbols)
        lines.append("  ;")
    lines.append(MARKER)
    return "\n".join(lines) + "\n"


def run(command, cwd=None):
    try:
        return subprocess.run(command, cwd=cwd, check=True, text=True, capture_output=True).stdout
    except FileNotFoundError:
        sys.exit(f"command not found: {command[0]}")
    except subprocess.CalledProcessError as error:
        sys.exit(f"{' '.join(map(str, command))} failed:\n{error.stdout}{error.stderr}")


def build_pyacc(config_path):
    """Clones and compiles pyacc as configured. Returns the executable and its code template."""
    config = configparser.ConfigParser()
    if not config.read(config_path):
        sys.exit(f"config file not found: {config_path}")
    section = config["tply"]
    source = (Path(config_path).resolve().parent / section["directory"]).resolve()
    ref = section.get("ref", "")

    if not source.exists():
        run(["git", "clone", section["repository"], str(source)])
    if ref:
        run(["git", "-C", str(source), "checkout", "--quiet", ref])

    revision = run(["git", "-C", str(source), "rev-parse", "HEAD"]).strip()
    build = source / "build"
    stamp = build / "revision"
    executable = build / ("pyacc.exe" if sys.platform == "win32" else "pyacc")
    if not executable.exists() or not stamp.exists() or stamp.read_text() != revision:
        build.mkdir(exist_ok=True)
        run([section.get("fpc", "fpc"), f"-FE{build}", f"-FU{build}", "pyacc.pas"], cwd=source)
        stamp.write_text(revision)
    return executable, source / "yyparse.cod"


def print_file(name, content):
    print(f"----- {name} -----")
    print(content.rstrip("\n"))
    print(f"----- end of {name} -----")


def run_pyacc(grammar, config_path, verbose=False):
    """Returns the Pascal source pyacc writes for the grammar."""
    executable, code_template = build_pyacc(config_path)
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        shutil.copy(code_template, work)
        source = yacc_source(grammar)
        (work / "grammar.y").write_text(source, encoding="ascii")
        command = [str(executable), "grammar.y", "grammar.pas"]
        if verbose:
            print_file("grammar.y", source)
            print(subprocess.list2cmdline(command) if sys.platform == "win32" else shlex.join(command))
        output = run(command, cwd=work)
        print(output.strip())
        result = work / "grammar.pas"
        if not result.exists():
            sys.exit("pyacc did not produce a parser")
        pascal = result.read_text(encoding="latin-1")
        if verbose:
            print_file("grammar.pas", pascal)
        return pascal


def parse_tables(pascal):
    constants = {}
    for name in ("yynacts", "yyngotos", "yynstates", "yynrules"):
        constants[name] = int(re.search(rf"^{name}\s*=\s*(\d+);", pascal, re.M).group(1))

    def block(name):
        pattern = rf"^{name}\s*:\s*array\s*\[[^\]]*\]\s*of\s*\w+\s*=\s*\((.*?)^\);"
        body = re.search(pattern, pascal, re.M | re.S).group(1)
        return re.sub(r"\{[^}]*\}", "", body)

    def records(name, first, second):
        pattern = rf"\(\s*{first}:\s*(-?\d+);\s*{second}:\s*(-?\d+)\s*\)"
        return [(int(a), int(b)) for a, b in re.findall(pattern, block(name))]

    tables = {
        "yya": records("yya", "sym", "act"),
        "yyg": records("yyg", "sym", "act"),
        "yyr": records("yyr", "len", "sym"),
    }
    for name in ("yyd", "yyal", "yyah", "yygl", "yygh"):
        tables[name] = [int(value) for value in re.findall(r"-?\d+", block(name))]

    sizes = {"yya": "yynacts", "yyg": "yyngotos", "yyr": "yynrules", "yyd": "yynstates",
             "yyal": "yynstates", "yyah": "yynstates", "yygl": "yynstates", "yygh": "yynstates"}
    for name, size in sizes.items():
        if len(tables[name]) != constants[size]:
            sys.exit(f"table {name}: {len(tables[name])} entries, expected {constants[size]}")
    return constants, tables


def constants_block(grammar):
    names = [name for name, _ in grammar.tokens if name != IGNORE]
    lines = [f"                int t_{name} = {number};" for number, name in enumerate(names, 257)]
    lines.append("                int t_ignore = 256;")
    bar = "/" * 59
    lines += [bar, "/// Global settings: ", bar, grammar.global_code, bar, ""]
    return lines


def action_block(grammar):
    lines = []
    for number, (_, symbols, code) in enumerate(grammar.rules, 1):
        def value(match):
            if match.group(1) == "$":
                return "yyval"
            return f"yyv[yysp-{len(symbols) - int(match.group(1))}]"

        lines.append("\t" * 7 + f"case {number:4} : ")
        for line in code.split("\n")[1:-1]:
            lines.append(" " * 9 + re.sub(r"\$(\$|\d+)", value, line.lstrip(" ")))
        lines.append("       break;")
    return lines


def table_block(constants, tables):
    indent = "\t" * 5
    lines = [""]
    for name in ("yynacts", "yyngotos", "yynstates", "yynrules"):
        lines.append(f"{indent}int {name:<9} = {constants[name]};")
    lines += [
        f"{indent}yya = new YYARec[yynacts+1];  int yyac = 1;",
        f"{indent}yyg = new YYARec[yyngotos+1]; int yygc = 1;",
        f"{indent}yyr = new YYRRec[yynrules+1]; int yyrc = 1;",
    ]

    def records(name, counter, kind):
        lines.append("")
        for first, second in tables[name]:
            # negative actions carry a space before the parenthesis
            pad = " " if kind == "YYARec" and second < 0 else ""
            lines.append(f"{indent}{name}[{counter}] = new {kind}({first},{second}{pad});{counter}++; ")
        lines[-1] = lines[-1].rstrip()

    def integers(name, first_index=0):
        lines.append("")
        lines.append(f"{indent}{name} = new int[yynstates];")
        for index, number in enumerate(tables[name], first_index):
            lines.append(f"{indent}{name}[{index}] = {number};  ")
        lines[-1] = lines[-1][:-1]

    records("yya", "yyac", "YYARec")
    records("yyg", "yygc", "YYARec")
    for name in ("yyd", "yyal", "yyah", "yygl", "yygh"):
        integers(name)
    records("yyr", "yyrc", "YYRRec")
    return lines


def csharp_string(text):
    return text.replace("\\", "\\\\").replace('"', '\\"')


def scanner_block(grammar, default_scanner):
    """Token declarations of the parser class, optionally with the default Scanner and FindToken."""
    bar = "\t\t" + "/" * 64
    declarations = [
        bar, "\t\t/// Scanner", bar, "",
        "\t\tpublic class AToken", "\t\t{", "\t\t\tpublic int token;", "\t\t\tpublic string val;", "\t\t}", "",
        "\t\tArrayList TokenList = new ArrayList();", "",
    ]
    if not default_scanner:
        return declarations + ["\t}"]
    head = [
        "\t\tpublic bool Scanner (string Input)", "\t\t{",
        "\t\t        if (Input.Length == 0) return true;",
        "\t\t\tTokenList = new ArrayList();",
        "\t\t\twhile (1==1)", "\t\t\t{",
        "\t\t\t\tAToken lasttoken = FindToken(Input);",
        "\t\t\t\tif (lasttoken.token == 0) break;",
        "\t\t\t\tif (lasttoken.token != t_ignore) TokenList.Add(lasttoken);",
        "\t\t\t\tif (Input.Length > lasttoken.val.Length)",
        "\t\t\t\tInput = Input.Substring(lasttoken.val.Length); else return true;",
        "\t\t\t}",
        "                      System.Console.WriteLine(Input);",
        "\t\t\tSystem.Console.WriteLine();",
        '\t\t\tSystem.Console.WriteLine("No matching token found!");',
        "\t\t\treturn false;", "\t\t}",
        "\t\tpublic AToken FindToken (string Rest)", "\t\t{",
        "\t\t\tArrayList Results  = new ArrayList();",
        "\t\t\tArrayList ResultsV = new ArrayList();",
        "                      try{", "",
    ]
    matches = []
    for name, regex in grammar.tokens:
        name = "ignore" if name == IGNORE else name
        pattern = csharp_string(f"^({regex})")
        matches += [
            f'\t\t\tif (Regex.IsMatch(Rest,"{pattern}")){{',
            f"\t\t\t\tResults.Add (t_{name});",
            f'\t\t\t\tResultsV.Add(Regex.Match(Rest,"{pattern}").Value);}}',
            "",
        ]
    tail = [
        "\t\t\t}catch{}",
        "\t\t\tint maxlength = 0;", "\t\t\tint besttoken = 0;", "\t\t\tAToken ret = new AToken();",
        "\t\t        ret.token = besttoken;",
        "\t\t\tfor (int i = 0; i < Results.Count; i++){",
        "\t\t\t\tif (ResultsV[i].ToString().Length > maxlength)", "\t\t\t\t{",
        "\t\t\t\t\tmaxlength = ResultsV[i].ToString().Length;",
        "\t\t\t\t\tbesttoken = (int)Results[i];",
        "\t\t         \t        ret.token = besttoken;",
        "\t\t                  \tif (besttoken != 0)",
        "\t\t\t                ret.val   = ResultsV[i].ToString();",
        "\t\t\t\t}", "\t\t\t}", "\t\t\treturn ret;", "\t\t}", "", "", "\t}",
    ]
    return declarations + head + matches + tail


def fill_template(template, grammar, constants, tables, default_scanner):
    lines = template.rstrip("\n").split("\n")
    markers = [i for i, line in enumerate(lines) if line == MARKER]
    if len(markers) != 4:
        sys.exit(f"template: expected 4 '{MARKER}' lines, found {len(markers)}")
    if lines[-2].strip() != "}" or lines[-1] != "}":
        sys.exit("template: expected the closing braces of class and namespace at the end")

    constants_at, actions_at, locals_at, tables_at = markers
    # from the end, so that the earlier positions stay valid
    lines[-2:-1] = scanner_block(grammar, default_scanner)
    lines[tables_at:tables_at + 1] = table_block(constants, tables)
    lines[locals_at:locals_at + 1] = []
    lines[actions_at:actions_at + 1] = action_block(grammar)
    lines[constants_at:constants_at + 1] = constants_block(grammar)
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grammar", help="VCC grammar (parser_vcc.xml)")
    parser.add_argument("template", help="parser template (yacc.ctpl)")
    parser.add_argument("output", help="C# file to write")
    parser.add_argument("--config", default=SCRIPT_DIR / "config.ini", help="default: %(default)s")
    parser.add_argument("--no-default-scanner", action="store_true",
                        help="omit the Scanner and FindToken functions")
    parser.add_argument("--verbose", action="store_true", help="print the pyacc call and the contents of grammar.y and grammar.pas")
    args = parser.parse_args()

    grammar = Grammar(args.grammar)
    constants, tables = parse_tables(run_pyacc(grammar, args.config, args.verbose))
    template = Path(args.template).read_text(encoding="latin-1")
    with open(args.output, "w", encoding="latin-1", newline="\n") as output:
        output.write(fill_template(template, grammar, constants, tables, not args.no_default_scanner))


if __name__ == "__main__":
    main()
