"""Suite de testes automáticos para a Fase 2 (Análise Sintática e AST).

Cobre: ausência de conflitos na gramática, testes unitários por construção,
precedência e associatividade de operadores, separação de fases (casos
sintaticamente válidos mas semanticamente errados), erros sintáticos e
recuperação, integração com os 7 exemplos do enunciado, ficheiros golden em
`tests/parser/` e interface CLI (`--ast`).
"""

import logging
from collections import Counter
from pathlib import Path

import pytest

from src.ast_nodes import (
    ArrayOrCall,
    Assign,
    BinOp,
    Call,
    Continue,
    DimensionDecl,
    DoBlock,
    DoLoop,
    Goto,
    IfBlock,
    ImplicitNone,
    IntLit,
    LogicalIf,
    NodeVisitor,
    ParameterDecl,
    Print,
    Program,
    ProgramUnit,
    Read,
    Return,
    Stop,
    UnaryOp,
    Var,
    VarDecl,
    Write,
    dump,
)
from src.fortran_compiler import main as cli_main
from src.parser import build_parser, parse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = PROJECT_ROOT / "tests" / "examples"
PARSER_TESTS_DIR = PROJECT_ROOT / "tests" / "parser"


def _parse_expr(expr_src):
    """Auxiliar: faz parse de um programa mínimo e devolve o nó de expressão."""
    src = f"PROGRAM E\n  X = {expr_src}\nEND\n"
    res = parse(src)
    assert res.lex_errors == []
    assert res.syntax_errors == []
    assert res.ast is not None
    stmt = res.ast.units[0].body[0]
    assert isinstance(stmt, Assign)
    return stmt.value


def _count_nodes(node):
    """Conta ocorrências de cada classe de nó AST usando NodeVisitor."""
    counts = Counter()

    class CounterVisitor(NodeVisitor):
        def generic_visit(self, n):
            counts[type(n).__name__] += 1
            return super().generic_visit(n)

    CounterVisitor().visit(node)
    return counts


# ======================================================================
# 1. Verificação de 0 conflitos na gramática (R3.8)
# ======================================================================


def test_grammar_has_zero_conflicts(caplog):
    """A gramática ply.yacc não pode produzir nenhum conflito shift/reduce ou reduce/reduce."""
    logger = logging.getLogger("test_ply_conflicts")
    with caplog.at_level(logging.WARNING, logger="test_ply_conflicts"):
        build_parser(errorlog=logger)

    conflict_msgs = [
        rec.getMessage()
        for rec in caplog.records
        if "conflict" in rec.getMessage().lower()
    ]
    assert conflict_msgs == [], f"Conflitos detetados na gramática: {conflict_msgs}"


# ======================================================================
# 2. Testes unitários por construção sintática
# ======================================================================


def test_declarations_variants():
    src = """\
      PROGRAM D
      IMPLICIT NONE
      INTEGER A(5), B(0:9)
      REAL X
      LOGICAL FLAG
      CHARACTER*10 NOME
      DIMENSION V(20)
      PARAMETER (PI = 3.14, LIM = 10)
      END
"""
    res = parse(src)
    assert res.lex_errors == []
    assert res.syntax_errors == []
    decls = res.ast.units[0].decls
    assert isinstance(decls[0], ImplicitNone)
    assert isinstance(decls[1], VarDecl)
    assert decls[1].declarators[0].dims[0].lower is None
    assert decls[1].declarators[0].dims[0].upper == 5
    assert decls[1].declarators[1].dims[0].lower == 0
    assert decls[1].declarators[1].dims[0].upper == 9
    assert decls[4].type_spec.name == "CHARACTER"
    assert decls[4].type_spec.length == 10
    assert isinstance(decls[5], DimensionDecl)
    assert isinstance(decls[6], ParameterDecl)
    assert len(decls[6].items) == 2


def test_assignments_scalar_and_array():
    src = """\
      PROGRAM A
      X = 1
      V(I) = X + 2
      M(I, J) = 0
      END
"""
    res = parse(src)
    assert res.syntax_errors == []
    body = res.ast.units[0].body
    assert isinstance(body[0].target, Var)
    assert isinstance(body[1].target, ArrayOrCall)
    assert len(body[2].target.args) == 2


