"""Analisador sintático (parser) para Fortran 77 com ply.yacc.

Versão final (Fase 2): gramática completa, construção da AST, diagnóstico
sintático detalhado (linha, coluna, contexto com `^`, tokens esperados e
mensagens específicas) e recuperação de erros linha a linha sem conflitos.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

import ply.yacc as yacc

from src.ast_nodes import (
    ArrayOrCall,
    Assign,
    BinOp,
    Call,
    Continue,
    Declarator,
    Decl,
    Dim,
    DimensionDecl,
    DoBlock,
    DoLoop,
    ElseIfBranch,
    Expr,
    Goto,
    IfBlock,
    ImplicitNone,
    IntLit,
    LogicalIf,
    LogicalLit,
    ParameterDecl,
    ParameterItem,
    Print,
    Program,
    ProgramUnit,
    Read,
    RealLit,
    Return,
    Stmt,
    Stop,
    StringLit,
    TypeSpec,
    UnaryOp,
    Var,
    VarDecl,
    Write,
)
from src.lexer import LexError, build_lexer, tokens  # noqa: F401

# Palavras-chave reconhecidas pelo lexer mas não suportadas pelo compilador.
UNSUPPORTED_STMT_TOKENS = {
    "COMMON",
    "DATA",
    "EQUIVALENCE",
    "EXTERNAL",
    "INTRINSIC",
    "SAVE",
    "ENTRY",
    "PAUSE",
    "ASSIGN_KW",
    "COMPLEX",
    "BLOCK_DATA",
    "FORMAT",
    "OPEN",
    "CLOSE",
    "REWIND",
    "BACKSPACE",
    "ENDFILE",
    "INQUIRE",
}

# Tokens que iniciam declarações (usados para detetar declarações após instruções).
DECL_START_TOKENS = {
    "INTEGER",
    "REAL",
    "LOGICAL",
    "CHARACTER",
    "DOUBLE_PRECISION",
    "DIMENSION",
    "PARAMETER",
    "IMPLICIT",
}

# Nomes legíveis para apresentar em mensagens "esperava-se ...".
TOKEN_DISPLAY_NAMES = {
    "NEWLINE": "fim de linha",
    "ID": "identificador",
    "INTEGER_CONST": "constante inteira",
    "REAL_CONST": "constante real",
    "LOGICAL_CONST": "constante lógica",
    "STRING_CONST": "string",
    "LABEL": "label",
    "ASSIGN": "'='",
    "LPAREN": "'('",
    "RPAREN": "')'",
    "COMMA": "','",
    "COLON": "':'",
    "STAR": "'*'",
    "PLUS": "'+'",
    "MINUS": "'-'",
    "SLASH": "'/'",
    "POWER": "'**'",
    "CONCAT": "'//'",
}


@dataclass
class SyntaxErrorInfo:
    """Erro produzido durante a análise sintática."""

    line: int
    column: int
    message: str
    context: str = ""

    def __str__(self) -> str:
        header = f"Erro sintático (linha {self.line}, coluna {self.column}): {self.message}"
        if self.context:
            return f"{header}\n{self.context}"
        return header


@dataclass
class ParseResult:
    """Resultado completo da análise (léxica + sintática)."""

    ast: Optional[Program]
    syntax_errors: list[SyntaxErrorInfo] = field(default_factory=list)
    lex_errors: list[LexError] = field(default_factory=list)
    warnings: list[LexError] = field(default_factory=list)


class _PlyParserRules:
    """Especificação da gramática Fortran 77 para o ply.yacc.

    Encapsulada numa classe para evitar estado global mutável entre análises.
    """

    tokens = tokens

    # Precedência oficial do Fortran 77 (da mais baixa para a mais alta):
    # .EQV./.NEQV. < .OR. < .AND. < .NOT. < relacionais (nonassoc) <
    # // < + - (binários e unários) < * / < ** (right).
    precedence = (
        ("left", "EQV", "NEQV"),
        ("left", "OR"),
        ("left", "AND"),
        ("right", "NOT"),
        ("nonassoc", "EQ", "NE", "LT", "LE", "GT", "GE"),
        ("left", "CONCAT"),
        ("left", "PLUS", "MINUS", "UPLUS", "UMINUS"),
        ("left", "STAR", "SLASH"),
        ("right", "POWER"),
    )

    start = "program"

    def __init__(self, errorlog: Any = None) -> None:
        self.syntax_errors: list[SyntaxErrorInfo] = []
        self._source_lines: list[str] = []
        self._last_error_line: int = -1
        kwargs: dict[str, Any] = {
            "module": self,
            "write_tables": False,
            "debug": False,
        }
        if errorlog is not None:
            kwargs["errorlog"] = errorlog
        self.parser = yacc.yacc(**kwargs)

    def reset(self, source: str = "") -> None:
        """Limpa o estado de erros e guarda as linhas do código-fonte."""
        self.syntax_errors = []
        normalized = source.replace("\r\n", "\n").replace("\r", "\n")
        self._source_lines = normalized.split("\n")
        self._last_error_line = -1

    @staticmethod
    def _pos(p: Any, idx: int) -> tuple[int, int]:
        """Extrai `(line, col)` do token ou nó AST no índice `idx` de `p`."""
        sym = p.slice[idx]
        if hasattr(sym, "col"):
            return sym.lineno, sym.col
        val = p[idx]
        if hasattr(val, "line") and hasattr(val, "col"):
            return val.line, val.col
        return getattr(sym, "lineno", 1), 1

    def _format_context(self, line: int, col: int) -> str:
        """Formata a linha de código-fonte com uma seta `^` na coluna do erro."""
        if line < 1 or line > len(self._source_lines):
            return ""
        src_line = self._source_lines[line - 1]
        caret_pos = max(col - 1, 0)
        return f"  {line:4d} | {src_line}\n       | {' ' * caret_pos}^"

    def _add_error(self, line: int, col: int, message: str) -> None:
        """Regista um erro sintático com contexto, evitando duplicados na mesma linha."""
        if line == self._last_error_line:
            return
        self._last_error_line = line
        self.syntax_errors.append(
            SyntaxErrorInfo(
                line=line,
                column=col,
                message=message,
                context=self._format_context(line, col),
            )
        )

    def _expected_tokens(self) -> list[str]:
        """Obtém a lista de tokens válidos no estado atual do parser LALR."""
        state = getattr(self.parser, "state", None)
        action_table = getattr(self.parser, "action", None)
        if state is None or action_table is None:
            return []
        raw = action_table.get(state, {})
        expected = [t for t in raw.keys() if t not in ("$end", "error")]
        return sorted(expected)

    @staticmethod
    def _format_expected(expected: list[str]) -> str:
        """Formata uma lista curta de tokens esperados em português."""
        if not expected or len(expected) > 5:
            return ""
        names = [TOKEN_DISPLAY_NAMES.get(t, f"'{t}'") for t in expected]
        if len(names) == 1:
            return f"; esperava-se {names[0]}"
        return f"; esperava-se {', '.join(names[:-1])} ou {names[-1]}"

    def _stack_tokens(self) -> list[Any]:
        """Devolve os tokens terminais presentes na pilha atual do parser."""
        symstack = getattr(self.parser, "symstack", [])
        return [s for s in symstack if hasattr(s, "type") and hasattr(s, "lineno")]

    def _diagnose_eof(self) -> tuple[int, int, str]:
        """Constrói uma mensagem específica para fim de ficheiro inesperado."""
        last_line = max(len(self._source_lines), 1)
        last_col = len(self._source_lines[-1]) + 1 if self._source_lines else 1

        for sym in reversed(self._stack_tokens()):
            if sym.type == "IF":
                return (
                    last_line,
                    last_col,
                    f"fim de ficheiro inesperado: IF aberto na linha {sym.lineno} sem ENDIF correspondente.",
                )
            if sym.type == "DO":
                return (
                    last_line,
                    last_col,
                    f"fim de ficheiro inesperado: DO aberto na linha {sym.lineno} sem ENDDO correspondente.",
                )
            if sym.type in ("PROGRAM", "SUBROUTINE", "FUNCTION"):
                return (
                    last_line,
                    last_col,
                    f"fim de ficheiro inesperado: unidade '{sym.value}' aberta na linha {sym.lineno} sem END correspondente.",
                )

        return last_line, last_col, "fim de ficheiro inesperado."

    def _diagnose_token_error(self, p: Any) -> str:
        """Produz a mensagem mais específica possível para o token inesperado `p`."""
        tok_type = p.type
        tok_name = TOKEN_DISPLAY_NAMES.get(tok_type, f"'{p.value}'")
        expected = self._expected_tokens()
        stack_toks = self._stack_tokens()
        recent_types = [s.type for s in stack_toks[-6:]]

        # 1. Instruções reconhecidas mas não suportadas por este compilador.
        if tok_type in UNSUPPORTED_STMT_TOKENS:
            return f"instrução '{p.value}' não suportada por este compilador."

        # 2. Declaração colocada após instruções executáveis.
        if tok_type in DECL_START_TOKENS and "NEWLINE" in recent_types:
            if "FUNCTION" not in expected:
                return f"declaração '{p.value}' após instrução executável."

        # 3. ENDIF / ELSE / ELSEIF sem IF correspondente.
        if tok_type in ("ENDIF", "ELSE", "ELSEIF"):
            return f"'{p.value}' inesperado sem bloco IF correspondente."

        # 4. Parêntese não fechado antes do fim da linha.
        if tok_type == "NEWLINE" and "RPAREN" in expected and "LPAREN" in recent_types:
            return "parêntese não fechado antes do fim da linha; esperava-se ')'."

        # 5. Falta de THEN após IF (...) ou ELSEIF (...).
        if tok_type == "NEWLINE" and "THEN" in expected:
            return "token inesperado 'NEWLINE'; esperava-se 'THEN' ou instrução simples."

        # 6. Ciclo DO mal formado (ex.: falta limite superior após '=').
        if "DO" in recent_types and tok_type == "NEWLINE":
            hint = self._format_expected(expected)
            return f"instrução DO mal formada{hint}."

        # 7. Erro genérico enriquecido com os tokens esperados.
        hint = self._format_expected(expected)
        return f"token inesperado {tok_name}{hint}."

    # ==================================================================
    # 1. Programa e unidades de programa
    # ==================================================================

    def p_program(self, p: Any) -> None:
        """program : unit_list"""
        first = p[1][0]
        p[0] = Program(line=first.line, col=first.col, units=p[1])

    def p_unit_list_multi(self, p: Any) -> None:
        """unit_list : unit_list program_unit"""
        p[0] = p[1] + [p[2]]

    def p_unit_list_single(self, p: Any) -> None:
        """unit_list : program_unit"""
        p[0] = [p[1]]

    def p_program_unit_main(self, p: Any) -> None:
        """program_unit : PROGRAM ID NEWLINE decl_list body_and_end"""
        line, col = self._pos(p, 1)
        body, end_label = p[5]
        p[0] = ProgramUnit(
            line=line,
            col=col,
            kind="PROGRAM",
            name=p[2],
            params=[],
            return_type=None,
            decls=p[4],
            body=body,
            end_label=end_label,
        )

    def p_program_unit_subroutine(self, p: Any) -> None:
        """program_unit : SUBROUTINE ID opt_param_list NEWLINE decl_list body_and_end"""
        line, col = self._pos(p, 1)
        body, end_label = p[6]
        p[0] = ProgramUnit(
            line=line,
            col=col,
            kind="SUBROUTINE",
            name=p[2],
            params=p[3],
            return_type=None,
            decls=p[5],
            body=body,
            end_label=end_label,
        )

    def p_program_unit_function_typed(self, p: Any) -> None:
        """program_unit : type_spec FUNCTION ID LPAREN opt_id_list RPAREN NEWLINE decl_list body_and_end"""
        line, col = self._pos(p, 1)
        body, end_label = p[9]
        p[0] = ProgramUnit(
            line=line,
            col=col,
            kind="FUNCTION",
            name=p[3],
            params=p[5],
            return_type=p[1],
            decls=p[8],
            body=body,
            end_label=end_label,
        )

    def p_program_unit_function_untyped(self, p: Any) -> None:
        """program_unit : FUNCTION ID LPAREN opt_id_list RPAREN NEWLINE decl_list body_and_end"""
        line, col = self._pos(p, 1)
        body, end_label = p[8]
        p[0] = ProgramUnit(
            line=line,
            col=col,
            kind="FUNCTION",
            name=p[2],
            params=p[4],
            return_type=None,
            decls=p[7],
            body=body,
            end_label=end_label,
        )

    def p_opt_param_list_some(self, p: Any) -> None:
        """opt_param_list : LPAREN opt_id_list RPAREN"""
        p[0] = p[2]

    def p_opt_param_list_empty(self, p: Any) -> None:
        """opt_param_list : empty"""
        p[0] = []

    def p_opt_id_list_some(self, p: Any) -> None:
        """opt_id_list : id_list"""
        p[0] = p[1]

    def p_opt_id_list_empty(self, p: Any) -> None:
        """opt_id_list : empty"""
        p[0] = []

    def p_id_list_multi(self, p: Any) -> None:
        """id_list : id_list COMMA ID"""
        p[0] = p[1] + [p[3]]

    def p_id_list_single(self, p: Any) -> None:
        """id_list : ID"""
        p[0] = [p[1]]

    def p_body_and_end_unlabeled(self, p: Any) -> None:
        """body_and_end : unlabeled_stmt body_and_end"""
        rest_body, end_label = p[2]
        p[0] = ([p[1]] + rest_body, end_label)

    def p_body_and_end_labeled(self, p: Any) -> None:
        """body_and_end : LABEL unlabeled_stmt body_and_end"""
        node = p[2]
        node.label = p[1]
        rest_body, end_label = p[3]
        p[0] = ([node] + rest_body, end_label)

    def p_error_line(self, p: Any) -> None:
        """error_line : error NEWLINE"""
        self.parser.errok()
        p[0] = None

    def p_body_and_end_error(self, p: Any) -> None:
        """body_and_end : error_line body_and_end"""
        p[0] = p[2]

    def p_body_and_end_plain_end(self, p: Any) -> None:
        """body_and_end : END NEWLINE"""
        p[0] = ([], None)

    def p_body_and_end_labeled_end(self, p: Any) -> None:
        """body_and_end : LABEL END NEWLINE"""
        p[0] = ([], p[1])

    # ==================================================================
    # 2. Declarações (sempre antes das instruções executáveis)
    # ==================================================================

    def p_decl_list_multi(self, p: Any) -> None:
        """decl_list : decl_list decl"""
        if p[2] is not None:
            p[0] = p[1] + [p[2]]
        else:
            p[0] = p[1]

    def p_decl_list_empty(self, p: Any) -> None:
        """decl_list : empty"""
        p[0] = []

    def p_decl_var(self, p: Any) -> None:
        """decl : type_spec declarator_list NEWLINE"""
        line, col = self._pos(p, 1)
        p[0] = VarDecl(line=line, col=col, type_spec=p[1], declarators=p[2])

    def p_decl_dimension(self, p: Any) -> None:
        """decl : DIMENSION declarator_list NEWLINE"""
        line, col = self._pos(p, 1)
        p[0] = DimensionDecl(line=line, col=col, declarators=p[2])

    def p_decl_parameter(self, p: Any) -> None:
        """decl : PARAMETER LPAREN param_item_list RPAREN NEWLINE"""
        line, col = self._pos(p, 1)
        p[0] = ParameterDecl(line=line, col=col, items=p[3])

    def p_decl_implicit_none(self, p: Any) -> None:
        """decl : IMPLICIT NONE NEWLINE"""
        line, col = self._pos(p, 1)
        p[0] = ImplicitNone(line=line, col=col)

    # Recuperação ancorada em declarações (evita conflito com `error NEWLINE`).
    def p_decl_error_recovery(self, p: Any) -> None:
        """decl : type_spec error NEWLINE
                | DIMENSION error NEWLINE
                | PARAMETER error NEWLINE
                | IMPLICIT error NEWLINE"""
        self.parser.errok()
        p[0] = None

    def p_type_spec_simple(self, p: Any) -> None:
        """type_spec : INTEGER
                     | REAL
                     | LOGICAL
                     | CHARACTER
                     | DOUBLE_PRECISION"""
        line, col = self._pos(p, 1)
        p[0] = TypeSpec(line=line, col=col, name=p[1], length=None)

    def p_type_spec_char_len(self, p: Any) -> None:
        """type_spec : CHARACTER STAR INTEGER_CONST"""
        line, col = self._pos(p, 1)
        p[0] = TypeSpec(line=line, col=col, name="CHARACTER", length=p[3])

    def p_declarator_list_multi(self, p: Any) -> None:
        """declarator_list : declarator_list COMMA declarator"""
        p[0] = p[1] + [p[3]]

    def p_declarator_list_single(self, p: Any) -> None:
        """declarator_list : declarator"""
        p[0] = [p[1]]

    def p_declarator_scalar(self, p: Any) -> None:
        """declarator : ID"""
        line, col = self._pos(p, 1)
        p[0] = Declarator(line=line, col=col, name=p[1], dims=[])

    def p_declarator_array(self, p: Any) -> None:
        """declarator : ID LPAREN dim_list RPAREN"""
        line, col = self._pos(p, 1)
        p[0] = Declarator(line=line, col=col, name=p[1], dims=p[3])

    def p_dim_list_multi(self, p: Any) -> None:
        """dim_list : dim_list COMMA dim"""
        p[0] = p[1] + [p[3]]

    def p_dim_list_single(self, p: Any) -> None:
        """dim_list : dim"""
        p[0] = [p[1]]

    def p_dim_bound(self, p: Any) -> None:
        """dim_bound : INTEGER_CONST
                     | ID"""
        p[0] = p[1]

    def p_dim_upper(self, p: Any) -> None:
        """dim : dim_bound"""
        line, col = self._pos(p, 1)
        p[0] = Dim(line=line, col=col, lower=None, upper=p[1])

    def p_dim_range(self, p: Any) -> None:
        """dim : INTEGER_CONST COLON dim_bound"""
        line, col = self._pos(p, 1)
        p[0] = Dim(line=line, col=col, lower=p[1], upper=p[3])

    def p_param_item_list_multi(self, p: Any) -> None:
        """param_item_list : param_item_list COMMA param_item"""
        p[0] = p[1] + [p[3]]

    def p_param_item_list_single(self, p: Any) -> None:
        """param_item_list : param_item"""
        p[0] = [p[1]]

    def p_param_item(self, p: Any) -> None:
        """param_item : ID ASSIGN expr"""
        line, col = self._pos(p, 1)
        p[0] = ParameterItem(line=line, col=col, name=p[1], value=p[3])

    # ==================================================================
    # 3. Instruções executáveis
    # ==================================================================

    def p_stmt_list_multi(self, p: Any) -> None:
        """stmt_list : stmt_list stmt"""
        if p[2] is not None:
            p[0] = p[1] + [p[2]]
        else:
            p[0] = p[1]

    def p_stmt_list_empty(self, p: Any) -> None:
        """stmt_list : empty"""
        p[0] = []

    def p_stmt_unlabeled(self, p: Any) -> None:
        """stmt : unlabeled_stmt"""
        p[0] = p[1]

    def p_stmt_labeled(self, p: Any) -> None:
        """stmt : LABEL unlabeled_stmt"""
        node = p[2]
        if node is not None:
            node.label = p[1]
        p[0] = node

    # Recuperação linha a linha em instruções executáveis (dentro de blocos IF/DO).
    def p_stmt_error(self, p: Any) -> None:
        """stmt : error NEWLINE"""
        self.parser.errok()
        p[0] = None

    def p_unlabeled_stmt_simple(self, p: Any) -> None:
        """unlabeled_stmt : simple_stmt NEWLINE"""
        p[0] = p[1]

    def p_unlabeled_stmt_compound(self, p: Any) -> None:
        """unlabeled_stmt : if_block
                          | logical_if
                          | do_loop
                          | do_block"""
        p[0] = p[1]

    # --- Instruções simples (também válidas no corpo de IF lógico) ---

    def p_simple_stmt(self, p: Any) -> None:
        """simple_stmt : assign_stmt
                       | goto_stmt
                       | continue_stmt
                       | return_stmt
                       | stop_stmt
                       | call_stmt
                       | read_stmt
                       | print_stmt
                       | write_stmt"""
        p[0] = p[1]

    def p_assign_scalar(self, p: Any) -> None:
        """assign_stmt : ID ASSIGN expr"""
        line, col = self._pos(p, 1)
        target = Var(line=line, col=col, name=p[1])
        p[0] = Assign(line=line, col=col, target=target, value=p[3])

    def p_assign_array(self, p: Any) -> None:
        """assign_stmt : ID LPAREN arg_list RPAREN ASSIGN expr"""
        line, col = self._pos(p, 1)
        target = ArrayOrCall(line=line, col=col, name=p[1], args=p[3])
        p[0] = Assign(line=line, col=col, target=target, value=p[6])

    def p_goto_stmt(self, p: Any) -> None:
        """goto_stmt : GOTO INTEGER_CONST"""
        line, col = self._pos(p, 1)
        p[0] = Goto(line=line, col=col, target=p[2])

    def p_continue_stmt(self, p: Any) -> None:
        """continue_stmt : CONTINUE"""
        line, col = self._pos(p, 1)
        p[0] = Continue(line=line, col=col)

    def p_return_stmt(self, p: Any) -> None:
        """return_stmt : RETURN"""
        line, col = self._pos(p, 1)
        p[0] = Return(line=line, col=col)

    def p_stop_stmt_plain(self, p: Any) -> None:
        """stop_stmt : STOP"""
        line, col = self._pos(p, 1)
        p[0] = Stop(line=line, col=col, code=None)

    def p_stop_stmt_code(self, p: Any) -> None:
        """stop_stmt : STOP INTEGER_CONST
                     | STOP STRING_CONST"""
        line, col = self._pos(p, 1)
        p[0] = Stop(line=line, col=col, code=p[2])

    def p_call_stmt_noargs(self, p: Any) -> None:
        """call_stmt : CALL ID"""
        line, col = self._pos(p, 1)
        p[0] = Call(line=line, col=col, name=p[2], args=[])

    def p_call_stmt_empty_parens(self, p: Any) -> None:
        """call_stmt : CALL ID LPAREN RPAREN"""
        line, col = self._pos(p, 1)
        p[0] = Call(line=line, col=col, name=p[2], args=[])

    def p_call_stmt_args(self, p: Any) -> None:
        """call_stmt : CALL ID LPAREN arg_list RPAREN"""
        line, col = self._pos(p, 1)
        p[0] = Call(line=line, col=col, name=p[2], args=p[4])

    # --- Instruções de I/O (STAR só é unidade/formato neste contexto) ---

    def p_print_stmt_list(self, p: Any) -> None:
        """print_stmt : PRINT STAR COMMA arg_list"""
        line, col = self._pos(p, 1)
        p[0] = Print(line=line, col=col, items=p[4])

    def p_print_stmt_empty(self, p: Any) -> None:
        """print_stmt : PRINT STAR"""
        line, col = self._pos(p, 1)
        p[0] = Print(line=line, col=col, items=[])

    def p_read_stmt_star(self, p: Any) -> None:
        """read_stmt : READ STAR COMMA io_input_list"""
        line, col = self._pos(p, 1)
        p[0] = Read(line=line, col=col, unit="*", fmt="*", items=p[4])

    def p_read_stmt_parens(self, p: Any) -> None:
        """read_stmt : READ LPAREN io_spec COMMA io_spec RPAREN io_input_list"""
        line, col = self._pos(p, 1)
        p[0] = Read(line=line, col=col, unit=p[3], fmt=p[5], items=p[7])

    def p_read_stmt_parens_empty(self, p: Any) -> None:
        """read_stmt : READ LPAREN io_spec COMMA io_spec RPAREN"""
        line, col = self._pos(p, 1)
        p[0] = Read(line=line, col=col, unit=p[3], fmt=p[5], items=[])

    def p_write_stmt_list(self, p: Any) -> None:
        """write_stmt : WRITE LPAREN io_spec COMMA io_spec RPAREN arg_list"""
        line, col = self._pos(p, 1)
        p[0] = Write(line=line, col=col, unit=p[3], fmt=p[5], items=p[7])

    def p_write_stmt_empty(self, p: Any) -> None:
        """write_stmt : WRITE LPAREN io_spec COMMA io_spec RPAREN"""
        line, col = self._pos(p, 1)
        p[0] = Write(line=line, col=col, unit=p[3], fmt=p[5], items=[])

    def p_io_spec(self, p: Any) -> None:
        """io_spec : STAR
                   | INTEGER_CONST"""
        p[0] = p[1]

    def p_io_input_list_multi(self, p: Any) -> None:
        """io_input_list : io_input_list COMMA io_input_item"""
        p[0] = p[1] + [p[3]]

    def p_io_input_list_single(self, p: Any) -> None:
        """io_input_list : io_input_item"""
        p[0] = [p[1]]

    def p_io_input_item_var(self, p: Any) -> None:
        """io_input_item : ID"""
        line, col = self._pos(p, 1)
        p[0] = Var(line=line, col=col, name=p[1])

    def p_io_input_item_array(self, p: Any) -> None:
        """io_input_item : ID LPAREN arg_list RPAREN"""
        line, col = self._pos(p, 1)
        p[0] = ArrayOrCall(line=line, col=col, name=p[1], args=p[3])

    # --- IF em bloco (recursivo à direita via `if_tail` para zero conflitos) ---

    def p_if_block(self, p: Any) -> None:
        """if_block : IF LPAREN expr RPAREN THEN NEWLINE stmt_list if_tail"""
        line, col = self._pos(p, 1)
        elseifs, else_body, else_label, endif_label = p[8]
        p[0] = IfBlock(
            line=line,
            col=col,
            cond=p[3],
            then_body=p[7],
            elseifs=elseifs,
            else_body=else_body,
            else_label=else_label,
            endif_label=endif_label,
        )

    def p_if_tail_endif(self, p: Any) -> None:
        """if_tail : ENDIF NEWLINE"""
        p[0] = ([], [], None, None)

    def p_if_tail_labeled_endif(self, p: Any) -> None:
        """if_tail : LABEL ENDIF NEWLINE"""
        p[0] = ([], [], None, p[1])

    def p_if_tail_else(self, p: Any) -> None:
        """if_tail : ELSE NEWLINE stmt_list endif_stmt"""
        p[0] = ([], p[3], None, p[4])

    def p_if_tail_labeled_else(self, p: Any) -> None:
        """if_tail : LABEL ELSE NEWLINE stmt_list endif_stmt"""
        p[0] = ([], p[4], p[1], p[5])

    def p_if_tail_elseif(self, p: Any) -> None:
        """if_tail : ELSEIF LPAREN expr RPAREN THEN NEWLINE stmt_list if_tail"""
        line, col = self._pos(p, 1)
        rest_elseifs, else_body, else_label, endif_label = p[8]
        branch = ElseIfBranch(line=line, col=col, cond=p[3], body=p[7], label=None)
        p[0] = ([branch] + rest_elseifs, else_body, else_label, endif_label)

    def p_if_tail_labeled_elseif(self, p: Any) -> None:
        """if_tail : LABEL ELSEIF LPAREN expr RPAREN THEN NEWLINE stmt_list if_tail"""
        line, col = self._pos(p, 2)
        rest_elseifs, else_body, else_label, endif_label = p[9]
        branch = ElseIfBranch(line=line, col=col, cond=p[4], body=p[8], label=p[1])
        p[0] = ([branch] + rest_elseifs, else_body, else_label, endif_label)

    def p_endif_stmt_plain(self, p: Any) -> None:
        """endif_stmt : ENDIF NEWLINE"""
        p[0] = None

    def p_endif_stmt_labeled(self, p: Any) -> None:
        """endif_stmt : LABEL ENDIF NEWLINE"""
        p[0] = p[1]

    # --- IF lógico numa linha (nunca aceita outro IF nem DO) ---

    def p_logical_if(self, p: Any) -> None:
        """logical_if : IF LPAREN expr RPAREN simple_stmt NEWLINE"""
        line, col = self._pos(p, 1)
        p[0] = LogicalIf(line=line, col=col, cond=p[3], stmt=p[5])

    # --- Ciclos DO (com label = plano; sem label com ENDDO = bloco) ---

    def p_do_loop(self, p: Any) -> None:
        """do_loop : DO INTEGER_CONST ID ASSIGN expr COMMA expr opt_step NEWLINE"""
        line, col = self._pos(p, 1)
        p[0] = DoLoop(
            line=line,
            col=col,
            end_label=p[2],
            var=p[3],
            start=p[5],
            stop=p[7],
            step=p[8],
        )

    def p_do_block(self, p: Any) -> None:
        """do_block : DO ID ASSIGN expr COMMA expr opt_step NEWLINE stmt_list enddo_stmt"""
        line, col = self._pos(p, 1)
        p[0] = DoBlock(
            line=line,
            col=col,
            var=p[2],
            start=p[4],
            stop=p[6],
            step=p[7],
            body=p[9],
            enddo_label=p[10],
        )

    def p_enddo_stmt_plain(self, p: Any) -> None:
        """enddo_stmt : ENDDO NEWLINE"""
        p[0] = None

    def p_enddo_stmt_labeled(self, p: Any) -> None:
        """enddo_stmt : LABEL ENDDO NEWLINE"""
        p[0] = p[1]

    def p_opt_step_some(self, p: Any) -> None:
        """opt_step : COMMA expr"""
        p[0] = p[2]

    def p_opt_step_empty(self, p: Any) -> None:
        """opt_step : empty"""
        p[0] = None

    # ==================================================================
    # 4. Expressões e argumentos
    # ==================================================================

    def p_arg_list_multi(self, p: Any) -> None:
        """arg_list : arg_list COMMA expr"""
        p[0] = p[1] + [p[3]]

    def p_arg_list_single(self, p: Any) -> None:
        """arg_list : expr"""
        p[0] = [p[1]]

    def p_expr_binop(self, p: Any) -> None:
        """expr : expr PLUS expr
                | expr MINUS expr
                | expr STAR expr
                | expr SLASH expr
                | expr POWER expr
                | expr CONCAT expr
                | expr EQ expr
                | expr NE expr
                | expr LT expr
                | expr LE expr
                | expr GT expr
                | expr GE expr
                | expr AND expr
                | expr OR expr
                | expr EQV expr
                | expr NEQV expr"""
        line, col = self._pos(p, 2)
        p[0] = BinOp(line=line, col=col, op=p[2], left=p[1], right=p[3])

    def p_expr_uplus(self, p: Any) -> None:
        """expr : PLUS expr %prec UPLUS"""
        line, col = self._pos(p, 1)
        p[0] = UnaryOp(line=line, col=col, op="+", operand=p[2])

    def p_expr_uminus(self, p: Any) -> None:
        """expr : MINUS expr %prec UMINUS"""
        line, col = self._pos(p, 1)
        p[0] = UnaryOp(line=line, col=col, op="-", operand=p[2])

    def p_expr_not(self, p: Any) -> None:
        """expr : NOT expr"""
        line, col = self._pos(p, 1)
        p[0] = UnaryOp(line=line, col=col, op=".NOT.", operand=p[2])

    def p_expr_paren(self, p: Any) -> None:
        """expr : LPAREN expr RPAREN"""
        p[0] = p[2]

    def p_expr_int(self, p: Any) -> None:
        """expr : INTEGER_CONST"""
        line, col = self._pos(p, 1)
        p[0] = IntLit(line=line, col=col, value=p[1])

    def p_expr_real(self, p: Any) -> None:
        """expr : REAL_CONST"""
        line, col = self._pos(p, 1)
        p[0] = RealLit(line=line, col=col, value=p[1])

    def p_expr_logical(self, p: Any) -> None:
        """expr : LOGICAL_CONST"""
        line, col = self._pos(p, 1)
        p[0] = LogicalLit(line=line, col=col, value=p[1])

    def p_expr_string(self, p: Any) -> None:
        """expr : STRING_CONST"""
        line, col = self._pos(p, 1)
        p[0] = StringLit(line=line, col=col, value=p[1])

    def p_expr_var(self, p: Any) -> None:
        """expr : ID"""
        line, col = self._pos(p, 1)
        p[0] = Var(line=line, col=col, name=p[1])

    def p_expr_array_or_call(self, p: Any) -> None:
        """expr : ID LPAREN arg_list RPAREN"""
        line, col = self._pos(p, 1)
        p[0] = ArrayOrCall(line=line, col=col, name=p[1], args=p[3])

    def p_expr_call_empty(self, p: Any) -> None:
        """expr : ID LPAREN RPAREN"""
        line, col = self._pos(p, 1)
        p[0] = ArrayOrCall(line=line, col=col, name=p[1], args=[])

    def p_expr_type_conversion(self, p: Any) -> None:
        """expr : REAL LPAREN arg_list RPAREN
                | INTEGER LPAREN arg_list RPAREN"""
        line, col = self._pos(p, 1)
        p[0] = ArrayOrCall(line=line, col=col, name=p[1], args=p[3])

    # ==================================================================
    # 5. Produção vazia e tratamento de erros sintáticos
    # ==================================================================

    def p_empty(self, p: Any) -> None:
        """empty :"""
        pass

    def p_error(self, p: Any) -> None:
        if p is None:
            line, col, msg = self._diagnose_eof()
            self._add_error(line, col, msg)
            return

        col = getattr(p, "col", 1)
        msg = self._diagnose_token_error(p)
        self._add_error(p.lineno, col, msg)


def build_parser(errorlog: Any = None) -> _PlyParserRules:
    """Constrói e devolve uma nova instância isolada do parser."""
    return _PlyParserRules(errorlog=errorlog)


def parse(source: str) -> ParseResult:
    """Executa análise léxica e sintática sobre `source`, devolvendo `ParseResult`."""
    lexer = build_lexer()
    rules = build_parser(errorlog=yacc.NullLogger())
    rules.reset(source)

    ast = rules.parser.parse(source, lexer=lexer)

    has_errors = bool(lexer.errors or rules.syntax_errors)
    return ParseResult(
        ast=None if has_errors else ast,
        syntax_errors=list(rules.syntax_errors),
        lex_errors=list(lexer.errors),
        warnings=list(lexer.warnings),
    )