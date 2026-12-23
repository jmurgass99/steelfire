# -*- coding: utf-8 -*-
"""Modelo de calculo simple de temperatura del acero (EN 1993-1-2 §4.2.5).

Evolucion incremental de la temperatura de una seccion de acero bajo fuego, por
el factor de seccion Am/V (1/m):
  - §4.2.5.1 elemento sin proteger (con efecto sombra ksh).
  - §4.2.5.2 elemento protegido (material de proteccion dp, lambda_p, cp, rho_p).

Calor especifico del acero ca(θ) segun §3.4.1.2 (piecewise). Curva de gas por
defecto ISO 834.
"""
from __future__ import annotations

import math
import re
import warnings
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, List, Tuple

if TYPE_CHECKING:
    from .member_stability import BeamColumn

_RHO_A = 7850.0      # kg/m3
_SIGMA = 5.67e-8     # W/m2K4
_ALPHA_C = 25.0      # W/m2K, curva ISO 834 (EN 1991-1-2 3.2.1)
ALPHA_C_HYDROCARBON = 50.0   # EN 1991-1-2 3.2.3
ALPHA_C_NATURAL_FIRE = 35.0  # EN 1991-1-2 3.3.1.1(3), modelos simplificados de fuego natural
_EMISS = 0.7         # emisividad resultante (εm·εf)


def specific_heat_steel(theta_C: float) -> float:
    """Calor especifico del acero ca(θ) en J/kgK (EN 1993-1-2 §3.4.1.2)."""
    t = theta_C
    if t < 600.0:
        return 425.0 + 0.773 * t - 1.69e-3 * t ** 2 + 2.22e-6 * t ** 3
    if t < 735.0:
        return 666.0 + 13002.0 / (738.0 - t)
    if t < 900.0:
        return 545.0 + 17820.0 / (t - 731.0)
    return 650.0


def iso834_gas(t_min: float) -> float:
    """Curva de gas ISO 834 (°C)."""
    return 20.0 + 345.0 * math.log10(8.0 * t_min + 1.0)


iso834_gas.alpha_c = _ALPHA_C  # type: ignore[attr-defined]


@dataclass(frozen=True)
class ParametricFireInput:
    """Parámetros de curva de incendio paramétrica según EN 1991-1-2 Anexo A.

    Atributos:
        O_m_half: factor de abertura O = A_v · sqrt(h_eq) / A_t [m^(1/2)] (0.02 <= O <= 0.20).
        b_J_m2s05K: inercia térmica del cerramiento b = sqrt(rho·c·lambda) [J/(m²·s^0.5·K)].
        q_t_d_MJ_m2: densidad de carga de fuego de diseño referida al área total A_t [MJ/m²].
        t_lim_min: tiempo límite de crecimiento (min): 25 (lento), 20 (medio), 15 (rápido).
    """
    O_m_half: float = 0.04
    b_J_m2s05K: float = 1160.0
    q_t_d_MJ_m2: float = 150.0
    t_lim_min: float = 20.0


def parametric_fire_gas(
    t_min: float,
    O_m_half: float = 0.04,
    b_J_m2s05K: float = 1160.0,
    q_t_d_MJ_m2: float = 150.0,
    t_lim_min: float = 20.0,
) -> float:
    """Temperatura de los gases Θ_g (°C) según la curva paramétrica de EN 1991-1-2 Anexo A."""
    if t_min <= 0.0:
        return 20.0
    O = float(min(max(O_m_half, 0.02), 0.20))
    b = float(min(max(b_J_m2s05K, 100.0), 2200.0))
    q_td = float(min(max(q_t_d_MJ_m2, 50.0), 1000.0))
    t_hr = t_min / 60.0
    t_lim_hr = t_lim_min / 60.0

    Gamma = ((O / 0.04) / (b / 1160.0)) ** 2
    t_max_vent_hr = 0.2e-3 * q_td / O                     # Ec. (A.7), rama de ventilación
    t_max_hr = max(t_max_vent_hr, t_lim_hr)
    fuel_controlled = t_max_vent_hr < t_lim_hr

    def _heating(t_star: float) -> float:                 # Ec. (A.1)
        return 20.0 + 1325.0 * (
            1.0
            - 0.324 * math.exp(-0.2 * t_star)
            - 0.204 * math.exp(-1.7 * t_star)
            - 0.472 * math.exp(-19.0 * t_star)
        )

    # Γ del calentamiento: Γ, o Γ_lim (Ec. A.8-A.9) si el fuego lo controla el combustible.
    Gamma_heat = Gamma
    if fuel_controlled:
        O_lim = 0.1e-3 * q_td / t_lim_hr
        Gamma_heat = ((O_lim / 0.04) / (b / 1160.0)) ** 2
        if O > 0.04 and q_td < 75.0 and b < 1160.0:
            k = 1.0 + ((O - 0.04) / 0.04) * ((q_td - 75.0) / 75.0) * ((1160.0 - b) / 1160.0)
            Gamma_heat *= k

    if t_hr <= t_max_hr:
        return _heating(Gamma_heat * t_hr)

    # Fase de enfriamiento (EN 1991-1-2 §A.10 - A.12): Θ_max es la temperatura al final del
    # calentamiento (con Γ_lim si el fuego lo controla el combustible) y t*_max = (0,2·10⁻³·q_t,d/O)·Γ.
    theta_max = _heating(Gamma_heat * t_max_hr)
    t_star_max = Gamma * t_max_vent_hr
    x_factor = (t_lim_hr * Gamma / max(t_star_max, 1e-9)) if fuel_controlled else 1.0
    t_star = Gamma * t_hr
    if t_star_max <= 0.5:
        theta = theta_max - 625.0 * (t_star - t_star_max * x_factor)
    elif t_star_max < 2.0:
        theta = theta_max - (250.0 * (3.0 - t_star_max)) * (t_star - t_star_max * x_factor)
    else:
        theta = theta_max - 250.0 * (t_star - t_star_max * x_factor)
    return max(theta, 20.0)


