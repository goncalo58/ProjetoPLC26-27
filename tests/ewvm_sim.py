"""Simulador mínimo da EWVM em Python para testes automáticos da Fase 4.

Implementa o subconjunto de instruções usado pelo compilador de Fortran 77,
respeitando os comportamentos confirmados pelas Sondas 1–10 na EWVM real:
- `div` e `mod` com truncagem em direção a zero (Sonda 2);
- `store n` espera `[..., addr, val]` (valor no topo) (Sonda 1);
- `padd` funciona sobre endereços de pilha e da Struct Heap (Sonda 6);
- `alloc n` inicializa células com `None` (`null`) (Sonda 8);
- `return` restaura `(PC, FP)` sem limpar locais acima de `FP` (Sonda 6).
"""

from __future__ import annotations

import math
from typing import Any, Optional


class _HeapPtr:
    """Apontador para uma célula `(base_id, offset)` na Struct Heap."""

    def __init__(self, base: int, offset: int = 0) -> None:
        self.base = base
        self.offset = offset

    def add(self, delta: int) -> "_HeapPtr":
        return _HeapPtr(self.base, self.offset + delta)


class _StackPtr:
    """Apontador para um índice absoluto na Operand Stack."""

    def __init__(self, index: int) -> None:
        self.index = index

    def add(self, delta: int) -> "_StackPtr":
        return _StackPtr(self.index + delta)


