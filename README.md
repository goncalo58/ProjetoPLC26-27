# ProjetoPLC26-27
Gonçalo Miguel Abreu Pereira
Nuno Rei de Sousa Pinto
Tiago Varandas Guedes

# Compilador de Fortran 77 (ANSI X3.9-1978) para EWVM

Projeto de Processamento de Linguagens e Compiladores (2026/2027) desenvolvido em Python com PLY (`ply.lex` e `ply.yacc`).

## Estado Atual
* **Fase 1 — Análise Léxica (`src/lexer.py`)**: concluída.
* **Fase 2 — Análise Sintática e AST (`src/parser.py`, `src/ast_nodes.py`)**: concluída (gramática LALR(1) com 0 conflitos).
* **Fase 3 — Análise Semântica (`src/symbol_table.py`, `src/semantic.py`)**: concluída (tabela de símbolos, verificação de tipos, labels/DO/GOTO, arrays 1D, subprogramas e anotações para a Fase 4).
* **Fase 4 — Geração de Código EWVM**: próxima etapa.

## Estrutura do Repositório

```text
ProjetoPLC26-27/
├── src/
│   ├── lexer.py              # Fase 1: Análise Léxica
│   ├── ast_nodes.py          # Nós da AST, dump() e NodeVisitor
│   ├── parser.py             # Fase 2: Análise Sintática
│   ├── symbol_table.py       # Fase 3: Tabela de símbolos e âmbitos
│   ├── semantic.py           # Fase 3: Verificador semântico e anotações
│   └── fortran_compiler.py   # Interface de linha de comandos (CLI)
├── tests/
│   ├── examples/             # Os 7 programas oficiais do enunciado
│   ├── parser/               # Casos golden do parser (.f / .ast / .err)
│   ├── semantic/             # Casos golden inválidos da semântica (.f / .err)
│   ├── test_lexer.py
│   ├── test_parser.py
│   └── test_semantic.py
└── doc/
    ├── lexer.md
    ├── parser.md
    └── semantic.md
```

## Instalação e Utilização

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install ply pytest

# Fase 1: listar tokens
python src/fortran_compiler.py --tokens tests/examples/02_fatorial.f

# Fase 2: imprimir AST
python src/fortran_compiler.py --ast tests/examples/02_fatorial.f

# Fase 3: análise léxica + sintática + semântica
python src/fortran_compiler.py --check tests/examples/05_conversor.f

# Executar toda a bateria de testes
python -m pytest -v
```