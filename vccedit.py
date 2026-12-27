#!/usr/bin/env python3
"""vccedit: keeps a plain text grammar and its configuration file (.xml) together."""
import argparse
import sys
from pathlib import Path

from editor import checks, server
from editor.extract import grammar_from_configuration
from editor.project import Project, ProjectError, write_file
from vccgen import SCRIPT_DIR

COMMANDS = {
    "serve": "edit in the browser (default)",
    "check": "report mismatches and problems, fail on mismatches and errors",
    "sync": "configure new rules and literals with their defaults",
    "extract": "create the text grammar from a configuration file",
}


def report(project, config_path):
    """Prints all findings. Returns False on mismatches and errors."""
    found, _ = checks.integrity(project, config_path)
    for item in found:
        print(f"{item['severity']}: {item['message']}")
    ok = not any(p["severity"] in ("error", "mismatch") for p in found)
    if ok:
        print(f"ok: {len(project.tokens)} tokens, {len(project.rules)} rules")
    return ok


def parse_arguments(argv):
    # 'serve' is the default command
    if not argv or argv[0] not in (*COMMANDS, "-h", "--help"):
        argv = ["serve", *argv]
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in COMMANDS.items():
        command = commands.add_parser(name, help=text, description=text)
        command.add_argument("grammar", nargs="?", help="text grammar, default: grammar.txt")
        command.add_argument("xml", nargs="?", help="configuration file, default: grammar.xml")
        command.add_argument("--config", default=SCRIPT_DIR / "config.ini", help="default: %(default)s")
        if name == "serve":
            command.add_argument("--port", type=int, default=8765, help="default: %(default)s")
            command.add_argument("--no-browser", action="store_true", help="do not open a browser")
    args = parser.parse_args(argv)
    if args.grammar and not args.xml:
        parser.error("name both files or none")
    args.grammar = args.grammar or "grammar.txt"
    args.xml = args.xml or "grammar.xml"
    return args


def main():
    args = parse_arguments(sys.argv[1:])
    try:
        if args.command == "serve":
            Project(args.grammar, args.xml, create=True)
            server.serve(args.grammar, args.xml, args.config, args.port, not args.no_browser)
        elif args.command == "extract":
            if Path(args.grammar).exists():
                sys.exit(f"{args.grammar} exists already")
            write_file(Path(args.grammar), grammar_from_configuration(args.xml).encode("utf-8"))
            print(f"created {args.grammar}")
        elif args.command == "check":
            sys.exit(0 if report(Project(args.grammar, args.xml), args.config) else 1)
        else:
            project = Project(args.grammar, args.xml)
            project.generate_defaults()
            project.save()
            report(Project(args.grammar, args.xml), args.config)
    except (ProjectError, OSError, ValueError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
