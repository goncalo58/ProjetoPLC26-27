"""Interface de linha de comandos (CLI) do compilador Fortran 77 para EWVM.

Pipeline completo:
    lexer -> parser -> semântica -> geração de código EWVM -> escrita `.vm`

Opções suportadas:
- `--tokens`        (Fase 1: imprime tokens)
- `--ast`           (Fase 2: imprime AST)
- `--check`         (Fase 3: valida léxica, sintática e semântica)
- `-o <saida.vm>`   (Fase 4: ficheiro `.vm` de saída; por omissão `<fonte>.vm`)
- `--ir`            (Fase 4: imprime a lista de instruções simbólicas do Emitter)
- `-O`              (Reservado para a fase futura de otimizações)
"""

import argparse
import sys
from pathlib import Path

# Permitir execução direta (`python src/fortran_compiler.py ...`) ou como módulo.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from src.ast_nodes import dump
from src.codegen import CodeGenError, generate_code
from src.lexer import tokenize_with_diagnostics
from src.optimizer import OptimizationStats, optimize_ast, optimize_ir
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
        help="Ficheiro de saída de código EWVM (.vm). Por omissão: <fonte>.vm.",
    )
    parser.add_argument(
        "--ir",
        action="store_true",
        help="Imprime a representação simbólica intermédia gerada pelo Emitter.",
    )
    parser.add_argument(
        "-O",
        "--optimize",
        action="store_true",
        help="(Fase futura) Ativa otimizações de código.",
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


def run_compile(source_path, output_path=None, print_ir=False, optimize=False):
    """Executa o pipeline completo e escreve o ficheiro `.vm`."""
    code, ast, sem = run_semantic_check(source_path, emit_ok_message=False)
    if code != 0 or ast is None or sem is None:
        return 1

    stats = None
    if optimize:
        stats = OptimizationStats()
        ast = optimize_ast(ast, stats)
        sem = analyze_semantics(ast)

    try:
        emitter = generate_code(ast, sem)
    except CodeGenError as err:
        print(f"Erro de geração:\n  {err}", file=sys.stderr)
        return 1

    if optimize and stats is not None:
        optimize_ir(emitter, stats)

    if print_ir:
        print(emitter.format_ir())

    out_path = output_path if output_path is not None else source_path.with_suffix(".vm")
    try:
        out_path.write_text(emitter.to_vm(), encoding="utf-8")
    except OSError as exc:
        print(f"Erro ao escrever '{out_path}': {exc}", file=sys.stderr)
        return 1

    if optimize and stats is not None:
        print(
            f"Compilação otimizada concluída: {out_path} "
            f"(RI: {stats.ir_instructions_before} -> {stats.ir_instructions_after} instruções, "
            f"-{stats.ir_removed})"
        )
    else:
        print(f"Compilação concluída com sucesso: {out_path}")
    return 0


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

    return run_compile(
        args.source,
        output_path=args.output,
        print_ir=args.ir,
        optimize=args.optimize,
    )


if __name__ == "__main__":
    sys.exit(main())