parametric_fire_gas.alpha_c = ALPHA_C_NATURAL_FIRE  # type: ignore[attr-defined]


def parametric_fire_curve(inp: ParametricFireInput) -> Callable[[float], float]:
    """Devuelve un callable ``gas_curve(t_min)`` para usar con :func:`steel_temperature_history`."""
    def _curve(t_min: float) -> float:
        return parametric_fire_gas(
            t_min,
            O_m_half=inp.O_m_half,
            b_J_m2s05K=inp.b_J_m2s05K,
            q_t_d_MJ_m2=inp.q_t_d_MJ_m2,
            t_lim_min=inp.t_lim_min,
        )
    _curve.alpha_c = ALPHA_C_NATURAL_FIRE  # type: ignore[attr-defined]
    return _curve


def _resolve_alpha_c(gas_curve: Callable[[float], float], alpha_c: float | None) -> float:
    """α_c [W/m²K]: el explicito, el que declara la curva o 25 con aviso.

    α_c depende del tipo de fuego (EN 1991-1-2). Una curva propia sin declararlo
    se integra con 25, que en hidrocarburos o fuego natural es inseguro: se avisa.
    """
    if alpha_c is not None:
        return alpha_c
    declared = getattr(gas_curve, "alpha_c", None)
    if declared is not None:
        return float(declared)
    warnings.warn(
        "la curva de gas no declara alpha_c: se usa 25 W/m2K (ISO 834). Pase alpha_c "
        "(50 en hidrocarburos, 35 en fuego natural).", UserWarning, stacklevel=3)
    return _ALPHA_C


@dataclass(frozen=True)
class UnprotectedSteel:
    Am_V_1_m: float          # factor de seccion Am/V (1/m)
    ksh: float = 1.0         # factor de sombra (I-sections < 1)


@dataclass(frozen=True)
class ProtectedSteel:
    Am_V_1_m: float          # Ap/V del material de proteccion
    dp_m: float              # espesor de la proteccion
    lambda_p: float          # conductividad W/mK
    cp: float                # calor especifico J/kgK
    rho_p: float             # densidad kg/m3


def steel_temperature_history(
    section,
    duration_min: float = 60.0,
    dt_s: float = 5.0,
    gas_curve: Callable[[float], float] = iso834_gas,
    alpha_c: float | None = None,
) -> List[Tuple[float, float]]:
    """Historia (t_min, θ_a) de la temperatura del acero.

    ``section`` es UnprotectedSteel o ProtectedSteel. Integra por Euler con paso
    dt_s. Devuelve lista de (tiempo_min, temperatura_°C). ``alpha_c`` [W/m²K]
    solo interviene sin proteccion; por defecto, el de la curva de gas.
    """
    theta_a = 20.0
    t = 0.0
    out = [(0.0, theta_a)]
    n = int(duration_min * 60.0 / dt_s)
    protected = isinstance(section, ProtectedSteel)
    h_c = 0.0 if protected else _resolve_alpha_c(gas_curve, alpha_c)
    for _ in range(n):
        t_min = t / 60.0
        theta_g = gas_curve(t_min)
        theta_g_next = gas_curve((t + dt_s) / 60.0)
        ca = specific_heat_steel(theta_a)
        if not protected:
            # §4.2.5.1: hnet = conveccion + radiacion.
            hnet_c = h_c * (theta_g - theta_a)
            hnet_r = _EMISS * _SIGMA * ((theta_g + 273.0) ** 4 - (theta_a + 273.0) ** 4)
            dtheta = section.ksh * (section.Am_V_1_m / (ca * _RHO_A)) * (hnet_c + hnet_r) * dt_s
        else:
            # §4.2.5.2: con phi del material de proteccion.
            phi = (section.cp * section.rho_p / (ca * _RHO_A)) * section.dp_m * section.Am_V_1_m
            term = (section.lambda_p * section.Am_V_1_m / (section.dp_m * ca * _RHO_A))
            dtheta = term * (theta_g - theta_a) / (1.0 + phi / 3.0) * dt_s
            dtheta -= (math.exp(phi / 10.0) - 1.0) * (theta_g_next - theta_g)
            if theta_g_next > theta_g:
                dtheta = max(dtheta, 0.0)  # sin enfriamiento solo mientras el gas sube
        theta_a += dtheta
        t += dt_s
        out.append((t / 60.0, theta_a))
    return out


