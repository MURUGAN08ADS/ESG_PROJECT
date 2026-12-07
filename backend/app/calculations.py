import math

from pint import UnitRegistry
from pint.errors import PintError


_UNITS = UnitRegistry(autoconvert_offset_to_baseunit=True)
_UNITS.define("tCO2e = tonne")
_UNITS.define("kgCO2e = kilogram")
_UNITS.define("currency = [currency]")
_UNITS.define("USD = currency")
_UNITS.define("EUR = currency")
_UNITS.define("INR = currency")
_UNITS.define("USD_million = 1000000 * USD")
_UNITS.define("employee = [employee]")


def normalize_unit(value: str):
    normalized = value.strip().casefold().replace(" ", "")
    aliases = {
        "m3": "meter ** 3",
        "m³": "meter ** 3",
        "litre": "liter",
        "litres": "liter",
        "liters": "liter",
        "tonnes": "tonne",
        "metricton": "tonne",
        "tco2e": "tCO2e",
        "kgco2e": "kgCO2e",
        "usdmillion": "USD_million",
        "usdmillions": "USD_million",
        "$m": "USD_million",
    }
    return aliases.get(normalized, value.strip())


def convert_value(value: float, source_unit: str, target_unit: str):
    try:
        return (value * _UNITS(normalize_unit(source_unit))).to(
            normalize_unit(target_unit)
        ).magnitude
    except PintError as error:
        raise ValueError(f"Unknown or incompatible calculation unit: {error}") from error


def units_compatible(source_unit: str, target_unit: str):
    try:
        _UNITS(normalize_unit(source_unit)).to(normalize_unit(target_unit))
        return True
    except PintError:
        return False


def calculate_emissions(
    input_value: float,
    input_unit: str,
    emission_factor: float,
    factor_input_unit: str,
    output_unit: str,
):
    try:
        activity = input_value * _UNITS(normalize_unit(input_unit))
        factor_basis = normalize_unit(factor_input_unit)
        converted_activity = activity.to(factor_basis)
        _UNITS(normalize_unit(output_unit))
    except PintError as error:
        raise ValueError(f"Unknown or incompatible calculation unit: {error}") from error
    result = converted_activity.magnitude * emission_factor
    if not math.isfinite(result):
        raise ValueError("Calculation result is outside the supported numeric range.")
    return result, f"{input_value} {input_unit} converted to {converted_activity.magnitude} {factor_input_unit}; x {emission_factor} {output_unit}/{factor_input_unit}"


def calculate_intensity(
    emissions_value: float,
    emissions_unit: str,
    denominator_value: float,
    denominator_unit: str,
    output_unit: str,
):
    try:
        emissions = (emissions_value * _UNITS(normalize_unit(emissions_unit))).to(
            normalize_unit(output_unit)
        )
        denominator = denominator_value * _UNITS(normalize_unit(denominator_unit))
    except PintError as error:
        raise ValueError(f"Unknown or incompatible intensity unit: {error}") from error
    if denominator.magnitude <= 0:
        raise ValueError("Intensity denominator must be greater than zero.")
    result = emissions / denominator
    if not math.isfinite(result.magnitude):
        raise ValueError("Calculation result is outside the supported numeric range.")
    return (
        result.magnitude,
        f"{emissions_value} {emissions_unit} converted to {emissions.magnitude} {output_unit}; / {denominator_value} {denominator_unit}",
        str(result.units),
    )
