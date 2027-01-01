"""Nós da Árvore Sintática Abstrata (AST) para Fortran 77.

Define a hierarquia de nós em dataclasses com informação de posição (`line`,
`col`), uma função `dump()` para visualização textual estável da árvore e a
classe base `NodeVisitor` para percursos nas Fases 3 (semântica) e 4 (EWVM).
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, Iterator, Optional


@dataclass
class ASTNode:
    """Classe base para todos os nós da AST."""

    line: int
    col: int

    def children(self) -> Iterator[ASTNode]:
        """Devolve todos os nós filhos diretos deste nó."""
        for f in fields(self):
            val = getattr(self, f.name)
            if isinstance(val, ASTNode):
                yield val
            elif isinstance(val, list):
                for item in val:
                    if isinstance(item, ASTNode):
                        yield item
                    elif isinstance(item, tuple):
                        for sub in item:
                            if isinstance(sub, ASTNode):
                                yield sub
                            elif isinstance(sub, list):
                                for sub_item in sub:
                                    if isinstance(sub_item, ASTNode):
                                        yield sub_item


# ======================================================================
# Programa e unidades de programa
# ======================================================================


@dataclass
class Program(ASTNode):
    """Raiz da AST: sequência de uma ou mais unidades de programa."""

    units: list[ProgramUnit] = field(default_factory=list)


@dataclass
class ProgramUnit(ASTNode):
    """Unidade de programa Fortran 77 (PROGRAM, SUBROUTINE ou FUNCTION)."""

    kind: str  # "PROGRAM" | "SUBROUTINE" | "FUNCTION"
    name: str
    params: list[str] = field(default_factory=list)
    return_type: Optional[TypeSpec] = None
    decls: list[Decl] = field(default_factory=list)
    body: list[Stmt] = field(default_factory=list)
    end_label: Optional[int] = None


# ======================================================================
# Declarações
# ======================================================================


@dataclass
class Decl(ASTNode):
    """Classe base para declarações."""


@dataclass
class TypeSpec(ASTNode):
    """Especificação de tipo (ex.: INTEGER, REAL, LOGICAL, CHARACTER*10)."""

    name: str  # "INTEGER" | "REAL" | "LOGICAL" | "CHARACTER" | "DOUBLE PRECISION"
    length: Optional[int] = None


@dataclass
class Dim(ASTNode):
    """Dimensão de array: `upper` (1-based por omissão) ou `lower:upper`."""

    lower: Optional[int]
    upper: int | str  # str: nome de constante ou de argumento


@dataclass
class Declarator(ASTNode):
    """Nome declarado com lista opcional de dimensões de array."""

    name: str
    dims: list[Dim] = field(default_factory=list)


@dataclass
class VarDecl(Decl):
    """Declaração de variáveis com tipo explícito."""

    type_spec: TypeSpec
    declarators: list[Declarator] = field(default_factory=list)


@dataclass
class DimensionDecl(Decl):
    """Declaração `DIMENSION A(5), B(0:9)`."""

    declarators: list[Declarator] = field(default_factory=list)


@dataclass
class ParameterItem(ASTNode):
    """Par `nome = expr` dentro de uma declaração `PARAMETER`."""

    name: str
    value: Expr


@dataclass
class ParameterDecl(Decl):
    """Declaração `PARAMETER (PI = 3.14, N = 10)`."""

    items: list[ParameterItem] = field(default_factory=list)


@dataclass
class ImplicitNone(Decl):
    """Declaração `IMPLICIT NONE`."""


# ======================================================================
# Instruções executáveis
# ======================================================================


@dataclass
class Stmt(ASTNode):
    """Classe base para instruções executáveis (todas suportam `label`)."""

    label: Optional[int] = None


@dataclass
class Assign(Stmt):
    """Atribuição a variável escalar (`Var`) ou elemento de array (`ArrayOrCall`)."""

    target: Expr = field(default=None)  # type: ignore[assignment]
    value: Expr = field(default=None)  # type: ignore[assignment]


@dataclass
class ElseIfBranch(ASTNode):
    """Ramo `ELSEIF (cond) THEN ...` de um `IfBlock`."""

    cond: Expr
    body: list[Stmt] = field(default_factory=list)
    label: Optional[int] = None


@dataclass
class IfBlock(Stmt):
    """Instrução `IF (cond) THEN ... [ELSEIF ...] [ELSE ...] ENDIF`."""

    cond: Expr = field(default=None)  # type: ignore[assignment]
    then_body: list[Stmt] = field(default_factory=list)
    elseifs: list[ElseIfBranch] = field(default_factory=list)
    else_body: list[Stmt] = field(default_factory=list)
    else_label: Optional[int] = None
    endif_label: Optional[int] = None


@dataclass
class LogicalIf(Stmt):
    """Instrução `IF (cond) instrucao_simples` numa única linha."""

    cond: Expr = field(default=None)  # type: ignore[assignment]
    stmt: Stmt = field(default=None)  # type: ignore[assignment]


@dataclass
class DoLoop(Stmt):
    """Ciclo `DO label var = start, stop [, step]` (representação plana)."""

    end_label: int = 0
    var: str = ""
    start: Expr = field(default=None)  # type: ignore[assignment]
    stop: Expr = field(default=None)  # type: ignore[assignment]
    step: Optional[Expr] = None


@dataclass
class DoBlock(Stmt):
    """Ciclo `DO var = start, stop [, step] ... ENDDO` (bloco estruturado)."""

    var: str = ""
    start: Expr = field(default=None)  # type: ignore[assignment]
    stop: Expr = field(default=None)  # type: ignore[assignment]
    step: Optional[Expr] = None
    body: list[Stmt] = field(default_factory=list)
    enddo_label: Optional[int] = None


@dataclass
class Goto(Stmt):
    """Salto incondicional `GOTO label`."""

    target: int = 0


@dataclass
class Continue(Stmt):
    """Instrução `CONTINUE` (frequentemente alvo de label de ciclo `DO`)."""


@dataclass
class Return(Stmt):
    """Instrução `RETURN`."""


@dataclass
class Stop(Stmt):
    """Instrução `STOP [code]`."""

    code: Optional[int | str] = None


@dataclass
class Call(Stmt):
    """Invocação de subrotina `CALL name [(args)]`."""

    name: str = ""
    args: list[Expr] = field(default_factory=list)


@dataclass
class Read(Stmt):
    """Instrução `READ *, items` ou `READ (unit, fmt) items`."""

    unit: str | int = "*"
    fmt: str | int = "*"
    items: list[Expr] = field(default_factory=list)


@dataclass
class Print(Stmt):
    """Instrução `PRINT *` ou `PRINT *, items`."""

    items: list[Expr] = field(default_factory=list)


@dataclass
class Write(Stmt):
    """Instrução `WRITE (unit, fmt) [items]`."""

    unit: str | int = "*"
    fmt: str | int = "*"
    items: list[Expr] = field(default_factory=list)


# ======================================================================
# Expressões
# ======================================================================


@dataclass
class Expr(ASTNode):
    """Classe base para expressões."""


@dataclass
class BinOp(Expr):
    """Operação binária (`+`, `-`, `*`, `/`, `**`, `//`, `.EQ.`, `.AND.`, ...)."""

    op: str
    left: Expr
    right: Expr


@dataclass
class UnaryOp(Expr):
    """Operação unária (`+`, `-`, `.NOT.`)."""

    op: str
    operand: Expr


@dataclass
class IntLit(Expr):
    """Literal inteiro."""

    value: int


@dataclass
class RealLit(Expr):
    """Literal real (ponto flutuante)."""

    value: float


@dataclass
class LogicalLit(Expr):
    """Literal lógico (`.TRUE.` ou `.FALSE.`)."""

    value: bool


@dataclass
class StringLit(Expr):
    """Literal de cadeia de caracteres."""

    value: str


@dataclass
class Var(Expr):
    """Referência a variável escalar."""

    name: str


@dataclass
class ArrayOrCall(Expr):
    """Acesso a array `A(I)` ou chamada de função `F(X, Y)` (resolvido na Fase 3)."""

    name: str
    args: list[Expr] = field(default_factory=list)


# ======================================================================
# Impressão da AST (`dump`) e Visitor (`NodeVisitor`)
# ======================================================================


def dump(node: ASTNode, indent: int = 0) -> str:
    """Devolve uma representação textual indentada, estável e legível da AST."""
    pad = "  " * indent
    cls_name = type(node).__name__

    scalar_parts: list[str] = []
    child_entries: list[tuple[str, Any]] = []

    for f in fields(node):
        if f.name not in ("line", "col"):
            val = getattr(node, f.name)
            if isinstance(val, ASTNode):
                child_entries.append((f.name, val))
            elif isinstance(val, list):
                if val and all(isinstance(x, ASTNode) for x in val):
                    child_entries.append((f.name, val))
                elif val:
                    scalar_parts.append(f"{f.name}={val!r}")
            elif val is not None:
                scalar_parts.append(f"{f.name}={val!r}")

    header = f"{pad}{cls_name}"
    if scalar_parts:
        header += f"({', '.join(scalar_parts)})"

    if not child_entries:
        return header

    lines = [header]
    for field_name, child_val in child_entries:
        if isinstance(child_val, ASTNode):
            lines.append(f"{pad}  {field_name}:")
            lines.append(dump(child_val, indent + 2))
        else:
            lines.append(f"{pad}  {field_name}:")
            for item in child_val:
                lines.append(dump(item, indent + 2))
    return "\n".join(lines)


class NodeVisitor:
    """Visitor genérico com despacho por nome de classe (`visit_<NomeDoNo>`)."""

    def visit(self, node: ASTNode) -> Any:
        """Despacha para `visit_<ClassName>` ou para `generic_visit`."""
        method_name = f"visit_{type(node).__name__}"
        visitor = getattr(self, method_name, self.generic_visit)
        return visitor(node)

    def generic_visit(self, node: ASTNode) -> list[Any]:
        """Visita todos os filhos diretos do nó por omissão."""
        return [self.visit(child) for child in node.children()]