def steel_temperature_at(section, duration_min: float, dt_s: float = 5.0,
                         gas_curve: Callable[[float], float] = iso834_gas,
                         alpha_c: float | None = None) -> float:
    """Temperatura del acero al cabo de ``duration_min`` (°C)."""
    return steel_temperature_history(section, duration_min, dt_s, gas_curve, alpha_c)[-1][1]


def critical_temperature(mu_0: float = 0.65) -> float:
    """Temperatura critica del acero segun EN 1993-1-2 §4.2.4 (Eq. 4.22).

    theta_crit = 39.19 * ln(1 / (0.9674 * mu_0^3.833) - 1) + 482

    Solo vale sin fenomenos de inestabilidad ni criterios de deformacion
    (§4.2.4(2)). Con pandeo, ver ``critical_temperature_buckling`` y
    ``member_stability.critical_temperature_beam_column``.

    Dominio: 0 < mu_0 <= 1. El grado de utilizacion es el cociente
    E_fi,d / R_fi,d,0 (§4.2.4): por encima de 1 el elemento ya no resiste a
    tiempo cero y no existe temperatura critica. Ademas el argumento del
    logaritmo se anula en mu_0 = 0.9674^(-1/3.833) = 1.00874 y es negativo por
    encima, de modo que fuera del dominio la ecuacion no tiene solucion real.

    Raises:
        ValueError: si mu_0 esta fuera de (0, 1].
    """
    if not (0.0 < mu_0 <= 1.0):
        raise ValueError(
            f"mu_0 fuera del dominio de EN 1993-1-2 §4.2.4: recibido {mu_0!r}. "
            "El grado de utilizacion debe cumplir 0 < mu_0 <= 1."
        )
    # Sin clamp: dentro del dominio el argumento es siempre estrictamente
    # positivo (minimo 1/0.9674 - 1 = 0.03370 en mu_0 = 1). Un clamp aqui
    # devolveria temperaturas negativas en vez de senalar el error.
    term = 1.0 / (0.9674 * (mu_0 ** 3.833)) - 1.0
    return 39.19 * math.log(term) + 482.0


def buckling_reduction_fire(lambda_bar: float, theta_C: float, fy_MPa: float) -> float:
    """χ_fi a temperatura θ, de pandeo por flexion o lateral (EN 1993-1-2 §4.2.3.2 y §4.2.3.3).

    ``lambda_bar`` es la esbeltez adimensional a 20 °C: la de pandeo por flexion con
    la longitud de pandeo de incendio, o λ_LT. La curva es la misma. Clases 1 a 3.
    """
    from .thermal_iter import k_E, k_y

    if lambda_bar < 0.0 or fy_MPa <= 0.0:
        raise ValueError(f"lambda_bar >= 0 y fy_MPa > 0; recibido {lambda_bar!r}, {fy_MPa!r}")
    if theta_C >= 1200.0:
        return 0.0
    lam = lambda_bar * math.sqrt(k_y(theta_C) / k_E(theta_C))
    alpha = 0.65 * math.sqrt(235.0 / fy_MPa)
    phi = 0.5 * (1.0 + alpha * lam + lam ** 2)
    return 1.0 / (phi + math.sqrt(phi ** 2 - lam ** 2))


