# Fase 3 — Análise Semântica

## 1. Decisões de Arquitetura

* **Separação entre tabela de símbolos e verificador**: os modelos de dados residem em `src/symbol_table.py` (`Symbol`, `ProcedureInfo`, `UnitScope`, `SymbolTable`) e o percurso/validação em `src/semantic.py` (`SemanticAnalyzer(NodeVisitor)`), sem estado global mutável.
* **Análise em duas passagens**:
  1. Recolha global de subprogramas (`FUNCTION` e `SUBROUTINE`) em `SymbolTable.procedures` e deteção de unidades duplicadas, permitindo *forward references* (ex.: `PROGRAM` antes de `SUBROUTINE`/`FUNCTION`).
  2. Validação isolada de cada `ProgramUnit` com o seu próprio `UnitScope`.
* **Política de declaração obrigatória**: todas as variáveis têm de ser explicitamente declaradas, mesmo sem `IMPLICIT NONE`, para cumprir diretamente o requisito do enunciado (*"verificação de identificadores não declarados"*). Por isso, `IMPLICIT NONE` é aceite como *no-op* e não existe campo morto `implicit_none` em `UnitScope`.
* **Ciclo `DO label` terminado em `CONTINUE`**: o enunciado exige explicitamente a *"correspondência entre os labels dos ciclos DO e as respetivas instruções CONTINUE"*. Esta simplificação face ao Fortran 77 completo (onde qualquer instrução executável pode fechar o ciclo) é assumida e comunicada na mensagem de erro.
* **`DOUBLE PRECISION` e arrays 1D**: `DOUBLE PRECISION` é normalizado para `REAL` na verificação de tipos; arrays são estritamente unidimensionais com suporte a intervalos `lower:upper` (`lower <= upper`, 1-based por omissão).
* **Anotações sem mutar a AST**: toda a informação para a Fase 4 é guardada em `SemanticAnnotations` (indexada por `id(nó)`), mantendo `src/ast_nodes.py` e `dump()` intactos.

---

## 2. Estrutura da Tabela de Símbolos (`src/symbol_table.py`)

| Estrutura | Campos principais | Papel |
| :--- | :--- | :--- |
| `Symbol` | `name`, `kind` (`VAR`/`ARRAY`/`PARAM`/`FUNCTION`/`CONSTANT`), `dtype`, `line`, `col`, `dims` (`[(lower, upper)]`), `is_param`, `is_arg`, `typed`, `const_value` | Entrada de variável, array, parâmetro formal, variável de retorno de função ou constante `PARAMETER`. |
| `ProcedureInfo` | `name`, `kind` (`FUNCTION`/`SUBROUTINE`), `params`, `param_types`, `return_type`, `line`, `col` | Assinatura global de subprogramas para validar `CALL` e chamadas a funções. |
| `UnitScope` | `kind`, `name`, `symbols`, `defined_labels`, `goto_targets`, `assigned_return` | Âmbito isolado de uma unidade de programa. |
| `SymbolTable` | `scopes`, `procedures` | Contentor global devolvido em `SemanticResult`. |

---

## 3. Regras de Tipos (Operador × Operandos → Resultado)

`DOUBLE PRECISION` é normalizado para `REAL`.

| Operador / Contexto | Operando(s) válidos | Resultado | Notas / Avisos |
| :--- | :--- | :--- | :--- |
| `+`, `-`, `*`, `/`, `**` | `(INTEGER, INTEGER)` | `INTEGER` | Divisão por constante `0` → **aviso**. |
| `+`, `-`, `*`, `/`, `**` | `(INTEGER, REAL)`, `(REAL, INTEGER)`, `(REAL, REAL)` | `REAL` | Promove `INTEGER → REAL` (anotado). |
| `+`, `-` (unários) | `INTEGER` \| `REAL` | Mesmo tipo | Rejeita `LOGICAL`/`CHARACTER`. |
| `//` | `(CHARACTER, CHARACTER)` | `CHARACTER` | — |
| `.EQ.`, `.NE.`, `.LT.`, `.LE.`, `.GT.`, `.GE.` | Par numérico ou `(CHARACTER, CHARACTER)` | `LOGICAL` | Promove `INTEGER → REAL` se misto. |
| `.AND.`, `.OR.`, `.EQV.`, `.NEQV.` | `(LOGICAL, LOGICAL)` | `LOGICAL` | — |
| `.NOT.` | `LOGICAL` | `LOGICAL` | — |
| Atribuição `REAL = INTEGER` | `REAL` ← `INTEGER` | Válido | Sem erro nem aviso (promoção anotada). |
| Atribuição `INTEGER = REAL` | `INTEGER` ← `REAL` | Válido | **Aviso** de truncagem (conversão anotada). |
| Condição de `IF` / `ELSEIF` | `LOGICAL` | Válido | Outro tipo → erro. |
| Variável e limites de `DO` | `INTEGER` escalar | Válido | Real, array ou `PARAMETER` → erro. |

---

## 4. Catálogo de Erros e Avisos

