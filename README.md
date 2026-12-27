# vccgen

Replacement for **VCC**, the compiler generator of the [AtoCC](https://atocc.de/) toolchain, **for C# only**.
The other target languages of VCC are not supported.

vccgen generates a C# parser from a VCC grammar (`.xml`) and a VCC template (`.ctpl`), without
Windows or AtoCC. The parse tables are built by `pyacc` from [TP Lex/Yacc](https://github.com/martok/fpc-tply).
The editor [vccedit](#vccedit) covers the editing which was done with kfgEdit and VCC.

## Requirements

* Python 3.8 or newer
* git and Free Pascal (Debian/Ubuntu: `apt install fp-compiler`) for `pyacc`.
  `vccedit` needs them only to report parser conflicts.

## Usage

    python3 vccgen.py <grammar.xml> <template.ctpl> <output.cs> [--config <config.ini>] [--no-default-scanner] [--verbose]

On the first run, `pyacc` is cloned and compiled as set up in `config.ini`.
Conflicts reported by `pyacc` are printed to the console.

`--verbose` prints the `pyacc` call and the contents of its input `grammar.y` and its result `grammar.pas`.

The output corresponds to the file VCC generates.

`--no-default-scanner` omits the `Scanner` and `FindToken` functions, for projects with their own
scanner. The `AToken` class and `TokenList` are generated in both cases.

## Windows

* Install [Python](https://www.python.org/), [Git](https://git-scm.com/) and [Free Pascal](https://www.freepascal.org/).
* Run the script with `py` (or `python`) instead of `python3`:

      py vccgen.py <grammar.xml> <template.ctpl> <output.cs>

* `git` has to be on the `PATH`.
* If `fpc` is not on the `PATH`, set its full path in `config.ini`, without quotes:

      fpc = C:\FPC\<version>\bin\<platform>\fpc.exe

* The generated parser has LF line endings. When comparing it with a file using CRLF, ignore the difference,
  for example with `git diff --ignore-space-at-eol`.

## Grammar file

* `SCANNER`: tokens and their regular expressions. The order defines the token numbers and
  which token wins if several match the same length. `IGNORE` marks skipped input.
* `RULES`: rules and alternatives with their code. `$$` and `$1`, `$2`, ... refer to the values
  of the rule. The order of the alternatives defines the rule numbers.

## vccedit

vccedit edits the input of vccgen. It works on two files:

* a plain text grammar, which defines rules and tokens,
* the configuration file (`.xml`), which holds the regular expressions and the code. It is the
  input of `vccgen.py` and is created if it does not exist.

Commands:

    python3 vccedit.py [serve] [<grammar.txt> <grammar.xml>] [--port <port>] [--no-browser]
    python3 vccedit.py check   [<grammar.txt> <grammar.xml>]
    python3 vccedit.py sync    [<grammar.txt> <grammar.xml>]
    python3 vccedit.py extract [<grammar.txt> <grammar.xml>]

* `serve` is the default. It opens the editor in the browser; the server is reachable from the
  local computer only.
* `check` changes nothing. It lists mismatches and problems, including parser conflicts if
  `pyacc` is available, and fails on mismatches and errors, so it can precede a build.
* `sync` configures all new rules without code and all new literals with their default expression.
* `extract` creates the text grammar from an existing configuration, see below.

Without file names, `grammar.txt` and `grammar.xml` of the current folder are used. All commands
take `--config <config.ini>`. On Windows use `py` instead of `python3`.

### New project

Run `python3 vccedit.py` in an empty folder, enter the rules on the *Grammar text* tab and save.
*Generate defaults* writes the configuration with all rules and literals. Then enter the expressions of
the remaining tokens and the code of the rules. `IGNORE` defaults to `\s+`.

### Files

*New*, *Open* and *Save as* choose the grammar and the configuration file, which may be in
different folders. *Save as* copies both, including unsaved grammar text, and continues with the
copies.

The *Grammar text* tab numbers the lines and checks the grammar while typing. Grammar errors do
not block editing the configuration; only generating defaults needs a valid grammar.

### Grammar from a configuration

For a configuration without a text grammar, `extract` creates one. In the editor, open the
configuration with the name of a grammar file which does not exist yet, then choose
*Create grammar*. Existing files are not overwritten.

The result has one line per rule, the start rule first. Comments and line layout are not part of
the configuration, and alternatives follow the order of the configuration. Tokens which no rule
uses cannot be expressed and show up as orphaned.

### Text grammar

    % comment
    Start -> List
    List -> List , Item | Item
    Item -> WHILE name | '=>' | EPSILON

* One rule per line, alternatives separated by `|`. A line starting with `|` continues the rule.
* The left side of the first rule is the start symbol.
* Symbols which never appear on a left side are tokens. Quotes are optional, `'|'` needs them.
* A line starting with `%` is a comment, as is `%` followed by a letter after a rule.
* Punctuation and upper case words are literals: their expression is suggested from their text.
  Other tokens need an expression.
* A `|` directly next to a word separates alternatives, too.
* Characters other than letters and digits are written as `CharNN` in the configuration.

### Mismatches

| Status   | Meaning                                  |
|----------|------------------------------------------|
| New      | in the grammar, not configured yet       |
| Orphaned | configured, but not in the grammar       |

* A new entry is written to the configuration once it is accepted, saved or generated. Until then
  `vccgen.py` does not know about it.
* Orphaned entries stay configured, and therefore in the parser, until they are moved or
  deleted.
* A changed rule shows up as one new and one orphaned entry. The editor suggests to move the
  content. Check `$1`, `$2`, ... afterwards.
* Deleted, moved and replaced content is appended to a log file next to the configuration
  (`grammar.log` for `grammar.xml`).

### Order

The order of the configuration has priority. New entries are inserted next to their neighbors, new
tokens which are not literals behind the others. The start rule is always first and `IGNORE`
always the last token. If rules or alternatives are reordered on the *Grammar text* tab, the
editor asks whether to keep the configured order or to adopt the change. Changes made with other
editors keep the configured order.

Tokens, rules and alternatives are moved by dragging them in their list. The token order sets
the match priority. The rule order matters only for reduce/reduce conflicts, where the earlier
rule wins. New entries can be moved once they are configured.

### Integrity check

*Check integrity* rereads both files, takes the grammar text as it is in the editor, and lists:

* mismatches: new and orphaned rules and tokens
* configuration: entries listed twice, symbols of the wrong kind, undefined symbols
* grammar: unreachable and never ending rules, duplicate alternatives, ignored lines
* tokens: invalid expressions, tokens hidden by earlier ones
* code: references such as `$3` beyond the number of symbols
* parser: conflicts reported by `pyacc`

The token checks and the regex tester use Python's regex engine. .NET differs in some
constructs. Hidden tokens are found by trying sample texts, so the check is not exhaustive.
