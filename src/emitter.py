"""Emissor simbólico de instruções EWVM (Fase 4).

Acumula instruções como objetos estruturados (`Instruction`) separados por
secções (`globals`, `main`, `subprograms`, `runtime`) antes da serialização
para texto `.vm`. Esta representação simbólica permite inspeção via `--ir` e
prepara o compilador para otimizações peephole numa fase futura.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class Instruction:
    """Representa uma instrução EWVM ou uma etiqueta simbólica."""

    opcode: str  # mnemónica em minúsculas (ex.: "pushi", "add") ou "" se só label
    operand: Optional[str | int | float] = None
    comment: Optional[str] = None
    label: Optional[str] = None

    def format(self) -> str:
        """Formata a instrução ou etiqueta em texto Assembly EWVM."""
        if self.label is not None and not self.opcode:
            line = f"{self.label}:"
            if self.comment:
                return f"{line}    // {self.comment}"
            return line

        if self.operand is not None:
            text = f"    {self.opcode} {self.operand}"
        else:
            text = f"    {self.opcode}"

        if self.comment:
            return f"{text:<32} // {self.comment}"
        return text


class Emitter:
    """Gestor de secções, etiquetas únicas e emissão simbólica de código EWVM."""

    SECTIONS = ("globals", "main", "subprograms", "runtime")

    def __init__(self) -> None:
        self._sections: dict[str, list[Instruction]] = {s: [] for s in self.SECTIONS}
        self._current_section: str = "main"
        self._label_counter: int = 0

    def set_section(self, name: str) -> None:
        """Seleciona a secção ativa de emissão."""
        if name not in self._sections:
            raise ValueError(f"Secção desconhecida: {name!r}")
        self._current_section = name

    def new_label(self, prefix: str = "l") -> str:
        """Gera uma etiqueta única no ficheiro inteiro (em minúsculas)."""
        self._label_counter += 1
        return f"{prefix.lower()}_{self._label_counter}"

    def emit(
        self,
        opcode: str,
        operand: Optional[str | int | float] = None,
        comment: Optional[str] = None,
    ) -> None:
        """Adiciona uma instrução à secção ativa."""
        self._sections[self._current_section].append(
            Instruction(opcode=opcode.lower(), operand=operand, comment=comment)
        )

    def emit_label(self, label: str, comment: Optional[str] = None) -> None:
        """Adiciona uma etiqueta à secção ativa."""
        self._sections[self._current_section].append(
            Instruction(opcode="", label=label.lower(), comment=comment)
        )

    def get_instructions(self) -> list[Instruction]:
        """Devolve a lista plana de todas as instruções pela ordem das secções."""
        result: list[Instruction] = []
        for sec in self.SECTIONS:
            result.extend(self._sections[sec])
        return result

    def format_ir(self) -> str:
        """Formata a representação simbólica interna (para a flag `--ir`)."""
        lines: list[str] = []
        for sec in self.SECTIONS:
            insts = self._sections[sec]
            if insts:
                lines.append(f"; === SECTION: {sec.upper()} ===")
                for idx, inst in enumerate(insts):
                    if inst.label is not None and not inst.opcode:
                        lines.append(f"  [{idx:03d}] LABEL {inst.label}")
                    else:
                        op_str = f" {inst.operand}" if inst.operand is not None else ""
                        cmt_str = f"  ; {inst.comment}" if inst.comment else ""
                        lines.append(f"  [{idx:03d}] {inst.opcode.upper()}{op_str}{cmt_str}")
        return "\n".join(lines) + "\n"

    def to_vm(self) -> str:
        """Serializa todas as secções para código Assembly EWVM (`.vm`)."""
        blocks: list[str] = []
        for sec in self.SECTIONS:
            insts = self._sections[sec]
            if insts:
                lines: list[str] = []
                for inst in insts:
                    if sec == "globals" and inst.opcode:
                        # Globais e `start` sem indentação, seguindo o estilo canónico.
                        raw = inst.format().lstrip()
                        lines.append(raw)
                    elif inst.opcode in ("start", "stop") and sec == "main":
                        lines.append(inst.format().lstrip())
                    else:
                        lines.append(inst.format())
                blocks.append("\n".join(lines))
        return "\n\n".join(blocks) + "\n"