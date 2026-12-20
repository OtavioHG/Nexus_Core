import subprocess
import sys
import unittest
from decimal import Decimal
from pathlib import Path

from calculadora import calcular


class CalculadoraTest(unittest.TestCase):
    def test_soma_decimal(self):
        self.assertEqual(calcular("0.1", "+", "0.2"), Decimal("0.3"))

    def test_subtracao(self):
        self.assertEqual(calcular("2", "-", "3"), Decimal("-1"))

    def test_multiplicacao(self):
        self.assertEqual(calcular("-2", "x", "5"), Decimal("-10"))

    def test_divisao(self):
        self.assertEqual(calcular("7.5", "/", "2.5"), Decimal("3"))

    def test_divisao_por_zero(self):
        with self.assertRaises(ZeroDivisionError):
            calcular("1", "/", "0")

    def test_operacao_e_operandos_invalidos(self):
        for a, op in [("NaN", "+"), ("abc", "+"), ("1", "?")]:
            with self.subTest(a=a, op=op), self.assertRaises(ValueError):
                calcular(a, op, "2")

    def test_cli(self):
        script = Path(__file__).with_name("calculadora.py")
        command = [sys.executable, str(script)]
        result = subprocess.run([*command, "12", "x", "3"], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), "36")
        result = subprocess.run([*command, "1", "/", "0"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Divisão por zero", result.stderr)


if __name__ == "__main__":
    unittest.main()
