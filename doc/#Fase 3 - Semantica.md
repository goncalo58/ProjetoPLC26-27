# Fase 3 — Análise Semântica

## 1. Decisões de Arquitetura

O analisador semântico foi implementado em Python num único módulo (`src/semantic.py`), percorrendo a AST produzida na Fase 2 com base no padrão `NodeVisitor` de `src/ast_nodes.py`.

Principais decisões:
- **Encapsulamento sem estado global**: toda a lógica está encapsulada em `SemanticAnalyzer` e exposta através da função `analyze_semantics(program)`, que limpa as estruturas internas no início de cada análise e devolve um `SemanticResult(ok, errors, warnings, scopes)`.
- **Declaração obrigatória**: por decisão de projeto, **todas as variáveis têm de ser explicitamente declaradas**, mesmo na ausência de `IMPLICIT NONE`, para cumprir a verificação de identificadores não declarados pedida no enunciado. Ainda assim, a flag `implicit_none` é registada em `UnitScope` e a regra implícita clássica (`I`–`N` → `INTEGER`, restantes → `REAL`) continua a ser usada internamente para tipar símbolos que só aparecem em `DIMENSION` ou argumentos ainda sem declaração explícita.
- **Análise em duas passagens**:
  1. **Recolha de subprogramas**: percorre todas as unidades de programa (`program.units`) para detetar nomes de unidades duplicados e registar `FUNCTION` e `SUBROUTINE` em `self.procedures`, permitindo invocações antes da respetiva definição (*forward references*).
  2. **Percurso e validação por unidade**: visita cada `ProgramUnit` com o seu próprio `UnitScope` isolado (tabela de símbolos local, labels definidos e destinos de `GOTO`).
- **Símbolos não declarados com recuperação**: quando `_ensure_symbol()` encontra um identificador não declarado, regista o erro e insere o símbolo na tabela local com tipo implícito para evitar erros repetidos em cascata nas utilizações seguintes.
- **Funções intrínsecas**: suportadas através da tabela `INTRINSICS` (`MOD`, `ABS`, `MAX`, `MIN`, `SQRT`, `INT`, `INTEGER`, `REAL`), validando aridade e argumentos numéricos.

---

## 2. Estruturas de Dados e Fluxo

`AST (Program)` → `src/semantic.py` (`SemanticAnalyzer.analyze()`) → `SemanticResult(ok, errors, warnings, scopes)`

| Estrutura | Campos principais | Função |
| :--- | :--- | :--- |
| `SemanticError` | `line`, `col`, `message`, `severity` (`"ERROR"` \| `"WARNING"`) | Representa um erro ou aviso semântico com formatação legível (inclui propriedade `column`). |
| `Symbol` | `name`, `kind`, `dtype`, `line`, `col`, `dims`, `is_param`, `is_arg`, `typed` | Entrada na tabela de símbolos (`kind`: `"VAR"`, `"ARRAY"`, `"FUNCTION"`, `"PARAM"`; `is_param` distingue constantes `PARAMETER` de argumentos formais `is_arg`; `typed=False` assinala arrays vistos apenas em `DIMENSION`). |
| `UnitScope` | `kind`, `name`, `symbols`, `defined_labels`, `goto_targets`, `implicit_none` | Âmbito isolado de cada unidade (`PROGRAM`, `SUBROUTINE` ou `FUNCTION`). |
| `SemanticResult` | `ok`, `errors`, `warnings`, `scopes` | Resultado final da análise semântica, com os âmbitos indexados pelo nome da unidade. |

---

## 3. Verificações Semânticas Implementadas

### 3.1 Declarações e Tabela de Símbolos
- **Unidades duplicadas**: deteta múltiplas unidades (`PROGRAM`, `SUBROUTINE`, `FUNCTION`) com o mesmo nome.
- **Redeclarações**: impede redeclarar variáveis, arrays já dimensionados (`DIMENSION` repetido) ou constantes `PARAMETER`. Permite apenas o refinamento esperado de tipo para argumentos formais (`is_arg=True`), nomes de `FUNCTION` (variável de retorno) e arrays previamente declarados apenas em `DIMENSION` (`typed=False`).
- **Constantes `PARAMETER`**: atribui `is_param=True` e impede qualquer atribuição posterior ao símbolo.

### 3.2 Tipos e Operações
- **Atribuição (`Assign`)**: verifica compatibilidade entre o tipo do alvo e da expressão. Conversões entre `INTEGER` e `REAL` geram **aviso** (*conversão implícita*); restantes incompatibilidades geram **erro**. Em `A(I) = ...`, exige que `A` seja um `ARRAY`.
- **Operações binárias (`BinOp`)**:
  - Aritméticas (`+`, `-`, `*`, `/`, `**`): exigem operandos numéricos (`INTEGER` ou `REAL`); devolvem `REAL` se algum operando for `REAL`, caso contrário `INTEGER`.
  - Concatenação (`//`): exige ambos os operandos `CHARACTER`.
  - Relacionais (`.EQ.`, `.NE.`, `.LT.`, `.LE.`, `.GT.`, `.GE.`): aceitam pares numéricos ou pares `CHARACTER`; devolvem `LOGICAL`.
  - Lógicas (`.AND.`, `.OR.`, `.EQV.`, `.NEQV.`): exigem ambos os operandos `LOGICAL`; devolvem `LOGICAL`.
