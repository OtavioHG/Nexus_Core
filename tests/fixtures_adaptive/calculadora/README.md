# Calculadora Python

Requer Python 3.11 ou posterior. Usa apenas a biblioteca padrão.

```bash
python calculadora.py 0.1 + 0.2
python calculadora.py 8 / 2
python calculadora.py 7 x 6
python -m unittest -v test_calculadora
```

Aceita números decimais finitos com ponto. Use `+`, `-`, `x` ou `/`. A divisão segue a precisão do contexto `decimal` do Python. Uso inválido e divisão por zero retornam código de saída 2.
