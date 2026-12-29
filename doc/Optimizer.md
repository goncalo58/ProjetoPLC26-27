# Valorização B — Representação Intermédia e Otimizações (`-O`)

## 1. Arquitetura em Duas Camadas (`src/optimizer.py`)

Quando a flag `-O` é ativada na CLI, o compilador executa primeiro a análise semântica sobre a AST original (garantindo que erros em código morto continuam a ser detetados) e aplica depois duas camadas de otimização:

1. **Otimizações independentes da máquina (`optimize_ast`)**:
   * **Constant Folding:** avalia em tempo de compilação expressões aritméticas (`+`, `-`, `*`, `/`, `**`), relacionais e lógicas sobre literais.
   * **Simplificação Algébrica:** remove operações neutras (`x + 0`, `x - 0`, `x * 1`, `x / 1`, `x ** 1`, `+x`, `--x`, `.NOT. .NOT. x`).
   * **Eliminação de Código Morto (DCE):** substitui `IF (.TRUE.)` / `IF (.FALSE.)` e `IF` lógicos constantes pelo ramo ativo e descarta instruções inalcançáveis após `GOTO`, `RETURN` ou `STOP` até à próxima instrução com `label`.
2. **Otimizações locais / *Peephole* sobre a RI simbólica (`optimize_ir`)**:
   * Opera iterativamente até ponto fixo sobre a lista de `Instruction` do `Emitter` (`main` e `subprograms`).
   * **Dobragem na pilha:** `pushi a / pushi b / (add|sub|mul|div)` → `pushi res`.
   * **Identidades na pilha:** remove `pushi 0 / (add|sub)`, `pushi 1 / (mul|div)` e `not / not`.
   * **Otimização de saltos:** elimina `jump L` imediatamente seguido de `L:`; converte `pushi 0 / jz L` em `jump L`; remove `pushi 1 / jz L`.
   * **Código morto na RI:** remove instruções após `jump`, `stop` ou `return` até à etiqueta seguinte.

## 2. Utilização e Testes

```bash
source .venv/bin/activate
python src/fortran_compiler.py tests/examples/05_conversor.f -O -o 05_opt.vm
python -m pytest tests/test_optimizer.py -v
```