def critical_temperature_buckling(mu_0: float, lambda_bar: float, fy_MPa: float) -> float:
    """Temperatura (°C) a la que se agota χ_fi·k_y: pilar (§4.2.3.2) o viga sin arriostrar (§4.2.3.3).

    ``mu_0`` = N_fi,Ed / N_b,fi,0,Rd o M_fi,Ed / M_b,fi,0,Rd, con la resistencia a 20 °C
    calculada tambien con la curva de pandeo de incendio (χ_fi a 20 °C). Un solo
    esfuerzo; con axil y flexion use ``member_stability``.
    """
    from .thermal_iter import k_y

    if not (0.0 < mu_0 <= 1.0):
        raise ValueError(f"mu_0 debe cumplir 0 < mu_0 <= 1; recibido {mu_0!r}")
    r_0 = buckling_reduction_fire(lambda_bar, 20.0, fy_MPa)

    def fails(theta: float) -> bool:
        return buckling_reduction_fire(lambda_bar, theta, fy_MPa) * k_y(theta) < mu_0 * r_0 * (1.0 - 1e-12)

    # Primer grado en que falla y biseccion dentro de el.
    hi = next(float(t) for t in range(21, 1201) if fails(float(t)))
    lo = hi - 1.0
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        lo, hi = (lo, mid) if fails(mid) else (mid, hi)
    return lo


# Clases de prestacion EN 13501-2: R (capacidad portante), E (integridad),
# I (aislamiento), W (radiacion), M (impacto), C (cierre automatico),
# S (estanqueidad al humo).
_RATING_RE = re.compile(r"^\s*([REIWMCS]+)\s*[-\s]?\s*(\d+)\s*$", re.IGNORECASE)

_RATING_FORMATS = (
    "letras de clase EN 13501-2 (R, E, I, W, M, C, S) seguidas de los minutos: "
    "'R60', 'R 90', 'REI90', 'REI 90', 'REI-90', 'EI30'"
)


def parse_fire_rating_minutes(required_rating: str) -> float:
    """Minutos de un requisito de resistencia al fuego EN 13501-2.

    El numero de la clasificacion ES la duracion normalizada en minutos, de modo
    que 'REI90' son 90 minutos. Una cadena que no se pueda interpretar ABORTA:
    degradarla a un valor por defecto evaluaria el elemento por debajo de su
    requisito y del lado inseguro.

    Raises:
        ValueError: si la cadena no corresponde a una clasificacion valida.
    """
    m = _RATING_RE.match(required_rating or "")
    if m is None:
        raise ValueError(
            f"requisito de resistencia al fuego no interpretable: {required_rating!r}. "
            f"Formatos aceptados: {_RATING_FORMATS}."
        )
    minutos = float(m.group(2))
    if minutos <= 0.0:
        raise ValueError(
            f"requisito de resistencia al fuego no positivo: {required_rating!r}. "
            f"Formatos aceptados: {_RATING_FORMATS}."
        )
    return minutos


def _rating_classes(rating: str) -> frozenset[str]:
    """Letras de prestacion EN 13501-2 de una clasificacion ('REI90' -> R,E,I).

    Raises:
        ValueError: si la cadena no es una clasificacion interpretable.
    """
    m = _RATING_RE.match(rating or "")
    if m is None:
        raise ValueError(
            f"clasificacion de resistencia al fuego no interpretable: {rating!r}. "
            f"Formatos aceptados: {_RATING_FORMATS}."
        )
    return frozenset(m.group(1).upper())


def rating_covers(certified_rating: str, required_rating: str) -> bool:
    """Devuelve si ``certified_rating`` cubre el requisito ``required_rating``.

    Una clasificacion cubre a otra si cumple LAS DOS condiciones:

    1. Duracion: EN 13501-2 define el numero de la clase como la duracion
       normalizada en MINUTOS, asi que la comparacion es numerica y nunca entre
       cadenas. Como texto "R120" < "R90" (porque '1' < '9'), lo que invertiria
       justamente el par R90/R120.
    2. Prestaciones: las letras certificadas deben incluir a las requeridas.
       R (capacidad portante), E (integridad) e I (aislamiento) son prestaciones
       distintas y se ensayan por separado: un producto clasificado R120 NO
       acredita E ni I, de modo que no cubre un EI90 por mucho que 120 >= 90.
       Al reves si: REI120 cubre R90.

    Raises:
        ValueError: si alguna de las dos cadenas no es interpretable.
    """
    if not _rating_classes(certified_rating) >= _rating_classes(required_rating):
        return False
    return (parse_fire_rating_minutes(certified_rating)
            >= parse_fire_rating_minutes(required_rating))


# Estados de verificacion posibles del chequeo de resistencia al fuego.
STATUS_SIN_PROTECCION_CUMPLE = "SIN_PROTECCION_CUMPLE"
STATUS_CON_PROTECCION_CUMPLE = "CON_PROTECCION_CUMPLE"
STATUS_CON_PROTECCION_NO_CUMPLE = "CON_PROTECCION_NO_CUMPLE"
STATUS_NO_VERIFICADO = "NO_VERIFICADO"


