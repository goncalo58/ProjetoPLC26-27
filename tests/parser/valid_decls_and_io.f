PROGRAM DECLS
      INTEGER A(5), B(0:9)
      CHARACTER*10 NOME
      PARAMETER (N = 10)
      DIMENSION C(3)
      READ (5, *) A(1)
      WRITE (*, *) 'Valor:', A(1)
      STOP 0
      END