def test_if_forms_and_dangling_else_nesting():
    src = """\
      PROGRAM IFS
      IF (A .GT. 0) THEN
        IF (B .GT. 0) THEN
          X = 1
        ELSE
          X = 2
        ENDIF
      ELSEIF (A .EQ. 0) THEN
        X = 0
      ELSE
        X = -1
      ENDIF
      IF (X .LT. 0) GOTO 10
   10 CONTINUE
      END
"""
    res = parse(src)
    assert res.syntax_errors == []
    body = res.ast.units[0].body
    outer_if = body[0]
    assert isinstance(outer_if, IfBlock)
    assert len(outer_if.elseifs) == 1
    assert len(outer_if.else_body) == 1
    inner_if = outer_if.then_body[0]
    assert isinstance(inner_if, IfBlock)
    assert len(inner_if.else_body) == 1
    assert isinstance(body[1], LogicalIf)
    assert isinstance(body[1].stmt, Goto)
    assert isinstance(body[2], Continue)
    assert body[2].label == 10


def test_do_label_flat_and_do_enddo_and_shared_label():
    src = """\
      PROGRAM DOS
      DO 10 I = 1, 5
        DO 10 J = 1, 5, 2
          S = S + I * J
   10 CONTINUE
      DO K = 1, 3
        PRINT *, K
      ENDDO
      END
"""
    res = parse(src)
    assert res.syntax_errors == []
    body = res.ast.units[0].body
    # DO com label é plano na AST (dois DoLoop seguidos na mesma lista)
    assert isinstance(body[0], DoLoop)
    assert body[0].end_label == 10
    assert isinstance(body[1], DoLoop)
    assert body[1].end_label == 10
    assert body[1].step is not None
    assert isinstance(body[2], Assign)
    assert isinstance(body[3], Continue)
    assert body[3].label == 10
    # DO ... ENDDO é aninhado (DoBlock)
    assert isinstance(body[4], DoBlock)
    assert len(body[4].body) == 1


def test_io_call_subprograms_stop_return_and_labeled_end():
    src = """\
      PROGRAM MAIN
      READ *, A, B(1)
      READ (5, *) A
      PRINT *
      PRINT *, 'OLA', A
      WRITE (*, *) A
      CALL FOO
      CALL BAR(A, REAL(A), INTEGER(1.5))
      STOP 'FIM'
   99 END

      INTEGER FUNCTION DOBRO(X)
      INTEGER X
      DOBRO = X * 2
      RETURN
      END

      SUBROUTINE FOO
      RETURN
      END
"""
    res = parse(src)
    assert res.syntax_errors == []
    assert len(res.ast.units) == 3
    main_u, func_u, sub_u = res.ast.units
    assert main_u.end_label == 99
    assert isinstance(main_u.body[0], Read)
    assert isinstance(main_u.body[2], Print)
    assert main_u.body[2].items == []
    assert isinstance(main_u.body[4], Write)
    assert isinstance(main_u.body[5], Call)
    assert main_u.body[5].args == []
    assert isinstance(main_u.body[6], Call)
    assert len(main_u.body[6].args) == 3
    assert isinstance(main_u.body[7], Stop)
    assert main_u.body[7].code == "FIM"
    assert func_u.kind == "FUNCTION"
    assert func_u.return_type.name == "INTEGER"
    assert isinstance(func_u.body[-1], Return)
    assert sub_u.kind == "SUBROUTINE"
    assert sub_u.params == []


# ======================================================================
# 3. Expressões e precedência (R2)
# ======================================================================


def test_precedence_add_mul():
    # A + B * C  =>  A + (B * C)
    e = _parse_expr("A + B * C")
    assert isinstance(e, BinOp) and e.op == "+"
    assert isinstance(e.left, Var) and e.left.name == "A"
    assert isinstance(e.right, BinOp) and e.right.op == "*"


def test_precedence_power_right_associative():
    # A ** B ** C  =>  A ** (B ** C)
    e = _parse_expr("A ** B ** C")
    assert isinstance(e, BinOp) and e.op == "**"
    assert isinstance(e.left, Var) and e.left.name == "A"
    assert isinstance(e.right, BinOp) and e.right.op == "**"


def test_precedence_unary_minus_and_power():
    # -A ** 2  =>  -(A ** 2)
    e = _parse_expr("-A ** 2")
    assert isinstance(e, UnaryOp) and e.op == "-"
    assert isinstance(e.operand, BinOp) and e.operand.op == "**"