- **Operações unárias (`UnaryOp`)**: `.NOT.` exige `LOGICAL`; `+` e `-` exigem tipo numérico.
- **Condições (`IfBlock`, `ElseIfBranch`, `LogicalIf`)**: a condição tem de ter tipo `LOGICAL`.
- **Ciclos (`DoLoop`, `DoBlock`)**: a variável de controlo tem de ser `INTEGER` escalar (não array) e os limites (`start`, `stop`, `step`) têm de ser `INTEGER`.
- **Arrays usados sem índice**: em expressões normais, referenciar o nome de um `ARRAY` sem parênteses produz erro. No entanto, em `PRINT`, `WRITE`, `READ` e na passagem de argumentos (`_visit_allowing_array`), o nome de um array inteiro é aceite.

### 3.3 Labels e Fluxo de Controlo
- **Labels duplicados**: detetados em `_visit_stmt_with_label()` dentro de cada `UnitScope`.
- **Saltos (`GOTO`)**: os destinos são acumulados em `goto_targets` e validados no final da unidade (incluindo `end_label` do `END`) para detetar labels inexistentes.
- **Emparelhamento e aninhamento de `DO label`**: em `_visit_block()`, mantém-se uma pilha `open_dos` por bloco:
  - O fecho de um `DoLoop` tem de ocorrer numa instrução `CONTINUE` com o label correspondente.
  - Deteta ciclos `DO` mal aninhados (fecho fora da ordem LIFO).
  - Deteta ciclos `DO` abertos sem o respetivo `CONTINUE` no mesmo bloco.

### 3.4 Resolução de `ArrayOrCall` e Subprogramas
- **`CALL`**: exige que o nome exista em `self.procedures` e seja uma `SUBROUTINE` (rejeita `FUNCTION` ou nomes inexistentes) e valida os argumentos via `_check_args()`.
- **`ArrayOrCall` em expressões**:
  1. Se for `ARRAY` no âmbito atual: valida que todos os índices são `INTEGER` e que o número de índices coincide com `len(sym.dims)`.
  2. Se for `FUNCTION` definida em `self.procedures`: valida os argumentos e verifica se o tipo declarado localmente (caso exista) coincide com o tipo de retorno da função.
  3. Se estiver em `INTRINSICS`: valida número de argumentos e se todos são numéricos.
  4. Caso contrário: emite erro (`não é um array nem uma função conhecida`).
- **Validação de argumentos (`_check_args`)**: verifica aridade, correspondência de tipos e compatibilidade array/escalar (um array inteiro só casa com parâmetro array; um escalar não casa com parâmetro array, aceitando-se elemento de array `A(I)`).

---

## 4. Tabela de Funções Intrínsecas

| Nome | Mín. Args | Máx. Args | Tipo de Retorno |
| :--- | :---: | :---: | :--- |
| `MOD` | 2 | 2 | `REAL` se algum arg. for `REAL`, senão `INTEGER` |
| `ABS` | 1 | 1 | `REAL` se o arg. for `REAL`, senão `INTEGER` |
| `MAX` | 2 | 99 | `REAL` se algum arg. for `REAL`, senão `INTEGER` |
| `MIN` | 2 | 99 | `REAL` se algum arg. for `REAL`, senão `INTEGER` |
| `SQRT` | 1 | 1 | `REAL` |
| `INT` | 1 | 1 | `INTEGER` |
| `INTEGER` | 1 | 1 | `INTEGER` |
| `REAL` | 1 | 1 | `REAL` |

---

## 5. Limitações e Simplificações Assumidas

- **Declaração obrigatória**: não é permitida a criação implícita de variáveis pelo primeiro uso (mesmo sem `IMPLICIT NONE`).
- **Tipos `CHARACTER` e strings**: não são verificados comprimentos de `CHARACTER*N` nem limites de índice em arrays em tempo de compilação.
- **Funções intrínsecas**: a validação exige argumentos numéricos, sem regras específicas por tipo exato em casos como `MOD` com argumentos mistos.
- **Passagem de `end_label`**: o `end_label` da unidade é registado em `defined_labels` no fim da unidade, mas não verifica duplicação prévia caso o mesmo label já tenha sido usado no corpo.
- **Integração CLI**: o ponto de entrada programático é `analyze_semantics(program)` (ainda não ligado a uma flag específica em `src/fortran_compiler.py`).

---

## 6. Execução e Testes

```bash
# Correr a suite de testes
python -m pytest -v
```

Utilização programática a partir da AST da Fase 2:

```python
from src.parser import parse
from src.semantic import analyze_semantics

parsed = parse(source)
if not parsed.lex_errors and not parsed.syntax_errors:
    sem = analyze_semantics(parsed.ast)
    for w in sem.warnings:
        print(w)
    for e in sem.errors:
        print(e)
```