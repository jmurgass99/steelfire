"""
Carga de fuego (fire load density) por uso (idea #15).

q_f,k [MJ/m2 de planta] de EN 1991-1-2 Tabla E.4, fractil del 80 % (distribucion de
Gumbel). El resto de normas y los usos sin fila en la tabla no tienen aqui un valor con
fuente citable: hay que dar ``qfk_MJ_m2`` del proyecto.

Calcula:
- q_f,d valor de calculo = q_f,k * m * δq1 * δq2 * δn
- Duracion equivalente t_eq con k_b (EN 1991-1-2 Anexo F, simplificado: w_f = k_c = 1).
"""
from dataclasses import dataclass


# EN 1991-1-2 Tabla E.4, columna del fractil 80 % [MJ/m2]. La media (780, 420, 230...)
# no es el valor caracteristico.
_EN_TABLE_E4_80 = {
    "vivienda": 948.0,
    "oficina": 511.0,
    "hospital": 280.0,
    "hotel": 377.0,
    "biblioteca": 1824.0,
    "comercial": 730.0,
}
_OCCUPANCIES = (*_EN_TABLE_E4_80, "industria")
#: Codigo normalizado -> tabla. SG adopta el EN (SS EN 1991-1-2; anejo nacional sin contrastar).
_CODES = {
    "EU": _EN_TABLE_E4_80, "EUROCODE": _EN_TABLE_E4_80, "SG": _EN_TABLE_E4_80, "SS": _EN_TABLE_E4_80,
    "USA": {}, "NFPA": {}, "AS": {}, "AU": {}, "NSR": {}, "CO": {},
}


@dataclass(frozen=True)
class FireLoadInput:
    occupancy: str
    floor_area_m2: float = 100.0
    m_factor: float = 0.8        # combustion factor
    delta_q1: float = 1.2        # riesgo activación área
    delta_q2: float = 1.0        # riesgo activación uso
    delta_n: float = 1.0         # protección activa
    code: str = "EU"
    qfk_MJ_m2: float | None = None   # valor del proyecto; sustituye a la tabla


@dataclass(frozen=True)
class FireLoadResult:
    qfk_MJ_m2: float
    qfd_MJ_m2: float
    total_energy_GJ: float
    code: str


def fire_load_density(inp: FireLoadInput) -> FireLoadResult:
    code = inp.code.upper()
    if code not in _CODES:
        raise ValueError(f"Código desconocido: {inp.code}")
    if inp.occupancy not in _OCCUPANCIES:
        raise ValueError(f"Uso desconocido: {inp.occupancy}")
    if inp.qfk_MJ_m2 is not None:
        if inp.qfk_MJ_m2 <= 0:
            raise ValueError("qfk_MJ_m2 debe ser > 0")
        qfk = inp.qfk_MJ_m2
    elif inp.occupancy in _CODES[code]:
        qfk = _CODES[code][inp.occupancy]
    else:
        raise ValueError(
            f"Sin valor con fuente para {inp.occupancy!r} en {inp.code}: indique qfk_MJ_m2.")
    qfd = qfk * inp.m_factor * inp.delta_q1 * inp.delta_q2 * inp.delta_n
    total_GJ = qfd * inp.floor_area_m2 / 1000.0
    return FireLoadResult(qfk_MJ_m2=qfk, qfd_MJ_m2=qfd,
                          total_energy_GJ=total_GJ, code=inp.code)


def equivalent_fire_duration_min(qfd_MJ_m2: float, kc: float = 0.07) -> float:
    """t_eq = kc * q_fd  (kc en min·m2/MJ)."""
    if qfd_MJ_m2 < 0:
        raise ValueError("qfd >= 0")
    return kc * qfd_MJ_m2
