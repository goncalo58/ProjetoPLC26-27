"""Tabela de símbolos e estruturas de âmbito para a Análise Semântica (Fase 3).

Separa os modelos de dados (símbolos, procedimentos globais e âmbitos por
unidade de programa) do verificador semântico em `src/semantic.py`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Symbol:
    """Entrada na tabela de símbolos de uma unidade de programa."""

    name: str
    kind: str  # "VAR" | "ARRAY" | "PARAM" | "FUNCTION" | "CONSTANT"
    dtype: str  # "INTEGER" | "REAL" | "LOGICAL" | "CHARACTER" | "UNKNOWN"
    line: int
    col: int
    dims: list[tuple[int, int]] = field(default_factory=list)  # lista de (lower, upper)
    is_param: bool = False  # True se for constante declarada por PARAMETER
    is_arg: bool = False  # True se for argumento formal de FUNCTION/SUBROUTINE
    typed: bool = True  # False se o tipo explícito ainda não foi declarado
    const_value: Optional[int | float | bool | str] = None


@dataclass
class ProcedureInfo:
    """Metadados globais de uma `FUNCTION` ou `SUBROUTINE`."""

    name: str
    kind: str  # "FUNCTION" | "SUBROUTINE"
    params: list[str]
    param_types: dict[str, tuple[str, bool]]  # nome -> (dtype, is_array)
    return_type: Optional[str]  # None para SUBROUTINE
    line: int
    col: int


@dataclass
class UnitScope:
    """Âmbito isolado de uma unidade de programa (`PROGRAM`, `SUBROUTINE`, `FUNCTION`).

    Nota: `implicit_none` foi removido intencionalmente porque, por decisão de
    projeto alinhada com o enunciado, a declaração explícita é obrigatória em
    todas as unidades (com ou sem `IMPLICIT NONE`).
    """

    kind: str  # "PROGRAM" | "SUBROUTINE" | "FUNCTION"
    name: str
    symbols: dict[str, Symbol] = field(default_factory=dict)
    defined_labels: dict[int, int] = field(default_factory=dict)  # label -> linha
    goto_targets: list[tuple[int, int, int, tuple[int, ...]]] = field(default_factory=list)  # (target, line, col, bloco)
    label_blocks: dict[int, tuple[int, ...]] = field(default_factory=dict)  # label -> bloco
    assigned_return: bool = False

    def lookup(self, name: str) -> Optional[Symbol]:
        """Devolve o símbolo com nome `name` neste âmbito, ou None."""
        return self.symbols.get(name)

    def define(self, symbol: Symbol) -> None:
        """Regista ou atualiza `symbol` neste âmbito."""
        self.symbols[symbol.name] = symbol


@dataclass
class SymbolTable:
    """Tabela de símbolos global: âmbitos por unidade e tabela de subprogramas."""

    scopes: dict[str, UnitScope] = field(default_factory=dict)
    procedures: dict[str, ProcedureInfo] = field(default_factory=dict)

    def add_scope(self, scope: UnitScope) -> None:
        """Regista o âmbito de uma unidade de programa."""
        self.scopes[scope.name] = scope

    def get_scope(self, name: str) -> Optional[UnitScope]:
        """Devolve o âmbito da unidade `name`, ou None."""
        return self.scopes.get(name)

    def add_procedure(self, proc: ProcedureInfo) -> None:
        """Regista uma `FUNCTION` ou `SUBROUTINE` na tabela global."""
        self.procedures[proc.name] = proc

    def get_procedure(self, name: str) -> Optional[ProcedureInfo]:
        """Devolve os metadados do subprograma `name`, ou None."""
        return self.procedures.get(name)