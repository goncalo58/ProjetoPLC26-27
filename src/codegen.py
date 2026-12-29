"""Gerador de código EWVM para Fortran 77 (Fase 4 — Completo).

Percorre a AST anotada pela Fase 3 (`SemanticResult`) e emite instruções
simbólicas através de `Emitter` (`src/emitter.py`). Suporta:
- Programa principal (`PROGRAM`) com variáveis globais (`gp[n]`).
- Subprogramas (`FUNCTION` e `SUBROUTINE`) com variáveis locais (`fp[k]`),
  passagem por referência (`padd` + `load 0` / `store 0`), slot de retorno
  reservado pelo chamador e limpeza explícita de locais no epílogo (`pop N`).
- Arrays 1D na Struct Heap com desfasamento `lower` (1-based por omissão).
- Expressões, conversões anotadas, intrínsecas, potência/raiz via runtime,
  condicionais, ciclos DO (planos e em bloco), GOTO e I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from src.ast_nodes import (
    ArrayOrCall,
    Assign,
    BinOp,
    Call,
    Continue,
    DoBlock,
    DoLoop,
    Expr,
    Goto,
    IfBlock,
    IntLit,
    LogicalIf,
    LogicalLit,
    NodeVisitor,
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
    Write,
)
from src.emitter import Emitter, Instruction
from src.runtime_helpers import emit_fpow, emit_ipow, emit_sqrt
from src.semantic import SemanticResult
from src.symbol_table import ProcedureInfo, Symbol, UnitScope


class CodeGenError(Exception):
    """Erro de geração de código para construções não suportadas na EWVM."""

    def __init__(self, line: int, col: int, message: str) -> None:
        self.line = line
        self.col = col
        self.message = message
        super().__init__(str(self))

    def __str__(self) -> str:
        return f"Erro de geração de código (linha {self.line}, coluna {self.col}): {self.message}"


@dataclass
class _OpenDo:
    """Estado de um ciclo `DO` aberto (suporta aninhamento e labels partilhados)."""

    end_label: Optional[int]
    var_name: str
    cnt_slot: int
    step_slot: Optional[int]
    step_const: Optional[int]
    test_label: str
    out_label: str


class CodeGenerator(NodeVisitor):
    """Gerador de código EWVM baseado na AST anotada pela Fase 3."""

    def __init__(self, sem: SemanticResult) -> None:
        self.sem = sem
        self.ann = sem.annotations
        self.emitter = Emitter()
        self._used_helpers: set[str] = set()

        # Estado da unidade atualmente em emissão
        self._unit_name: str = ""
        self._unit_kind: str = "PROGRAM"
        self._is_main: bool = True
        self._scope: Optional[UnitScope] = None
        self._slots: dict[str, int] = {}  # nome -> offset (gp[n] ou fp[k], negativo se param)
        self._next_slot: int = 0
        self._local_inits: list[tuple[int, str, str]] = []  # (slot, dtype, desc)
        self._epilogue_label: str = ""
        self._open_dos: list[_OpenDo] = []

    def generate(self, program: Program) -> Emitter:
        """Gera o código EWVM completo para `program` e devolve o `Emitter`."""
        main_units = [u for u in program.units if u.kind == "PROGRAM"]
        sub_units = [u for u in program.units if u.kind in ("FUNCTION", "SUBROUTINE")]
        if not main_units:
            raise CodeGenError(program.line, program.col, "programa sem unidade PROGRAM principal.")

        # 1. Programa principal sempre primeiro.
        self._emit_main_unit(main_units[0])

        # 2. Subprogramas (FUNCTION e SUBROUTINE) depois do `stop`.
        if sub_units:
            self.emitter.set_section("subprograms")
            for sub in sub_units:
                self._emit_subprogram(sub)

        # 3. Rotinas de runtime apenas se foram usadas.
        if self._used_helpers:
            self.emitter.set_section("runtime")
            if "__ipow" in self._used_helpers:
                emit_ipow(self.emitter)
            if "__fpow" in self._used_helpers:
                emit_fpow(self.emitter)
            if "__sqrt" in self._used_helpers:
                emit_sqrt(self.emitter)

        return self.emitter

    # ------------------------------------------------------------------
    # Utilitários de etiquetas, slots e acesso a variáveis
    # ------------------------------------------------------------------

    def _user_label(self, num: int) -> str:
        return f"{self._unit_name.lower()}_l{num}"

    @staticmethod
    def _proc_label(proc: ProcedureInfo) -> str:
        prefix = "fn" if proc.kind == "FUNCTION" else "sub"
        return f"{prefix}_{proc.name.lower()}"

    def _alloc_hidden_slot(self, dtype: str = "INTEGER") -> int:
        slot = self._next_slot
        self._next_slot += 1
        if self._is_main:
            prev = self.emitter._current_section
            self.emitter.set_section("globals")
            if dtype == "REAL":
                self.emitter.emit("pushf", 0.0, f"gp[{slot}]: temp")
            else:
                self.emitter.emit("pushi", 0, f"gp[{slot}]: temp")
            self.emitter.set_section(prev)
        else:
            self._local_inits.append((slot, dtype, f"fp[{slot}]: temp"))
        return slot

    def _emit_load_slot(self, slot: int) -> None:
        self.emitter.emit("pushg" if self._is_main else "pushl", slot)

    def _emit_store_slot(self, slot: int, comment: Optional[str] = None) -> None:
        self.emitter.emit("storeg" if self._is_main else "storel", slot, comment=comment)

    def _emit_slot_address(self, slot: int) -> None:
        """Empilha o endereço de um slot global (`gp[slot]`) ou local (`fp[slot]`)."""
        self.emitter.emit("pushgp" if self._is_main else "pushfp")
        self.emitter.emit("pushi", slot)
        self.emitter.emit("padd")

    def _emit_load_var(self, name: str) -> None:
        """Empilha o valor da variável `name` (global, local ou parâmetro por referência)."""
        assert self._scope is not None
        sym = self._scope.lookup(name)
        assert sym is not None
        slot = self._slots[name]
        if sym.is_arg and sym.kind != "ARRAY":
            self.emitter.emit("pushl", slot)
            self.emitter.emit("load", 0)
        else:
            self._emit_load_slot(slot)

    def _emit_store_var(self, name: str, comment: Optional[str] = None) -> None:
        """Guarda o valor no topo da pilha na variável `name`."""
        assert self._scope is not None
        sym = self._scope.lookup(name)
        assert sym is not None
        slot = self._slots[name]
        if sym.is_arg and sym.kind != "ARRAY":
            # Topo tem [..., val]; `store 0` espera [..., addr, val] (Sonda 1).
            self.emitter.emit("pushl", slot)
            self.emitter.emit("swap")
            self.emitter.emit("store", 0, comment=comment)
        else:
            self._emit_store_slot(slot, comment=comment)

    def _eval_int_const(self, expr: Expr) -> Optional[int]:
        """Devolve o valor inteiro se `expr` for constante inteira em compile-time."""
        if isinstance(expr, IntLit):
            return expr.value
        if isinstance(expr, Var) and self._scope is not None:
            sym = self._scope.lookup(expr.name)
            if (
                sym is not None
                and sym.is_param
                and isinstance(sym.const_value, int)
                and not isinstance(sym.const_value, bool)
            ):
                return sym.const_value
        if isinstance(expr, UnaryOp) and expr.op in ("+", "-"):
            v = self._eval_int_const(expr.operand)
            if v is not None:
                return v if expr.op == "+" else -v
        return None

    def _escape_string(self, text: str) -> str:
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'

    def _emit_conversion_if_needed(self, expr: Expr) -> None:
        conv = self.ann.get_conversion(expr)
        if conv == ("INTEGER", "REAL"):
            self.emitter.emit("itof")
        elif conv == ("REAL", "INTEGER"):
            self.emitter.emit("ftoi")

    # ------------------------------------------------------------------
    # Programa principal e subprogramas
    # ------------------------------------------------------------------

    def _emit_main_unit(self, unit: ProgramUnit) -> None:
        self._unit_name = unit.name
        self._unit_kind = "PROGRAM"
        self._is_main = True
        self._scope = self.sem.scopes[unit.name]
        self._slots = {}
        self._next_slot = 0
        self._local_inits = []
        self._open_dos = []

        self.emitter.set_section("globals")
        arrays_to_alloc: list[tuple[Symbol, int]] = []
        for sym in self._scope.symbols.values():
            # Ignorar constantes PARAMETER e declarações de tipo de FUNCTION externas.
            if not sym.is_param and sym.name not in self.sem.procedures:
                slot = self._next_slot
                self._next_slot += 1
                self._slots[sym.name] = slot
                if sym.kind == "ARRAY":
                    self.emitter.emit("pushi", 0, f"gp[{slot}]: array {sym.name} (base)")
                    arrays_to_alloc.append((sym, slot))
                elif sym.dtype == "REAL":
                    self.emitter.emit("pushf", 0.0, f"gp[{slot}]: {sym.name} (REAL)")
                else:
                    self.emitter.emit("pushi", 0, f"gp[{slot}]: {sym.name} ({sym.dtype})")

        self.emitter.set_section("main")
        self.emitter.emit("start", comment=f"PROGRAM {unit.name}")
        for sym, slot in arrays_to_alloc:
            lower, upper = sym.dims[0]
            size = upper - lower + 1
            self.emitter.emit("alloc", size, f"aloca {sym.name}({lower}:{upper})")
            self.emitter.emit("storeg", slot)

        self._emit_block(unit.body)
        if unit.end_label is not None:
            self.emitter.emit_label(self._user_label(unit.end_label))
        self.emitter.emit("stop")

    def _emit_subprogram(self, unit: ProgramUnit) -> None:
        proc = self.sem.procedures[unit.name]
        self._unit_name = unit.name
        self._unit_kind = unit.kind
        self._is_main = False
        self._scope = self.sem.scopes[unit.name]
        self._slots = {}
        self._next_slot = 0
        self._local_inits = []
        self._open_dos = []

        proc_lbl = self._proc_label(proc)
        self._epilogue_label = f"{proc_lbl}_epilogue"
        self.emitter.emit_label(proc_lbl, f"{unit.kind} {unit.name}({', '.join(unit.params)})")

        # Posição onde o prólogo (inicialização dos locais `fp[0..L-1]`) será inserido.
        prologue_idx = len(self.emitter._sections["subprograms"])

        # Parâmetros formais: fp[-(n - i)] para i = 0..n-1.
        nargs = len(unit.params)
        for i, pname in enumerate(unit.params):
            self._slots[pname] = -(nargs - i)

        # Variáveis locais (incluindo variável de retorno de FUNCTION) em fp[0..].
        arrays_to_alloc: list[tuple[Symbol, int]] = []
        for sym in self._scope.symbols.values():
            if (
                not sym.is_param
                and not sym.is_arg
                and (sym.name not in self.sem.procedures or sym.name == unit.name)
            ):
                slot = self._next_slot
                self._next_slot += 1
                self._slots[sym.name] = slot
                if sym.kind == "ARRAY":
                    self._local_inits.append((slot, "INTEGER", f"fp[{slot}]: array {sym.name} (base)"))
                    arrays_to_alloc.append((sym, slot))
                else:
                    self._local_inits.append((slot, sym.dtype, f"fp[{slot}]: {sym.name} ({sym.dtype})"))

        # Alocar arrays locais na Struct Heap.
        for sym, slot in arrays_to_alloc:
            lower, upper = sym.dims[0]
            size = upper - lower + 1
            self.emitter.emit("alloc", size, f"aloca {sym.name}({lower}:{upper})")
            self.emitter.emit("storel", slot)

        # Corpo executável.
        self._emit_block(unit.body)
        if unit.end_label is not None:
            self.emitter.emit_label(self._user_label(unit.end_label))

        # Epílogo único: copiar valor de retorno (se FUNCTION), libertar locais e retornar.
        self.emitter.emit_label(self._epilogue_label)
        if unit.kind == "FUNCTION":
            ret_local_slot = self._slots[unit.name]
            ret_caller_offset = -(nargs + 1)
            self.emitter.emit("pushl", ret_local_slot, f"retorno de {unit.name}")
            self.emitter.emit("storel", ret_caller_offset)

        for _sym, slot in arrays_to_alloc:
            self.emitter.emit("pushl", slot)
            self.emitter.emit("free")

        # Sonda 6: `return` na EWVM real não descarta locais acima de FP.
        if self._next_slot > 0:
            self.emitter.emit("pop", self._next_slot, "limpa variáveis locais")
        self.emitter.emit("return")

        # Inserir as instruções de reserva de locais (incluindo temporários ocultos) no prólogo.
        prologue_insts: list[Instruction] = []
        for _slot, dtype, desc in self._local_inits:
            if dtype == "REAL":
                prologue_insts.append(Instruction(opcode="pushf", operand=0.0, comment=desc))
            else:
                prologue_insts.append(Instruction(opcode="pushi", operand=0, comment=desc))
        self.emitter._sections["subprograms"][prologue_idx:prologue_idx] = prologue_insts

    # ------------------------------------------------------------------
    # Blocos e instruções
    # ------------------------------------------------------------------

    def _emit_block(self, stmts: list[Stmt]) -> None:
        for stmt in stmts:
            if stmt.label is not None:
                self.emitter.emit_label(self._user_label(stmt.label), f"linha {stmt.line}")
            self.visit(stmt)
            if stmt.label is not None:
                while self._open_dos and self._open_dos[-1].end_label == stmt.label:
                    self._close_do(self._open_dos.pop())

    def _close_do(self, do_info: _OpenDo) -> None:
        """Emite o incremento da variável, decremento do contador e salto do ciclo DO."""
        self._emit_load_var(do_info.var_name)
        if do_info.step_const is not None:
            self.emitter.emit("pushi", do_info.step_const)
        else:
            assert do_info.step_slot is not None
            self._emit_load_slot(do_info.step_slot)
        self.emitter.emit("add")
        self._emit_store_var(do_info.var_name)

        self._emit_load_slot(do_info.cnt_slot)
        self.emitter.emit("pushi", 1)
        self.emitter.emit("sub")
        self._emit_store_slot(do_info.cnt_slot)
        self.emitter.emit("jump", do_info.test_label)
        self.emitter.emit_label(do_info.out_label)

    def visit_Assign(self, node: Assign) -> None:
        target = node.target
        if isinstance(target, ArrayOrCall):
            sym = self.ann.get_symbol(target)
            assert sym is not None
            self._emit_array_base_and_index(target, sym)
            self._emit_expr(node.value)
            self._emit_conversion_if_needed(node.value)
            self.emitter.emit("storen", comment=f"linha {node.line}")
        else:
            assert isinstance(target, Var)
            self._emit_expr(node.value)
            self._emit_conversion_if_needed(node.value)
            self._emit_store_var(target.name, comment=f"linha {node.line}")

    def visit_IfBlock(self, node: IfBlock) -> None:
        end_lbl = self.emitter.new_label(f"{self._unit_name}_endif")
        next_lbl = self.emitter.new_label(f"{self._unit_name}_else")

        self._emit_expr(node.cond)
        self.emitter.emit("jz", next_lbl, comment=f"linha {node.line}")
        self._emit_block(node.then_body)
        self.emitter.emit("jump", end_lbl)

        for branch in node.elseifs:
            self.emitter.emit_label(next_lbl)
            if branch.label is not None:
                self.emitter.emit_label(self._user_label(branch.label))
            next_lbl = self.emitter.new_label(f"{self._unit_name}_else")
            self._emit_expr(branch.cond)
            self.emitter.emit("jz", next_lbl, comment=f"linha {branch.line}")
            self._emit_block(branch.body)
            self.emitter.emit("jump", end_lbl)

        self.emitter.emit_label(next_lbl)
        if node.else_label is not None:
            self.emitter.emit_label(self._user_label(node.else_label))
        self._emit_block(node.else_body)

        self.emitter.emit_label(end_lbl)
        if node.endif_label is not None:
            self.emitter.emit_label(self._user_label(node.endif_label))

    def visit_LogicalIf(self, node: LogicalIf) -> None:
        end_lbl = self.emitter.new_label(f"{self._unit_name}_lif")
        self._emit_expr(node.cond)
        self.emitter.emit("jz", end_lbl, comment=f"linha {node.line}")
        self.visit(node.stmt)
        self.emitter.emit_label(end_lbl)

    def _emit_do_header(self, node: DoLoop | DoBlock, end_label: Optional[int]) -> _OpenDo:
        cnt_slot = self._alloc_hidden_slot("INTEGER")
        test_lbl = self.emitter.new_label(f"{self._unit_name}_do_test")
        out_lbl = self.emitter.new_label(f"{self._unit_name}_do_end")

        c_start = self._eval_int_const(node.start)
        c_stop = self._eval_int_const(node.stop)
        c_step = 1 if node.step is None else self._eval_int_const(node.step)

        self._emit_expr(node.start)
        self._emit_store_var(node.var, comment=f"DO {node.var} (linha {node.line})")

        step_slot: Optional[int] = None
        if c_start is not None and c_stop is not None and c_step is not None and c_step != 0:
            iters = max(0, int((c_stop - c_start + c_step) / c_step))
            self.emitter.emit("pushi", iters, "iterações em compile-time")
            self._emit_store_slot(cnt_slot)
        else:
            if c_step is None:
                assert node.step is not None
                step_slot = self._alloc_hidden_slot("INTEGER")
                self._emit_expr(node.step)
                self._emit_store_slot(step_slot)
            self._emit_expr(node.stop)
            self._emit_load_var(node.var)
            self.emitter.emit("sub")
            if c_step is not None:
                self.emitter.emit("pushi", c_step)
            else:
                assert step_slot is not None
                self._emit_load_slot(step_slot)
            self.emitter.emit("add")
            if c_step is not None:
                self.emitter.emit("pushi", c_step)
            else:
                assert step_slot is not None
                self._emit_load_slot(step_slot)
            self.emitter.emit("div")
            self._emit_store_slot(cnt_slot)

        self.emitter.emit_label(test_lbl)
        self._emit_load_slot(cnt_slot)
        self.emitter.emit("pushi", 0)
        self.emitter.emit("sup")
        self.emitter.emit("jz", out_lbl)

        return _OpenDo(
            end_label=end_label,
            var_name=node.var,
            cnt_slot=cnt_slot,
            step_slot=step_slot,
            step_const=c_step,
            test_label=test_lbl,
            out_label=out_lbl,
        )

    def visit_DoLoop(self, node: DoLoop) -> None:
        do_info = self._emit_do_header(node, end_label=node.end_label)
        self._open_dos.append(do_info)

    def visit_DoBlock(self, node: DoBlock) -> None:
        do_info = self._emit_do_header(node, end_label=None)
        self._emit_block(node.body)
        if node.enddo_label is not None:
            self.emitter.emit_label(self._user_label(node.enddo_label))
        self._close_do(do_info)

    def visit_Goto(self, node: Goto) -> None:
        self.emitter.emit("jump", self._user_label(node.target), comment=f"linha {node.line}")

    def visit_Continue(self, node: Continue) -> None:
        pass

    def visit_Stop(self, node: Stop) -> None:
        self.emitter.emit("stop", comment=f"linha {node.line}")

    def visit_Return(self, node: Return) -> None:
        if self._is_main:
            self.emitter.emit("stop", comment=f"RETURN em PROGRAM (linha {node.line})")
        else:
            self.emitter.emit("jump", self._epilogue_label, comment=f"RETURN (linha {node.line})")

    def visit_Call(self, node: Call) -> None:
        proc = self.sem.procedures[node.name]
        for arg in node.args:
            self._emit_arg_address(arg)
        self.emitter.emit("pusha", self._proc_label(proc), comment=f"CALL {node.name} (linha {node.line})")
        self.emitter.emit("call")
        if node.args:
            self.emitter.emit("pop", len(node.args))

    def _emit_arg_address(self, arg: Expr) -> None:
        """Empilha o endereço de `arg` para passagem por referência (semântica Fortran)."""
        assert self._scope is not None
        if isinstance(arg, Var):
            sym = self.ann.get_symbol(arg)
            assert sym is not None
            if sym.is_param:
                # Constante PARAMETER: copia para slot oculto e passa endereço.
                tmp = self._alloc_hidden_slot(sym.dtype)
                self._emit_expr(arg)
                self._emit_store_slot(tmp)
                self._emit_slot_address(tmp)
            elif sym.is_arg:
                # Já é um endereço (escalar por referência ou base de array): reencaminha.
                self.emitter.emit("pushl", self._slots[sym.name])
            elif sym.kind == "ARRAY":
                # Array inteiro: empilha o endereço base da Struct Heap.
                self._emit_load_slot(self._slots[sym.name])
            else:
                # Variável escalar global ou local: empilha o seu endereço na pilha.
                self._emit_slot_address(self._slots[sym.name])
            return

        if isinstance(arg, ArrayOrCall):
            resolved = self.ann.get_resolved_call(arg)
            if resolved is not None and resolved[0] == "ARRAY":
                sym = resolved[1]
                assert isinstance(sym, Symbol)
                # Elemento de array A(I): base + (I - lower) via padd (Sonda 6).
                self._emit_array_base_and_index(arg, sym)
                self.emitter.emit("padd")
                return

        # Expressão arbitrária ou literal: avalia para slot oculto e passa endereço.
        dtype = self.ann.get_expr_type(arg) or "INTEGER"
        tmp = self._alloc_hidden_slot(dtype)
        self._emit_expr(arg)
        self._emit_store_slot(tmp)
        self._emit_slot_address(tmp)

    def visit_Read(self, node: Read) -> None:
        for item in node.items:
            if isinstance(item, ArrayOrCall):
                sym = self.ann.get_symbol(item)
                assert sym is not None
                self._emit_array_base_and_index(item, sym)
                self._emit_read_value(sym.dtype, item.line)
                self.emitter.emit("storen")
            elif isinstance(item, Var):
                sym = self.ann.get_symbol(item)
                assert sym is not None
                self._emit_read_value(sym.dtype, item.line)
                self._emit_store_var(item.name)

    def _emit_read_value(self, dtype: str, line: int) -> None:
        self.emitter.emit("read", comment=f"linha {line}")
        if dtype in ("INTEGER", "LOGICAL"):
            self.emitter.emit("atoi")
        elif dtype == "REAL":
            self.emitter.emit("atof")

    def visit_Print(self, node: Print) -> None:
        self._emit_output_items(node.items, node.line)

    def visit_Write(self, node: Write) -> None:
        self._emit_output_items(node.items, node.line)

    def _emit_output_items(self, items: list[Expr], line: int) -> None:
        for item in items:
            dtype = self.ann.get_expr_type(item) or "INTEGER"
            self._emit_expr(item)
            if dtype == "INTEGER":
                self.emitter.emit("writei")
            elif dtype == "REAL":
                self.emitter.emit("writef")
            elif dtype == "CHARACTER":
                self.emitter.emit("writes")
            elif dtype == "LOGICAL":
                lbl_f = self.emitter.new_label("bool_f")
                lbl_e = self.emitter.new_label("bool_e")
                self.emitter.emit("jz", lbl_f)
                self.emitter.emit("pushs", '"T"')
                self.emitter.emit("writes")
                self.emitter.emit("jump", lbl_e)
                self.emitter.emit_label(lbl_f)
                self.emitter.emit("pushs", '"F"')
                self.emitter.emit("writes")
                self.emitter.emit_label(lbl_e)
        self.emitter.emit("writeln", comment=f"linha {line}")

    # ------------------------------------------------------------------
    # Expressões, arrays, chamadas de função e intrínsecas
    # ------------------------------------------------------------------

    def _emit_array_base_and_index(self, node: ArrayOrCall, sym: Symbol) -> None:
        if sym.is_arg:
            self.emitter.emit("pushl", self._slots[sym.name])
        else:
            self._emit_load_slot(self._slots[sym.name])
        lower, _upper = sym.dims[0]
        idx_expr = node.args[0]
        c_idx = self._eval_int_const(idx_expr)
        if c_idx is not None:
            self.emitter.emit("pushi", c_idx - lower)
        else:
            self._emit_expr(idx_expr)
            if lower != 0:
                self.emitter.emit("pushi", lower)
                self.emitter.emit("sub")

    def _emit_expr(self, expr: Expr) -> None:
        if isinstance(expr, IntLit):
            self.emitter.emit("pushi", expr.value)
        elif isinstance(expr, RealLit):
            self.emitter.emit("pushf", expr.value)
        elif isinstance(expr, LogicalLit):
            self.emitter.emit("pushi", 1 if expr.value else 0)
        elif isinstance(expr, StringLit):
            self.emitter.emit("pushs", self._escape_string(expr.value))
        elif isinstance(expr, Var):
            sym = self.ann.get_symbol(expr)
            assert sym is not None
            if sym.is_param and sym.const_value is not None:
                if sym.dtype == "REAL":
                    self.emitter.emit("pushf", float(sym.const_value))
                elif sym.dtype == "CHARACTER":
                    self.emitter.emit("pushs", self._escape_string(str(sym.const_value)))
                elif sym.dtype == "LOGICAL":
                    self.emitter.emit("pushi", 1 if sym.const_value else 0)
                else:
                    self.emitter.emit("pushi", int(sym.const_value))
            else:
                self._emit_load_var(sym.name)
        elif isinstance(expr, UnaryOp):
            self._emit_unary(expr)
        elif isinstance(expr, BinOp):
            self._emit_binop(expr)
        elif isinstance(expr, ArrayOrCall):
            self._emit_array_or_call(expr)

    def _emit_unary(self, expr: UnaryOp) -> None:
        if expr.op == "+":
            self._emit_expr(expr.operand)
        elif expr.op == "-":
            dtype = self.ann.get_expr_type(expr) or "INTEGER"
            if dtype == "REAL":
                self.emitter.emit("pushf", 0.0)
                self._emit_expr(expr.operand)
                self.emitter.emit("fsub")
            else:
                self.emitter.emit("pushi", 0)
                self._emit_expr(expr.operand)
                self.emitter.emit("sub")
        elif expr.op == ".NOT.":
            self._emit_expr(expr.operand)
            self.emitter.emit("not")

    def _emit_binop(self, expr: BinOp) -> None:
        lt = self.ann.get_expr_type(expr.left) or "INTEGER"
        rt = self.ann.get_expr_type(expr.right) or "INTEGER"
        res_t = self.ann.get_expr_type(expr) or "INTEGER"

        if expr.op == "**":
            if lt == "INTEGER" and rt == "INTEGER":
                self._used_helpers.add("__ipow")
                self.emitter.emit("pushi", 0)
                self._emit_expr(expr.left)
                self._emit_expr(expr.right)
                self.emitter.emit("pusha", "__ipow")
                self.emitter.emit("call")
                self.emitter.emit("pop", 2)
                return
            if lt == "REAL" and rt == "INTEGER":
                self._used_helpers.add("__fpow")
                self.emitter.emit("pushf", 0.0)
                self._emit_expr(expr.left)
                self._emit_expr(expr.right)
                self.emitter.emit("pusha", "__fpow")
                self.emitter.emit("call")
                self.emitter.emit("pop", 2)
                return
            raise CodeGenError(
                expr.line, expr.col, f"potência '{lt} ** {rt}' não é suportada na EWVM."
            )

        if expr.op in (".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE.") and lt == "CHARACTER":
            raise CodeGenError(
                expr.line, expr.col, "comparação de cadeias CHARACTER não é suportada na EWVM."
            )

        self._emit_expr(expr.left)
        self._emit_conversion_if_needed(expr.left)
        self._emit_expr(expr.right)
        self._emit_conversion_if_needed(expr.right)

        if expr.op == "//":
            self.emitter.emit("concat")
            return

        is_real = (res_t == "REAL") or ("REAL" in (lt, rt))
        arith_map = {
            "+": "fadd" if is_real else "add",
            "-": "fsub" if is_real else "sub",
            "*": "fmul" if is_real else "mul",
            "/": "fdiv" if is_real else "div",
        }
        if expr.op in arith_map:
            self.emitter.emit(arith_map[expr.op])
            return

        rel_map = {
            ".LT.": "finf" if is_real else "inf",
            ".LE.": "finfeq" if is_real else "infeq",
            ".GT.": "fsup" if is_real else "sup",
            ".GE.": "fsupeq" if is_real else "supeq",
        }
        if expr.op in rel_map:
            self.emitter.emit(rel_map[expr.op])
            return

        if expr.op == ".EQ.":
            self.emitter.emit("equal")
        elif expr.op == ".NE.":
            self.emitter.emit("equal")
            self.emitter.emit("not")
        elif expr.op == ".AND.":
            self.emitter.emit("and")
        elif expr.op == ".OR.":
            self.emitter.emit("or")
        elif expr.op == ".EQV.":
            self.emitter.emit("equal")
        elif expr.op == ".NEQV.":
            self.emitter.emit("equal")
            self.emitter.emit("not")

    def _emit_array_or_call(self, expr: ArrayOrCall) -> None:
        resolved = self.ann.get_resolved_call(expr)
        assert resolved is not None
        kind, target = resolved

        if kind == "ARRAY":
            assert isinstance(target, Symbol)
            self._emit_array_base_and_index(expr, target)
            self.emitter.emit("loadn")
            return

        if kind == "FUNCTION":
            assert isinstance(target, ProcedureInfo)
            # 1. Reservar slot de retorno antes dos argumentos.
            if target.return_type == "REAL":
                self.emitter.emit("pushf", 0.0, f"slot retorno {target.name}")
            else:
                self.emitter.emit("pushi", 0, f"slot retorno {target.name}")
            # 2. Empilhar endereços dos argumentos (passagem por referência).
            for arg in expr.args:
                self._emit_arg_address(arg)
            # 3. Invocar função e descartar argumentos (fica o retorno no topo).
            self.emitter.emit("pusha", self._proc_label(target))
            self.emitter.emit("call")
            if expr.args:
                self.emitter.emit("pop", len(expr.args))
            return

        if kind == "INTRINSIC":
            self._emit_intrinsic(expr)
            return

        raise CodeGenError(expr.line, expr.col, f"chamada desconhecida '{expr.name}'.")

    def _emit_intrinsic(self, expr: ArrayOrCall) -> None:
        name = expr.name
        res_t = self.ann.get_expr_type(expr) or "INTEGER"

        if name == "MOD":
            if res_t == "REAL":
                raise CodeGenError(expr.line, expr.col, "MOD com argumentos REAL não é suportado.")
            self._emit_expr(expr.args[0])
            self._emit_expr(expr.args[1])
            self.emitter.emit("mod")
        elif name in ("INT", "INTEGER"):
            self._emit_expr(expr.args[0])
            if self.ann.get_expr_type(expr.args[0]) == "REAL":
                self.emitter.emit("ftoi")
        elif name in ("REAL", "FLOAT"):
            self._emit_expr(expr.args[0])
            if self.ann.get_expr_type(expr.args[0]) == "INTEGER":
                self.emitter.emit("itof")
        elif name == "SIN":
            self._emit_expr(expr.args[0])
            if self.ann.get_expr_type(expr.args[0]) == "INTEGER":
                self.emitter.emit("itof")
            self.emitter.emit("fsin")
        elif name == "COS":
            self._emit_expr(expr.args[0])
            if self.ann.get_expr_type(expr.args[0]) == "INTEGER":
                self.emitter.emit("itof")
            self.emitter.emit("fcos")
        elif name == "SQRT":
            self._used_helpers.add("__sqrt")
            self.emitter.emit("pushf", 0.0)
            self._emit_expr(expr.args[0])
            if self.ann.get_expr_type(expr.args[0]) == "INTEGER":
                self.emitter.emit("itof")
            self.emitter.emit("pusha", "__sqrt")
            self.emitter.emit("call")
            self.emitter.emit("pop", 1)
        elif name == "ABS":
            slot = self._alloc_hidden_slot(res_t)
            lbl_ok = self.emitter.new_label("abs_ok")
            self._emit_expr(expr.args[0])
            self._emit_store_slot(slot)
            self._emit_load_slot(slot)
            self.emitter.emit("pushf", 0.0) if res_t == "REAL" else self.emitter.emit("pushi", 0)
            self.emitter.emit("finf" if res_t == "REAL" else "inf")
            self.emitter.emit("jz", lbl_ok)
            self.emitter.emit("pushf", 0.0) if res_t == "REAL" else self.emitter.emit("pushi", 0)
            self._emit_load_slot(slot)
            self.emitter.emit("fsub" if res_t == "REAL" else "sub")
            self._emit_store_slot(slot)
            self.emitter.emit_label(lbl_ok)
            self._emit_load_slot(slot)
        elif name in ("MAX", "MIN"):
            acc = self._alloc_hidden_slot(res_t)
            tmp = self._alloc_hidden_slot(res_t)
            self._emit_expr(expr.args[0])
            if res_t == "REAL" and self.ann.get_expr_type(expr.args[0]) == "INTEGER":
                self.emitter.emit("itof")
            self._emit_store_slot(acc)
            cmp_op = (
                ("fsup" if res_t == "REAL" else "sup")
                if name == "MAX"
                else ("finf" if res_t == "REAL" else "inf")
            )
            for arg in expr.args[1:]:
                lbl_skip = self.emitter.new_label("mm_skip")
                self._emit_expr(arg)
                if res_t == "REAL" and self.ann.get_expr_type(arg) == "INTEGER":
                    self.emitter.emit("itof")
                self._emit_store_slot(tmp)
                self._emit_load_slot(tmp)
                self._emit_load_slot(acc)
                self.emitter.emit(cmp_op)
                self.emitter.emit("jz", lbl_skip)
                self._emit_load_slot(tmp)
                self._emit_store_slot(acc)
                self.emitter.emit_label(lbl_skip)
            self._emit_load_slot(acc)
        else:
            raise CodeGenError(expr.line, expr.col, f"intrínseca '{name}' não suportada na EWVM.")


def generate_code(program: Program, sem: SemanticResult) -> Emitter:
    """Ponto de entrada da geração de código EWVM."""
    return CodeGenerator(sem).generate(program)