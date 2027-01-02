"""Analisador semântico para Fortran 77 (Fase 3).

Percorre a AST produzida por `src/parser.py` com `NodeVisitor`: constrói a
tabela de símbolos (`src/symbol_table.py`), valida tipos, labels, ciclos DO,
arrays unidimensionais, constantes PARAMETER, chamadas a subprogramas e gera
as anotações necessárias para a Fase 4 (geração de código EWVM).

Decisões de projeto:
- Declaração explícita obrigatória em todas as unidades (mesmo sem IMPLICIT NONE).
- Ciclos `DO label` terminam obrigatoriamente em `CONTINUE` (requisito do enunciado).
- `DOUBLE PRECISION` é tratado como tipo numérico equivalente a `REAL`.
- Arrays são estritamente unidimensionais (`lower <= upper`, 1-based por omissão).
- Anotações guardadas em `SemanticAnnotations` (indexadas por `id(nó)`), sem
  mutar as dataclasses de `src/ast_nodes.py`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from src.ast_nodes import (
    ASTNode,
    ArrayOrCall,
    Assign,
    BinOp,
    Call,
    Continue,
    Declarator,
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
    NodeVisitor,
    ParameterDecl,
    Print,
    Program,
    ProgramUnit,
    Read,
    RealLit,
    Return,
    Stmt,
    Stop,
    StringLit,
    UnaryOp,
    Var,
    VarDecl,
    Write,
)
from src.symbol_table import ProcedureInfo, Symbol, SymbolTable, UnitScope


@dataclass
class SemanticError:
    """Erro ou aviso produzido durante a análise semântica."""

    line: int
    col: int
    message: str
    severity: str = "ERROR"  # "ERROR" | "WARNING"

    def __str__(self) -> str:
        prefix = "Erro semântico" if self.severity == "ERROR" else "Aviso semântico"
        return f"{prefix} (linha {self.line}, coluna {self.col}): {self.message}"

    @property
    def column(self) -> int:
        """Alias de compatibilidade com `LexError` e `SyntaxErrorInfo`."""
        return self.col


@dataclass
class SemanticAnnotations:
    """Anotações produzidas pela Fase 3 para consumo direto na Fase 4 (EWVM).

    Todas as chaves são `id(node)` dos nós da AST original, preservando a
    imutabilidade da árvore construída na Fase 2.
    """

    # id(expr) -> "INTEGER" | "REAL" | "LOGICAL" | "CHARACTER" | "UNKNOWN"
    expr_types: dict[int, str] = field(default_factory=dict)
    # id(ArrayOrCall) -> ("ARRAY", Symbol) | ("FUNCTION", ProcedureInfo) | ("INTRINSIC", None)
    resolved_calls: dict[int, tuple[str, Optional[Symbol | ProcedureInfo]]] = field(
        default_factory=dict
    )
    # id(node) -> Symbol resolvido (para Var, alvo de Assign/Read e variável de DO)
    resolved_symbols: dict[int, Symbol] = field(default_factory=dict)
    # id(expr) -> (tipo_origem, tipo_destino), ex.: ("INTEGER", "REAL") ou ("REAL", "INTEGER")
    implicit_conversions: dict[int, tuple[str, str]] = field(default_factory=dict)

    def get_expr_type(self, node: ASTNode) -> Optional[str]:
        """Devolve o tipo anotado para a expressão `node`, ou None."""
        return self.expr_types.get(id(node))

    def get_resolved_call(
        self, node: ArrayOrCall
    ) -> Optional[tuple[str, Optional[Symbol | ProcedureInfo]]]:
        """Devolve `(categoria, alvo)` para um nó `ArrayOrCall`, ou None."""
        return self.resolved_calls.get(id(node))

    def get_symbol(self, node: ASTNode) -> Optional[Symbol]:
        """Devolve o `Symbol` resolvido para `node`, ou None."""
        return self.resolved_symbols.get(id(node))

    def get_conversion(self, node: Expr) -> Optional[tuple[str, str]]:
        """Devolve `(origem, destino)` se `node` requer conversão implícita, ou None."""
        return self.implicit_conversions.get(id(node))


@dataclass
class SemanticResult:
    """Resultado completo da análise semântica."""

    ok: bool
    errors: list[SemanticError] = field(default_factory=list)
    warnings: list[SemanticError] = field(default_factory=list)
    scopes: dict[str, UnitScope] = field(default_factory=dict)
    procedures: dict[str, ProcedureInfo] = field(default_factory=dict)
    annotations: SemanticAnnotations = field(default_factory=SemanticAnnotations)


ARITH_OPS = {"+", "-", "*", "/", "**"}
REL_OPS = {".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE."}
LOGIC_BIN_OPS = {".AND.", ".OR.", ".EQV.", ".NEQV."}
NUMERIC = ("INTEGER", "REAL")

# nome -> (mínimo de args, máximo de args, tipo de retorno; None = tipo promovido dos args)
INTRINSICS: dict[str, tuple[int, int, Optional[str]]] = {
    "MOD": (2, 2, None),
    "ABS": (1, 1, None),
    "MAX": (2, 99, None),
    "MIN": (2, 99, None),
    "SQRT": (1, 1, "REAL"),
    "INT": (1, 1, "INTEGER"),
    "INTEGER": (1, 1, "INTEGER"),
    "REAL": (1, 1, "REAL"),
    "FLOAT": (1, 1, "REAL"),
    "SIN": (1, 1, "REAL"),
    "COS": (1, 1, "REAL"),
}


def _normalize_dtype(type_name: str) -> str:
    """Normaliza `DOUBLE PRECISION` para `REAL` na verificação de tipos."""
    if type_name == "DOUBLE PRECISION":
        return "REAL"
    return type_name


class SemanticAnalyzer(NodeVisitor):
    """Verificador semântico baseado em `NodeVisitor` (sem estado global)."""

    def __init__(self) -> None:
        self.errors: list[SemanticError] = []
        self.warnings: list[SemanticError] = []
        self.symtab = SymbolTable()
        self.annotations = SemanticAnnotations()
        self.current_scope: Optional[UnitScope] = None

    def _add_error(self, line: int, col: int, msg: str) -> None:
        self.errors.append(SemanticError(line, col, msg, "ERROR"))

    def _add_warning(self, line: int, col: int, msg: str) -> None:
        self.warnings.append(SemanticError(line, col, msg, "WARNING"))

    @staticmethod
    def _implicit_dtype(name: str) -> str:
        """Regra clássica I-N (usada apenas como fallback para cabeçalhos sem tipo)."""
        return "INTEGER" if name and name[0] in "IJKLMN" else "REAL"

    def analyze(self, program: Program) -> SemanticResult:
        """Executa a análise semântica em duas passagens sobre `program`."""
        self.errors.clear()
        self.warnings.clear()
        self.symtab = SymbolTable()
        self.annotations = SemanticAnnotations()
        self.current_scope = None

        # 1.ª passagem: recolher subprogramas globais e detetar unidades duplicadas.
        seen_units: set[str] = set()
        for unit in program.units:
            if unit.name in seen_units:
                self._add_error(
                    unit.line,
                    unit.col,
                    f"unidade '{unit.name}' definida mais do que uma vez.",
                )
            seen_units.add(unit.name)

            if unit.kind in ("SUBROUTINE", "FUNCTION"):
                param_types = {p: self._decl_info(unit, p) for p in unit.params}
                ret_type = self._return_type(unit) if unit.kind == "FUNCTION" else None
                self.symtab.add_procedure(
                    ProcedureInfo(
                        name=unit.name,
                        kind=unit.kind,
                        params=list(unit.params),
                        param_types=param_types,
                        return_type=ret_type,
                        line=unit.line,
                        col=unit.col,
                    )
                )

        # 2.ª passagem: validar cada unidade de programa e preencher anotações.
        self.visit(program)

        return SemanticResult(
            ok=not self.errors,
            errors=list(self.errors),
            warnings=list(self.warnings),
            scopes=dict(self.symtab.scopes),
            procedures=dict(self.symtab.procedures),
            annotations=self.annotations,
        )

    # ------------------------------------------------------------------
    # Utilitários de labels e avaliação de constantes
    # ------------------------------------------------------------------

    def _register_label(self, label: Optional[int], line: int, col: int) -> None:
        """Regista um label na unidade atual, reportando duplicados."""
        if label is None or self.current_scope is None:
            return
        labels = self.current_scope.defined_labels
        if label in labels:
            self._add_error(
                line,
                col,
                f"label {label} duplicado (já definido na linha {labels[label]}).",
            )
        else:
            labels[label] = line
            self.current_scope.label_blocks[label] = self._block_path

    def _enter_block(self) -> None:
        self._block_count += 1
        self._block_path += (self._block_count,)

    def _leave_block(self) -> None:
        self._block_path = self._block_path[:-1]

    def _eval_const(self, expr: Expr) -> Optional[int | float | bool | str]:
        """Avalia uma expressão constante em tempo de compilação (ou None)."""
        if isinstance(expr, (IntLit, RealLit, LogicalLit, StringLit)):
            return expr.value
        if isinstance(expr, Var) and self.current_scope is not None:
            sym = self.current_scope.lookup(expr.name)
            if sym is not None and sym.is_param:
                return sym.const_value
            return None
        if isinstance(expr, UnaryOp):
            val = self._eval_const(expr.operand)
            if val is None:
                return None
            if expr.op == "+" and isinstance(val, (int, float)) and not isinstance(val, bool):
                return +val
            if expr.op == "-" and isinstance(val, (int, float)) and not isinstance(val, bool):
                return -val
            if expr.op == ".NOT." and isinstance(val, bool):
                return not val
            return None
        if isinstance(expr, BinOp):
            lv = self._eval_const(expr.left)
            rv = self._eval_const(expr.right)
            if lv is None or rv is None:
                return None
            if isinstance(lv, bool) or isinstance(rv, bool):
                return None
            if isinstance(lv, (int, float)) and isinstance(rv, (int, float)):
                if expr.op == "+":
                    return lv + rv
                if expr.op == "-":
                    return lv - rv
                if expr.op == "*":
                    return lv * rv
                if expr.op == "/":
                    if rv == 0:
                        return None
                    if isinstance(lv, int) and isinstance(rv, int):
                        return int(lv / rv)  # truncagem em direção a zero (F77)
                    return lv / rv
                if expr.op == "**":
                    try:
                        return lv ** rv
                    except (ZeroDivisionError, OverflowError, ValueError):
                        return None
        return None

    # ------------------------------------------------------------------
    # Unidades, blocos e controlo de fluxo
    # ------------------------------------------------------------------

    def visit_Program(self, node: Program) -> None:
        for unit in node.units:
            self.visit(unit)

    def visit_ProgramUnit(self, node: ProgramUnit) -> None:
        scope = UnitScope(kind=node.kind, name=node.name)
        self.symtab.add_scope(scope)
        self.current_scope = scope
        self._block_path: tuple[int, ...] = ()
        self._block_count = 0
        self._do_vars: list[str] = []  # variaveis dos ciclos DO abertos

        for param in node.params:
            if scope.lookup(param) is not None:
                self._add_error(
                    node.line,
                    node.col,
                    f"parâmetro formal '{param}' duplicado em '{node.name}'.",
                )
            else:
                scope.define(
                    Symbol(
                        name=param,
                        kind="PARAM",
                        dtype=self._implicit_dtype(param),
                        line=node.line,
                        col=node.col,
                        is_arg=True,
                        typed=False,
                    )
                )

        if node.kind == "FUNCTION":
            has_header_type = node.return_type is not None
            scope.define(
                Symbol(
                    name=node.name,
                    kind="FUNCTION",
                    dtype=self._return_type(node),
                    line=node.line,
                    col=node.col,
                    typed=has_header_type,
                )
            )

        for decl in node.decls:
            self.visit(decl)

        self._visit_block(node.body)
        self._register_label(node.end_label, node.line, node.col)

        for target, line, col, origem in scope.goto_targets:
            if target not in scope.defined_labels:
                self._add_error(line, col, f"GOTO para label inexistente {target}.")
                continue
            destino = scope.label_blocks[target]
            if origem[: len(destino)] != destino:
                self._add_error(line, col, f"GOTO {target} salta para dentro de um bloco IF ou DO.")

        if node.kind == "FUNCTION" and not scope.assigned_return:
            self._add_error(
                node.line,
                node.col,
                f"a função '{node.name}' nunca atribui um valor de retorno ao seu nome.",
            )

        self.current_scope = None

    def _visit_block(self, stmts: list[Stmt]) -> None:
        """Visita uma lista de instruções e emparelha cada DO com o seu CONTINUE."""
        self._enter_block()
        open_dos: list[DoLoop] = []
        for stmt in stmts:
            self._register_label(stmt.label, stmt.line, stmt.col)
            self.visit(stmt)

            if stmt.label is not None and any(d.end_label == stmt.label for d in open_dos):
                if not isinstance(stmt, Continue):
                    self._add_error(
                        stmt.line,
                        stmt.col,
                        f"o ciclo DO {stmt.label} tem de terminar num CONTINUE (restrição do subconjunto).",
                    )
                if open_dos[-1].end_label != stmt.label:
                    self._add_error(
                        stmt.line,
                        stmt.col,
                        f"ciclos DO mal aninhados no label {stmt.label}.",
                    )
                for d in open_dos:
                    if d.end_label == stmt.label:
                        self._leave_block()  # fim do corpo do DO
                        self._do_vars.pop()
                open_dos = [d for d in open_dos if d.end_label != stmt.label]

            if isinstance(stmt, DoLoop):
                open_dos.append(stmt)
                self._enter_block()  # corpo do DO com label
                self._do_vars.append(stmt.var)

        for do in open_dos:
            self._add_error(
                do.line,
                do.col,
                f"ciclo DO sem 'CONTINUE' com o label {do.end_label} depois dele, no mesmo bloco.",
            )
            self._leave_block()
            self._do_vars.pop()
        self._leave_block()

    # ------------------------------------------------------------------
    # Declarações
    # ------------------------------------------------------------------

    def visit_ImplicitNone(self, node: ImplicitNone) -> None:
        # Declaração explícita já é obrigatória em todas as unidades; aceite como no-op.
        pass

    def _validate_dims(self, decl: Declarator) -> list[tuple[int, int]]:
        """Valida dimensões de array (1D obrigatório, lower <= upper) e devolve [(lower, upper)]."""
        if len(decl.dims) > 1:
            self._add_error(
                decl.line,
                decl.col,
                f"array '{decl.name}' tem {len(decl.dims)} dimensões; apenas arrays unidimensionais são suportados.",
            )
        dims: list[tuple[int, int]] = []
        for d in decl.dims:
            lower = d.lower if d.lower is not None else 1
            upper = d.upper
            if isinstance(upper, str):
                upper = self._resolve_bound(decl, upper)
            if upper is not None and lower > upper:
                self._add_error(
                    d.line,
                    d.col,
                    f"limites inválidos no array '{decl.name}': limite inferior ({lower}) > limite superior ({upper}).",
                )
            dims.append((lower, upper))
        return dims

    def _resolve_bound(self, decl: Declarator, name: str) -> Optional[int]:
        """Limite dado por um nome: constante PARAMETER ou array ajustável (devolve None)."""
        assert self.current_scope is not None
        bound = self.current_scope.lookup(name)
        if bound is not None and bound.is_param and type(bound.const_value) is int:
            return bound.const_value
        array = self.current_scope.lookup(decl.name)
        if (
            array is not None and array.is_arg
            and bound is not None and bound.is_arg
            and bound.dtype == "INTEGER" and not bound.dims
        ):
            return None  # o tamanho só é conhecido por quem chama
        self._add_error(
            decl.line,
            decl.col,
            f"dimensão '{name}' do array '{decl.name}' inválida: use uma constante, "
            "ou um argumento INTEGER se o array também for argumento.",
        )
        return None

    def _check_shadowing(self, name: str, line: int, col: int) -> None:
        """Emite aviso se uma declaração local sombreia intrínseca ou subprograma."""
        assert self.current_scope is not None
        if name in INTRINSICS:
            self._add_warning(
                line,
                col,
                f"declaração local '{name}' sombreia a função intrínseca '{name}'.",
            )
            return
        proc = self.symtab.get_procedure(name)
        if proc is not None and name != self.current_scope.name:
            if proc.kind == "SUBROUTINE":
                self._add_warning(
                    line,
                    col,
                    f"declaração local '{name}' sombreia a subrotina '{name}'.",
                )

    def visit_VarDecl(self, node: VarDecl) -> None:
        dtype = _normalize_dtype(node.type_spec.name)
        for decl in node.declarators:
            self._register_declarator(decl, dtype)

    def visit_DimensionDecl(self, node: DimensionDecl) -> None:
        assert self.current_scope is not None
        for decl in node.declarators:
            dims = self._validate_dims(decl)
            sym = self.current_scope.lookup(decl.name)
            if sym is None:
                self._check_shadowing(decl.name, decl.line, decl.col)
                self.current_scope.define(
                    Symbol(
                        name=decl.name,
                        kind="ARRAY",
                        dtype=self._implicit_dtype(decl.name),
                        line=decl.line,
                        col=decl.col,
                        dims=dims,
                        typed=False,
                    )
                )
            elif sym.dims:
                self._add_error(
                    decl.line,
                    decl.col,
                    f"array '{decl.name}' dimensionado duas vezes.",
                )
            elif sym.is_param:
                self._add_error(
                    decl.line,
                    decl.col,
                    f"constante PARAMETER '{decl.name}' não pode ser dimensionada como array.",
                )
            else:
                sym.kind = "ARRAY"
                sym.dims = dims

    def _register_declarator(self, decl: Declarator, dtype: str) -> None:
        assert self.current_scope is not None
        dims = self._validate_dims(decl) if decl.dims else []
        sym = self.current_scope.lookup(decl.name)

        if sym is None:
            self._check_shadowing(decl.name, decl.line, decl.col)
            kind = "ARRAY" if dims else "VAR"
            self.current_scope.define(
                Symbol(
                    name=decl.name,
                    kind=kind,
                    dtype=dtype,
                    line=decl.line,
                    col=decl.col,
                    dims=dims,
                    typed=True,
                )
            )
            return

        if not sym.typed and sym.kind == "PARAM":
            sym.dtype = dtype
            sym.typed = True
            if dims:
                sym.kind = "ARRAY"
                sym.dims = dims
        elif not sym.typed and sym.kind == "ARRAY" and not dims:
            sym.dtype = dtype
            sym.typed = True
        elif not sym.typed and sym.kind == "FUNCTION" and not dims:
            sym.dtype = dtype
            sym.typed = True
        else:
            self._add_error(
                decl.line,
                decl.col,
                f"identificador '{decl.name}' redeclarado (já declarado na linha {sym.line}).",
            )

    def visit_ParameterDecl(self, node: ParameterDecl) -> None:
        assert self.current_scope is not None
        for item in node.items:
            val_type = self.visit_expr(item.value)
            const_val = self._eval_const(item.value)
            sym = self.current_scope.lookup(item.name)

            if sym is not None and (sym.is_param or sym.dims or sym.is_arg):
                self._add_error(
                    item.line,
                    item.col,
                    f"identificador '{item.name}' redeclarado (já declarado na linha {sym.line}).",
                )
            else:
                if sym is not None:
                    self._check_assign_types(sym.dtype, val_type, item.line, item.col, item.value)
                    dtype = sym.dtype
                else:
                    self._check_shadowing(item.name, item.line, item.col)
                    dtype = val_type

                self.current_scope.define(
                    Symbol(
                        name=item.name,
                        kind="CONSTANT",
                        dtype=dtype,
                        line=item.line,
                        col=item.col,
                        is_param=True,
                        typed=True,
                        const_value=const_val,
                    )
                )

    # ------------------------------------------------------------------
    # Instruções executáveis
    # ------------------------------------------------------------------

    def visit_Assign(self, node: Assign) -> None:
        assert self.current_scope is not None
        val_type = self.visit_expr(node.value)
        target = node.target

        if isinstance(target, ArrayOrCall):
            sym = self._ensure_symbol(target.name, target.line, target.col)
            if sym.dtype == "UNKNOWN":
                return
            if sym.kind != "ARRAY":
                self._add_error(target.line, target.col, f"'{target.name}' não é um array.")
                return
            target_type = self.visit_expr(target)
            self.annotations.resolved_symbols[id(target)] = sym
        else:
            assert isinstance(target, Var)
            self._check_do_var(target.name, node.line, node.col)
            proc = self.symtab.get_procedure(target.name)
            if proc is not None and target.name != self.current_scope.name:
                self._add_error(
                    node.line,
                    node.col,
                    f"não é permitido atribuir ao nome do subprograma '{target.name}' fora do seu corpo.",
                )
                return

            sym = self._ensure_symbol(target.name, target.line, target.col)
            self.annotations.resolved_symbols[id(target)] = sym
            self.annotations.expr_types[id(target)] = sym.dtype
            if sym.kind == "ARRAY":
                self._add_error(target.line, target.col, f"array '{target.name}' usado sem índice.")
                return
            target_type = sym.dtype

            if self.current_scope.kind == "FUNCTION" and target.name == self.current_scope.name:
                self.current_scope.assigned_return = True

        if sym.is_param:
            self._add_error(
                node.line,
                node.col,
                f"não é permitido atribuir a uma constante PARAMETER: '{sym.name}'.",
            )
            return

        self._check_assign_types(target_type, val_type, node.line, node.col, node.value)

    def _check_assign_types(
        self,
        target_type: str,
        val_type: str,
        line: int,
        col: int,
        value_node: Optional[Expr] = None,
    ) -> None:
        if "UNKNOWN" in (target_type, val_type) or target_type == val_type:
            return
        if target_type == "REAL" and val_type == "INTEGER":
            if value_node is not None:
                self.annotations.implicit_conversions[id(value_node)] = ("INTEGER", "REAL")
            return
        if target_type == "INTEGER" and val_type == "REAL":
            if value_node is not None:
                self.annotations.implicit_conversions[id(value_node)] = ("REAL", "INTEGER")
            self._add_warning(
                line,
                col,
                "conversão implícita de REAL para INTEGER (possível perda de precisão por truncagem).",
            )
            return
        self._add_error(line, col, f"não é possível atribuir {val_type} a {target_type}.")

    def _check_condition(self, cond: Expr) -> None:
        cond_type = self.visit_expr(cond)
        if cond_type not in ("LOGICAL", "UNKNOWN"):
            self._add_error(
                cond.line,
                cond.col,
                f"condição de IF deve ser LOGICAL, obteve {cond_type}.",
            )

    def visit_IfBlock(self, node: IfBlock) -> None:
        self._check_condition(node.cond)
        self._visit_block(node.then_body)
        for branch in node.elseifs:
            self._register_label(branch.label, branch.line, branch.col)
            self.visit(branch)
        if node.else_label is not None:
            self._register_label(node.else_label, node.line, node.col)
        self._visit_block(node.else_body)
        if node.endif_label is not None:
            self._register_label(node.endif_label, node.line, node.col)

    def visit_ElseIfBranch(self, node: ElseIfBranch) -> None:
        self._check_condition(node.cond)
        self._visit_block(node.body)

    def visit_LogicalIf(self, node: LogicalIf) -> None:
        self._check_condition(node.cond)
        self.visit(node.stmt)

    def _check_do_var(self, name: str, line: int, col: int) -> None:
        if name in self._do_vars:
            self._add_error(
                line, col, f"a variável '{name}' controla um ciclo DO e não pode ser alterada dentro dele."
            )

    def _check_do_header(self, node: DoLoop | DoBlock) -> None:
        var = self._ensure_symbol(node.var, node.line, node.col)
        self.annotations.resolved_symbols[id(node)] = var
        self._check_do_var(node.var, node.line, node.col)
        if var.is_param:
            self._add_error(
                node.line,
                node.col,
                f"constante PARAMETER '{node.var}' não pode ser variável de controlo de ciclo DO.",
            )
        elif var.dtype != "UNKNOWN" and (var.dtype != "INTEGER" or var.dims):
            self._add_error(
                node.line,
                node.col,
                f"a variável do ciclo DO '{node.var}' deve ser INTEGER escalar.",
            )

        for bound in (node.start, node.stop, node.step):
            if bound is not None:
                btype = self.visit_expr(bound)
                if btype not in ("INTEGER", "UNKNOWN"):
                    self._add_error(
                        bound.line,
                        bound.col,
                        f"limite de ciclo DO deve ser INTEGER, obteve {btype}.",
                    )

    def visit_DoLoop(self, node: DoLoop) -> None:
        self._check_do_header(node)

    def visit_DoBlock(self, node: DoBlock) -> None:
        self._check_do_header(node)
        self._enter_block()
        self._do_vars.append(node.var)
        self._visit_block(node.body)
        self._do_vars.pop()
        if node.enddo_label is not None:
            self._register_label(node.enddo_label, node.line, node.col)
        self._leave_block()

    def visit_Goto(self, node: Goto) -> None:
        assert self.current_scope is not None
        self.current_scope.goto_targets.append((node.target, node.line, node.col, self._block_path))

    def visit_Call(self, node: Call) -> None:
        proc = self.symtab.get_procedure(node.name)
        if proc is None or proc.kind != "SUBROUTINE":
            why = "não está definida" if proc is None else "é uma FUNCTION, não se invoca com CALL"
            self._add_error(node.line, node.col, f"CALL inválido: '{node.name}' {why}.")
            for arg in node.args:
                self._visit_allowing_array(arg)
            return
        self._check_args(proc, node.args, node.line, node.col)

    def visit_Read(self, node: Read) -> None:
        for item in node.items:
            if isinstance(item, ArrayOrCall):
                sym = self._ensure_symbol(item.name, item.line, item.col)
                if sym.dtype != "UNKNOWN":
                    if sym.kind != "ARRAY":
                        self._add_error(item.line, item.col, f"'{item.name}' não é um array.")
                    else:
                        self.visit_expr(item)
                        self.annotations.resolved_symbols[id(item)] = sym
            elif isinstance(item, Var):
                sym = self._ensure_symbol(item.name, item.line, item.col)
                self.annotations.resolved_symbols[id(item)] = sym
                self.annotations.expr_types[id(item)] = sym.dtype
                self._check_do_var(item.name, item.line, item.col)
                if sym.is_param:
                    self._add_error(
                        item.line,
                        item.col,
                        f"não é permitido ler (READ) para a constante PARAMETER '{sym.name}'.",
                    )

    def visit_Print(self, node: Print) -> None:
        for item in node.items:
            self._visit_allowing_array(item)

    def visit_Write(self, node: Write) -> None:
        for item in node.items:
            self._visit_allowing_array(item)

    def visit_Continue(self, node: Continue) -> None:
        pass

    def visit_Return(self, node: Return) -> None:
        assert self.current_scope is not None
        if self.current_scope.kind == "PROGRAM":
            self._add_warning(
                node.line,
                node.col,
                "instrução RETURN no programa principal (use STOP ou END).",
            )

    def visit_Stop(self, node: Stop) -> None:
        pass

    # ------------------------------------------------------------------
    # Símbolos, subprogramas e expressões
    # ------------------------------------------------------------------

    def _ensure_symbol(self, name: str, line: int, col: int) -> Symbol:
        """Obtém o símbolo no âmbito atual ou regista-o como UNKNOWN (sem cascatas)."""
        assert self.current_scope is not None
        sym = self.current_scope.lookup(name)
        if sym is None:
            self._add_error(line, col, f"identificador '{name}' não declarado.")
            sym = Symbol(name=name, kind="VAR", dtype="UNKNOWN", line=line, col=col, typed=False)
            self.current_scope.define(sym)
        return sym

    def _decl_info(self, unit: ProgramUnit, name: str) -> tuple[str, bool]:
        """Devolve `(dtype, is_array)` de um nome segundo as declarações de `unit`."""
        dtype, is_array = self._implicit_dtype(name), False
        for decl in unit.decls:
            if isinstance(decl, (VarDecl, DimensionDecl)):
                for d in decl.declarators:
                    if d.name == name:
                        is_array = is_array or bool(d.dims)
                        if isinstance(decl, VarDecl):
                            dtype = _normalize_dtype(decl.type_spec.name)
        return dtype, is_array

    def _return_type(self, unit: ProgramUnit) -> str:
        if unit.return_type is not None:
            return _normalize_dtype(unit.return_type.name)
        return self._decl_info(unit, unit.name)[0]

    def _visit_allowing_array(self, expr: Expr) -> str:
        """Como `visit_expr`, mas aceita o nome de um array inteiro (I/O e argumentos)."""
        if isinstance(expr, Var):
            sym = self._ensure_symbol(expr.name, expr.line, expr.col)
            self.annotations.resolved_symbols[id(expr)] = sym
            self.annotations.expr_types[id(expr)] = sym.dtype
            return sym.dtype
        return self.visit_expr(expr)

    def _check_args(self, proc: ProcedureInfo, args: list[Expr], line: int, col: int) -> None:
        assert self.current_scope is not None
        types = [self._visit_allowing_array(a) for a in args]
        if len(args) != len(proc.params):
            self._add_error(
                line,
                col,
                f"'{proc.name}' espera {len(proc.params)} argumento(s), recebeu {len(args)}.",
            )
            return

        for i, (param, arg, atype) in enumerate(zip(proc.params, args, types), start=1):
            ptype, parray = proc.param_types[param]
            sym = self.current_scope.lookup(arg.name) if isinstance(arg, (Var, ArrayOrCall)) else None
            is_array = isinstance(arg, Var) and sym is not None and sym.kind == "ARRAY"
            is_element = isinstance(arg, ArrayOrCall) and sym is not None and sym.kind == "ARRAY"
            if atype != "UNKNOWN":
                if atype != ptype:
                    self._add_error(
                        arg.line,
                        arg.col,
                        f"argumento {i} de '{proc.name}': esperava {ptype}, recebeu {atype}.",
                    )
                elif (is_array and not parray) or (parray and not (is_array or is_element)):
                    self._add_error(
                        arg.line,
                        arg.col,
                        f"argumento {i} de '{proc.name}': array e escalar não combinam.",
                    )

    def visit_expr(self, expr: Expr) -> str:
        """Valida `expr`, regista o tipo em `annotations.expr_types` e devolve-o."""
        dtype = self._eval_expr_type(expr)
        self.annotations.expr_types[id(expr)] = dtype
        return dtype

    def _eval_expr_type(self, expr: Expr) -> str:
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
            self.annotations.resolved_symbols[id(expr)] = sym
            if sym.kind == "ARRAY":
                self._add_error(expr.line, expr.col, f"array '{expr.name}' usado sem índice.")
                return "UNKNOWN"
            return sym.dtype
        if isinstance(expr, UnaryOp):
            op_type = self.visit_expr(expr.operand)
            if op_type == "UNKNOWN":
                return "UNKNOWN"
            if expr.op == ".NOT.":
                if op_type != "LOGICAL":
                    self._add_error(
                        expr.line,
                        expr.col,
                        f"operador .NOT. exige LOGICAL, obteve {op_type}.",
                    )
                    return "UNKNOWN"
                return "LOGICAL"
            if op_type not in NUMERIC:
                self._add_error(
                    expr.line,
                    expr.col,
                    f"operador unário '{expr.op}' exige tipo numérico, obteve {op_type}.",
                )
                return "UNKNOWN"
            return op_type
        if isinstance(expr, BinOp):
            return self._visit_binop(expr)
        if isinstance(expr, ArrayOrCall):
            return self._visit_array_or_call(expr)
        return "UNKNOWN"

    def _mark_mixed_numeric_promotion(self, left: Expr, right: Expr, lt: str, rt: str) -> None:
        """Anota a conversão implícita INTEGER -> REAL quando os operandos são mistos."""
        if lt == "INTEGER" and rt == "REAL":
            self.annotations.implicit_conversions[id(left)] = ("INTEGER", "REAL")
        elif lt == "REAL" and rt == "INTEGER":
            self.annotations.implicit_conversions[id(right)] = ("INTEGER", "REAL")

    def _visit_binop(self, expr: BinOp) -> str:
        lt = self.visit_expr(expr.left)
        rt = self.visit_expr(expr.right)
        unknown = "UNKNOWN" in (lt, rt)
        numeric = lt in NUMERIC and rt in NUMERIC

        if expr.op in ARITH_OPS:
            if unknown:
                return "UNKNOWN"
            if not numeric:
                self._add_error(
                    expr.line,
                    expr.col,
                    f"operação '{expr.op}' inválida entre {lt} e {rt}.",
                )
                return "UNKNOWN"
            if expr.op == "/":
                rval = self._eval_const(expr.right)
                if rval is not None and not isinstance(rval, bool) and rval == 0:
                    self._add_warning(expr.line, expr.col, "divisão por constante zero.")
            self._mark_mixed_numeric_promotion(expr.left, expr.right, lt, rt)
            return "REAL" if "REAL" in (lt, rt) else "INTEGER"

        if expr.op == "//":
            if unknown:
                return "UNKNOWN"
            if not (lt == rt == "CHARACTER"):
                self._add_error(expr.line, expr.col, "concatenação '//' exige CHARACTER.")
                return "UNKNOWN"
            return "CHARACTER"

        if expr.op in REL_OPS:
            if unknown:
                return "UNKNOWN"
            if not numeric and not (lt == rt == "CHARACTER"):
                self._add_error(
                    expr.line,
                    expr.col,
                    f"comparação '{expr.op}' inválida entre {lt} e {rt}.",
                )
                return "UNKNOWN"
            if numeric:
                self._mark_mixed_numeric_promotion(expr.left, expr.right, lt, rt)
            return "LOGICAL"

        if expr.op in LOGIC_BIN_OPS:
            if unknown:
                return "UNKNOWN"
            if not (lt == rt == "LOGICAL"):
                self._add_error(
                    expr.line,
                    expr.col,
                    f"operador lógico '{expr.op}' exige LOGICAL, obteve {lt} e {rt}.",
                )
                return "UNKNOWN"
            return "LOGICAL"

        return "UNKNOWN"

    def _visit_array_or_call(self, expr: ArrayOrCall) -> str:
        assert self.current_scope is not None
        name = expr.name
        sym = self.current_scope.lookup(name)

        # 1. Acesso a array local
        if sym is not None and sym.kind == "ARRAY":
            self.annotations.resolved_calls[id(expr)] = ("ARRAY", sym)
            self.annotations.resolved_symbols[id(expr)] = sym
            for i, arg in enumerate(expr.args):
                itype = self.visit_expr(arg)
                if itype not in ("INTEGER", "UNKNOWN"):
                    self._add_error(arg.line, arg.col, f"índice de '{name}' deve ser INTEGER.")
                elif i < len(sym.dims):
                    idx_val = self._eval_const(arg)
                    if isinstance(idx_val, int) and not isinstance(idx_val, bool):
                        lower, upper = sym.dims[i]
                        if idx_val < lower or (upper is not None and idx_val > upper):
                            self._add_error(
                                arg.line,
                                arg.col,
                                f"índice constante {idx_val} fora dos limites [{lower}:{upper if upper is not None else '*'}] do array '{name}'.",
                            )
            if len(expr.args) != len(sym.dims):
                self._add_error(
                    expr.line,
                    expr.col,
                    f"array '{name}' tem {len(sym.dims)} dimensão(ões), recebeu {len(expr.args)}.",
                )
            return sym.dtype

        # 2. Chamada a subprograma definido no programa
        proc = self.symtab.get_procedure(name)
        if proc is not None:
            if proc.kind == "SUBROUTINE":
                self._add_error(
                    expr.line,
                    expr.col,
                    f"'{name}' é uma SUBROUTINE e não pode ser usada numa expressão (use CALL).",
                )
                return "UNKNOWN"
            self.annotations.resolved_calls[id(expr)] = ("FUNCTION", proc)
            self._check_args(proc, expr.args, expr.line, expr.col)
            rtype = proc.return_type or "UNKNOWN"
            if sym is not None and sym.dtype not in ("UNKNOWN", rtype):
                self._add_error(
                    expr.line,
                    expr.col,
                    f"'{name}' declarado como {sym.dtype}, mas a função devolve {rtype}.",
                )
            return rtype

        # 3. Chamada a função intrínseca
        if name in INTRINSICS:
            self.annotations.resolved_calls[id(expr)] = ("INTRINSIC", None)
            types = [self.visit_expr(a) for a in expr.args]
            low, high, result = INTRINSICS[name]
            if not (low <= len(types) <= high):
                self._add_error(
                    expr.line,
                    expr.col,
                    f"número de argumentos errado em '{name}' (esperava entre {low} e {high}, recebeu {len(types)}).",
                )
            if any(t not in (*NUMERIC, "UNKNOWN") for t in types):
                self._add_error(expr.line, expr.col, f"'{name}' exige argumentos numéricos.")
                return "UNKNOWN"
            if "UNKNOWN" in types:
                return "UNKNOWN"
            return result or ("REAL" if "REAL" in types else "INTEGER")

        # 4. Nome desconhecido ou variável escalar indexada
        for arg in expr.args:
            self.visit_expr(arg)
        if sym is not None:
            self._add_error(
                expr.line,
                expr.col,
                f"'{name}' é um escalar e não pode ser indexado nem invocado como função.",
            )
        else:
            self._add_error(
                expr.line,
                expr.col,
                f"'{name}' não é um array nem uma função conhecida.",
            )
        return "UNKNOWN"


def analyze_semantics(program: Program) -> SemanticResult:
    """Ponto de entrada da análise semântica."""
    return SemanticAnalyzer().analyze(program)