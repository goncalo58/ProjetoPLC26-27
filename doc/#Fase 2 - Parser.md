# Fase 2 — Análise Sintática e Construção da AST

## 1. Decisões de Arquitetura

* **AST baseada em `dataclasses` (`src/ast_nodes.py`)**: cada construção sintática é representada por um nó tipado contendo `line` e `col` (1-based) extraídos diretamente dos tokens do lexer. Inclui `dump()` para visualização textual estável e `NodeVisitor` (despacho por nome de classe) para as Fases 3 e 4.
* **Sem `tracking=True` no `ply.yacc`**: em vez de adicionar propriedades `lineno`/`lexpos` ao wrapper `FortranLexer`, a posição de cada nó é obtida diretamente dos tokens (`tok.lineno`, `tok.col`).
* **`IF` em bloco aninhado vs `DO` com label plano**:
  * O `IF ... THEN ... ENDIF` é aninhado pela gramática (`IfBlock`), porque o terminador `ENDIF` delimita univocamente o bloco.
  * O `DO label var = e1, e2 [, e3]` gera um nó **plano** (`DoLoop`) na `stmt_list`, porque em Fortran 77 a instrução terminal pode ser qualquer instrução executável, múltiplos `DO` podem partilhar o mesmo label, e a validação `DO ↔ label` pertence à Análise Semântica (Fase 3).
  * O `DO var = e1, e2 [, e3] ... ENDDO` (extensão estruturada) é aninhado (`DoBlock`).
* **Ordem de declarações**: cada unidade impõe `decl_list` antes de `stmt_list`. Declarações após instruções executáveis produzem uma mensagem de erro específica.
* **Cabeçalho explícito de unidade**: todas as unidades exigem cabeçalho (`PROGRAM`, `SUBROUTINE` ou `[tipo] FUNCTION`), evitando ambiguidades entre unidades consecutivas no mesmo ficheiro.
* **Tabelas PLY**: o parser é construído com `write_tables=False, debug=False` para não gerar `parsetab.py`/`parser.out` acidentalmente no repositório.

---

## 2. Especificação Formal da Gramática (BNF Numerada)