| Severidade | Condição | Mensagem emitida (padrão) |
| :--- | :--- | :--- |
| **ERROR** | Identificador não declarado | `identificador '<X>' não declarado.` |
| **ERROR** | Identificador / parâmetro / função redeclarado | `identificador '<X>' redeclarado (já declarado na linha <L>).` |
| **ERROR** | Unidade duplicada | `unidade '<U>' definida mais do que uma vez.` |
| **ERROR** | Tipos incompatíveis em atribuição | `não é possível atribuir <T2> a <T1>.` |
| **ERROR** | Operação aritmética / lógica / relacional inválida | `operação '<op>' inválida entre <T1> e <T2>.` / `exige LOGICAL...` |
| **ERROR** | Condição de `IF` não lógica | `condição de IF deve ser LOGICAL, obteve <T>.` |
| **ERROR** | `DO` sem `CONTINUE`, mal aninhado ou terminado noutra instrução | `ciclo DO sem 'CONTINUE'...` / `ciclos DO mal aninhados...` / `tem de terminar num CONTINUE...` |
| **ERROR** | `GOTO` para label inexistente / label duplicado | `GOTO para label inexistente <L>.` / `label <L> duplicado...` |
| **ERROR** | Array >1D, limites invertidos, índice não inteiro ou fora de limites | `apenas arrays unidimensionais são suportados.` / `limites inválidos...` / `fora dos limites [lo:hi]...` |
| **ERROR** | `CALL` inválido, aridade/tipo de argumento errado | `CALL inválido...` / `espera <N> argumento(s)...` / `esperava <T1>, recebeu <T2>.` |
| **ERROR** | `FUNCTION` sem retorno ou atribuída fora do corpo | `a função '<F>' nunca atribui um valor de retorno...` / `fora do seu corpo.` |
| **ERROR** | Alteração de `PARAMETER` (`Assign`, `READ`, `DO`) | `não é permitido atribuir/ler... PARAMETER...` |
| **WARNING** | Atribuição `REAL` → `INTEGER` | `conversão implícita de REAL para INTEGER (possível perda de precisão por truncagem).` |
| **WARNING** | `RETURN` no programa principal | `instrução RETURN no programa principal (use STOP ou END).` |
| **WARNING** | Divisão por constante zero | `divisão por constante zero.` |
| **WARNING** | Sombreamento de intrínseca ou subrotina | `declaração local '<X>' sombreia...` |

---

## 5. Estratégia de Propagação de Erros (`"UNKNOWN"`)

Quando um identificador não está declarado, `_ensure_symbol()` regista um único erro e insere o símbolo com `dtype="UNKNOWN"`. Qualquer expressão com erro de tipo devolve `"UNKNOWN"`. Operadores, condições, atribuições, índices e argumentos ignoram verificações adicionais quando recebem `"UNKNOWN"`, eliminando cascatas de erros derivados e permitindo reportar todos os erros independentes do ficheiro numa única passagem.

---

## 6. Anotações para a Fase 4 (`SemanticAnnotations`)

`analyze_semantics(program)` devolve `SemanticResult(ok, errors, warnings, scopes, procedures, annotations)`:

* `annotations.expr_types[id(expr)]` → `"INTEGER" | "REAL" | "LOGICAL" | "CHARACTER" | "UNKNOWN"` (escolhe `ADD` vs `FADD`, `WRITEI` vs `WRITEF`).
* `annotations.resolved_calls[id(node)]` → `("ARRAY", Symbol)` | `("FUNCTION", ProcedureInfo)` | `("INTRINSIC", None)`.
* `annotations.resolved_symbols[id(node)]` → `Symbol` resolvido para `Var`, alvos de `Assign`/`Read` e variável de controlo de `DO`.
* `annotations.implicit_conversions[id(expr)]` → `("INTEGER", "REAL")` ou `("REAL", "INTEGER")` para emitir `ITOF`/`FTOI` na EWVM.

---

## 7. Subprogramas: Exemplo 5 (`FUNCTION`) e Exemplo 7 (`SUBROUTINE`)

* **Nome de função (Exemplo 5)**: dentro de `INTEGER FUNCTION CONVRT(N, B)`, `CONVRT` é registado com `kind="FUNCTION"` e permite `CONVRT = VAL` (marcando `assigned_return=True`). No `PROGRAM CONVERSOR`, `INTEGER CONVRT` declara o tipo de retorno esperado sem gerar erro de sombreamento nem redeclaração; tentar `CONVRT = 5` no `PROGRAM` é rejeitado.
* **Passagem por referência (Exemplo 7)**: em `CALL TROCA(A, B)`, `_check_args()` valida aridade, correspondência exata de tipos e compatibilidade escalar/array, mantendo o `Symbol` resolvido nos argumentos para a Fase 4 passar endereços na EWVM.

---

## 8. Limitações Assumidas

* Declaração explícita obrigatória mesmo sem `IMPLICIT NONE`.
* Ciclos `DO label` têm de terminar numa instrução `CONTINUE`.
* Arrays estritamente unidimensionais; verificação de limites em tempo de compilação apenas para índices constantes.
* `DOUBLE PRECISION` tratado como `REAL`; comprimentos de `CHARACTER*N` não são verificados em atribuições.

---

## 9. Instalação, Execução e Testes

```bash
source .venv/bin/activate
python src/fortran_compiler.py --check tests/examples/05_conversor.f
python -m pytest -v
```