@dataclass(frozen=True)
class FireDesignCheckResult:
    """Resultado del chequeo de resistencia al fuego de un perfil estructural.

    ``is_safe`` sale SIEMPRE de una comparacion termica real
    (theta_alcanzada <= theta_crit). Cuando esa comparacion no se puede hacer
    -- por ejemplo porque no hay proteccion del tipo solicitado en el catalogo --
    ``is_safe`` es ``None`` y ``verification_status`` vale ``"NO_VERIFICADO"``.
    Nunca ``True`` por ausencia de datos.
    """
    section_name: str
    Am_V_m_inv: float
    required_rating: str
    duration_min: float
    load_ratio_mu0: float
    theta_crit_C: float | None
    theta_unprotected_C: float
    requires_protection: bool | None
    recommended_protection: dict | None
    is_safe: bool | None
    verification_status: str
    theta_protected_C: float | None = None
    available_protection_types: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "section_name": self.section_name,
            "Am_V_m_inv": self.Am_V_m_inv,
            "required_rating": self.required_rating,
            "duration_min": self.duration_min,
            "load_ratio_mu0": self.load_ratio_mu0,
            "theta_crit_C": None if self.theta_crit_C is None else round(self.theta_crit_C, 1),
            "theta_unprotected_C": round(self.theta_unprotected_C, 1),
            "theta_protected_C": (
                None if self.theta_protected_C is None
                else round(self.theta_protected_C, 1)
            ),
            "requires_protection": self.requires_protection,
            "recommended_protection": self.recommended_protection,
            "available_protection_types": list(self.available_protection_types),
            "is_safe": self.is_safe,
            "verification_status": self.verification_status,
            "notes": list(self.notes),
        }


_BENDING_OR_TENSION = ("beam", "tie")
_COMPRESSION = ("column", "brace")
_BEAM_COLUMN = ("beam_column",)


