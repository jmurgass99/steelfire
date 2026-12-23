"""FEA térmica 2D simplificada para secciones de acero expuestas a fuego.

Resuelve la ecuación de difusión de calor por diferencias finitas explícitas
sobre una malla cartesiana cubriendo la sección transversal.

    ρ·c · ∂T/∂t = k · (∂²T/∂x² + ∂²T/∂y²) + q_boundary

donde q_boundary incluye convección + radiación según EC3 Annex A.
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np


# Propiedades térmicas del acero (EC3 §3.4)
RHO_STEEL = 7850.0        # kg/m³
K_STEEL = 45.0            # W/(m·K) — conservador, varía con T
EMISSIVITY = 0.7          # emisividad de superficie
ALPHA_CONV = 25.0         # coef. convección W/(m²·K)
SIGMA_SB = 5.67e-8        # constante Stefan-Boltzmann


def c_steel(T_C: float) -> float:
    """Calor específico del acero c(T) [J/(kg·K)] — EC3 §3.4.1.2."""
    T = T_C
    if T < 600:
        return 425.0 + 7.73e-1 * T - 1.69e-3 * T**2 + 2.22e-6 * T**3
    if T < 735:
        return 666.0 + 13002.0 / (738.0 - T)
    if T < 900:
        return 545.0 + 17820.0 / (T - 731.0)
    return 650.0


def k_steel(T_C: float) -> float:
    """Conductividad térmica del acero λ_a(θ_a) [W/(m·K)] — EN 1993-1-2 §3.4.1.3."""
    T = float(np.clip(T_C, 20.0, 1200.0))
    if T < 800.0:
        return 54.0 - 3.33e-2 * T
    return 27.3


@dataclass
class ThermalSection:
    """Sección rectangular de acero (con o sin protección). Las cuatro caras
    pueden tener o no exposición al fuego.

    Atributos:
        b: ancho m (eje x)
        h: peralte m (eje y)
        n_x: divisiones malla en x
        n_y: divisiones malla en y
        exposed_faces: tuple de booleanos (bottom, right, top, left) — True = expuesto
        protection_thickness: m de material protector (0 = sin protección)
        protection_k: conductividad protección W/(m·K) (típico vermiculita 0.12)
    """
    b: float
    h: float
    n_x: int = 20
    n_y: int = 20
    exposed_faces: tuple[bool, bool, bool, bool] = (True, True, True, True)
    protection_thickness: float = 0.0
    protection_k: float = 0.12


@dataclass
class ThermalResult:
    times: np.ndarray              # s
    T_field: list[np.ndarray]      # lista de mallas (n_y, n_x) en °C
    T_max_history: np.ndarray      # máximo de T sobre toda la sección, por tiempo
    T_mean_history: np.ndarray     # media de T sobre la sección, por tiempo


def _gas_temperature_iso834(t_s: float) -> float:
    """Curva ISO 834 (incendio celulósico)."""
    t_min = t_s / 60.0
    return 20.0 + 345.0 * math.log10(8.0 * t_min + 1.0)


def _boundary_flux(T_steel_C, T_gas_C: float, h_protection: float, k_protection: float,
                   alpha_c: float = ALPHA_CONV):
    """Flujo de calor entrante por unidad de área expuesta (escalar o array).

        q = α·(Tg - Ts) + ε·σ·((Tg+273)^4 - (Ts+273)^4)

    Con protección, la capa es una resistencia d/k en serie con la película
    superficial: se busca la temperatura x de su cara caliente tal que el flujo del
    gas a x sea k/d·(x - T_acero). La capa no almacena calor (conservador).
    """
    Tg_K = T_gas_C + 273.15

    def surface(x):
        return alpha_c * (T_gas_C - x) + EMISSIVITY * SIGMA_SB * (Tg_K**4 - (x + 273.15)**4)

    if h_protection <= 0:
        return surface(T_steel_C)
    K = k_protection / h_protection
    # Newton: la función es decreciente y cóncava, así que converge desde Tg.
    x = T_gas_C + 0.0 * T_steel_C
    for _ in range(8):
        f = surface(x) - K * (x - T_steel_C)
        x = x + f / (alpha_c + 4.0 * EMISSIVITY * SIGMA_SB * (x + 273.15)**3 + K)
    return K * (x - T_steel_C)


def solve_thermal(
    section: ThermalSection,
    t_total: float = 1800.0,     # 30 min default
    dt: float | None = None,
    t_save_every: int = 10,
    gas_temperature_fn: Callable[[float], float] = _gas_temperature_iso834,
    variable_k: bool = False,
    alpha_c: float = ALPHA_CONV,
) -> ThermalResult:
    """Integra la ecuación de calor 2D por diferencias finitas explícitas.

    Args:
        section: definición de la sección.
        t_total: duración total de exposición (s).
        dt: paso de tiempo (s). Si None se calcula para estabilidad (CFL).
        t_save_every: guardar el campo cada N steps.
        gas_temperature_fn: función T_gas(t_s) en °C; por defecto ISO 834.
        variable_k: si True, usa conductividad térmica dependiente de T según
            EN 1993-1-2 §3.4.1.3.
        alpha_c: convección W/(m²·K): 25 en ISO 834, 50 en hidrocarburos, 35 en fuego
            natural (EN 1991-1-2). Cámbielo junto con gas_temperature_fn.

    Returns:
        ThermalResult con historial de campos T(x,y) y series de T_max, T_mean.
    """
    n_x, n_y = section.n_x, section.n_y
    dx = section.b / n_x
    dy = section.h / n_y
    # Estabilidad CFL para difusión explícita:
    # dt <= (1 / 2α) · (dx²·dy²) / (dx² + dy²)
    k_max_cfl = 54.0 if variable_k else K_STEEL
    alpha_diff_max = k_max_cfl / (RHO_STEEL * 425.0)  # diffusividad mínima ~ c bajo
    dt_max = 0.5 * (dx**2 * dy**2) / (dx**2 + dy**2) / alpha_diff_max
    if dt is None:
        dt = 0.4 * dt_max  # margen de seguridad
    elif dt > dt_max:
        raise ValueError(
            f"dt={dt:.4f}s viola CFL (dt_max={dt_max:.4f}s). Reduce dt o aumenta resolución."
        )

    T = np.full((n_y, n_x), 20.0)  # condición inicial: 20 °C uniforme
    n_steps = int(t_total / dt) + 1

    times: list[float] = [0.0]
    T_fields: list[np.ndarray] = [T.copy()]
    T_max: list[float] = [float(T.max())]
    T_mean: list[float] = [float(T.mean())]

    for step in range(1, n_steps):
        t = step * dt
        Tg = gas_temperature_fn(t)
        t_mean_now = float(T.mean())
        c = c_steel(t_mean_now)
        k_eff = k_steel(t_mean_now) if variable_k else K_STEEL
        alpha = k_eff / (RHO_STEEL * c)
        # Conducción en TODA la malla, con gradiente nulo en los bordes (nodos
        # fantasma por replicación). Hasta 2026-10-31 el laplaciano solo se
        # aplicaba al interior y las celdas de borde se actualizaban únicamente
        # con el flujo del gas: nunca cedían calor hacia dentro, de modo que su
        # temperatura y la media de la sección crecían al refinar la malla
        # (200x200 mm, 10 min: media 132/208/324 °C con 5/10/20 divisiones) y
        # una barra de 60 mm calentaba casi el doble que el modelo de masa
        # concentrada de EN 1993-1-2 §4.2.5.1 con el mismo flujo.
        Tp = np.pad(T, 1, mode="edge")
        lap = ((Tp[1:-1, 2:] - 2.0 * T + Tp[1:-1, :-2]) / dx**2
               + (Tp[2:, 1:-1] - 2.0 * T + Tp[:-2, 1:-1]) / dy**2)
        T_new = T + alpha * dt * lap
        # Flujo del gas en las caras expuestas, absorbido por la celda de borde
        # (energía q·dt por unidad de área de cara, capacidad ρ·c·Δn por área).
        bot, right, top, left = section.exposed_faces
        if bot:
            q = _boundary_flux(T[0, :], Tg, section.protection_thickness,
                               section.protection_k, alpha_c)
            T_new[0, :] += dt * q / (RHO_STEEL * c * dy)
        if top:
            q = _boundary_flux(T[-1, :], Tg, section.protection_thickness,
                               section.protection_k, alpha_c)
            T_new[-1, :] += dt * q / (RHO_STEEL * c * dy)
        if left:
            q = _boundary_flux(T[:, 0], Tg, section.protection_thickness,
                               section.protection_k, alpha_c)
            T_new[:, 0] += dt * q / (RHO_STEEL * c * dx)
        if right:
            q = _boundary_flux(T[:, -1], Tg, section.protection_thickness,
                               section.protection_k, alpha_c)
            T_new[:, -1] += dt * q / (RHO_STEEL * c * dx)
        T = T_new
        if step % t_save_every == 0:
            times.append(t)
            T_fields.append(T.copy())
            T_max.append(float(T.max()))
            T_mean.append(float(T.mean()))

    return ThermalResult(
        times=np.array(times),
        T_field=T_fields,
        T_max_history=np.array(T_max),
        T_mean_history=np.array(T_mean),
    )
