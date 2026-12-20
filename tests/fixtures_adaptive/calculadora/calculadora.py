"""Calculadora de duas operações decimais por vez, via terminal."""

import argparse
from decimal import Decimal, InvalidOperation


def calcular(a, operacao, b):
    try:
        a, b = Decimal(str(a)), Decimal(str(b))
    except InvalidOperation as error:
        raise ValueError("Informe dois números decimais.") from error
    if not a.is_finite() or not b.is_finite():
        raise ValueError("Informe números finitos.")
    if operacao == "+":
        return a + b
    if operacao == "-":
        return a - b
    if operacao == "x":
        return a * b
    if operacao == "/":
        if b == 0:
            raise ZeroDivisionError("Divisão por zero.")
        return a / b
    raise ValueError("Operação desconhecida. Use +, -, x ou /.")


def main():
    parser = argparse.ArgumentParser(description="Calculadora decimal")
    parser.add_argument("a")
    parser.add_argument("operacao", choices=["+", "-", "x", "/"])
    parser.add_argument("b")
    args = parser.parse_args()
    try:
        print(calcular(args.a, args.operacao, args.b))
    except (ArithmeticError, ValueError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
