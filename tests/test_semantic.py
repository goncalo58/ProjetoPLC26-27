"""Testes da análise semântica (Fase 3).

Cobre tabela de símbolos, redeclarações, não declarados sem cascatas, tipos
em atribuições/operações/expressões booleanas, ciclos DO, GOTO/labels, arrays
unidimensionais, subprogramas, intrínsecas, PARAMETER, anotações para a Fase 4,
os 7 exemplos do enunciado, ficheiros golden em `tests/semantic/` e a CLI `--check`.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from src.ast_nodes import ArrayOrCall, Assign, BinOp
from src.parser import parse
from src.semantic import SemanticResult, analyze_semantics

ROOT_DIR = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = Path(__file__).resolve().parent / "examples"
SEMANTIC_GOLDEN_DIR = Path(__file__).resolve().parent / "semantic"
CLI_SCRIPT = ROOT_DIR / "src" / "fortran_compiler.py"


def _analyze(source: str) -> SemanticResult:
    """Executa parser + semântica e devolve `SemanticResult`."""
    result = parse(source)
    assert result.ast is not None, f"Erros antes da semântica: {result.syntax_errors}"
    return analyze_semantics(result.ast)


def _program(*lines: str) -> str:
    """Envolve as linhas num `PROGRAM T ... END`."""
    return "\n".join(["PROGRAM T", *lines, "END"]) + "\n"


# ======================================================================
# 1. Casos unitários de erro (cada um verifica linha e fragmento da mensagem)
# ======================================================================

# chave -> (código, linha_esperada, fragmento_mensagem)
ERROR_CASES = {
    "nao_declarado_sem_implicit_none": (_program("M = 1"), 2, "não declarado"),
    "nao_declarado_com_implicit_none": (
        _program("IMPLICIT NONE", "M = 1"),
        3,
        "não declarado",
    ),
    "redeclarado_var": (_program("INTEGER N", "REAL N"), 3, "redeclarado"),
    "redeclarado_param_formal": (
        "SUBROUTINE S(X)\nINTEGER X\nREAL X\nEND\n",
        3,
        "redeclarado",
    ),
    "redeclarado_nome_funcao": (
        "INTEGER FUNCTION F(X)\nINTEGER X\nREAL F\nF = X\nRETURN\nEND\n",
        3,
        "redeclarado",
    ),
    "atribuicao_int_logico": (_program("INTEGER X", "X = .TRUE."), 3, "não é possível atribuir"),
    "atribuicao_logico_int": (_program("LOGICAL L", "L = 5"), 3, "não é possível atribuir"),
    "condicao_if_inteira": (_program("INTEGER N", "IF (N) THEN", "ENDIF"), 3, "deve ser LOGICAL"),
    "condicao_if_and_inteiro": (
        _program("INTEGER A", "IF (A .AND. 5) A = 1"),
        3,
        "exige LOGICAL",
    ),
    "aritmetica_string_int": (_program("INTEGER X", "X = 'texto' + 1"), 3, "inválida entre CHARACTER e INTEGER"),
    "aritmetica_int_logico": (_program("INTEGER A, X", "LOGICAL L", "X = A + L"), 4, "inválida entre INTEGER e LOGICAL"),
    "goto_sem_destino": (_program("GOTO 999"), 2, "label inexistente 999"),
    "label_duplicado": (_program("10 CONTINUE", "10 CONTINUE"), 3, "duplicado"),
    "label_duplicado_no_end": (
        "PROGRAM T\n10 CONTINUE\n10 END\n",
        1,
        "duplicado",
    ),
    "do_sem_continue": (_program("INTEGER I", "DO 10 I = 1, 3"), 3, "sem 'CONTINUE'"),
    "do_label_antes": (_program("INTEGER I", "10 CONTINUE", "DO 10 I = 1, 3"), 4, "sem 'CONTINUE'"),
    "do_termina_noutra_instrucao": (
        _program("INTEGER I", "DO 10 I = 1, 3", "10 PRINT *, I"),
        4,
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
        5,
        "mal aninhados",
    ),
    "do_var_real": (_program("REAL R", "DO 10 R = 1, 3", "10 CONTINUE"), 3, "INTEGER escalar"),
    "do_var_array": (_program("INTEGER V(5)", "DO 10 V = 1, 3", "10 CONTINUE"), 3, "INTEGER escalar"),
    "do_var_parameter": (
        _program("INTEGER N", "PARAMETER (N = 10)", "DO 10 N = 1, 3", "10 CONTINUE"),
        4,
        "PARAMETER",
    ),
    "array_sem_indice": (_program("INTEGER V(5)", "V = 1"), 3, "sem índice"),
    "escalar_com_indice": (_program("INTEGER A, I", "I = A(1)"), 3, "escalar"),
    "indice_real": (_program("INTEGER A(5), X", "X = A(1.5)"), 3, "deve ser INTEGER"),
    "dimensoes_erradas_acesso": (_program("INTEGER V(5)", "V(1, 2) = 0"), 3, "dimensão"),
    "array_2d_nao_suportado": (_program("INTEGER M(3, 3)"), 2, "unidimensionais"),
    "array_limites_invertidos": (_program("INTEGER V(5:2)"), 2, "limites inválidos"),
    "array_indice_constante_fora": (_program("INTEGER V(5)", "V(6) = 1"), 3, "fora dos limites"),
    "atribuir_a_parameter": (
        _program("INTEGER N", "PARAMETER (N = 10)", "N = 5"),
        4,
        "PARAMETER",
    ),
    "read_para_parameter": (
        _program("INTEGER N", "PARAMETER (N = 10)", "READ *, N"),
        4,
        "PARAMETER",
    ),
    "read_nao_declarado": (_program("READ *, X"), 2, "não declarado"),
    "call_inexistente": (_program("CALL FOO"), 2, "não está definida"),
    "call_a_function": (
        _program("INTEGER X", "CALL F(X)") + "INTEGER FUNCTION F(A)\nINTEGER A\nF = A\nRETURN\nEND\n",
        3,
        "é uma FUNCTION",
    ),
    "subroutine_em_expressao": (
        _program("INTEGER X", "X = S(1)") + "SUBROUTINE S(A)\nINTEGER A\nRETURN\nEND\n",
        3,
        "é uma SUBROUTINE",
    ),
    "numero_de_argumentos": (
        _program("CALL S(1, 2)") + "SUBROUTINE S(X)\nINTEGER X\nRETURN\nEND\n",
        2,
        "espera 1 argumento",
    ),
    "tipo_de_argumento": (
        _program("CALL S(.TRUE.)") + "SUBROUTINE S(X)\nINTEGER X\nRETURN\nEND\n",
        2,
        "esperava INTEGER",
    ),
    "function_sem_retorno": (
        "INTEGER FUNCTION F(X)\nINTEGER X\nRETURN\nEND\n",
        1,
        "nunca atribui um valor de retorno",
    ),
    "atribuicao_a_function_fora": (
        _program("INTEGER F", "F = 5") + "INTEGER FUNCTION F(X)\nINTEGER X\nF = X\nRETURN\nEND\n",
        3,
        "fora do seu corpo",
    ),
    "intrinseca_aridade_errada": (_program("INTEGER X", "X = MOD(1)"), 3, "número de argumentos errado"),
}


@pytest.mark.parametrize("source,expected_line,expected_msg", ERROR_CASES.values(), ids=ERROR_CASES.keys())
def test_erro_semantico(source: str, expected_line: int, expected_msg: str) -> None:
    """Cada programa inválido produz exatamente o erro esperado na linha correta."""
    sem = _analyze(source)
    assert not sem.ok
    assert len(sem.errors) == 1, sem.errors
    assert sem.errors[0].line == expected_line
    assert expected_msg in sem.errors[0].message


# ======================================================================
# 2. Casos válidos, avisos e sem cascatas
# ======================================================================


def test_nao_declarado_nao_gera_cascata() -> None:
    """Um identificador não declarado em IF (FLAG) gera exatamente 1 erro (propaga UNKNOWN)."""
    sem = _analyze(_program("IF (FLAG) THEN", "  FLAG = 1", "ENDIF"))
    assert len(sem.errors) == 1
    assert sem.errors[0].line == 2
    assert "FLAG" in sem.errors[0].message


def test_multiplos_erros_independentes_todos_reportados() -> None:
    """Vários erros independentes no mesmo ficheiro são todos reportados numa só passagem."""
    sem = _analyze(
        _program(
            "INTEGER A",
            "LOGICAL L",
            "A = .TRUE.",
            "IF (A) A = 1",
            "GOTO 999",
        )
    )
    assert [e.line for e in sem.errors] == [4, 5, 6]


def test_conversoes_implicita_e_avisos() -> None:
    """REAL->INTEGER gera aviso; INTEGER->REAL passa sem erro nem aviso."""
    sem = _analyze(_program("INTEGER I", "REAL R", "I = 3.7", "R = I"))
    assert sem.ok
    assert len(sem.warnings) == 1
    assert sem.warnings[0].line == 4
    assert "truncagem" in sem.warnings[0].message


def test_relacional_misto_e_double_precision_e_float() -> None:
    """Relacional INTEGER/REAL, DOUBLE PRECISION e intrínseca FLOAT são aceites."""
    sem = _analyze(
        _program(
            "INTEGER A",
            "REAL B",
            "DOUBLE PRECISION D",
            "A = 2",
            "B = FLOAT(A)",
            "D = B + 1.0",
            "IF (A .LT. B) D = D + 1.0",
        )
    )
    assert sem.ok
    assert sem.errors == []


def test_ciclos_do_partilhados_e_goto_para_endif_e_unidades() -> None:
    """DOs a partilhar CONTINUE, GOTO para ENDIF com label e mesmo label noutra unidade."""
    src = (
        _program(
            "INTEGER I, J",
            "DO 10 I = 1, 3",
            "DO 10 J = 1, 3",
            "10 CONTINUE",
            "GOTO 50",
            "IF (.TRUE.) THEN",
            "50 ENDIF",
            "CALL S",
        )
        + "SUBROUTINE S\n10 CONTINUE\nSTOP\nEND\n"
    )
    sem = _analyze(src)
    assert sem.ok
    assert sem.errors == []


def test_goto_para_label_de_outra_unidade_falha() -> None:
    """GOTO não pode saltar para um label definido noutra unidade de programa."""
    src = _program("GOTO 20") + "SUBROUTINE S\n20 CONTINUE\nRETURN\nEND\n"
    sem = _analyze(src)
    assert len(sem.errors) == 1
    assert sem.errors[0].line == 2
    assert "label inexistente 20" in sem.errors[0].message


def test_return_no_program_e_divisao_por_zero_geram_avisos() -> None:
    """RETURN em PROGRAM e divisão por constante zero geram avisos (não erros)."""
    sem = _analyze(_program("INTEGER X", "X = 10 / 0", "RETURN"))
    assert sem.ok
    assert len(sem.warnings) == 2
    assert sem.warnings[0].line == 3 and "zero" in sem.warnings[0].message
    assert sem.warnings[1].line == 4 and "RETURN" in sem.warnings[1].message


# ======================================================================
# 3. Anotações para a Fase 4 (EWVM)
# ======================================================================


def test_anotacoes_tipos_e_resolucao_array_or_call() -> None:
    """Verifica expr_types, implicit_conversions e resolved_calls (ARRAY/FUNCTION/INTRINSIC)."""
    src = (
        _program(
            "INTEGER A(5), I, F",
            "REAL R",
            "I = 2",
            "R = I + 1.5",
            "A(1) = F(I) + MOD(I, 2)",
        )
        + "INTEGER FUNCTION F(X)\nINTEGER X\nF = X * 2\nRETURN\nEND\n"
    )
    parsed = parse(src)
    assert parsed.ast is not None
    sem = analyze_semantics(parsed.ast)
    assert sem.ok

    main_body = parsed.ast.units[0].body
    # R = I + 1.5
    assign_r = main_body[1]
    assert isinstance(assign_r, Assign)
    assert isinstance(assign_r.value, BinOp)
    assert sem.annotations.get_expr_type(assign_r.value) == "REAL"
    assert sem.annotations.get_conversion(assign_r.value.left) == ("INTEGER", "REAL")

    # A(1) = F(I) + MOD(I, 2)
    assign_a = main_body[2]
    assert isinstance(assign_a, Assign)
    assert isinstance(assign_a.target, ArrayOrCall)
    assert isinstance(assign_a.value, BinOp)
    assert isinstance(assign_a.value.left, ArrayOrCall)
    assert isinstance(assign_a.value.right, ArrayOrCall)

    assert sem.annotations.get_resolved_call(assign_a.target)[0] == "ARRAY"
    assert sem.annotations.get_resolved_call(assign_a.value.left)[0] == "FUNCTION"
    assert sem.annotations.get_resolved_call(assign_a.value.right)[0] == "INTRINSIC"


# ======================================================================
# 4. Os 7 exemplos oficiais do enunciado
# ======================================================================


@pytest.mark.parametrize("path", sorted(EXAMPLES_DIR.glob("*.f")), ids=lambda p: p.name)
def test_exemplos_do_enunciado(path: Path) -> None:
    """Todos os exemplos do enunciado passam sem erros semânticos."""
    sem = _analyze(path.read_text(encoding="utf-8"))
    assert sem.ok, sem.errors
    assert sem.errors == []


# ======================================================================
# 5. Ficheiros golden inválidos em `tests/semantic/`
# ======================================================================

GOLDEN_INVALID = sorted(SEMANTIC_GOLDEN_DIR.glob("*.f")) if SEMANTIC_GOLDEN_DIR.is_dir() else []


@pytest.mark.parametrize("f_path", GOLDEN_INVALID, ids=lambda p: p.name)
def test_semantic_invalid_golden_files(f_path: Path) -> None:
    """Cada ficheiro inválido em `tests/semantic/` produz os fragmentos listados em `.err`."""
    sem = _analyze(f_path.read_text(encoding="utf-8"))
    assert not sem.ok
    full_err = "\n".join(str(e) for e in sem.errors)
    expected_lines = [
        line.strip()
        for line in f_path.with_suffix(".err").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    for snippet in expected_lines:
        assert snippet in full_err, f"Esperava '{snippet}' em:\n{full_err}"


# ======================================================================
# 6. CLI `--check`
# ======================================================================


def test_cli_check_valid_and_invalid(tmp_path: Path) -> None:
    """`--check` devolve 0 em ficheiro válido e != 0 com diagnóstico em stderr em inválido."""
    valid_file = EXAMPLES_DIR / "05_conversor.f"
    proc_ok = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "--check", str(valid_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0
    assert "sem erros" in proc_ok.stdout

    invalid_file = tmp_path / "bad.f"
    invalid_file.write_text(_program("INTEGER X", "X = .TRUE."), encoding="utf-8")
    proc_err = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "--check", str(invalid_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_err.returncode != 0
    assert "Erro semântico (linha 3" in proc_err.stderr

@pytest.mark.parametrize(
    "corpo, valido",
    [
        ("      GOTO 5\n      IF (.TRUE.) THEN\n5     CONTINUE\n      ENDIF\n", False),
        ("      GOTO 5\n      DO 10 I = 1, 3\n5     CONTINUE\n10    CONTINUE\n", False),
        ("      IF (.TRUE.) THEN\n      GOTO 5\n      ENDIF\n5     CONTINUE\n", True),
        ("      DO 10 I = 1, 3\n      GOTO 10\n10    CONTINUE\n", True),
    ],
)
def test_goto_e_blocos(corpo, valido):
    fonte = "      PROGRAM T\n      INTEGER I\n" + corpo + "      END\n"
    erros = analyze_semantics(parse(fonte).ast).errors
    assert (not erros) == valido


def _erros_dim(fonte):
    return analyze_semantics(parse(fonte).ast).errors


def test_array_ajustavel_e_parameter():
    assert not _erros_dim(
        "      PROGRAM T\n      INTEGER M\n      PARAMETER (M=3)\n      INTEGER V(M)\n"
        "      CALL S(V, M)\n      END\n"
        "      SUBROUTINE S(A, N)\n      INTEGER N, A(N)\n      A(1) = N\n      END\n"
    )


def test_dimensao_variavel_fora_de_argumento_e_erro():
    assert _erros_dim("      PROGRAM T\n      INTEGER N, V(N)\n      END\n")


@pytest.mark.parametrize(
    "corpo, valido",
    [
        ("      DO 10 I = 1, 3\n      I = I + 1\n10    CONTINUE\n", False),
        ("      DO 10 I = 1, 3\n      READ *, I\n10    CONTINUE\n", False),
        ("      DO I = 1, 3\n      DO I = 1, 2\n      ENDDO\n      ENDDO\n", False),
        ("      DO 10 I = 1, 3\n10    CONTINUE\n      I = 0\n", True),
    ],
)
def test_variavel_do_ciclo_do(corpo, valido):
    fonte = "      PROGRAM T\n      INTEGER I\n" + corpo + "      END\n"
    erros = analyze_semantics(parse(fonte).ast).errors
    assert (not erros) == valido