```bnf
(1)  program          ::= unit_list
(2)  unit_list        ::= unit_list program_unit | program_unit
(3)  program_unit     ::= PROGRAM ID NEWLINE unit_body end_stmt
                        | SUBROUTINE ID opt_param_list NEWLINE unit_body end_stmt
                        | type_spec FUNCTION ID '(' opt_id_list ')' NEWLINE unit_body end_stmt
                        | FUNCTION ID '(' opt_id_list ')' NEWLINE unit_body end_stmt
(4)  opt_param_list   ::= '(' opt_id_list ')' | ε
(5)  opt_id_list      ::= id_list | ε
(6)  id_list          ::= id_list ',' ID | ID
(7)  unit_body        ::= decl_list stmt_list
(8)  end_stmt         ::= END NEWLINE | LABEL END NEWLINE

(9)  decl_list        ::= decl_list decl | ε
(10) decl             ::= type_spec declarator_list NEWLINE
                        | DIMENSION declarator_list NEWLINE
                        | PARAMETER '(' param_item_list ')' NEWLINE
                        | IMPLICIT NONE NEWLINE
(11) type_spec        ::= INTEGER | REAL | LOGICAL | CHARACTER
                        | CHARACTER '*' INTEGER_CONST | DOUBLE_PRECISION
(12) declarator_list  ::= declarator_list ',' declarator | declarator
(13) declarator       ::= ID | ID '(' dim_list ')'
(14) dim_list         ::= dim_list ',' dim | dim
(15) dim              ::= INTEGER_CONST | INTEGER_CONST ':' INTEGER_CONST
(16) param_item_list  ::= param_item_list ',' param_item | param_item
(17) param_item       ::= ID '=' expr

(18) stmt_list        ::= stmt_list stmt | ε
(19) stmt             ::= unlabeled_stmt | LABEL unlabeled_stmt
(20) unlabeled_stmt   ::= simple_stmt NEWLINE | if_block | logical_if | do_loop | do_block
(21) simple_stmt      ::= assign_stmt | goto_stmt | continue_stmt | return_stmt
                        | stop_stmt | call_stmt | read_stmt | print_stmt | write_stmt
(22) assign_stmt      ::= ID '=' expr | ID '(' arg_list ')' '=' expr
(23) goto_stmt        ::= GOTO INTEGER_CONST
(24) continue_stmt    ::= CONTINUE
(25) return_stmt      ::= RETURN
(26) stop_stmt        ::= STOP | STOP INTEGER_CONST | STOP STRING_CONST
(27) call_stmt        ::= CALL ID | CALL ID '(' ')' | CALL ID '(' arg_list ')'
(28) print_stmt       ::= PRINT '*' ',' arg_list | PRINT '*'
(29) read_stmt        ::= READ '*' ',' io_input_list
                        | READ '(' io_spec ',' io_spec ')' io_input_list
                        | READ '(' io_spec ',' io_spec ')'
(30) write_stmt       ::= WRITE '(' io_spec ',' io_spec ')' arg_list
                        | WRITE '(' io_spec ',' io_spec ')'
(31) io_spec          ::= '*' | INTEGER_CONST
(32) io_input_list    ::= io_input_list ',' io_input_item | io_input_item
(33) io_input_item    ::= ID | ID '(' arg_list ')'

(34) if_block         ::= IF '(' expr ')' THEN NEWLINE stmt_list if_tail
(35) if_tail          ::= ENDIF NEWLINE | LABEL ENDIF NEWLINE
                        | ELSE NEWLINE stmt_list endif_stmt
                        | LABEL ELSE NEWLINE stmt_list endif_stmt
                        | ELSEIF '(' expr ')' THEN NEWLINE stmt_list if_tail
                        | LABEL ELSEIF '(' expr ')' THEN NEWLINE stmt_list if_tail
(36) endif_stmt       ::= ENDIF NEWLINE | LABEL ENDIF NEWLINE
(37) logical_if       ::= IF '(' expr ')' simple_stmt NEWLINE

(38) do_loop          ::= DO INTEGER_CONST ID '=' expr ',' expr opt_step NEWLINE
(39) do_block         ::= DO ID '=' expr ',' expr opt_step NEWLINE stmt_list enddo_stmt
(40) enddo_stmt       ::= ENDDO NEWLINE | LABEL ENDDO NEWLINE
(41) opt_step         ::= ',' expr | ε

(42) arg_list         ::= arg_list ',' expr | expr
(43) expr             ::= expr binop expr | '+' expr | '-' expr | '.NOT.' expr
                        | '(' expr ')' | INTEGER_CONST | REAL_CONST
                        | LOGICAL_CONST | STRING_CONST | ID
                        | ID '(' arg_list ')'
                        | REAL '(' arg_list ')' | INTEGER '(' arg_list ')'
```

### Tabela de Precedência (da mais baixa para a mais alta)

| Nível | Operadores | Associatividade |
| :---: | :--- | :--- |
| 1 | `.EQV.`, `.NEQV.` | Esquerda |
| 2 | `.OR.` | Esquerda |
| 3 | `.AND.` | Esquerda |
| 4 | `.NOT.` | Direita (unário) |
| 5 | `.EQ.`, `.NE.`, `.LT.`, `.LE.`, `.GT.`, `.GE.` | Não associativo |
| 6 | `//` | Esquerda |
| 7 | `+`, `-` (binários e unários `%prec UPLUS`/`UMINUS`) | Esquerda |
| 8 | `*`, `/` | Esquerda |
| 9 | `**` | Direita |

---

## 3. Ambiguidades Resolvidas e Verificação de Conflitos

1. **Precedência e associatividade**: resolvidas pela tabela `precedence` do PLY. Como `UMINUS` está ao nível de `+`/`-`, `-A**2` é analisado como `-(A**2)` e `A.LT.B.LT.C` produz erro sintático.
2. **Dangling else**: não existe ambiguidade porque o `IF` em bloco exige `ENDIF` e o `IF` lógico só aceita `simple_stmt` (nunca outro `IF`). Numa linguagem sem terminador (como C), o conflito shift/reduce sobre `ELSE` é resolvido preferindo *shift* (associar o `ELSE` ao `IF` mais interno).
3. **`A(I)` array vs chamada de função**: representados pelo mesmo nó `ArrayOrCall`; a distinção faz-se na Fase 3 com a tabela de símbolos. No lado esquerdo de uma atribuição (`A(I) = ...`) é sempre elemento de array.
4. **`IF (c) THEN` vs `IF (c) simple_stmt`**: distinguidos pelo token imediatamente a seguir a `)`.
5. **`*` em I/O vs multiplicação**: `STAR` só atua como unidade/formato nas produções de `PRINT`, `READ` e `WRITE`.
6. **`INTEGER FUNCTION f(...)` vs `INTEGER N`**: `type_spec` seguido de `FUNCTION` só surge no início de `program_unit`, sem conflito com declarações.
7. **`REAL(...)`/`INTEGER(...)` em expressões**: aceites explicitamente em `expr` como nós `ArrayOrCall`.
8. **Resultado da verificação**: **0 conflitos shift/reduce e 0 conflitos reduce/reduce**, garantido automaticamente por `test_grammar_has_zero_conflicts` em `tests/test_parser.py`.

