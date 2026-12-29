"""Interface de linha de comandos (CLI) do compilador Fortran 77.

Suporta:
- `--tokens` (Fase 1: Análise Léxica)
- `--ast`    (Fase 2: Análise Sintática)
- `--check`  (Fase 3: Análise Léxica + Sintática + Semântica)

As opções da Fase 4 (`-o`, `--ir`, `-O`) já estão estruturadas no `argparse`.
O fluxo de compilação bloqueia o avanço para a Fase 4 se existir qualquer
erro léxico, sintático ou semântico.
"""

import argparse
import sys
from pathlib import Path

# Permitir execução direta (`python src/fortran_compiler.py ...`) ou como módulo.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from src.ast_nodes import dump
from src.lexer import tokenize_with_diagnostics
from src.parser import parse
from src.semantic import analyze_semantics


def build_arg_parser():
    """Cria o parser de argumentos da linha de comandos."""
    parser = argparse.ArgumentParser(
        prog="fortran_compiler.py",
        description="Compilador de Fortran 77 (ANSI X3.9-1978) para EWVM.",
    )
    parser.add_argument(
        "source",
        type=Path,
        help="Caminho para o ficheiro fonte Fortran (.f).",
    )
    parser.add_argument(
        "--tokens",
        action="store_true",
        help="Executa apenas a análise léxica e imprime os tokens produzidos.",
    )
    parser.add_argument(
        "--ast",
        action="store_true",
        help="Executa análise léxica e sintática e imprime a AST.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Executa análise léxica, sintática e semântica (sem gerar código).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="(Fase 4) Ficheiro de saída de código EWVM (.vm).",
    )
    parser.add_argument(
        "--ir",
        action="store_true",
        help="(Fase 4) Imprime a representação intermédia gerada.",
    )
    parser.add_argument(
        "-O",
        "--optimize",
        action="store_true",
        help="(Fase 4) Ativa otimizações de código.",
    )
    return parser


def _read_source(source_path):
    """Lê o ficheiro fonte ou devolve None imprimindo o erro em stderr."""
    if not source_path.is_file():
        print(f"Erro: ficheiro não encontrado: '{source_path}'", file=sys.stderr)
        return None
    try:
        return source_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"Erro ao ler '{source_path}': {exc}", file=sys.stderr)
        return None


def _print_parse_diagnostics(result):
    """Imprime avisos e erros léxicos/sintáticos em stderr."""
    if result.warnings:
        print("Avisos:", file=sys.stderr)
        for warn in result.warnings:
            print(f"  {warn}", file=sys.stderr)

    if result.lex_errors:
        print("Erros léxicos:", file=sys.stderr)
        for err in result.lex_errors:
            print(f"  {err}", file=sys.stderr)

    if result.syntax_errors:
        if result.lex_errors:
            print(
                "\nErros sintáticos (nota: podem ser consequência dos erros léxicos acima):",
                file=sys.stderr,
            )
        else:
            print("Erros sintáticos:", file=sys.stderr)
        for err in result.syntax_errors:
            print(f"  {err}", file=sys.stderr)


def run_lex_only(source_path):
    """Corre a análise léxica sobre `source_path` e imprime o resultado."""
    source = _read_source(source_path)
    if source is None:
        return 1

    tokens_list, errors, warnings = tokenize_with_diagnostics(source)

    print(f"{'TIPO':<18} {'VALOR':<32} {'LINHA':>5} {'COL':>5}")
    print("-" * 64)
    for tok in tokens_list:
        col = getattr(tok, "col", 0)
        print(f"{tok.type:<18} {repr(tok.value):<32} {tok.lineno:>5} {col:>5}")

    if warnings:
        print("\nAvisos:", file=sys.stderr)
        for warn in warnings:
            print(f"  {warn}", file=sys.stderr)

    if errors:
        print("\nErros:", file=sys.stderr)
        for err in errors:
            print(f"  {err}", file=sys.stderr)
        return 1

    return 0


def run_parse_only(source_path):
    """Corre análise léxica + sintática e imprime a AST em stdout."""
    source = _read_source(source_path)
    if source is None:
        return 1

    result = parse(source)
    _print_parse_diagnostics(result)

    if result.lex_errors or result.syntax_errors:
        return 1

    if result.ast is not None:
        print(dump(result.ast))
    return 0


def run_semantic_check(source_path, emit_ok_message=True):
    """Corre lexer -> parser -> semântica; devolve `(exit_code, ast, sem_result)`."""
    source = _read_source(source_path)
    if source is None:
        return 1, None, None

    parsed = parse(source)
    _print_parse_diagnostics(parsed)

    # A análise semântica só executa se não houver erros léxicos/sintáticos.
    if parsed.lex_errors or parsed.syntax_errors or parsed.ast is None:
        return 1, None, None

    sem = analyze_semantics(parsed.ast)

    if sem.warnings:
        print("Avisos semânticos:", file=sys.stderr)
        for warn in sem.warnings:
            print(f"  {warn}", file=sys.stderr)

    if sem.errors:
        print("Erros semânticos:", file=sys.stderr)
        for err in sem.errors:
            print(f"  {err}", file=sys.stderr)
        return 1, parsed.ast, sem

    if emit_ok_message:
        print(f"Análise semântica concluída sem erros: {source_path}")
    return 0, parsed.ast, sem


def main(argv=None):
    """Ponto de entrada principal da CLI."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.tokens:
        return run_lex_only(args.source)

    if args.ast:
        return run_parse_only(args.source)

    if args.check:
        code, _ast, _sem = run_semantic_check(args.source, emit_ok_message=True)
        return code

    # Fluxo normal de compilação: lexer -> parser -> semântica -> (Fase 4 futura).
    # Bloqueia o avanço para a Fase 4 se existir qualquer erro nas fases 1-3.
    code, _ast, _sem = run_semantic_check(args.source, emit_ok_message=False)
    if code != 0:
        return code

    print(
        "Fases 1 a 3 (Léxica, Sintática e Semântica) concluídas sem erros. "
        "A Fase 4 (geração de código EWVM) ainda não está implementada.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())