def check_fire_resistance_from_profile(
    section_name: str,
    Am_V_m_inv: float,
    load_ratio_mu0: float = 0.65,
    required_rating: str = "R60",
    preferred_protection_type: str = "intumescent",
    member_type: str = "beam",
    lambda_bar: float | None = None,
    fy_MPa: float | None = None,
    ksh: float = 1.0,
    lambda_LT: float | None = None,
    beam_column: BeamColumn | None = None,
) -> FireDesignCheckResult:
    """Evalúa la resistencia al fuego de un perfil y verifica la protección propuesta.

    El veredicto ``is_safe`` se obtiene comparando la temperatura ALCANZADA con
    la critica: sin proteger si no hace falta protegerlo, y con la temperatura
    calculada segun §4.2.5.2 para el espesor propuesto si hace falta. Si no se
    puede calcular esa temperatura protegida, ``is_safe`` es ``None`` y el
    estado es ``"NO_VERIFICADO"``.

    ``member_type``: "beam" o "tie" usan θ_cr de §4.2.4, que solo vale sin
    inestabilidad (viga con el ala comprimida arriostrada). "column" y "brace"
    necesitan ``lambda_bar`` (esbeltez a 20 °C) y ``fy_MPa`` para aplicar
    §4.2.3.2; sin ellos no hay veredicto.

    ``lambda_LT``: esbeltez de pandeo lateral a 20 °C de una viga sin arriostrar;
    con ``fy_MPa`` aplica §4.2.3.3 y ``load_ratio_mu0`` es M_fi,Ed / M_b,fi,0,Rd.

    ``beam_column``: datos de §4.2.3.5 para ``member_type="beam_column"``. En ese
    caso ``load_ratio_mu0`` se ignora y se devuelve el aprovechamiento a 20 °C.

    ``ksh``: factor de sombra sin proteger. 1,0 es conservador y es el valor de
    las secciones convexas (tubos); en perfiles I use ``shadow_factor_I``.

    Raises:
        ValueError: si ``required_rating`` no es una clasificacion interpretable
            o si ``load_ratio_mu0`` esta fuera del dominio de §4.2.4.
    """
    from . import protection_catalog

    # D2: un requisito ininteligible ABORTA; no cae a 60 min por defecto.
    duration_min = parse_fire_rating_minutes(required_rating)

    valid_types = _BENDING_OR_TENSION + _COMPRESSION + _BEAM_COLUMN
    if member_type not in valid_types:
        raise ValueError(f"member_type no soportado: {member_type!r}; use uno de {valid_types}")
    if lambda_LT is not None and member_type != "beam":
        raise ValueError('lambda_LT solo se admite con member_type="beam"; en flexocompresion va en beam_column')
    if beam_column is not None and member_type not in _BEAM_COLUMN:
        raise ValueError('beam_column exige member_type="beam_column"')
    if not (0.0 < ksh <= 1.0):
        raise ValueError(f"ksh debe cumplir 0 < ksh <= 1; recibido {ksh!r}")
    theta_crit_direct = critical_temperature(load_ratio_mu0)  # valida tambien mu_0
    theta_crit: float | None
    if member_type in _BEAM_COLUMN and beam_column is None:
        theta_crit = None
        scope = ("Elemento con axil y flexion sin beam_column: faltan los datos de EN 1993-1-2 "
                 "4.2.3.5. Sin ellos no hay veredicto.")
    elif beam_column is not None:
        from .member_stability import beam_column_check, critical_temperature_beam_column
        theta_crit = critical_temperature_beam_column(beam_column)
        load_ratio_mu0 = beam_column_check(beam_column, 20.0).utilization
        scope = ("Temperatura critica con flexocompresion (EN 1993-1-2 4.2.3.5), clases 1 a 3. "
                 "load_ratio_mu0 es el aprovechamiento a 20 C.")
        if beam_column.lambda_LT == 0.0:
            scope += " Se ha declarado el ala comprimida arriostrada: sin pandeo lateral."
    elif lambda_LT is not None and fy_MPa is not None:
        theta_crit = critical_temperature_buckling(load_ratio_mu0, lambda_LT, fy_MPa)
        scope = ("Temperatura critica con pandeo lateral (EN 1993-1-2 4.2.3.3), clases 1 a 3; "
                 "load_ratio_mu0 referido a M_b,fi a 20 C. No comprueba el cortante.")
    elif lambda_LT is not None:
        theta_crit = None
        scope = ("Viga con lambda_LT pero sin fy_MPa: no se puede aplicar EN 1993-1-2 4.2.3.3. "
                 "Sin limite elastico no hay veredicto.")
    elif member_type in _BENDING_OR_TENSION:
        theta_crit = theta_crit_direct
        scope = ("Temperatura critica de EN 1993-1-2 4.2.4: no vale si el elemento puede "
                 "pandear, lateralmente incluido, o si manda la deformacion.")
    elif lambda_bar is not None and fy_MPa is not None:
        theta_crit = critical_temperature_buckling(load_ratio_mu0, lambda_bar, fy_MPa)
        scope = ("Temperatura critica con pandeo por flexion (EN 1993-1-2 4.2.3.2), clases 1 a 3 "
                 "y compresion centrada. Con flexion use member_type='beam_column'.")
    else:
        theta_crit = None
        scope = ("Elemento comprimido sin lambda_bar o fy_MPa: EN 1993-1-2 4.2.4(2) excluye la "
                 "temperatura critica directa cuando hay pandeo. Sin esbeltez no hay veredicto.")

    # Temperatura alcanzada sin proteger
    unprotected = UnprotectedSteel(Am_V_1_m=Am_V_m_inv, ksh=ksh)
    theta_unprot = steel_temperature_at(unprotected, duration_min=duration_min)

    if theta_crit is None:
        return FireDesignCheckResult(
            section_name=section_name,
            Am_V_m_inv=Am_V_m_inv,
            required_rating=required_rating,
            duration_min=duration_min,
            load_ratio_mu0=load_ratio_mu0,
            theta_crit_C=None,
            theta_unprotected_C=theta_unprot,
            requires_protection=None,
            recommended_protection=None,
            is_safe=None,
            verification_status=STATUS_NO_VERIFICADO,
            notes=(scope,),
        )

    requires_prot = theta_unprot > theta_crit
    buckling = member_type in _COMPRESSION + _BEAM_COLUMN or lambda_LT is not None
    prot_info: dict | None = None
    theta_prot: float | None = None
    notes: list[str] = [scope]

    if not requires_prot:
        # Veredicto por comparacion directa del elemento sin proteger.
        return FireDesignCheckResult(
            section_name=section_name,
            Am_V_m_inv=Am_V_m_inv,
            required_rating=required_rating,
            duration_min=duration_min,
            load_ratio_mu0=load_ratio_mu0,
            theta_crit_C=theta_crit,
            theta_unprotected_C=theta_unprot,
            requires_protection=False,
            recommended_protection=None,
            is_safe=True,
            verification_status=STATUS_SIN_PROTECCION_CUMPLE,
            theta_protected_C=None,
            available_protection_types=(),
            notes=tuple(notes),
        )

    candidates = protection_catalog.recommend(target_rating_min=int(duration_min))
    available_types = tuple(sorted({p.type for p in candidates}))
    # D4: sin candidatos del tipo pedido NO se sustituye por otro material.
    matching = [p for p in candidates if preferred_protection_type in p.type]

    if not matching:
        notes.append(
            f"No hay proteccion de tipo {preferred_protection_type!r} en el catalogo "
            f"para {required_rating} ({duration_min:.0f} min). Tipos disponibles: "
            f"{', '.join(available_types) if available_types else 'ninguno'}. "
            "No se sustituye por otro material: sin proteccion evaluada no hay veredicto."
        )
        return FireDesignCheckResult(
            section_name=section_name,
            Am_V_m_inv=Am_V_m_inv,
            required_rating=required_rating,
            duration_min=duration_min,
            load_ratio_mu0=load_ratio_mu0,
            theta_crit_C=theta_crit,
            theta_unprotected_C=theta_unprot,
            requires_protection=True,
            recommended_protection=None,
            is_safe=None,
            verification_status=STATUS_NO_VERIFICADO,
            theta_protected_C=None,
            available_protection_types=available_types,
            notes=tuple(notes),
        )

    best_prot = matching[0]

    # D5: el metodo de verificacion depende de la FISICA del recubrimiento.
    if best_prot.design_method == protection_catalog.METHOD_CERTIFIED_TEST:
        # Recubrimiento REACTIVO (intumescente): se expande de 20 a 50 veces y su
        # conductividad efectiva varia con la temperatura, de modo que NO es la
        # capa inerte de espesor y lambda constantes que supone §4.2.5.2. No se
        # calcula ninguna temperatura: se comprueba si la clasificacion
        # CERTIFICADA de ensayo (UL 263 / EN 13381-8) cubre la requerida para
        # este factor de seccion.
        spec = protection_catalog.certified_specification(
            best_prot, Am_V_m_inv, required_rating,
            theta_crit_C=theta_crit, require_steel_temperature=buckling,
        )
        if spec is None:
            notes.append(
                f"{best_prot.code} es un recubrimiento reactivo: EN 1993-1-2 4.2.5.2 "
                "(capa inerte) no le aplica y su lambda_p de pelicula seca no "
                "representa la espuma expandida. Se verifica por espesor "
                "certificado de ensayo (UL 263 / EN 13381-8) y el catalogo no "
                f"tiene ninguna fila que cubra {required_rating} hasta "
                f"Am/V = {Am_V_m_inv:.0f} 1/m. Sin dato certificado no hay "
                "veredicto: se requiere el informe de ensayo del fabricante."
            )
            if buckling:
                notes.append(
                    "Con pandeo la fila debe declarar steel_temperature_C y no superar "
                    f"theta_crit = {theta_crit:.0f} C.")
            return FireDesignCheckResult(
                section_name=section_name,
                Am_V_m_inv=Am_V_m_inv,
                required_rating=required_rating,
                duration_min=duration_min,
                load_ratio_mu0=load_ratio_mu0,
                theta_crit_C=theta_crit,
                theta_unprotected_C=theta_unprot,
                requires_protection=True,
                recommended_protection=None,
                is_safe=None,
                verification_status=STATUS_NO_VERIFICADO,
                theta_protected_C=None,
                available_protection_types=available_types,
                notes=tuple(notes),
            )

        notes.append(
            f"{best_prot.code} verificado por clasificacion CERTIFICADA de ensayo, "
            f"no por EN 1993-1-2 4.2.5.2: {spec.rating} certificada con "
            f"{spec.thickness_mm:.2f} mm hasta Am/V = {spec.Am_V_max_1_m:.0f} 1/m "
            f"cubre el requisito {required_rating}. Fuente: {spec.source}. "
            "No se calcula temperatura del acero: para un recubrimiento reactivo "
            "no hay modelo de capa inerte aplicable."
        )
        prot_info = {
            "code": best_prot.code,
            "type": best_prot.type,
            "verification_method": best_prot.design_method,
            "thickness_mm": spec.thickness_mm,
            "thickness_range_mm": best_prot.typical_thickness_mm,
            "cost_USD_per_m2": best_prot.cost_USD_per_m2,
            "rating_minutes": best_prot.rating_minutes,
            "certified_rating": spec.rating,
            "certified_Am_V_max_1_m": spec.Am_V_max_1_m,
            "certified_source": spec.source,
        }
        return FireDesignCheckResult(
            section_name=section_name,
            Am_V_m_inv=Am_V_m_inv,
            required_rating=required_rating,
            duration_min=duration_min,
            load_ratio_mu0=load_ratio_mu0,
            theta_crit_C=theta_crit,
            theta_unprotected_C=theta_unprot,
            requires_protection=True,
            recommended_protection=prot_info,
            is_safe=True,
            verification_status=STATUS_CON_PROTECCION_CUMPLE,
            theta_protected_C=None,
            available_protection_types=available_types,
            notes=tuple(notes),
        )

    if best_prot.lambda_p_W_per_mK is None:
        # Capa inerte sin conductividad declarada: falta el dato de entrada de
        # §4.2.5.2 y no se sustituye por ninguno. Ausencia -> ausencia.
        notes.append(
            f"{best_prot.code} no declara lambda_p: sin conductividad no se puede "
            "integrar EN 1993-1-2 4.2.5.2 y no hay veredicto."
        )
        return FireDesignCheckResult(
            section_name=section_name,
            Am_V_m_inv=Am_V_m_inv,
            required_rating=required_rating,
            duration_min=duration_min,
            load_ratio_mu0=load_ratio_mu0,
            theta_crit_C=theta_crit,
            theta_unprotected_C=theta_unprot,
            requires_protection=True,
            recommended_protection=None,
            is_safe=None,
            verification_status=STATUS_NO_VERIFICADO,
            theta_protected_C=None,
            available_protection_types=available_types,
            notes=tuple(notes),
        )

    # Espesor típico medio recomendado
    t_min_mm, t_max_mm = best_prot.typical_thickness_mm
    chosen_t_mm = (t_min_mm + t_max_mm) / 2.0
    prot_info = {
        "code": best_prot.code,
        "type": best_prot.type,
        "verification_method": best_prot.design_method,
        "thickness_mm": chosen_t_mm,
        "thickness_range_mm": best_prot.typical_thickness_mm,
        "cost_USD_per_m2": best_prot.cost_USD_per_m2,
        "rating_minutes": best_prot.rating_minutes,
    }

    # D1: se APLICA el espesor propuesto y se compara de verdad (§4.2.5.2).
    # Se asume Ap/V = Am/V (proteccion que sigue el contorno del perfil).
    protected = ProtectedSteel(
        Am_V_1_m=Am_V_m_inv,
        dp_m=chosen_t_mm / 1000.0,
        lambda_p=best_prot.lambda_p_W_per_mK,
        cp=best_prot.c_p_J_per_kgK,
        rho_p=best_prot.rho_p_kg_m3,
    )
    theta_prot = steel_temperature_at(protected, duration_min=duration_min)
    notes.append(
        "Temperatura protegida calculada con Ap/V = Am/V (proteccion siguiendo el "
        f"contorno) y espesor {chosen_t_mm:.2f} mm (medio del rango tipico)."
    )
    is_safe = theta_prot <= theta_crit
    status = (
        STATUS_CON_PROTECCION_CUMPLE if is_safe else STATUS_CON_PROTECCION_NO_CUMPLE
    )
    if not is_safe:
        notes.append(
            f"El espesor propuesto ({chosen_t_mm:.2f} mm) no basta: "
            f"theta = {theta_prot:.1f} C > theta_crit = {theta_crit:.1f} C."
        )

    return FireDesignCheckResult(
        section_name=section_name,
        Am_V_m_inv=Am_V_m_inv,
        required_rating=required_rating,
        duration_min=duration_min,
        load_ratio_mu0=load_ratio_mu0,
        theta_crit_C=theta_crit,
        theta_unprotected_C=theta_unprot,
        requires_protection=True,
        recommended_protection=prot_info,
        is_safe=is_safe,
        verification_status=status,
        theta_protected_C=theta_prot,
        available_protection_types=available_types,
        notes=tuple(notes),
    )


def shadow_factor_I(Am_V_1_m: float, Am_V_box_1_m: float) -> float:
    """Efecto sombra para perfiles I (§4.2.5.1): ksh = 0.9·(Am/V)_box/(Am/V)."""
    return 0.9 * Am_V_box_1_m / Am_V_1_m


__all__ = [
    "UnprotectedSteel",
    "ProtectedSteel",
    "FireDesignCheckResult",
    "ParametricFireInput",
    "specific_heat_steel",
    "iso834_gas",
    "parametric_fire_gas",
    "parametric_fire_curve",
    "steel_temperature_history",
    "steel_temperature_at",
    "critical_temperature",
    "critical_temperature_buckling",
    "buckling_reduction_fire",
    "parse_fire_rating_minutes",
    "rating_covers",
    "check_fire_resistance_from_profile",
    "STATUS_SIN_PROTECCION_CUMPLE",
    "STATUS_CON_PROTECCION_CUMPLE",
    "STATUS_CON_PROTECCION_NO_CUMPLE",
    "STATUS_NO_VERIFICADO",
    "shadow_factor_I",
]