def test_precedence_or_and_not():
    # A .OR. B .AND. C  =>  A .OR. (B .AND. C)
    e1 = _parse_expr("A .OR. B .AND. C")
    assert isinstance(e1, BinOp) and e1.op == ".OR."
    assert isinstance(e1.right, BinOp) and e1.right.op == ".AND."

    # .NOT. A .AND. B  =>  (.NOT. A) .AND. B
    e2 = _parse_expr(".NOT. A .AND. B")
    assert isinstance(e2, BinOp) and e2.op == ".AND."
    assert isinstance(e2.left, UnaryOp) and e2.left.op == ".NOT."


def test_precedence_arithmetic_before_relational_and_parens():
    # A + B .LT. C  =>  (A + B) .LT. C
    e1 = _parse_expr("A + B .LT. C")
    assert isinstance(e1, BinOp) and e1.op == ".LT."
    assert isinstance(e1.left, BinOp) and e1.left.op == "+"

    # 2 * 3 ** 2  =>  2 * (3 ** 2)
    e2 = _parse_expr("2 * 3 ** 2")
    assert isinstance(e2, BinOp) and e2.op == "*"
    assert isinstance(e2.right, BinOp) and e2.right.op == "**"

    # (A + B) * C  =>  (A + B) * C
    e3 = _parse_expr("(A + B) * C")
    assert isinstance(e3, BinOp) and e3.op == "*"
    assert isinstance(e3.left, BinOp) and e3.left.op == "+"


def test_relational_non_associative_error():
    res = parse("PROGRAM R\n  X = A .LT. B .LT. C\nEND\n")
    assert res.ast is None
    assert len(res.syntax_errors) >= 1


# ======================================================================
# 4. Casos sintaticamente válidos mas semanticamente errados
# ======================================================================


def test_semantically_invalid_but_syntactically_valid():
    src = """\
      PROGRAM SEM
      INTEGER N
      N = .TRUE.
      UNDECLARED = A(1, 2, 3)
      GOTO 999
      DO 10 I = 1, 5
        PRINT *, I
      END
"""
    res = parse(src)
    assert res.lex_errors == []
    assert res.syntax_errors == []
    assert res.ast is not None


# ======================================================================
# 5. Erros sintáticos intencionais e recuperação (R5)
# ======================================================================


@pytest.mark.parametrize(
    "code, expected_line, expected_substr",
    [
        ("PROGRAM E\n  IF (X .GT. 0)\n  ENDIF\nEND\n", 2, "THEN"),
        ("PROGRAM E\n  IF (X .GT. 0) THEN\n    X = 1\nEND\n", 4, ""),
        ("PROGRAM E\n  ELSE\nEND\n", 2, "ELSE"),
        ("PROGRAM E\n  X = (1 + 2\nEND\n", 2, "parêntese não fechado"),
        ("PROGRAM E\n  DO 10 I = 1\nEND\n", 2, "DO mal formada"),
        ("PROGRAM E\n  X 1\nEND\n", 2, "token inesperado"),
        ("PROGRAM E\n  PRINT X\nEND\n", 2, "'*'"),
        ("PROGRAM E\n  X = 1\n  INTEGER Y\nEND\n", 3, "após instrução executável"),
        ("PROGRAM E\n  COMMON /B/ X\nEND\n", 2, "não suportada"),
    ],
)
def test_syntax_errors_diagnostics(code, expected_line, expected_substr):
    res = parse(code)
    assert res.ast is None
    assert len(res.syntax_errors) >= 1
    first = res.syntax_errors[0]
    assert first.line == expected_line
    assert first.column >= 1
    assert "^" in first.context
    if expected_substr:
        assert expected_substr in first.message


def test_unexpected_eof_reports_unclosed_block():
    src = "PROGRAM E\n  IF (X .GT. 0) THEN\n    X = 1\n"
    res = parse(src)
    assert res.ast is None
    assert len(res.syntax_errors) == 1
    assert "linha 2" in res.syntax_errors[0].message


def test_multiple_errors_recovery_same_file():
    src = """\
      PROGRAM MULTI
      INTEGER X
      X = 1
      INTEGER Y
      IF (X .GT. 0)
      COMMON /BLK/ X
      END
"""
    res = parse(src)
    assert res.ast is None
    lines = [e.line for e in res.syntax_errors]
    assert lines == [4, 5, 6]


# ======================================================================
# 6. Integração com os 7 exemplos do enunciado
# ======================================================================


