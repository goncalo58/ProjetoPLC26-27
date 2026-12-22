PROGRAM CTRL
      IMPLICIT NONE
      INTEGER I, S
      S = 0
      DO I = 1, 5, 2
        IF (I .EQ. 1) THEN
          S = S + 1
        ELSEIF (I .EQ. 3) THEN
          S = S + 3
        ELSE
          S = S + I
        ENDIF
      ENDDO
      PRINT *, S
      END