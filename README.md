# vccgen

Replacement for **VCC**, the compiler generator of the [AtoCC](https://atocc.de/) toolchain, **for C# only**.
The other target languages of VCC are not supported.

vccgen generates a C# parser from a VCC grammar (`.xml`) and a VCC template (`.ctpl`), without
Windows or AtoCC. The parse tables are built by `pyacc` from [TP Lex/Yacc](https://github.com/martok/fpc-tply).
It does not replace the other AtoCC tools, such as kfgEdit.

## Requirements

* Python 3.8 or newer
* git
* Free Pascal (Debian/Ubuntu: `apt install fp-compiler`)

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
