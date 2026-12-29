# Compilador de Fortran 77 (ANSI X3.9-1978) para EWVM

Projeto de Processamento de Linguagens e Compiladores (2026/2027) em Python/PLY.

## Estado do Projeto
- **Fase 1 — Análise Léxica (`src/lexer.py`)**: concluída.
- **Fase 2 — Análise Sintática e AST (`src/parser.py`, `src/ast_nodes.py`)**: concluída (LALR(1), 0 conflitos).
- **Fase 3 — Análise Semântica (`src/symbol_table.py`, `src/semantic.py`)**: concluída.
- **Fase 4 — Geração de Código EWVM (`src/emitter.py`, `src/codegen.py`, `src/runtime_helpers.py`)**: concluída.
- **Valorização A — Subprogramas (`FUNCTION`/`SUBROUTINE`)**: concluída (com passagem por referência).
- **Valorização B — Otimização (`src/optimizer.py`, flag `-O`)**: concluída (otimizações sobre a AST e *peephole* sobre a RI simbólica).

## Estrutura do Repositório

```text
ProjetoPLC26-27/
├── fortran_compiler.py   # Wrapper CLI na raiz do projeto
├── src/
│   ├── lexer.py
│   ├── ast_nodes.py
│   ├── parser.py
│   ├── symbol_table.py
│   ├── semantic.py
│   ├── emitter.py
│   ├── runtime_helpers.py
│   ├── codegen.py
│   ├── optimizer.py
│   └── fortran_compiler.py
├── tests/
│   ├── examples/         # 7 exemplos oficiais do enunciado
│   ├── probes/           # Sondas de validação na EWVM real
│   ├── codegen/          # 12 casos golden (.f, .in, .out, .vm)
│   ├── ewvm_sim.py       # Simulador mínimo EWVM para testes
│   ├── test_lexer.py
│   ├── test_parser.py
│   ├── test_semantic.py
│   ├── test_codegen.py
│   └── test_optimizer.py
├── doc/
│   ├── codegen.md        # Documentação técnica da Fase 4
│   └── optimizer.md      # Documentação técnica da Valorização B
└── README.md
```

## Utilização

```bash
source .venv/bin/activate

# Compilar para EWVM (gera <nome>.vm por omissão)
python fortran_compiler.py tests/examples/05_conversor.f
python fortran_compiler.py tests/examples/05_conversor.f -o saida.vm

# Compilar com otimização (-O) — Valorização B
python fortran_compiler.py tests/examples/05_conversor.f -O -o saida_opt.vm
python fortran_compiler.py tests/examples/07_subroutine.f -O --ir

# Imprimir representação simbólica intermédia (--ir)
python fortran_compiler.py tests/examples/07_subroutine.f --ir

# Fases individuais
python fortran_compiler.py --tokens tests/examples/02_fatorial.f
python fortran_compiler.py --ast tests/examples/02_fatorial.f
python fortran_compiler.py --check tests/examples/05_conversor.f

# Bateria completa de testes (221 testes — Fases 1 a 4 + Valorizações A e B)
python -m pytest -v
```