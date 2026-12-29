"""Testes da geração de código EWVM (Fase 4).

Inclui testes unitários por construção, execução dos 7 exemplos oficiais do
enunciado no simulador `tests/ewvm_sim.py`, erros de geração, testes da CLI
(`-o`, `--ir`, bloqueio em erro) e testes parametrizados de `tests/codegen/`.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from src.codegen import CodeGenError, generate_code
from src.parser import parse
from src.semantic import analyze_semantics
from tests.ewvm_sim import run_ewvm

ROOT_DIR = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = Path(__file__).resolve().parent / "examples"
CODEGEN_DIR = Path(__file__).resolve().parent / "codegen"
CLI_SCRIPT = ROOT_DIR / "src" / "fortran_compiler.py"


def _compile_and_run(source: str, inputs: list[str] | None = None) -> str:
    parsed = parse(source)
    assert parsed.ast is not None, f"Erros de parse: {parsed.syntax_errors}"
    sem = analyze_semantics(parsed.ast)
    assert sem.ok, f"Erros semânticos: {sem.errors}"
    vm_code = generate_code(parsed.ast, sem).to_vm()
    return run_ewvm(vm_code, inputs=inputs)


def _program(*lines: str) -> str:
    return "\n".join(["PROGRAM T", *lines, "END"]) + "\n"


# ======================================================================
# 1. Testes unitários por construção
# ======================================================================


def test_aritmetica_precedencia_mista_e_divisao_negativa() -> None:
    src = _program(
        "INTEGER A, B",
        "REAL R",
        "A = 2 + 3 * 4",
        "B = -7 / 2",
        "R = A + 1.5",
        "PRINT *, A, ' ', B, ' ', R",
    )
    assert _compile_and_run(src) == "14 -3 15.5\n"


def test_potencia_int_e_real_e_intrinsecas() -> None:
    src = _program(
        "INTEGER P, M, A, MX, MN",
        "REAL FP, SQ",
        "P = 2 ** 8",
        "FP = 2.0 ** 3",
        "M = MOD(-7, 2)",
        "A = ABS(-42)",
        "MX = MAX(3, 9, 5)",
        "MN = MIN(3, 9, 5)",
        "SQ = SQRT(16.0)",
        "PRINT *, P, ' ', FP, ' ', M, ' ', A, ' ', MX, ' ', MN, ' ', INT(SQ)",
    )
    assert _compile_and_run(src) == "256 8.0 -1 42 9 3 4\n"


def test_logica_e_comparacoes_int_e_real() -> None:
    src = _program(
        "LOGICAL L1, L2",
        "L1 = (.TRUE. .AND. .NOT. .FALSE.) .OR. .FALSE.",
        "L2 = (1.5 .EQ. 1.5) .AND. (2 .LT. 2.5)",
        "PRINT *, L1, ' ', L2",
    )
    assert _compile_and_run(src) == "T T\n"


def test_if_elseif_else_e_if_logico() -> None:
    src = _program(
        "INTEGER X, R",
        "READ *, X",
        "IF (X .GT. 10) THEN",
        "  R = 3",
        "ELSEIF (X .GT. 0) THEN",
        "  R = 2",
        "ELSE",
        "  R = 1",
        "ENDIF",
        "IF (R .EQ. 2) R = 20",
        "PRINT *, R",
    )
    assert _compile_and_run(src, ["15"]) == "3\n"
    assert _compile_and_run(src, ["5"]) == "20\n"
    assert _compile_and_run(src, ["-2"]) == "1\n"


def test_do_step_negativo_zero_iteracoes_e_label_partilhado() -> None:
    src = _program(
        "INTEGER I, J, S",
        "S = 0",
        "DO 10 I = 5, 1, -2",
        "  S = S + I",
        "10 CONTINUE",
        "DO 20 I = 10, 1, 1",
        "  S = S + 100",
        "20 CONTINUE",
        "DO 30 I = 1, 2",
        "  DO 30 J = 1, 3",
        "    S = S + 1",
        "30 CONTINUE",
        "PRINT *, S",
    )
    # 5+3+1 = 9; zero iterações = 0; 2*3 = 6 -> total 15
    assert _compile_and_run(src) == "15\n"


def test_arrays_lower_1_e_lower_0() -> None:
    src = _program(
        "INTEGER A(3), B(0:2)",
        "A(1) = 10",
        "A(3) = 30",
        "B(0) = 5",
        "B(2) = 15",
        "PRINT *, A(1) + A(3) + B(0) + B(2)",
    )
    assert _compile_and_run(src) == "60\n"


def test_subprogramas_array_como_argumento() -> None:
    src = (
        _program(
            "INTEGER V(3), I, SOMA3",
            "V(1) = 4",
            "V(2) = 5",
            "V(3) = 6",
            "I = SOMA3(V)",
            "PRINT *, I",
        )
        + "INTEGER FUNCTION SOMA3(A)\n"
        + "INTEGER A(3)\n"
        + "SOMA3 = A(1) + A(2) + A(3)\n"
        + "RETURN\n"
        + "END\n"
    )
    assert _compile_and_run(src) == "15\n"


# ======================================================================
# 2. Execução dos 7 exemplos oficiais do enunciado
# ======================================================================


def test_exemplo_01_hello() -> None:
    src = (EXAMPLES_DIR / "01_hello.f").read_text(encoding="utf-8")
    assert _compile_and_run(src) == "Ola, Mundo!\n"


def test_exemplo_02_fatorial() -> None:
    src = (EXAMPLES_DIR / "02_fatorial.f").read_text(encoding="utf-8")
    out = _compile_and_run(src, ["5"])
    assert "Fatorial de 5: 120\n" in out


def test_exemplo_03_primo() -> None:
    src = (EXAMPLES_DIR / "03_primo.f").read_text(encoding="utf-8")
    assert "7 e um numero primo\n" in _compile_and_run(src, ["7"])
    assert "9 nao e um numero primo\n" in _compile_and_run(src, ["9"])


def test_exemplo_04_somaarr() -> None:
    src = (EXAMPLES_DIR / "04_somaarr.f").read_text(encoding="utf-8")
    out = _compile_and_run(src, ["10", "20", "30", "40", "50"])
    assert "A soma dos numeros e: 150\n" in out


def test_exemplo_05_conversor() -> None:
    src = (EXAMPLES_DIR / "05_conversor.f").read_text(encoding="utf-8")
    out = _compile_and_run(src, ["10"])
    assert "BASE 2: 1010\n" in out
    assert "BASE 8: 12\n" in out
    assert "BASE 9: 11\n" in out


def test_exemplo_06_ordena() -> None:
    src = (EXAMPLES_DIR / "06_ordena.f").read_text(encoding="utf-8")
    out = _compile_and_run(src, ["5", "1", "4", "2", "3"])
    assert out.endswith("Array ordenado:\n1\n2\n3\n4\n5\n")


def test_exemplo_07_subroutine() -> None:
    src = (EXAMPLES_DIR / "07_subroutine.f").read_text(encoding="utf-8")
    out = _compile_and_run(src)
    assert "Antes da troca: A = 10 B = 25\n" in out
    assert "Depois da troca: A = 25 B = 10\n" in out


# ======================================================================
# 3. Erros de geração e CLI
# ======================================================================


def test_erros_de_geracao_nao_suportados() -> None:
    # Potência REAL ** REAL
    ast = parse(_program("REAL X", "X = 2.0 ** 3.5")).ast
    assert ast is not None
    sem = analyze_semantics(ast)
    with pytest.raises(CodeGenError) as exc1:
        generate_code(ast, sem)
    assert exc1.value.line == 3
    assert "não é suportada" in exc1.value.message

    # Comparação de CHARACTER
    ast2 = parse(_program("IF ('A' .EQ. 'B') PRINT *, 1")).ast
    assert ast2 is not None
    sem2 = analyze_semantics(ast2)
    with pytest.raises(CodeGenError) as exc2:
        generate_code(ast2, sem2)
    assert exc2.value.line == 2
    assert "CHARACTER" in exc2.value.message


def test_cli_compilacao_e_bloqueio_em_erro(tmp_path: Path) -> None:
    out_vm = tmp_path / "hello.vm"
    proc = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), str(EXAMPLES_DIR / "01_hello.f"), "-o", str(out_vm)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert out_vm.is_file()
    assert run_ewvm(out_vm.read_text(encoding="utf-8")) == "Ola, Mundo!\n"

    # Ficheiro com erro semântico NÃO pode gerar .vm
    bad_f = tmp_path / "bad.f"
    bad_vm = tmp_path / "bad.vm"
    bad_f.write_text(_program("X = 1"), encoding="utf-8")
    proc_err = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), str(bad_f), "-o", str(bad_vm)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_err.returncode != 0
    assert not bad_vm.exists()


# ======================================================================
# 4. Casos golden em `tests/codegen/`
# ======================================================================

CODEGEN_CASES = sorted(CODEGEN_DIR.glob("*.f")) if CODEGEN_DIR.is_dir() else []


@pytest.mark.parametrize("f_path", CODEGEN_CASES, ids=lambda p: p.name)
def test_codegen_golden_cases(f_path: Path) -> None:
    """Executa cada `.f` em `tests/codegen/` com `.in` e valida `.out` (e `.vm` se existir)."""
    in_path = f_path.with_suffix(".in")
    out_path = f_path.with_suffix(".out")
    vm_path = f_path.with_suffix(".vm")

    inputs = in_path.read_text(encoding="utf-8").splitlines() if in_path.is_file() else []
    expected_out = out_path.read_text(encoding="utf-8")

    parsed = parse(f_path.read_text(encoding="utf-8"))
    assert parsed.ast is not None
    sem = analyze_semantics(parsed.ast)
    assert sem.ok, sem.errors
    vm_code = generate_code(parsed.ast, sem).to_vm()

    if vm_path.is_file():
        assert vm_code == vm_path.read_text(encoding="utf-8")

    assert run_ewvm(vm_code, inputs=inputs) == expected_out