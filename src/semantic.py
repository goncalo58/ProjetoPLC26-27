"""Análise semântica para Fortran 77 (Fase 3).

Percorre a AST do `parser.py` com `NodeVisitor`: constrói uma tabela de símbolos
por unidade, valida tipos, labels, ciclos DO e chamadas a subprogramas.

Decisão de projeto: todas as variáveis têm de ser declaradas (o enunciado pede a
verificação de identificadores não declarados), mesmo sem IMPLICIT NONE.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from src.ast_nodes import (
    ArrayOrCall, Assign, BinOp, Call, Continue, Declarator, DimensionDecl,
    DoBlock, DoLoop, ElseIfBranch, Expr, Goto, IfBlock, ImplicitNone, IntLit,
    LogicalIf, LogicalLit, NodeVisitor, ParameterDecl, Print, Program,
    ProgramUnit, Read, RealLit, Return, Stmt, Stop, StringLit, UnaryOp, Var,
    VarDecl, Write,
)


@dataclass
class SemanticError:
    line: int
    col: int
    message: str
    severity: str = "ERROR"

    def __str__(self) -> str:
        prefix = "Erro semântico" if self.severity == "ERROR" else "Aviso semântico"
        return f"{prefix} (linha {self.line}, coluna {self.column}): {self.message}"

    @property
    def column(self) -> int:
        return self.col


@dataclass
class Symbol:
    name: str
    kind: str  # "VAR" | "ARRAY" | "FUNCTION" | "PARAM"
    dtype: str  # "INTEGER" | "REAL" | "LOGICAL" | "CHARACTER" | "UNKNOWN"
    line: int
    col: int
    dims: list[tuple[Optional[int], int]] = field(default_factory=list)
    is_param: bool = False  # constante PARAMETER
    is_arg: bool = False  # argumento formal
    typed: bool = True  # False se só apareceu em DIMENSION


@dataclass
class UnitScope:
    kind: str
    name: str
    symbols: dict[str, Symbol] = field(default_factory=dict)
    defined_labels: dict[int, int] = field(default_factory=dict)  # label -> linha
    goto_targets: list[tuple[int, int, int]] = field(default_factory=list)
    implicit_none: bool = False


@dataclass
class SemanticResult:
    ok: bool
    errors: list[SemanticError] = field(default_factory=list)
    warnings: list[SemanticError] = field(default_factory=list)
    scopes: dict[str, UnitScope] = field(default_factory=dict)


ARITH_OPS = {"+", "-", "*", "/", "**"}
REL_OPS = {".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE."}
LOGIC_BIN_OPS = {".AND.", ".OR.", ".EQV.", ".NEQV."}
NUMERIC = ("INTEGER", "REAL")

# nome -> (mínimo de args, máximo de args, tipo do resultado; None = o dos args)
INTRINSICS = {
    "MOD": (2, 2, None),
    "ABS": (1, 1, None),
    "MAX": (2, 99, None),
    "MIN": (2, 99, None),
    "SQRT": (1, 1, "REAL"),
    "INT": (1, 1, "INTEGER"),
    "INTEGER": (1, 1, "INTEGER"),
    "REAL": (1, 1, "REAL"),
}


class SemanticAnalyzer(NodeVisitor):
    """Analisador semântico baseado em `NodeVisitor`."""

    def __init__(self) -> None:
        self.errors: list[SemanticError] = []
        self.warnings: list[SemanticError] = []
        self.scopes: dict[str, UnitScope] = {}
        self.current_scope: Optional[UnitScope] = None
        self.procedures: dict[str, ProgramUnit] = {}  # nome -> unidade

    def _add_error(self, line: int, col: int, msg: str) -> None:
        self.errors.append(SemanticError(line, col, msg, "ERROR"))

    def _add_warning(self, line: int, col: int, msg: str) -> None:
        self.warnings.append(SemanticError(line, col, msg, "WARNING"))

    @staticmethod
    def _implicit_dtype(name: str) -> str:
        return "INTEGER" if name and name[0] in "IJKLMN" else "REAL"

    def analyze(self, program: Program) -> SemanticResult:
        self.errors.clear()
        self.warnings.clear()
        self.scopes.clear()
        self.current_scope = None
        self.procedures.clear()

        # Primeira passagem: recolher os subprogramas (podem ser usados antes).
        names: set[str] = set()
        for unit in program.units:
            if unit.name in names:
                self._add_error(unit.line, unit.col, f"unidade '{unit.name}' definida mais do que uma vez.")
            names.add(unit.name)
            if unit.kind in ("SUBROUTINE", "FUNCTION"):
                self.procedures[unit.name] = unit

        self.visit(program)
        return SemanticResult(
            ok=not self.errors,
            errors=list(self.errors),
            warnings=list(self.warnings),
            scopes=dict(self.scopes),
        )

    # ------------------------------------------------------------------
    # Unidades, blocos e labels
    # ------------------------------------------------------------------

    def visit_Program(self, node: Program) -> None:
        for unit in node.units:
            self.visit(unit)

    def visit_ProgramUnit(self, node: ProgramUnit) -> None:
        scope = UnitScope(kind=node.kind, name=node.name)
        self.scopes[node.name] = scope
        self.current_scope = scope

        for param in node.params:
            scope.symbols[param] = Symbol(
                param, "PARAM", self._implicit_dtype(param), node.line, node.col, is_arg=True
            )
        if node.kind == "FUNCTION":
            scope.symbols[node.name] = Symbol(
                node.name, "FUNCTION", self._return_type(node), node.line, node.col
            )

        for decl in node.decls:
            self.visit(decl)

        self._visit_block(node.body)
        if node.end_label is not None:
            scope.defined_labels[node.end_label] = node.line

        for target, line, col in scope.goto_targets:
            if target not in scope.defined_labels:
                self._add_error(line, col, f"GOTO para label inexistente {target}.")
        self.current_scope = None

    def _visit_block(self, stmts: list[Stmt]) -> None:
        """Visita uma lista de instruções e emparelha cada DO com o seu CONTINUE."""
        open_dos: list[DoLoop] = []
        for stmt in stmts:
            self._visit_stmt_with_label(stmt)

            if stmt.label is not None and any(d.end_label == stmt.label for d in open_dos):
                if not isinstance(stmt, Continue):
                    self._add_error(stmt.line, stmt.col, f"o ciclo DO {stmt.label} tem de terminar num CONTINUE.")
                if open_dos[-1].end_label != stmt.label:
                    self._add_error(stmt.line, stmt.col, f"ciclos DO mal aninhados no label {stmt.label}.")
                open_dos = [d for d in open_dos if d.end_label != stmt.label]

            if isinstance(stmt, DoLoop):
                open_dos.append(stmt)

        for do in open_dos:
            self._add_error(
                do.line, do.col,
                f"ciclo DO sem 'CONTINUE' com o label {do.end_label} depois dele, no mesmo bloco.",
            )

    def _visit_stmt_with_label(self, stmt: Stmt) -> None:
        assert self.current_scope is not None
        if stmt.label is not None:
            labels = self.current_scope.defined_labels
            if stmt.label in labels:
                self._add_error(
                    stmt.line, stmt.col,
                    f"label {stmt.label} duplicado (já definido na linha {labels[stmt.label]}).",
                )
            else:
                labels[stmt.label] = stmt.line
        self.visit(stmt)

    # ------------------------------------------------------------------
    # Declarações
    # ------------------------------------------------------------------

    def visit_ImplicitNone(self, node: ImplicitNone) -> None:
        self.current_scope.implicit_none = True

    def visit_VarDecl(self, node: VarDecl) -> None:
        for decl in node.declarators:
            self._register_declarator(decl, node.type_spec.name)

    def visit_DimensionDecl(self, node: DimensionDecl) -> None:
        symbols = self.current_scope.symbols
        for decl in node.declarators:
            dims = [(d.lower, d.upper) for d in decl.dims]
            sym = symbols.get(decl.name)
            if sym is None:
                symbols[decl.name] = Symbol(
                    decl.name, "ARRAY", self._implicit_dtype(decl.name),
                    decl.line, decl.col, dims, typed=False,
                )
            elif sym.dims:
                self._add_error(decl.line, decl.col, f"array '{decl.name}' dimensionado duas vezes.")
            else:
                sym.kind, sym.dims = "ARRAY", dims

    def _register_declarator(self, decl: Declarator, dtype: str) -> None:
        symbols = self.current_scope.symbols
        dims = [(d.lower, d.upper) for d in decl.dims]
        sym = symbols.get(decl.name)

        if sym is None:
            kind = "ARRAY" if dims else "VAR"
            symbols[decl.name] = Symbol(decl.name, kind, dtype, decl.line, decl.col, dims)
        elif sym.kind == "PARAM" or (sym.kind == "ARRAY" and not sym.typed and not dims):
            sym.dtype, sym.typed = dtype, True
            if dims:
                sym.kind, sym.dims = "ARRAY", dims
        elif sym.kind == "FUNCTION":
            sym.dtype = dtype
        else:
            self._add_error(
                decl.line, decl.col,
                f"identificador '{decl.name}' redeclarado (já declarado na linha {sym.line}).",
            )

    def visit_ParameterDecl(self, node: ParameterDecl) -> None:
        for item in node.items:
            val_type = self.visit_expr(item.value)
            sym = self.current_scope.symbols.get(item.name)
            if sym is not None and (sym.is_param or sym.dims):
                self._add_error(item.line, item.col, f"identificador '{item.name}' redeclarado.")
                continue
            dtype = sym.dtype if sym else val_type
            self.current_scope.symbols[item.name] = Symbol(
                item.name, "VAR", dtype, item.line, item.col, is_param=True
            )

    # ------------------------------------------------------------------
    # Instruções
    # ------------------------------------------------------------------

    def visit_Assign(self, node: Assign) -> None:
        val_type = self.visit_expr(node.value)
        target = node.target
        if isinstance(target, ArrayOrCall):
            sym = self._ensure_symbol(target.name, target.line, target.col)
            if sym.kind != "ARRAY":
                self._add_error(target.line, target.col, f"'{target.name}' não é um array.")
                return
        target_type = self.visit_expr(target)
        sym = self.current_scope.symbols[target.name]
        if sym.is_param:
            self._add_error(node.line, node.col, f"não é permitido atribuir a uma constante PARAMETER: '{sym.name}'.")
        self._check_assign_types(target_type, val_type, node.line, node.col)

    def _check_assign_types(self, target_type: str, val_type: str, line: int, col: int) -> None:
        if "UNKNOWN" in (target_type, val_type) or target_type == val_type:
            return
        if target_type in NUMERIC and val_type in NUMERIC:
            self._add_warning(line, col, f"conversão implícita de {val_type} para {target_type}.")
            return
        self._add_error(line, col, f"não é possível atribuir {val_type} a {target_type}.")

    def _check_condition(self, cond: Expr) -> None:
        cond_type = self.visit_expr(cond)
        if cond_type not in ("LOGICAL", "UNKNOWN"):
            self._add_error(cond.line, cond.col, f"condição de IF deve ser LOGICAL, obteve {cond_type}.")

    def visit_IfBlock(self, node: IfBlock) -> None:
        self._check_condition(node.cond)
        self._visit_block(node.then_body)
        for branch in node.elseifs:
            self.visit(branch)
        self._visit_block(node.else_body)

    def visit_ElseIfBranch(self, node: ElseIfBranch) -> None:
        self._check_condition(node.cond)
        self._visit_block(node.body)

    def visit_LogicalIf(self, node: LogicalIf) -> None:
        self._check_condition(node.cond)
        self.visit(node.stmt)

    def _check_do_header(self, node: DoLoop | DoBlock) -> None:
        var = self._ensure_symbol(node.var, node.line, node.col)
        if var.dtype != "INTEGER" or var.dims:
            self._add_error(node.line, node.col, f"a variável do ciclo DO '{node.var}' deve ser INTEGER escalar.")
        for bound in (node.start, node.stop, node.step):
            if bound is not None:
                btype = self.visit_expr(bound)
                if btype not in ("INTEGER", "UNKNOWN"):
                    self._add_error(bound.line, bound.col, f"limite de ciclo DO deve ser INTEGER, obteve {btype}.")

    def visit_DoLoop(self, node: DoLoop) -> None:
        self._check_do_header(node)

    def visit_DoBlock(self, node: DoBlock) -> None:
        self._check_do_header(node)
        self._visit_block(node.body)

    def visit_Goto(self, node: Goto) -> None:
        self.current_scope.goto_targets.append((node.target, node.line, node.col))

    def visit_Call(self, node: Call) -> None:
        unit = self.procedures.get(node.name)
        if unit is None or unit.kind != "SUBROUTINE":
            why = "não está definida" if unit is None else "é uma FUNCTION, não se invoca com CALL"
            self._add_error(node.line, node.col, f"CALL inválido: '{node.name}' {why}.")
            for arg in node.args:
                self._visit_allowing_array(arg)
            return
        self._check_args(unit, node.args, node.line, node.col)

    def visit_Read(self, node: Read) -> None:
        for item in node.items:
            if isinstance(item, ArrayOrCall):
                sym = self._ensure_symbol(item.name, item.line, item.col)
                if sym.kind != "ARRAY":
                    self._add_error(item.line, item.col, f"'{item.name}' não é um array.")
                    continue
            self._visit_allowing_array(item)

    def visit_Print(self, node: Print) -> None:
        for item in node.items:
            self._visit_allowing_array(item)

    def visit_Write(self, node: Write) -> None:
        for item in node.items:
            self._visit_allowing_array(item)

    def visit_Continue(self, node: Continue) -> None:
        pass

    def visit_Return(self, node: Return) -> None:
        pass

    def visit_Stop(self, node: Stop) -> None:
        pass

    # ------------------------------------------------------------------
    # Símbolos, subprogramas e expressões
    # ------------------------------------------------------------------

    def _ensure_symbol(self, name: str, line: int, col: int) -> Symbol:
        symbols = self.current_scope.symbols
        if name not in symbols:
            self._add_error(line, col, f"identificador '{name}' não declarado.")
            # Regista-o para não repetir o mesmo erro.
            symbols[name] = Symbol(name, "VAR", self._implicit_dtype(name), line, col)
        return symbols[name]

    def _decl_info(self, unit: ProgramUnit, name: str) -> tuple[str, bool]:
        """(tipo, é_array) de um nome segundo as declarações de `unit`."""
        dtype, is_array = self._implicit_dtype(name), False
        for decl in unit.decls:
            if isinstance(decl, (VarDecl, DimensionDecl)):
                for d in decl.declarators:
                    if d.name == name:
                        is_array = is_array or bool(d.dims)
                        if isinstance(decl, VarDecl):
                            dtype = decl.type_spec.name
        return dtype, is_array

    def _return_type(self, unit: ProgramUnit) -> str:
        if unit.return_type:
            return unit.return_type.name
        return self._decl_info(unit, unit.name)[0]

    def _visit_allowing_array(self, expr: Expr) -> str:
        """Como `visit_expr`, mas aceita o nome de um array inteiro."""
        if isinstance(expr, Var):
            sym = self._ensure_symbol(expr.name, expr.line, expr.col)
            return sym.dtype
        return self.visit_expr(expr)

    def _check_args(self, unit: ProgramUnit, args: list[Expr], line: int, col: int) -> None:
        types = [self._visit_allowing_array(a) for a in args]
        if len(args) != len(unit.params):
            self._add_error(line, col, f"'{unit.name}' espera {len(unit.params)} argumento(s), recebeu {len(args)}.")
            return
        for i, (param, arg, atype) in enumerate(zip(unit.params, args, types), start=1):
            ptype, parray = self._decl_info(unit, param)
            sym = self.current_scope.symbols.get(arg.name) if isinstance(arg, (Var, ArrayOrCall)) else None
            is_array = isinstance(arg, Var) and sym is not None and sym.kind == "ARRAY"
            element = isinstance(arg, ArrayOrCall) and sym is not None and sym.kind == "ARRAY"
            if atype != "UNKNOWN" and atype != ptype:
                self._add_error(arg.line, arg.col, f"argumento {i} de '{unit.name}': esperava {ptype}, recebeu {atype}.")
            elif is_array and not parray or parray and not (is_array or element):
                self._add_error(arg.line, arg.col, f"argumento {i} de '{unit.name}': array e escalar não combinam.")

    def visit_expr(self, expr: Expr) -> str:
        if isinstance(expr, IntLit):
            return "INTEGER"
        if isinstance(expr, RealLit):
            return "REAL"
        if isinstance(expr, LogicalLit):
            return "LOGICAL"
        if isinstance(expr, StringLit):
            return "CHARACTER"
        if isinstance(expr, Var):
            sym = self._ensure_symbol(expr.name, expr.line, expr.col)
            if sym.kind == "ARRAY":
                self._add_error(expr.line, expr.col, f"array '{expr.name}' usado sem índice.")
            return sym.dtype
        if isinstance(expr, UnaryOp):
            op_type = self.visit_expr(expr.operand)
            if expr.op == ".NOT.":
                if op_type not in ("LOGICAL", "UNKNOWN"):
                    self._add_error(expr.line, expr.col, f"operador .NOT. exige LOGICAL, obteve {op_type}.")
                return "LOGICAL"
            if op_type not in (*NUMERIC, "UNKNOWN"):
                self._add_error(expr.line, expr.col, f"operador unário '{expr.op}' exige tipo numérico.")
                return "UNKNOWN"
            return op_type
        if isinstance(expr, BinOp):
            return self._visit_binop(expr)
        if isinstance(expr, ArrayOrCall):
            return self._visit_array_or_call(expr)
        return "UNKNOWN"

    def _visit_binop(self, expr: BinOp) -> str:
        lt = self.visit_expr(expr.left)
        rt = self.visit_expr(expr.right)
        unknown = "UNKNOWN" in (lt, rt)
        numeric = lt in NUMERIC and rt in NUMERIC
        if expr.op in ARITH_OPS:
            if unknown:
                return "UNKNOWN"
            if not numeric:
                self._add_error(expr.line, expr.col, f"operação '{expr.op}' inválida entre {lt} e {rt}.")
                return "UNKNOWN"
            return "REAL" if "REAL" in (lt, rt) else "INTEGER"
        if expr.op == "//":
            if not unknown and not lt == rt == "CHARACTER":
                self._add_error(expr.line, expr.col, "concatenação '//' exige CHARACTER.")
            return "CHARACTER"
        if expr.op in REL_OPS:
            if not unknown and not numeric and not lt == rt == "CHARACTER":
                self._add_error(expr.line, expr.col, f"comparação '{expr.op}' inválida entre {lt} e {rt}.")
            return "LOGICAL"
        if expr.op in LOGIC_BIN_OPS:
            if not unknown and not lt == rt == "LOGICAL":
                self._add_error(expr.line, expr.col, f"operador lógico '{expr.op}' exige LOGICAL.")
            return "LOGICAL"
        return "UNKNOWN"

    def _visit_array_or_call(self, expr: ArrayOrCall) -> str:
        name = expr.name
        sym = self.current_scope.symbols.get(name)

        if sym is not None and sym.kind == "ARRAY":
            for arg in expr.args:
                itype = self.visit_expr(arg)
                if itype not in ("INTEGER", "UNKNOWN"):
                    self._add_error(arg.line, arg.col, f"índice de '{name}' deve ser INTEGER.")
            if len(expr.args) != len(sym.dims):
                self._add_error(expr.line, expr.col, f"array '{name}' tem {len(sym.dims)} dimensão(ões), recebeu {len(expr.args)}.")
            return sym.dtype

        unit = self.procedures.get(name)
        if unit is not None and unit.kind == "FUNCTION":
            self._check_args(unit, expr.args, expr.line, expr.col)
            rtype = self._return_type(unit)
            if sym is not None and sym.dtype != rtype:
                self._add_error(expr.line, expr.col, f"'{name}' declarado como {sym.dtype}, mas a função devolve {rtype}.")
            return rtype

        types = [self.visit_expr(a) for a in expr.args]
        if name in INTRINSICS:
            low, high, result = INTRINSICS[name]
            if not low <= len(types) <= high:
                self._add_error(expr.line, expr.col, f"número de argumentos errado em '{name}'.")
            if any(t not in (*NUMERIC, "UNKNOWN") for t in types):
                self._add_error(expr.line, expr.col, f"'{name}' exige argumentos numéricos.")
                return "UNKNOWN"
            return result or ("REAL" if "REAL" in types else "INTEGER")

        self._add_error(expr.line, expr.col, f"'{name}' não é um array nem uma função conhecida.")
        return "UNKNOWN"


def analyze_semantics(program: Program) -> SemanticResult:
    """Ponto de entrada da análise semântica."""
    return SemanticAnalyzer().analyze(program)