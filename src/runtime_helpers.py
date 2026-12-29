"""Rotinas auxiliares de runtime em EWVM (emitidas apenas quando usadas).

Inclui:
- `__ipow`: potência inteira (INTEGER ** INTEGER)
- `__fpow`: potência real com expoente inteiro (REAL ** INTEGER)
- `__sqrt`: raiz quadrada real via método de Newton-Raphson (15 iterações)

Convenção de chamada (confirmada pelas Sondas 5 e 6):
- O chamador reserva o slot de retorno antes dos argumentos (`pushi 0` ou `pushf 0.0`),
  empilha os argumentos pela ordem, executa `pusha <rotina>` + `call` e limpa os
  argumentos com `pop <nargs>`.
- Cada rotina limpa explicitamente as suas variáveis locais com `pop <n_locais>`
  antes de `return` (Sonda 6).
"""

from __future__ import annotations

from src.emitter import Emitter


def emit_ipow(emitter: Emitter) -> None:
    """Emite `__ipow(base, exp)`: fp[-3]=ret, fp[-2]=base, fp[-1]=exp."""
    emitter.emit_label("__ipow", "runtime: INTEGER ** INTEGER")
    emitter.emit("pushi", 1, "fp[0]: res = 1")
    emitter.emit("pushl", -1, "fp[1]: e = exp")
    emitter.emit_label("__ipow_loop")
    emitter.emit("pushl", 1)
    emitter.emit("pushi", 0)
    emitter.emit("sup")
    emitter.emit("jz", "__ipow_end")
    emitter.emit("pushl", 0)
    emitter.emit("pushl", -2)
    emitter.emit("mul")
    emitter.emit("storel", 0)
    emitter.emit("pushl", 1)
    emitter.emit("pushi", 1)
    emitter.emit("sub")
    emitter.emit("storel", 1)
    emitter.emit("jump", "__ipow_loop")
    emitter.emit_label("__ipow_end")
    emitter.emit("pushl", 0)
    emitter.emit("storel", -3)
    emitter.emit("pop", 2)
    emitter.emit("return")


def emit_fpow(emitter: Emitter) -> None:
    """Emite `__fpow(base_f, exp_i)`: fp[-3]=ret, fp[-2]=base, fp[-1]=exp."""
    emitter.emit_label("__fpow", "runtime: REAL ** INTEGER")
    emitter.emit("pushf", 1.0, "fp[0]: res = 1.0")
    emitter.emit("pushl", -1, "fp[1]: e = exp")
    emitter.emit("pushi", 0, "fp[2]: neg = 0")
    # Se e < 0: neg = 1, e = -e
    emitter.emit("pushl", 1)
    emitter.emit("pushi", 0)
    emitter.emit("inf")
    emitter.emit("jz", "__fpow_loop")
    emitter.emit("pushi", 1)
    emitter.emit("storel", 2)
    emitter.emit("pushi", 0)
    emitter.emit("pushl", 1)
    emitter.emit("sub")
    emitter.emit("storel", 1)
    emitter.emit_label("__fpow_loop")
    emitter.emit("pushl", 1)
    emitter.emit("pushi", 0)
    emitter.emit("sup")
    emitter.emit("jz", "__fpow_done")
    emitter.emit("pushl", 0)
    emitter.emit("pushl", -2)
    emitter.emit("fmul")
    emitter.emit("storel", 0)
    emitter.emit("pushl", 1)
    emitter.emit("pushi", 1)
    emitter.emit("sub")
    emitter.emit("storel", 1)
    emitter.emit("jump", "__fpow_loop")
    emitter.emit_label("__fpow_done")
    emitter.emit("pushl", 2)
    emitter.emit("jz", "__fpow_ret")
    emitter.emit("pushf", 1.0)
    emitter.emit("pushl", 0)
    emitter.emit("fdiv")
    emitter.emit("storel", 0)
    emitter.emit_label("__fpow_ret")
    emitter.emit("pushl", 0)
    emitter.emit("storel", -3)
    emitter.emit("pop", 3)
    emitter.emit("return")


def emit_sqrt(emitter: Emitter) -> None:
    """Emite `__sqrt(x)`: Newton-Raphson (15 iterações). fp[-2]=ret, fp[-1]=x."""
    emitter.emit_label("__sqrt", "runtime: SQRT(REAL)")
    emitter.emit("pushl", -1, "fp[0]: g = x")
    emitter.emit("pushi", 15, "fp[1]: iter = 15")
    # Se x <= 0.0, devolve 0.0
    emitter.emit("pushl", -1)
    emitter.emit("pushf", 0.0)
    emitter.emit("finfeq")
    emitter.emit("jz", "__sqrt_loop")
    emitter.emit("pushf", 0.0)
    emitter.emit("storel", 0)
    emitter.emit("jump", "__sqrt_end")
    emitter.emit_label("__sqrt_loop")
    emitter.emit("pushl", 1)
    emitter.emit("pushi", 0)
    emitter.emit("sup")
    emitter.emit("jz", "__sqrt_end")
    # g = 0.5 * (g + x / g)
    emitter.emit("pushl", 0)
    emitter.emit("pushl", -1)
    emitter.emit("pushl", 0)
    emitter.emit("fdiv")
    emitter.emit("fadd")
    emitter.emit("pushf", 0.5)
    emitter.emit("fmul")
    emitter.emit("storel", 0)
    emitter.emit("pushl", 1)
    emitter.emit("pushi", 1)
    emitter.emit("sub")
    emitter.emit("storel", 1)
    emitter.emit("jump", "__sqrt_loop")
    emitter.emit_label("__sqrt_end")
    emitter.emit("pushl", 0)
    emitter.emit("storel", -2)
    emitter.emit("pop", 2)
    emitter.emit("return")