"""Flexocompresión en incendio, EN 1993-1-2 §4.2.3.5, expresiones (4.21a) a (4.21d).

Las solicitaciones entran como cociente frente a la resistencia de la sección a 20 °C
con γ_M,fi. Con W_pl valen para clases 1 y 2 (4.21a y b) y con W_el para clase 3
(4.21c y d). La clase 4 queda fuera.

El pandeo lateral sin axil (§4.2.3.3) usa la misma curva que el pandeo por flexión:
``buckling_reduction_fire`` y ``critical_temperature_buckling`` con λ_LT.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, fields

from .en_steel_temperature import buckling_reduction_fire
from .thermal_iter import k_E, k_y

# Figura 4.2, momentos por cargas transversales en el plano.
BETA_M_UNIFORM_LOAD = 1.3
BETA_M_POINT_LOAD = 1.4


def beta_m_end_moments(psi: float) -> float:
    """β_M = 1,8 − 0,7·ψ para momentos en los extremos, con −1 ≤ ψ ≤ 1 (figura 4.2)."""
    if not (-1.0 <= psi <= 1.0):
        raise ValueError(f"psi debe cumplir -1 <= psi <= 1; recibido {psi!r}")
    return 1.8 - 0.7 * psi


@dataclass(frozen=True)
class BeamColumn:
    """Elemento con compresión y flexión en situación de incendio.

    Args:
        n: N_fi,Ed / (A·f_y/γ_M,fi), compresión positiva.
        m_y, m_z: M_fi,Ed / (W·f_y/γ_M,fi) en cada eje, en valor absoluto.
        lambda_y, lambda_z: esbelteces a 20 °C con la longitud de pandeo de incendio.
        lambda_LT: esbeltez de pandeo lateral a 20 °C, √(W_y·f_y/M_cr). Es obligatoria
            para que nadie la omita sin querer: 0 declara el ala comprimida arriostrada.
        beta_M_*: factores de momento de la figura 4.2. El 1,1 por defecto es el de
            momento uniforme, el más desfavorable.
    """
    n: float
    lambda_y: float
    lambda_z: float
    lambda_LT: float
    fy_MPa: float
    m_y: float = 0.0
    m_z: float = 0.0
    beta_M_y: float = 1.1
    beta_M_z: float = 1.1
    beta_M_LT: float = 1.1

    def __post_init__(self) -> None:
        for f in fields(self):
            value = getattr(self, f.name)
            low = 1.1 - 1e-9 if f.name.startswith("beta_M") else 0.0
            if not math.isfinite(value) or value < low:
                raise ValueError(f"{f.name} debe ser finito y >= {low:.3g}; recibido {value!r}")
        if self.fy_MPa <= 0.0:
            raise ValueError(f"fy_MPa debe ser > 0; recibido {self.fy_MPa!r}")


@dataclass(frozen=True)
class BeamColumnResult:
    """Factores e interacción a una temperatura. ``eq_421b`` es None sin pandeo lateral."""
    theta_C: float
    chi_y: float
    chi_z: float
    chi_LT: float
    mu_y: float
    mu_z: float
    mu_LT: float
    k_y: float
    k_z: float
    k_LT: float
    eq_421a: float
    eq_421b: float | None

    @property
    def utilization(self) -> float:
        return self.eq_421a if self.eq_421b is None else max(self.eq_421a, self.eq_421b)


def beam_column_check(member: BeamColumn, theta_C: float) -> BeamColumnResult:
    """Evalúa §4.2.3.5 con temperatura uniforme ``theta_C`` (20 °C <= θ < 1200 °C).

    La norma acompaña μ_y de la condición λ_y,20 °C ≤ 1,1. Aquí no se recorta λ_y a 1,1:
    recortarla reduciría k_y, del lado inseguro.
    """
    if not (20.0 <= theta_C < 1200.0):
        raise ValueError(f"theta_C debe cumplir 20 <= theta < 1200; recibido {theta_C!r}")
    ky = k_y(theta_C)
    root = math.sqrt(ky / k_E(theta_C))
    lam_y, lam_z = member.lambda_y * root, member.lambda_z * root
    chi_y, chi_z, chi_LT = (
        buckling_reduction_fire(lam, theta_C, member.fy_MPa)
        for lam in (member.lambda_y, member.lambda_z, member.lambda_LT))

    mu_y = min((2.0 * member.beta_M_y - 5.0) * lam_y + 0.44 * member.beta_M_y + 0.29, 0.8)
    mu_z = min((1.2 * member.beta_M_z - 3.0) * lam_z + 0.71 * member.beta_M_z - 0.29, 0.8)
    mu_LT = min(0.15 * lam_z * member.beta_M_LT - 0.15, 0.9)
    n_y = member.n / (chi_y * ky)
    n_z = member.n / (chi_z * ky)
    # Con n_b > 1 el elemento ya falla por axil; k no puede restar flexion hasta hacerla negativa.
    kk_y = max(min(1.0 - mu_y * n_y, 3.0), 0.0)
    kk_z = max(min(1.0 - mu_z * n_z, 3.0), 0.0)
    kk_LT = max(min(1.0 - mu_LT * n_z, 1.0), 0.0)

    weak = kk_z * member.m_z / ky
    eq_a = max(n_y, n_z) + kk_y * member.m_y / ky + weak
    eq_b = None
    if member.lambda_LT > 0.0:
        eq_b = n_z + kk_LT * member.m_y / (chi_LT * ky) + weak
    return BeamColumnResult(theta_C, chi_y, chi_z, chi_LT, mu_y, mu_z, mu_LT, kk_y, kk_z, kk_LT, eq_a, eq_b)


def critical_temperature_beam_column(member: BeamColumn) -> float:
    """Primera temperatura (°C) a la que la interacción de §4.2.3.5 supera 1.

    Raises:
        ValueError: si el elemento no cumple ya a 20 °C o si no tiene solicitación.
    """
    if member.n + member.m_y + member.m_z <= 0.0:
        raise ValueError("elemento sin solicitacion: no hay temperatura critica")

    def fails(theta: float) -> bool:
        return theta >= 1200.0 or beam_column_check(member, theta).utilization > 1.0 + 1e-12

    if fails(20.0):
        u = beam_column_check(member, 20.0).utilization
        raise ValueError(f"el elemento no cumple 4.2.3.5 ni a 20 °C (aprovechamiento {u:.2f})")
    hi = next(float(t) for t in range(21, 1201) if fails(float(t)))
    lo = hi - 1.0
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        lo, hi = (lo, mid) if fails(mid) else (mid, hi)
    return lo


__all__ = [
    "BETA_M_POINT_LOAD",
    "BETA_M_UNIFORM_LOAD",
    "BeamColumn",
    "BeamColumnResult",
    "beam_column_check",
    "beta_m_end_moments",
    "critical_temperature_beam_column",
]
