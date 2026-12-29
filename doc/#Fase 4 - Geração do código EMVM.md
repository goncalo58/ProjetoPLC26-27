# Fase 4 — Geração de Código EWVM

## 1. Decisões de Arquitetura

* **Visitor sobre a AST anotada (`src/codegen.py`)**: percorre a AST da Fase 2 consumindo diretamente `SemanticResult` (`scopes`, `procedures`, `annotations`), sem repetir inferência de tipos nem resolução de nomes.
* **Emissor simbólico (`src/emitter.py`)**: acumula instruções como objetos `Instruction(opcode, operand, comment, label)` divididos em quatro secções (`globals`, `main`, `subprograms`, `runtime`). A serialização para `.vm` ocorre apenas no fim (`to_vm()`), enquanto `format_ir()` expõe a lista simbólica via `--ir`, preparando o compilador para otimizações *peephole* na fase seguinte.
* **Rotinas de runtime sob demanda (`src/runtime_helpers.py`)**: `__ipow`, `__fpow` e `__sqrt` (Newton-Raphson) só são emitidas se efetivamente usadas pelo programa.

## 2. Layout de Memória e Frame de Ativação

* **Programa principal (`PROGRAM`)**: variáveis e temporários em `gp[0..G-1]` (`pushi 0` / `pushf 0.0` antes de `start`). Constantes `PARAMETER` são substituídas em tempo de compilação (*constant folding*).
* **Subprogramas (`FUNCTION` / `SUBROUTINE`)**:
  * Parâmetros formais (`1..n`): em `fp[-(n-k+1)]`, contendo **endereços** (passagem por referência).
  * Slot de retorno (só `FUNCTION`): reservado pelo chamador em `fp[-(n+1)]`.
  * Variáveis locais e temporários: em `fp[0..L-1]`, inicializados no prólogo e libertados explicitamente com `pop L` no epílogo antes de `return` (confirmado pela Sonda 6).

## 3. Tabela Construção Fortran → EWVM

| Construção | Tradução EWVM |
| :--- | :--- |
| Expressões (`+`, `-`, `*`, `/`) | RPN com `add`/`sub`/`mul`/`div` (`INTEGER`) ou `fadd`/`fsub`/`fmul`/`fdiv` (`REAL`); `itof`/`ftoi` onde anotado. |
| Relacionais e lógicas | `inf`/`infeq`/`sup`/`supeq`/`equal` (`finf`..`fsupeq` para `REAL`); `.NE.` = `equal` + `not`; `and`/`or`/`not`. |
| `IF` / `ELSEIF` / `ELSE` | Condição → `jz prox` → ramo → `jump fim`. |
| `DO` (plano e `DO`/`ENDDO`) | Avalia `start`, `stop`, `step` 1×; calcula `cnt = max(0, (stop-start+step)/step)`; testa `cnt > 0`; pilha `_open_dos` fecha DOs do mais interno para o mais externo no `CONTINUE`. |
| `GOTO n` | `jump <unidade>_l<n>` (etiquetas únicas por unidade). |
| Arrays 1D (`lower:upper`) | `alloc (upper - lower + 1)` na Struct Heap; acesso `A(i)` calcula `i - lower` (em compile-time se constante) + `loadn`/`storen`. |
| `PRINT *` / `READ *` | `writei`/`writef`/`writes` (`"T"`/`"F"` para `LOGICAL`) + `writeln`; `read` + `atoi`/`atof`. |
| `FUNCTION` / `SUBROUTINE` | Passagem por referência (`pushgp`/`pushfp` + `padd`; elementos de array via `base + idx + padd`; literais via slot oculto). Callee lê com `load 0` e escreve com `swap` + `store 0`. |

## 4. Resultados das Sondas na EWVM Real (`tests/probes/`)

* **Sondas 1–7, 9 e 10:** confirmaram `store 0` como `[addr, val]`, `pushl`/`storel` negativos, truncagem para zero em `div`/`mod`, `equal` com floats, retorno via slot do chamador + `pop N`, `padd` em pilha/heap, `read`+`atoi`/`atof`, etiquetas em minúsculas com `_` e `pusha` para a frente.
* **Descobertas críticas:** `return` não descarta locais acima de `FP` (Sonda 6 → `pop L` explícito no epílogo); `alloc n` inicializa células a `null` (Sonda 8).

## 5. Erros de Geração e Limitações

* **Erros claros (`CodeGenError`, código de saída ≠ 0):** potência `REAL ** REAL`, `MOD` com `REAL`, comparação de `CHARACTER` e intrínsecas não suportadas.
* **Limitações:** `CHARACTER` sem padding fixo; `READ *` lê um valor por linha; `PRINT *` sem espaços automáticos entre itens.

## 6. Execução e Testes

```bash
source .venv/bin/activate
python src/fortran_compiler.py tests/examples/05_conversor.f -o 05_conversor.vm
python src/fortran_compiler.py tests/examples/07_subroutine.f --ir
python -m pytest -v
```