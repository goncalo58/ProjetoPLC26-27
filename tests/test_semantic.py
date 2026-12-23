"""Testes da análise semântica (Fase 3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.parser import parse
from src.semantic import analyze_semantics

EXAMPLES_DIR = Path(__file__).resolve().parent / "examples"


def _errors(source: str) -> list[str]:
    """Analisa `source` e devolve as mensagens dos erros semânticos."""
    result = parse(source)
    assert result.ast is not None, f"Erros antes da semântica: {result.syntax_errors}"
    return [e.message for e in analyze_semantics(result.ast).errors]


def _program(*lines: str) -> str:
    """Envolve as linhas num PROGRAM ... END."""
    return "\n".join(["PROGRAM T", *lines, "END"]) + "\n"


# Cada caso: programa com um único erro e um excerto da mensagem esperada.
ERROR_CASES = {
    "nao_declarado": (_program("M = 1"), "não declarado"),
    "redeclarado": (_program("INTEGER N", "INTEGER N"), "redeclarado"),
    "tipos_na_atribuicao": (_program("LOGICAL L", "L = 1"), "não é possível atribuir"),
    "condicao_nao_logica": (_program("INTEGER I", "IF (I) I = 1"), "deve ser LOGICAL"),
    "goto_sem_destino": (_program("GOTO 99"), "label inexistente"),
    "label_duplicado": (_program("10 CONTINUE", "10 CONTINUE"), "duplicado"),
    "do_sem_continue": (
        _program("INTEGER I", "DO 10 I = 1, 3"),
        "sem 'CONTINUE'",
    ),
    "do_termina_noutra_instrucao": (
        _program("INTEGER I", "DO 10 I = 1, 3", "10 PRINT *, I"),
        "terminar num CONTINUE",
    ),
    "do_mal_aninhado": (
        _program(
            "INTEGER I, J",
            "DO 10 I = 1, 3",
            "DO 20 J = 1, 3",
            "10 CONTINUE",
            "20 CONTINUE",
        ),
        "mal aninhados",
    ),
    "array_sem_indice": (_program("INTEGER V(5)", "V = 1"), "sem índice"),
    "dimensoes_erradas": (_program("INTEGER V(5)", "V(1, 2) = 0"), "dimensão"),
    "atribuir_a_parameter": (
        _program("INTEGER N", "PARAMETER (N = 10)", "N = 1"),
        "PARAMETER",
    ),
    "call_inexistente": (_program("CALL NADA"), "não está definida"),
    "numero_de_argumentos": (
        _program("CALL S(1, 2)") + "SUBROUTINE S(X)\nINTEGER X\nEND\n",
        "espera 1 argumento",
    ),
    "tipo_de_argumento": (
        _program("CALL S(.TRUE.)") + "SUBROUTINE S(X)\nINTEGER X\nEND\n",
        "esperava INTEGER",
    ),
}


@pytest.mark.parametrize("source,expected", ERROR_CASES.values(), ids=ERROR_CASES.keys())
def test_erro_semantico(source: str, expected: str) -> None:
    """Cada programa errado produz exatamente o erro esperado."""
    errors = _errors(source)
    assert len(errors) == 1, errors
    assert expected in errors[0]


def test_ciclos_do_com_o_mesmo_continue() -> None:
    """Dois ciclos DO podem terminar no mesmo CONTINUE."""
    source = _program("INTEGER I, J", "DO 10 I = 1, 3", "DO 10 J = 1, 3", "10 CONTINUE")
    assert _errors(source) == []


@pytest.mark.parametrize("path", sorted(EXAMPLES_DIR.glob("*.f")), ids=lambda p: p.name)
def test_exemplos_do_enunciado(path: Path) -> None:
    """Os exemplos do enunciado não têm erros semânticos."""
    assert _errors(path.read_text(encoding="utf-8")) == []