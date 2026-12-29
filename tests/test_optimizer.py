"""Testes do otimizador de código (Valorização B — `-O`).

Valida:
1. Dobragem de constantes (constant folding) na AST e na RI.
2. Simplificação algébrica (`+0`, `-0`, `*1`, `/1`, `**1`, dupla negação).
3. Eliminação de código morto (ramos constantes e código após GOTO/RETURN/STOP).
4. Otimizações peephole (saltos redundantes, `jz` constante, código morto na RI).
5. Equivalência semântica: os 7 exemplos do enunciado produzem exatamente a
   mesma saída com e sem `-O`, nunca aumentando o número de instruções.
6. CLI com `-O`.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from src.codegen import generate_code
from src.optimizer import OptimizationStats, optimize_ast, optimize_ir
from src.parser import parse
from src.semantic import analyze_semantics
from tests.ewvm_sim import run_ewvm

ROOT_DIR = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = Path(__file__).resolve().parent / "examples"
CLI_SCRIPT = ROOT_DIR / "src" / "fortran_compiler.py"


def _compile_pair(source: str) -> tuple[str, str, OptimizationStats]:
    """Compila `source` sem e com `-O`, devolvendo `(vm_plain, vm_opt, stats)`."""
    parsed = parse(source)
    assert parsed.ast is not None
    sem = analyze_semantics(parsed.ast)
    assert sem.ok, sem.errors
    vm_plain = generate_code(parsed.ast, sem).to_vm()

    stats = OptimizationStats()
    opt_ast = optimize_ast(parsed.ast, stats)
    opt_sem = analyze_semantics(opt_ast)
    assert opt_sem.ok, opt_sem.errors
    emitter = generate_code(opt_ast, opt_sem)
    optimize_ir(emitter, stats)
    vm_opt = emitter.to_vm()
    return vm_plain, vm_opt, stats


def _program(*lines: str) -> str:
    return "\n".join(["PROGRAM OPT", *lines, "END"]) + "\n"


def test_constant_folding_aritmetico_e_logico() -> None:
    src = _program(
        "INTEGER X",
        "LOGICAL L",
        "X = (2 + 3) * 4 - 10 / 2",
        "L = (.TRUE. .AND. .NOT. .FALSE.) .OR. (1 .GT. 2)",
        "PRINT *, X, ' ', L",
    )
    vm_plain, vm_opt, stats = _compile_pair(src)
    assert stats.ast_folded >= 5
    assert len(vm_opt.splitlines()) < len(vm_plain.splitlines())
    assert run_ewvm(vm_plain) == run_ewvm(vm_opt) == "15 T\n"


def test_simplificacao_algebrica() -> None:
    src = _program(
        "INTEGER X, Y",
        "READ *, X",
        "Y = (X + 0) * 1 - 0 + (0 + X) / 1",
        "PRINT *, Y",
    )
    vm_plain, vm_opt, stats = _compile_pair(src)
    assert stats.ast_algebraic >= 4
    assert len(vm_opt.splitlines()) < len(vm_plain.splitlines())
    assert run_ewvm(vm_plain, ["7"]) == run_ewvm(vm_opt, ["7"]) == "14\n"


def test_eliminacao_codigo_morto_if_e_goto() -> None:
    src = _program(
        "INTEGER X",
        "X = 1",
        "IF (.FALSE.) THEN",
        "  X = 999",
        "ELSE",
        "  X = 42",
        "ENDIF",
        "GOTO 10",
        "X = 123",
        "10 PRINT *, X",
    )
    vm_plain, vm_opt, stats = _compile_pair(src)
    assert stats.ast_dead_code >= 2
    assert "999" not in vm_opt
    assert "123" not in vm_opt
    assert run_ewvm(vm_plain) == run_ewvm(vm_opt) == "42\n"


def test_peephole_elimina_saltos_redundantes() -> None:
    src = _program(
        "INTEGER X",
        "X = 5",
        "IF (X .GT. 0) THEN",
        "  X = X + 1",
        "ENDIF",
        "PRINT *, X",
    )
    vm_plain, vm_opt, stats = _compile_pair(src)
    assert stats.ir_removed >= 1
    assert run_ewvm(vm_plain) == run_ewvm(vm_opt) == "6\n"


@pytest.mark.parametrize(
    "filename,inputs",
    [
        ("01_hello.f", []),
        ("02_fatorial.f", ["5"]),
        ("03_primo.f", ["7"]),
        ("03_primo.f", ["9"]),
        ("04_somaarr.f", ["10", "20", "30", "40", "50"]),
        ("05_conversor.f", ["10"]),
        ("06_ordena.f", ["5", "1", "4", "2", "3"]),
        ("07_subroutine.f", []),
    ],
)
def test_equivalencia_exemplos_com_e_sem_O(filename: str, inputs: list[str]) -> None:
    src = (EXAMPLES_DIR / filename).read_text(encoding="utf-8")
    vm_plain, vm_opt, stats = _compile_pair(src)
    assert stats.ir_instructions_after <= stats.ir_instructions_before
    assert run_ewvm(vm_plain, inputs) == run_ewvm(vm_opt, inputs)


def test_cli_flag_O(tmp_path: Path) -> None:
    out_vm = tmp_path / "conv_opt.vm"
    proc = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), str(EXAMPLES_DIR / "05_conversor.f"), "-O", "-o", str(out_vm)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "Compilação otimizada concluída" in proc.stdout
    assert out_vm.is_file()
    out = run_ewvm(out_vm.read_text(encoding="utf-8"), ["10"])
    assert "BASE 2: 1010\n" in out