def test_example_01_hello_ast():
    res = parse((EXAMPLES_DIR / "01_hello.f").read_text(encoding="utf-8"))
    assert res.lex_errors == [] and res.syntax_errors == []
    expected = (
        "Program\n"
        "  units:\n"
        "    ProgramUnit(kind='PROGRAM', name='HELLO')\n"
        "      body:\n"
        "        Print\n"
        "          items:\n"
        "            StringLit(value='Ola, Mundo!')"
    )
    assert dump(res.ast) == expected


def test_example_02_fatorial_ast():
    res = parse((EXAMPLES_DIR / "02_fatorial.f").read_text(encoding="utf-8"))
    assert res.lex_errors == [] and res.syntax_errors == []
    text = dump(res.ast)
    assert "ProgramUnit(kind='PROGRAM', name='FATORIAL')" in text
    assert "DoLoop(end_label=10, var='I')" in text
    assert "Continue(label=10)" in text


def test_example_03_primo_ast():
    res = parse((EXAMPLES_DIR / "03_primo.f").read_text(encoding="utf-8"))
    assert res.lex_errors == [] and res.syntax_errors == []
    counts = _count_nodes(res.ast)
    assert counts["IfBlock"] == 3
    assert counts["Goto"] == 1
    assert counts["ArrayOrCall"] == 1


@pytest.mark.parametrize(
    "filename, expected_units, expected_min_counts",
    [
        ("04_somaarr.f", 1, {"VarDecl": 2, "DoLoop": 1, "Read": 1, "Continue": 1}),
        ("05_conversor.f", 2, {"ProgramUnit": 2, "DoLoop": 1, "IfBlock": 1, "Return": 1}),
        ("06_ordena.f", 1, {"DoLoop": 3, "IfBlock": 1, "LogicalIf": 1, "Goto": 1}),
        ("07_subroutine.f", 2, {"ProgramUnit": 2, "Call": 1, "Return": 1}),
    ],
)
def test_remaining_examples_structure(filename, expected_units, expected_min_counts):
    res = parse((EXAMPLES_DIR / filename).read_text(encoding="utf-8"))
    assert res.lex_errors == []
    assert res.syntax_errors == []
    assert res.ast is not None
    assert len(res.ast.units) == expected_units
    counts = _count_nodes(res.ast)
    for node_name, expected_count in expected_min_counts.items():
        assert counts[node_name] == expected_count


# ======================================================================
# 7. Ficheiros golden em `tests/parser/`
# ======================================================================


VALID_GOLDEN = sorted(PARSER_TESTS_DIR.glob("valid_*.f"))
INVALID_GOLDEN = sorted(PARSER_TESTS_DIR.glob("invalid_*.f"))


@pytest.mark.parametrize("f_path", VALID_GOLDEN)
def test_parser_valid_golden_files(f_path):
    res = parse(f_path.read_text(encoding="utf-8"))
    assert res.lex_errors == []
    assert res.syntax_errors == []
    expected = f_path.with_suffix(".ast").read_text(encoding="utf-8").strip()
    assert dump(res.ast).strip() == expected


@pytest.mark.parametrize("f_path", INVALID_GOLDEN)
def test_parser_invalid_golden_files(f_path):
    res = parse(f_path.read_text(encoding="utf-8"))
    assert res.ast is None
    assert len(res.syntax_errors) >= 1
    full_err = "\n".join(str(e) for e in res.syntax_errors)
    expected_snippets = [
        line.strip()
        for line in f_path.with_suffix(".err").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    for snippet in expected_snippets:
        assert snippet in full_err


# ======================================================================
# 8. CLI (`--ast`)
# ======================================================================


def test_cli_ast_valid_and_invalid(capsys):
    rc_ok = cli_main(["--ast", str(EXAMPLES_DIR / "01_hello.f")])
    captured_ok = capsys.readouterr()
    assert rc_ok == 0
    assert "ProgramUnit(kind='PROGRAM', name='HELLO')" in captured_ok.out
    assert captured_ok.err == ""

    rc_err = cli_main(["--ast", str(PARSER_TESTS_DIR / "invalid_multi_errors.f")])
    captured_err = capsys.readouterr()
    assert rc_err != 0
    assert "Erro sintático" in captured_err.err



# ======================================================================
# 9. Verifica que uma chamada sem argumentos, como X = F(), é aceite
#    pelo parser e gera uma lista de argumentos vazia.
# ======================================================================




def test_chamada_sem_argumentos():
    from src.parser import parse

    r = parse("PROGRAM P\nX = F()\nEND\n")

    assert r.syntax_errors == []
    assert r.ast.units[0].body[0].value.args == []