class EWVMSimulator:
    """Interpretador mínimo de código Assembly EWVM."""

    def __init__(self, code: str, inputs: Optional[list[str]] = None) -> None:
        self.raw_code = code
        self.inputs = list(inputs) if inputs else []
        self.input_idx = 0
        self.output: list[str] = []
        self.op_stack: list[Any] = []
        self.call_stack: list[tuple[int, int]] = []
        self.string_heap: list[str] = []
        self.struct_heap: dict[int, list[Any]] = {}
        self.heap_counter = 0
        self.gp = 0
        self.fp = 0
        self.pc = 0
        self.instructions: list[tuple[str, Optional[str], int]] = []
        self.labels: dict[str, int] = {}
        self._parse()

    def _parse(self) -> None:
        for line_no, raw in enumerate(self.raw_code.splitlines(), start=1):
            # Remover comentários `//` fora de strings
            clean = self._strip_comment(raw).strip()
            if clean:
                parsing_labels = True
                while ":" in clean and parsing_labels:
                    parts = clean.split(":", 1)
                    lbl = parts[0].strip()
                    if lbl and " " not in lbl and "\t" not in lbl and '"' not in lbl:
                        self.labels[lbl] = len(self.instructions)
                        clean = parts[1].strip()
                    else:
                        parsing_labels = False
                if clean:
                    tokens = clean.split(None, 1)
                    op = tokens[0].upper()
                    arg = tokens[1].strip() if len(tokens) > 1 else None
                    self.instructions.append((op, arg, line_no))

    @staticmethod
    def _strip_comment(line: str) -> str:
        in_str = False
        i = 0
        while i < len(line):
            ch = line[i]
            if ch == '"' and (i == 0 or line[i - 1] != "\\"):
                in_str = not in_str
            elif not in_str and ch == "/" and i + 1 < len(line) and line[i + 1] == "/":
                return line[:i]
            i += 1
        return line

    def _get_str(self, ptr: Any) -> str:
        if isinstance(ptr, str) and ptr.startswith("string#"):
            return self.string_heap[int(ptr.split("#")[1])]
        return str(ptr)

    def _read_mem(self, addr: Any, offset: int) -> Any:
        if isinstance(addr, _HeapPtr):
            return self.struct_heap[addr.base][addr.offset + offset]
        if isinstance(addr, _StackPtr):
            return self.op_stack[addr.index + offset]
        raise RuntimeError(f"Endereço inválido em LOAD: {addr!r}")

    def _write_mem(self, addr: Any, offset: int, val: Any) -> None:
        if isinstance(addr, _HeapPtr):
            self.struct_heap[addr.base][addr.offset + offset] = val
            return
        if isinstance(addr, _StackPtr):
            self.op_stack[addr.index + offset] = val
            return
        raise RuntimeError(f"Endereço inválido em STORE: {addr!r}")

    def run(self, max_steps: int = 500_000) -> str:
        steps = 0
        halted = False
        while self.pc < len(self.instructions) and steps < max_steps and not halted:
            steps += 1
            op, arg, line_no = self.instructions[self.pc]

            if op == "START":
                self.fp = len(self.op_stack)
                self.pc += 1
            elif op == "STOP":
                halted = True
            elif op == "NOP":
                self.pc += 1
            elif op == "ERR":
                raise RuntimeError(f"EWVM ERR: {arg}")
            elif op == "PUSHI":
                assert arg is not None
                self.op_stack.append(int(arg))
                self.pc += 1
            elif op == "PUSHN":
                assert arg is not None
                self.op_stack.extend([0] * int(arg))
                self.pc += 1
            elif op == "PUSHF":
                assert arg is not None
                self.op_stack.append(float(arg))
                self.pc += 1
            elif op == "PUSHS":
                assert arg is not None
                s = arg.strip()
                if s.startswith('"') and s.endswith('"'):
                    s = s[1:-1].replace('\\"', '"').replace("\\\\", "\\")
                idx = len(self.string_heap)
                self.string_heap.append(s)
                self.op_stack.append(f"string#{idx}")
                self.pc += 1
            elif op == "PUSHG":
                assert arg is not None
                self.op_stack.append(self.op_stack[self.gp + int(arg)])
                self.pc += 1
            elif op == "STOREG":
                assert arg is not None
                self.op_stack[self.gp + int(arg)] = self.op_stack.pop()
                self.pc += 1
            elif op == "PUSHL":
                assert arg is not None
                self.op_stack.append(self.op_stack[self.fp + int(arg)])
                self.pc += 1
            elif op == "STOREL":
                assert arg is not None
                self.op_stack[self.fp + int(arg)] = self.op_stack.pop()
                self.pc += 1
            elif op == "PUSHGP":
                self.op_stack.append(_StackPtr(self.gp))
                self.pc += 1
            elif op == "PUSHFP":
                self.op_stack.append(_StackPtr(self.fp))
                self.pc += 1
            elif op == "PUSHSP":
                self.op_stack.append(_StackPtr(len(self.op_stack)))
                self.pc += 1
            elif op == "PADD":
                n = self.op_stack.pop()
                addr = self.op_stack.pop()
                self.op_stack.append(addr.add(int(n)))
                self.pc += 1
            elif op == "DUP":
                n = int(arg) if arg else 1
                val = self.op_stack[-1]
                self.op_stack.extend([val] * n)
                self.pc += 1
            elif op == "POP":
                n = int(arg) if arg else 1
                for _ in range(n):
                    self.op_stack.pop()
                self.pc += 1
            elif op == "SWAP":
                v = self.op_stack.pop()
                m = self.op_stack.pop()
                self.op_stack.append(v)
                self.op_stack.append(m)
                self.pc += 1
            elif op == "ADD":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(m + n)
                self.pc += 1
            elif op == "SUB":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(m - n)
                self.pc += 1
            elif op == "MUL":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(m * n)
                self.pc += 1
            elif op == "DIV":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                # Truncagem em direção a zero (confirmado pela Sonda 2)
                self.op_stack.append(int(m / n))
                self.pc += 1
            elif op == "MOD":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                # Resto com sinal do dividendo (confirmado pela Sonda 2)
                self.op_stack.append(m - int(m / n) * n)
                self.pc += 1
            elif op == "NOT":
                n = self.op_stack.pop()
                self.op_stack.append(1 if n == 0 else 0)
                self.pc += 1
            elif op == "INF":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(1 if m < n else 0)
                self.pc += 1
            elif op == "INFEQ":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(1 if m <= n else 0)
                self.pc += 1
            elif op == "SUP":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(1 if m > n else 0)
                self.pc += 1
            elif op == "SUPEQ":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(1 if m >= n else 0)
                self.pc += 1
            elif op == "EQUAL":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(1 if m == n else 0)
                self.pc += 1
            elif op == "AND":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(1 if (m != 0 and n != 0) else 0)
                self.pc += 1
            elif op == "OR":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(1 if (m != 0 or n != 0) else 0)
                self.pc += 1
            elif op == "FADD":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(float(m) + float(n))
                self.pc += 1
            elif op == "FSUB":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(float(m) - float(n))
                self.pc += 1
            elif op == "FMUL":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(float(m) * float(n))
                self.pc += 1
            elif op == "FDIV":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(float(m) / float(n))
                self.pc += 1
            elif op == "FSIN":
                self.op_stack.append(math.sin(float(self.op_stack.pop())))
                self.pc += 1
            elif op == "FCOS":
                self.op_stack.append(math.cos(float(self.op_stack.pop())))
                self.pc += 1
            elif op == "FINF":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(1 if float(m) < float(n) else 0)
                self.pc += 1
            elif op == "FINFEQ":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(1 if float(m) <= float(n) else 0)
                self.pc += 1
            elif op == "FSUP":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(1 if float(m) > float(n) else 0)
                self.pc += 1
            elif op == "FSUPEQ":
                n, m = self.op_stack.pop(), self.op_stack.pop()
                self.op_stack.append(1 if float(m) >= float(n) else 0)
                self.pc += 1
            elif op == "ITOF":
                self.op_stack.append(float(self.op_stack.pop()))
                self.pc += 1
            elif op == "FTOI":
                self.op_stack.append(int(self.op_stack.pop()))
                self.pc += 1
            elif op == "ATOI":
                self.op_stack.append(int(self._get_str(self.op_stack.pop())))
                self.pc += 1
            elif op == "ATOF":
                self.op_stack.append(float(self._get_str(self.op_stack.pop())))
                self.pc += 1
            elif op == "CONCAT":
                b = self._get_str(self.op_stack.pop())
                a = self._get_str(self.op_stack.pop())
                idx = len(self.string_heap)
                self.string_heap.append(a + b)
                self.op_stack.append(f"string#{idx}")
                self.pc += 1
            elif op == "READ":
                val = self.inputs[self.input_idx] if self.input_idx < len(self.inputs) else ""
                self.input_idx += 1
                idx = len(self.string_heap)
                self.string_heap.append(str(val))
                self.op_stack.append(f"string#{idx}")
                self.pc += 1
            elif op == "WRITEI":
                v = self.op_stack.pop()
                if not isinstance(v, int) or isinstance(v, bool):
                    raise RuntimeError(f"Illegal Operand: writei - element not Integer ({v!r})")
                self.output.append(str(v))
                self.pc += 1
            elif op == "WRITEF":
                v = self.op_stack.pop()
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    raise RuntimeError(f"Illegal Operand: writef - element not Float ({v!r})")
                self.output.append(str(float(v)))
                self.pc += 1
            elif op == "WRITES":
                self.output.append(self._get_str(self.op_stack.pop()))
                self.pc += 1
            elif op == "WRITELN":
                self.output.append("\n")
                self.pc += 1
            elif op == "PUSHA":
                assert arg is not None
                self.op_stack.append(arg)
                self.pc += 1
            elif op == "JUMP":
                assert arg is not None
                self.pc = self.labels[arg]
            elif op == "JZ":
                assert arg is not None
                v = self.op_stack.pop()
                self.pc = self.labels[arg] if v == 0 else self.pc + 1
            elif op == "CALL":
                target = self.op_stack.pop()
                self.call_stack.append((self.pc, self.fp))
                self.fp = len(self.op_stack)
                self.pc = self.labels[target]
            elif op == "RETURN":
                ret_pc, old_fp = self.call_stack.pop()
                self.fp = old_fp
                self.pc = ret_pc + 1
            elif op == "ALLOC":
                assert arg is not None
                base = self.heap_counter
                self.heap_counter += 1
                self.struct_heap[base] = [None] * int(arg)
                self.op_stack.append(_HeapPtr(base, 0))
                self.pc += 1
            elif op == "ALLOCN":
                n = int(self.op_stack.pop())
                base = self.heap_counter
                self.heap_counter += 1
                self.struct_heap[base] = [None] * n
                self.op_stack.append(_HeapPtr(base, 0))
                self.pc += 1
            elif op == "FREE":
                ptr = self.op_stack.pop()
                if isinstance(ptr, _HeapPtr):
                    self.struct_heap.pop(ptr.base, None)
                self.pc += 1
            elif op == "LOAD":
                assert arg is not None
                addr = self.op_stack.pop()
                self.op_stack.append(self._read_mem(addr, int(arg)))
                self.pc += 1
            elif op == "LOADN":
                idx = int(self.op_stack.pop())
                addr = self.op_stack.pop()
                self.op_stack.append(self._read_mem(addr, idx))
                self.pc += 1
            elif op == "STORE":
                assert arg is not None
                val = self.op_stack.pop()
                addr = self.op_stack.pop()
                self._write_mem(addr, int(arg), val)
                self.pc += 1
            elif op == "STOREN":
                val = self.op_stack.pop()
                idx = int(self.op_stack.pop())
                addr = self.op_stack.pop()
                self._write_mem(addr, idx, val)
                self.pc += 1
            else:
                raise RuntimeError(f"Instrução desconhecida: {op} (linha {line_no})")

        if steps >= max_steps:
            raise RuntimeError("Limite máximo de passos excedido (possível ciclo infinito).")
        return "".join(self.output)


def run_ewvm(code: str, inputs: Optional[list[str]] = None) -> str:
    """Executa `code` no simulador EWVM e devolve o stdout produzido."""
    return EWVMSimulator(code, inputs=inputs).run()