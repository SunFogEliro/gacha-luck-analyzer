from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from math import gcd, lcm
from typing import Mapping

from .errors import InputError


def integer(value, name: str, *, minimum: int = 0, maximum: int | None = None) -> int:
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        end = f"至{maximum}" if maximum is not None else "以上"
        raise InputError(f"{name}必须为{minimum}{end}的整数。")
    return value


def boolean(value, name: str) -> bool:
    if type(value) is not bool:
        raise InputError(f"{name}必须明确填写true或false。")
    return value


def decimal_fraction(value, name: str) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise InputError(f"{name}必须是非负有限小数。")
    try:
        decimal = Decimal(str(value))
    except InvalidOperation as error:
        raise InputError(f"{name}不是有效小数。") from error
    if not decimal.is_finite() or decimal < 0:
        raise InputError(f"{name}必须是非负有限小数。")
    # Scores are ranked in exact integer units, but reported expectations use
    # float64. Keep both the common unit and any 10,000-draw total representable.
    if (abs(decimal.as_tuple().exponent) > 100 or len(decimal.as_tuple().digits) > 100
            or decimal and abs(decimal.adjusted()) > 100):
        raise InputError(f"{name}超出数值范围：最多100位小数／有效数字，非零值须在1e-100至1e100之间。")
    return Fraction(decimal)


def fraction_text(value: Fraction) -> str:
    with localcontext() as context:
        context.prec = max(32, len(str(abs(value.numerator))) + len(str(value.denominator)) + 2)
        result = format(Decimal(value.numerator) / Decimal(value.denominator), "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


@dataclass(frozen=True, slots=True)
class Weights:
    ids: tuple[str, ...]
    values: tuple[Fraction, ...]
    units: tuple[int, ...]
    unit: Fraction

    @classmethod
    def from_mapping(cls, data: Mapping, character_ids: tuple[str, ...]) -> "Weights":
        if not isinstance(data, Mapping) or any(not isinstance(key, str) for key in data):
            raise InputError("weights必须逐角色填写。")
        missing = set(character_ids) - set(data)
        extra = set(data) - set(character_ids)
        if missing or extra:
            raise InputError(f"权重角色不匹配：缺少{sorted(missing)}，多出{sorted(extra)}。")
        values = tuple(decimal_fraction(data[key], f"角色{key}权重") for key in character_ids)
        if not any(values):
            raise InputError("角色权重不能全部为0。")
        denominator = lcm(*(value.denominator for value in values))
        scaled = tuple(value.numerator * (denominator // value.denominator) for value in values)
        divisor = gcd(*scaled)
        return cls(character_ids, values, tuple(value // divisor for value in scaled), F(divisor, denominator))

    def as_units(self) -> dict[str, int]:
        return dict(zip(self.ids, self.units))

    def as_text(self) -> dict[str, str]:
        return {key: fraction_text(value) for key, value in zip(self.ids, self.values)}


F = Fraction
