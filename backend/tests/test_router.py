import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from app.router import calculate, inspect_prompt


def test_percent_calculation_is_local_tool():
    f = inspect_prompt("What is 18% of 4500?")
    assert f.arithmetic
    assert calculate(f.expression) == 810


def test_retrieval_and_risk_features():
    f = inspect_prompt("According to the syllabus, what is the exam rule?")
    assert f.retrieval
    assert f.risk == "high"


@pytest.mark.parametrize("expression", ["__import__('os')", "2**101", "1/0"])
def test_calculator_rejects_unsafe_or_invalid_expressions(expression):
    with pytest.raises((ValueError, ZeroDivisionError, SyntaxError)):
        calculate(expression)