---

## 4. Módulos e Fluxo de Dados

`código (.f)` → `src/lexer.py` (`FortranLexer`) → `src/parser.py` (`parse()`) → `ParseResult(ast, syntax_errors, lex_errors, warnings)` → `src/ast_nodes.py` (`dump` / `NodeVisitor`) → `src/fortran_compiler.py` (`--ast`).

---

## 5. Nós da AST (`src/ast_nodes.py`)

| Nó | Campos principais (além de `line`, `col`) |
| :--- | :--- |
| `Program` | `units: list[ProgramUnit]` |
| `ProgramUnit` | `kind`, `name`, `params`, `return_type`, `decls`, `body`, `end_label` |
| `TypeSpec` | `name`, `length` |
| `VarDecl` / `DimensionDecl` | `type_spec` (em `VarDecl`), `declarators: list[Declarator]` |
| `Declarator` / `Dim` | `name`, `dims` / `lower`, `upper` |
| `ParameterDecl` / `ParameterItem` | `items` / `name`, `value` |
| `ImplicitNone` | *(sem campos extra)* |
| `Assign` | `label`, `target`, `value` |
| `IfBlock` / `ElseIfBranch` | `label`, `cond`, `then_body`, `elseifs`, `else_body`, `else_label`, `endif_label` |
| `LogicalIf` | `label`, `cond`, `stmt` |
| `DoLoop` | `label`, `end_label`, `var`, `start`, `stop`, `step` |
| `DoBlock` | `label`, `var`, `start`, `stop`, `step`, `body`, `enddo_label` |
| `Goto` / `Continue` / `Return` / `Stop` | `label`, `target` (`Goto`), `code` (`Stop`) |
| `Call` | `label`, `name`, `args` |
| `Read` / `Print` / `Write` | `label`, `unit`, `fmt`, `items` |
| `BinOp` / `UnaryOp` | `op`, `left`, `right` / `op`, `operand` |
| `IntLit` / `RealLit` / `LogicalLit` / `StringLit` | `value` |
| `Var` / `ArrayOrCall` | `name`, `args` (em `ArrayOrCall`) |

---

## 6. Estratégia de Erros Sintáticos e Recuperação

* Cada erro inclui **linha, coluna, mensagem específica (com tokens esperados quando útil) e linha de código-fonte com seta `^`**.
* **Recuperação**: produções `stmt : error NEWLINE` e `decl : <kw> error NEWLINE` descartam até ao fim da linha e chamam `errok()`, permitindo reportar vários erros num só ficheiro sem cascatas na mesma linha.
* **Exemplo real**:

```text
Erro sintático (linha 4, coluna 3): declaração 'INTEGER' após instrução executável.
     4 |   INTEGER Y
       |   ^
Erro sintático (linha 5, coluna 16): token inesperado 'NEWLINE'; esperava-se 'THEN' ou instrução simples.
     5 |   IF (X .GT. 0)
       |                ^
```

---

## 7. Limitações Assumidas

* Instruções fora do âmbito (`COMMON`, `DATA`, `EQUIVALENCE`, `EXTERNAL`, `INTRINSIC`, `SAVE`, `ENTRY`, `PAUSE`, `ASSIGN`, `COMPLEX`, `BLOCK DATA`, `FORMAT`, `OPEN`, `CLOSE`, `REWIND`, `BACKSPACE`, `ENDFILE`, `INQUIRE`) produzem erro explícito de "não suportada".
* Sem linhas de continuação, sem `IF` aritmético, sem `GOTO` computado, sem funções de instrução (*statement functions*), sem `DO` implícito em I/O e sem substrings.
* Palavras-chave são tratadas como reservadas (herdado da Fase 1).

---

## 8. Instalação, Execução e Testes

```bash
pip install ply pytest
python src/fortran_compiler.py --ast tests/examples/02_fatorial.f
python -m pytest -v
```