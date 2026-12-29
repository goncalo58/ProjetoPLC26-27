"""Otimizador de código para Fortran 77 (Valorização B).

Implementa duas camadas de otimização ativadas pela flag `-O`:
1. Otimizações independentes da máquina sobre a AST (`optimize_ast`):
   - Dobragem de constantes (constant folding)
   - Simplificação algébrica
   - Eliminação de código morto (ramos constantes e código após GOTO/RETURN/STOP)
2. Otimizações peephole sobre a RI simbólica do `Emitter` (`optimize_ir`):
   - Dobragem de constantes na pilha
   - Eliminação de operações neutras (`+0`, `-0`, `*1`, `/1`, dupla negação)
   - Otimização de saltos (`jump L` seguido de `L:`, `jz` constante)
   - Eliminação de código inalcançável entre saltos e etiquetas
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

from src.ast_nodes import (
    ArrayOrCall,
    Assign,
    BinOp,
    Call,
    DoBlock,
    DoLoop,
    Expr,
    Goto,
    IfBlock,
    IntLit,
    LogicalIf,
    LogicalLit,
    Print,
    Program,
    ProgramUnit,
    Read,
    RealLit,
    Return,
    Stmt,
    Stop,
    UnaryOp,
    Write,
)
from src.emitter import Emitter, Instruction


@dataclass
class OptimizationStats:
    """Estatísticas das otimizações aplicadas numa compilação com `-O`."""

    ast_folded: int = 0
    ast_algebraic: int = 0
    ast_dead_code: int = 0
    peephole_passes: int = 0
    ir_instructions_before: int = 0
    ir_instructions_after: int = 0

    @property
    def ir_removed(self) -> int:
        return self.ir_instructions_before - self.ir_instructions_after


# ======================================================================
# 1. Otimizações independentes da máquina (sobre a AST)
# ======================================================================


class _ASTOptimizer:
    """Transforma a AST aplicando constant folding, simplificação algébrica e DCE."""

    def __init__(self, stats: OptimizationStats) -> None:
        self.stats = stats

    def optimize_program(self, program: Program) -> Program:
        return replace(
            program,
            units=[self._opt_unit(u) for u in program.units],
        )

    def _opt_unit(self, unit: ProgramUnit) -> ProgramUnit:
        return replace(unit, body=self._opt_stmt_list(unit.body))

    def _opt_stmt_list(self, stmts: list[Stmt]) -> list[Stmt]:
        result: list[Stmt] = []
        unreachable = False

        for stmt in stmts:
            # Uma instrução com label pode ser alvo de GOTO ou fecho de DO: volta a ser alcançável.
            if stmt.label is not None:
                unreachable = False

            if unreachable:
                self.stats.ast_dead_code += 1
            else:
                opt_stmts = self._opt_stmt(stmt)
                result.extend(opt_stmts)
                if len(opt_stmts) == 1 and isinstance(opt_stmts[0], (Goto, Return, Stop)):
                    unreachable = True

        return result

    def _opt_stmt(self, stmt: Stmt) -> list[Stmt]:
        if isinstance(stmt, Assign):
            target = self._opt_expr(stmt.target)
            value = self._opt_expr(stmt.value)
            return [replace(stmt, target=target, value=value)]

        if isinstance(stmt, IfBlock):
            cond = self._opt_expr(stmt.cond)
            then_body = self._opt_stmt_list(stmt.then_body)
            elseifs = [
                replace(b, cond=self._opt_expr(b.cond), body=self._opt_stmt_list(b.body))
                for b in stmt.elseifs
            ]
            else_body = self._opt_stmt_list(stmt.else_body)

            # DCE: IF (.TRUE.) sem labels internos nos ramos descartados
            if (
                isinstance(cond, LogicalLit)
                and stmt.label is None
                and stmt.else_label is None
                and stmt.endif_label is None
                and all(b.label is None for b in elseifs)
            ):
                if cond.value:
                    self.stats.ast_dead_code += 1
                    return then_body
                # IF (.FALSE.): promove o primeiro ELSEIF ou o ELSE
                self.stats.ast_dead_code += 1
                if elseifs:
                    first = elseifs[0]
                    return self._opt_stmt(
                        IfBlock(
                            line=first.line,
                            col=first.col,
                            cond=first.cond,
                            then_body=first.body,
                            elseifs=elseifs[1:],
                            else_body=else_body,
                        )
                    )
                return else_body

            return [
                replace(
                    stmt,
                    cond=cond,
                    then_body=then_body,
                    elseifs=elseifs,
                    else_body=else_body,
                )
            ]

        if isinstance(stmt, LogicalIf):
            cond = self._opt_expr(stmt.cond)
            inner = self._opt_stmt(stmt.stmt)
            if isinstance(cond, LogicalLit) and stmt.label is None:
                self.stats.ast_dead_code += 1
                return inner if cond.value else []
            return [replace(stmt, cond=cond, stmt=inner[0] if inner else stmt.stmt)]

        if isinstance(stmt, DoLoop):
            return [
                replace(
                    stmt,
                    start=self._opt_expr(stmt.start),
                    stop=self._opt_expr(stmt.stop),
                    step=self._opt_expr(stmt.step) if stmt.step is not None else None,
                )
            ]

        if isinstance(stmt, DoBlock):
            return [
                replace(
                    stmt,
                    start=self._opt_expr(stmt.start),
                    stop=self._opt_expr(stmt.stop),
                    step=self._opt_expr(stmt.step) if stmt.step is not None else None,
                    body=self._opt_stmt_list(stmt.body),
                )
            ]

        if isinstance(stmt, Call):
            return [replace(stmt, args=[self._opt_expr(a) for a in stmt.args])]

        if isinstance(stmt, Print):
            return [replace(stmt, items=[self._opt_expr(i) for i in stmt.items])]

        if isinstance(stmt, Write):
            return [replace(stmt, items=[self._opt_expr(i) for i in stmt.items])]

        if isinstance(stmt, Read):
            return [replace(stmt, items=[self._opt_expr(i) for i in stmt.items])]

        return [stmt]

    def _opt_expr(self, expr: Expr) -> Expr:
        if isinstance(expr, UnaryOp):
            operand = self._opt_expr(expr.operand)
            if expr.op == "+":
                self.stats.ast_algebraic += 1
                return operand
            if expr.op == "-":
                if isinstance(operand, IntLit):
                    self.stats.ast_folded += 1
                    return IntLit(line=expr.line, col=expr.col, value=-operand.value)
                if isinstance(operand, RealLit):
                    self.stats.ast_folded += 1
                    return RealLit(line=expr.line, col=expr.col, value=-operand.value)
                if isinstance(operand, UnaryOp) and operand.op == "-":
                    self.stats.ast_algebraic += 1
                    return operand.operand
            if expr.op == ".NOT.":
                if isinstance(operand, LogicalLit):
                    self.stats.ast_folded += 1
                    return LogicalLit(line=expr.line, col=expr.col, value=not operand.value)
                if isinstance(operand, UnaryOp) and operand.op == ".NOT.":
                    self.stats.ast_algebraic += 1
                    return operand.operand
            return replace(expr, operand=operand)

        if isinstance(expr, BinOp):
            left = self._opt_expr(expr.left)
            right = self._opt_expr(expr.right)
            folded = self._fold_binop(expr.op, left, right, expr.line, expr.col)
            if folded is not None:
                return folded
            simplified = self._simplify_binop(expr.op, left, right, expr.line, expr.col)
            if simplified is not None:
                return simplified
            return replace(expr, left=left, right=right)

        if isinstance(expr, ArrayOrCall):
            return replace(expr, args=[self._opt_expr(a) for a in expr.args])

        return expr

    def _fold_binop(
        self, op: str, left: Expr, right: Expr, line: int, col: int
    ) -> Optional[Expr]:
        # Aritmética e relacionais sobre literais numéricos
        if isinstance(left, (IntLit, RealLit)) and isinstance(right, (IntLit, RealLit)):
            lv, rv = left.value, right.value
            both_int = isinstance(left, IntLit) and isinstance(right, IntLit)
            if op == "+":
                self.stats.ast_folded += 1
                return IntLit(line, col, lv + rv) if both_int else RealLit(line, col, float(lv + rv))
            if op == "-":
                self.stats.ast_folded += 1
                return IntLit(line, col, lv - rv) if both_int else RealLit(line, col, float(lv - rv))
            if op == "*":
                self.stats.ast_folded += 1
                return IntLit(line, col, lv * rv) if both_int else RealLit(line, col, float(lv * rv))
            if op == "/" and rv != 0:
                self.stats.ast_folded += 1
                if both_int:
                    return IntLit(line, col, int(lv / rv))
                return RealLit(line, col, float(lv) / float(rv))
            if op == "**" and isinstance(right, IntLit) and right.value >= 0:
                self.stats.ast_folded += 1
                if both_int:
                    return IntLit(line, col, int(lv ** rv))
                return RealLit(line, col, float(lv ** rv))
            rel_ops = {
                ".EQ.": lv == rv,
                ".NE.": lv != rv,
                ".LT.": lv < rv,
                ".LE.": lv <= rv,
                ".GT.": lv > rv,
                ".GE.": lv >= rv,
            }
            if op in rel_ops:
                self.stats.ast_folded += 1
                return LogicalLit(line, col, rel_ops[op])

        # Operadores lógicos sobre literais lógicos
        if isinstance(left, LogicalLit) and isinstance(right, LogicalLit):
            logic_ops = {
                ".AND.": left.value and right.value,
                ".OR.": left.value or right.value,
                ".EQV.": left.value == right.value,
                ".NEQV.": left.value != right.value,
            }
            if op in logic_ops:
                self.stats.ast_folded += 1
                return LogicalLit(line, col, logic_ops[op])

        return None

    def _simplify_binop(
        self, op: str, left: Expr, right: Expr, line: int, col: int
    ) -> Optional[Expr]:
        # Identidades inteiras (só quando o literal é IntLit para preservar tipos REAL)
        if op == "+":
            if isinstance(right, IntLit) and right.value == 0:
                self.stats.ast_algebraic += 1
                return left
            if isinstance(left, IntLit) and left.value == 0:
                self.stats.ast_algebraic += 1
                return right
        elif op == "-":
            if isinstance(right, IntLit) and right.value == 0:
                self.stats.ast_algebraic += 1
                return left
        elif op == "*":
            if isinstance(right, IntLit) and right.value == 1:
                self.stats.ast_algebraic += 1
                return left
            if isinstance(left, IntLit) and left.value == 1:
                self.stats.ast_algebraic += 1
                return right
            if isinstance(right, IntLit) and right.value == 0 and isinstance(left, IntLit):
                self.stats.ast_algebraic += 1
                return IntLit(line, col, 0)
        elif op == "/":
            if isinstance(right, IntLit) and right.value == 1:
                self.stats.ast_algebraic += 1
                return left
        elif op == "**":
            if isinstance(right, IntLit) and right.value == 1:
                self.stats.ast_algebraic += 1
                return left
            if isinstance(right, IntLit) and right.value == 0 and isinstance(left, IntLit):
                self.stats.ast_algebraic += 1
                return IntLit(line, col, 1)
        return None


def optimize_ast(program: Program, stats: Optional[OptimizationStats] = None) -> Program:
    """Aplica otimizações independentes da máquina sobre a AST."""
    st = stats if stats is not None else OptimizationStats()
    return _ASTOptimizer(st).optimize_program(program)


# ======================================================================
# 2. Otimizações Peephole sobre a RI simbólica do `Emitter`
# ======================================================================


def _jump_targets_next_label(
    insts: list[Instruction], idx: int, target: object
) -> bool:
    """Devolve True se `target` aparecer entre as etiquetas imediatamente a seguir a `idx`."""
    j = idx + 1
    found = False
    while j < len(insts) and insts[j].opcode == "" and not found:
        if insts[j].label == target:
            found = True
        j += 1
    return found


def _peephole_pass(insts: list[Instruction]) -> tuple[list[Instruction], bool]:
    """Executa uma passagem peephole sobre uma secção de instruções simbólicas."""
    out: list[Instruction] = []
    changed = False
    i = 0
    n = len(insts)

    while i < n:
        cur = insts[i]

        # 1. Dobragem de constantes inteiras na pilha: pushi a / pushi b / (add|sub|mul|div)
        if (
            i + 2 < n
            and cur.opcode == "pushi"
            and insts[i + 1].opcode == "pushi"
            and insts[i + 2].opcode in ("add", "sub", "mul", "div")
            and not (insts[i + 2].opcode == "div" and int(insts[i + 1].operand) == 0)  # type: ignore[arg-type]
        ):
            a = int(cur.operand)  # type: ignore[arg-type]
            b = int(insts[i + 1].operand)  # type: ignore[arg-type]
            op = insts[i + 2].opcode
            res = (
                a + b
                if op == "add"
                else a - b
                if op == "sub"
                else a * b
                if op == "mul"
                else int(a / b)
            )
            out.append(Instruction(opcode="pushi", operand=res, comment="peephole: fold"))
            i += 3
            changed = True

        # 2. Operações neutras: pushi 0 / (add|sub) ou pushi 1 / (mul|div)
        elif (
            i + 1 < n
            and cur.opcode == "pushi"
            and (
                (cur.operand == 0 and insts[i + 1].opcode in ("add", "sub"))
                or (cur.operand == 1 and insts[i + 1].opcode in ("mul", "div"))
            )
        ):
            i += 2
            changed = True

        # 3. Dupla negação lógica: not / not
        elif i + 1 < n and cur.opcode == "not" and insts[i + 1].opcode == "not":
            i += 2
            changed = True

        # 4. Salto condicional constante: pushi 0 / jz L -> jump L; pushi 1 / jz L -> eliminar
        elif i + 1 < n and cur.opcode == "pushi" and insts[i + 1].opcode == "jz":
            if cur.operand == 0:
                out.append(Instruction(opcode="jump", operand=insts[i + 1].operand, comment="peephole: jz 0"))
            i += 2
            changed = True

        # 5. Salto redundante para uma etiqueta alcançável logo a seguir (só etiquetas pelo meio)
        elif cur.opcode == "jump" and _jump_targets_next_label(insts, i, cur.operand):
            i += 1
            changed = True

        # 6. Código morto após jump / stop / return até à próxima etiqueta
        else:
            out.append(cur)
            if cur.opcode in ("jump", "stop", "return"):
                j = i + 1
                while j < n and insts[j].opcode != "":
                    j += 1
                    changed = True
                i = j
            else:
                i += 1

    return out, changed


def optimize_ir(emitter: Emitter, stats: Optional[OptimizationStats] = None) -> OptimizationStats:
    """Aplica passagens peephole iterativas sobre `main` e `subprograms` do `Emitter`."""
    st = stats if stats is not None else OptimizationStats()
    st.ir_instructions_before = len(emitter.get_instructions())

    for sec in ("main", "subprograms"):
        insts = emitter._sections[sec]
        if insts:
            changed = True
            while changed:
                insts, changed = _peephole_pass(insts)
                if changed:
                    st.peephole_passes += 1
            emitter._sections[sec] = insts

    st.ir_instructions_after = len(emitter.get_instructions())
    return st