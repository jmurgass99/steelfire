"""Servicio ISO 834 — temperatura del gas y temperatura del acero (EN 1993-1-2 §4.2.5)."""
from __future__ import annotations

from dataclasses import dataclass

from ..exceptions import ConfigurationError


@dataclass
class ISO834Input:
    """Entrada para evaluación ISO 834.

    Atributos:
        time_minutes: tiempo de exposición (min).
        section_factor_amv: factor de masividad Am/V (m^-1).
        is_protected: True si la sección está protegida.
        use_en1993_exact_c_a: False recupera el estimador antiguo, sin base normativa.
        protection_*: propiedades del aislante (las cuatro o ninguna). Sin ellas se
            supone una placa de 15 mm y el estado es NO_VERIFICADO.
    """
    time_minutes: float
    section_factor_amv: float = 150.0
    is_protected: bool = False
    use_en1993_exact_c_a: bool = True
    protection_thickness_m: float | None = None
    protection_lambda_W_mK: float | None = None
    protection_c_J_kgK: float | None = None
    protection_rho_kg_m3: float | None = None

    def validate(self) -> None:
        if self.time_minutes < 0:
            raise ConfigurationError("time_minutes debe ser >= 0")
        if self.section_factor_amv <= 0:
            raise ConfigurationError("section_factor_amv debe ser > 0")


@dataclass
class ISO834Result:
    """Resultado tipado de evaluación ISO 834."""
    time_minutes: float
    gas_temperature_C: float
    steel_temperature_C: float
    yield_reduction_factor_ky: float
    status: str


def evaluate_iso834(inp: ISO834Input) -> ISO834Result:
    """Ejecuta la evaluación ISO 834 (gas + acero + ky).

    Args:
        inp: entrada validada.

    Returns:
        Resultado serializable.

    Raises:
        ConfigurationError: parámetros inválidos.
    """
    inp.validate()
    from ..iso834 import FireEvaluator
    try:
        fe = FireEvaluator(
            time_minutes=inp.time_minutes,
            section_factor_amv=inp.section_factor_amv,
            is_protected=inp.is_protected,
            use_en1993_exact_c_a=inp.use_en1993_exact_c_a,
            protection_thickness_m=inp.protection_thickness_m,
            protection_lambda_W_mK=inp.protection_lambda_W_mK,
            protection_c_J_kgK=inp.protection_c_J_kgK,
            protection_rho_kg_m3=inp.protection_rho_kg_m3,
        )
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from exc
    rep = fe.evaluation_report()
    return ISO834Result(
        time_minutes=rep["time_minutes"],
        gas_temperature_C=rep["gas_temperature_C"],
        steel_temperature_C=rep["steel_temperature_C"],
        yield_reduction_factor_ky=rep["yield_reduction_factor_ky"],
        status=rep["status"],
    )
