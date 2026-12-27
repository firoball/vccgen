# vccgen

Generates a C# parser from a VCC grammar (`.xml`) and a VCC template (`.ctpl`) without AtoCC.
The parse tables are built by `pyacc` from [TP Lex/Yacc](https://github.com/martok/fpc-tply).

## Requirements

* Python 3.8 or newer
* git
* Free Pascal (Debian/Ubuntu: `apt install fp-compiler`)

## Usage

    python3 vccgen.py <grammar.xml> <template.ctpl> <output.cs> [--config <config.ini>]

On the first run, `pyacc` is cloned and compiled as set up in `config.ini`.
Conflicts reported by `pyacc` are printed to the console.

The output corresponds to the file VCC generates, including the `#warning` line of the template.

## Grammar file

* `SCANNER`: tokens and their regular expressions. The order defines the token numbers and
  which token wins if several match the same length. `IGNORE` marks skipped input.
* `RULES`: rules and alternatives with their code. `$$` and `$1`, `$2`, ... refer to the values
  of the rule. The order of the alternatives defines the rule numbers.
