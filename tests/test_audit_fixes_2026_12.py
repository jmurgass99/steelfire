"""Regresión de los fallos de la auditoría de diciembre de 2026.

Los valores de referencia son literales de norma o cuentas hechas a mano en el propio
test; ninguno se capturó ejecutando el paquete. Donde la fuente no se pudo leer
completa, se dice en el docstring.
"""
from __future__ import annotations

import math

import pytest

from steelfire import concrete_fire as cf
from steelfire.en_steel_temperature import (
    ProtectedSteel,
    UnprotectedSteel,
    check_fire_resistance_from_profile,
    parametric_fire_curve,
    ParametricFireInput,
    steel_temperature_at,
    steel_temperature_history,
)
from steelfire.fire_load_density import FireLoadInput, fire_load_density
from steelfire.retention_multi import retention_factor
from steelfire.services.iso834 import ISO834Input, evaluate_iso834
from steelfire.thermal_fea import ThermalSection, solve_thermal

SIGMA = 5.67e-8


def _ca(t: float) -> float:
    """c_a(θ), EN 1993-1-2 §3.4.1.2, transcrito aquí para no usar el del paquete."""
    if t < 600:
        return 425 + 0.773 * t - 1.69e-3 * t**2 + 2.22e-6 * t**3
    if t < 735:
        return 666 + 13002 / (738 - t)
    if t < 900:
        return 545 + 17820 / (t - 731)
    return 650.0


def _lumped(am_v: float, minutes: float, gas, alpha_c: float, dt: float = 1.0) -> float:
    """Integrador independiente de la ec. (4.25) con paso de 1 s y k_sh = 1."""
    th = 20.0
    for i in range(int(minutes * 60 / dt)):
        g = gas(i * dt / 60.0)
        h = alpha_c * (g - th) + 0.7 * SIGMA * ((g + 273) ** 4 - (th + 273) ** 4)
        th += am_v / (_ca(th) * 7850.0) * h * dt
    return th


def _iso(t: float) -> float:
    return 20 + 345 * math.log10(8 * t + 1)


def _hydrocarbon(t: float) -> float:
    return 20 + 1080 * (1 - 0.325 * math.exp(-0.167 * t) - 0.675 * math.exp(-2.5 * t))


class TestIso834Service:
    @pytest.mark.parametrize("am_v, t", [(50.0, 30.0), (50.0, 60.0), (100.0, 15.0)])
    def test_default_follows_eq_4_25(self, am_v, t):
        res = evaluate_iso834(ISO834Input(time_minutes=t, section_factor_amv=am_v))
        assert res.steel_temperature_C == pytest.approx(_lumped(am_v, t, _iso, 25.0), abs=5.0)

    def test_steel_above_900C_is_not_ok(self):
        res = evaluate_iso834(ISO834Input(time_minutes=60.0, section_factor_amv=50.0))
        assert res.status == "DANGER"

    def test_assumed_protection_or_estimator_give_no_verdict(self):
        assumed = evaluate_iso834(ISO834Input(60.0, 200.0, is_protected=True))
        legacy = evaluate_iso834(ISO834Input(60.0, 50.0, use_en1993_exact_c_a=False))
        assert assumed.status == legacy.status == "NO_VERIFICADO"

    def test_declared_protection_is_used(self):
        thin, thick = (evaluate_iso834(ISO834Input(
            60.0, 200.0, is_protected=True, protection_thickness_m=d, protection_lambda_W_mK=0.12,
            protection_c_J_kgK=1100.0, protection_rho_kg_m3=300.0)) for d in (0.010, 0.030))
        assert thin.steel_temperature_C > thick.steel_temperature_C + 100.0
        assert thick.status in ("OK", "DANGER")

    def test_http_endpoint(self):
        pytest.importorskip("fastapi")
        from fastapi.testclient import TestClient
        from steelfire.api.app import create_app

        r = TestClient(create_app()).post(
            "/api/thermal/iso834", json={"time_minutes": 60, "section_factor_amv": 50})
        assert r.json()["steel_temperature_C"] == pytest.approx(_lumped(50.0, 60.0, _iso, 25.0), abs=5.0)
        assert r.json()["status"] == "DANGER"


class TestCompressionMembers:
    """§4.2.4(2) excluye la temperatura crítica directa cuando hay inestabilidad; §4.2.3.2.

    λ̄_θ = λ̄·(k_y/k_E)^0,5 y χ_fi = 1/(φ + (φ² - λ̄_θ²)^0,5), con
    φ = 0,5·(1 + α·λ̄_θ + λ̄_θ²) y α = 0,65·(235/f_y)^0,5.
    A mano para λ̄ = 0,8 y S275 (α = 0,600871):
      20 °C:  φ = 1,060348 → χ = 0,569373
      500 °C: k_y = 0,78, k_E = 0,60, λ̄_θ = 0,912140, φ = 1,190039 → χ = 0,511675
    R(500)/R(20) = 0,511675·0,78/0,569373 = 0,70096: con μ₀ = 0,70096, θ_cr = 500 °C.
    """

    def test_chi_by_hand(self):
        from steelfire.en_steel_temperature import buckling_reduction_fire
        assert buckling_reduction_fire(0.8, 20.0, 275.0) == pytest.approx(0.569373, abs=2e-5)
        assert buckling_reduction_fire(0.8, 500.0, 275.0) == pytest.approx(0.511675, abs=2e-5)

    def test_critical_temperature_by_hand(self):
        from steelfire.en_steel_temperature import critical_temperature_buckling
        assert critical_temperature_buckling(0.70096, 0.8, 275.0) == pytest.approx(500.0, abs=0.1)

    def test_column_without_slenderness_has_no_verdict(self):
        r = check_fire_resistance_from_profile("HEB 300", 115.0, 0.65, "R60", "spray", member_type="column")
        assert r.is_safe is None
        assert r.verification_status == "NO_VERIFICADO"
        assert r.theta_crit_C is None
        assert r.to_dict()["theta_crit_C"] is None

    def test_buckling_turns_a_false_pass_into_fail(self):
        kw = dict(Am_V_m_inv=115.0, load_ratio_mu0=0.80, required_rating="R60", preferred_protection_type="board")
        beam = check_fire_resistance_from_profile("HEB 300", **kw)
        col = check_fire_resistance_from_profile("HEB 300", member_type="column", lambda_bar=0.8, fy_MPa=275.0, **kw)
        assert beam.is_safe is True
        assert col.theta_crit_C < col.theta_protected_C
        assert col.is_safe is False

    def test_unknown_member_type_aborts(self):
        with pytest.raises(ValueError):
            check_fire_resistance_from_profile("x", 100.0, member_type="arco")

    def test_memo_column_without_slenderness_has_no_verdict(self):
        from steelfire.memos.critical_temperature import CriticalTempMemoInput, render_critical_temp_memo_full
        r = render_critical_temp_memo_full(
            CriticalTempMemoInput(member_type="column", load_ratio=0.65, Am_V=115.0), fire_resistance_min=5.0)
        assert r.pass_check is None and r.theta_cr_C is None
        assert "NO VERIFICADO" in r.markdown


def test_default_has_no_shadow_reduction():
    """§4.2.5.1: k_sh = 1 en secciones convexas (tubos); ignorar la sombra es conservador."""
    r = check_fire_resistance_from_profile("RHS", 50.0, 0.28, "R30")
    expected = _lumped(50.0, 30.0, _iso, 25.0)
    assert r.theta_unprotected_C == pytest.approx(expected, abs=2.0)
    assert r.is_safe is not True  # θ_cr = 674 °C; con k_sh = 0,90 pasaba con 667 °C


class TestConvectionCoefficient:
    """EN 1991-1-2: α_c = 50 (hidrocarburos, 3.2.3) y 35 W/m²K (fuego natural, 3.3.1.1)."""

    def test_hydrocarbon_uses_50(self):
        pytest.importorskip("sympy")
        from steelfire.fire_curves_sympy import hydrocarbon
        got = steel_temperature_at(UnprotectedSteel(50.0), 10.0, gas_curve=hydrocarbon().lambda_t_min)
        assert got == pytest.approx(_lumped(50.0, 10.0, _hydrocarbon, 50.0), abs=4.0)

    def test_parametric_uses_35(self):
        curve = parametric_fire_curve(ParametricFireInput())
        got = steel_temperature_at(UnprotectedSteel(50.0), 15.0, gas_curve=curve)
        assert got == pytest.approx(_lumped(50.0, 15.0, curve, 35.0), abs=3.0)

    def test_undeclared_curve_warns(self):
        with pytest.warns(UserWarning, match="alpha_c"):
            steel_temperature_at(UnprotectedSteel(50.0), 1.0, gas_curve=lambda t: 600.0)


def test_protected_steel_cools_after_the_fire():
    """Ec. (4.27): Δθ_a >= 0 solo si Δθ_g > 0. Con el gas a 20 °C, el acero debe enfriarse."""
    h = steel_temperature_history(ProtectedSteel(200.0, 0.02, 0.12, 1100.0, 300.0), 240.0,
                                  gas_curve=parametric_fire_curve(ParametricFireInput()))
    peak = max(t for _, t in h)
    assert h[-1][1] < 0.6 * peak


@pytest.mark.parametrize("t_min", [30.0, 60.0])
def test_2d_protected_bar_matches_eq_4_27_without_insulation_mass(t_min):
    """Barra de 60 mm con 15 mm de λ = 0,12: el 2D no puede apartarse de la ec. (4.27) con φ = 0.

    La (4.27) desprecia la resistencia superficial, así que el 2D debe quedar algo por debajo.
    """
    th = 20.0
    for i in range(int(t_min * 60)):
        th += (0.12 / 0.015) * (4 / 0.06) / (_ca(th) * 7850.0) * (_iso(i / 60.0) - th)
    res = solve_thermal(ThermalSection(0.06, 0.06, 6, 6, protection_thickness=0.015), t_total=t_min * 60)
    assert 0.88 * th < res.T_mean_history[-1] < 1.01 * th


@pytest.mark.parametrize("theta, kp", [
    (204, 0.80), (316, 0.58), (399, 0.42), (427, 0.40), (538, 0.29), (649, 0.13),
    (760, 0.06), (871, 0.04), (982, 0.03), (1093, 0.01)])
def test_aisc_kp_table_a_4_2_1(theta, kp):
    """AISC 360-22 Ap. 4, Tabla A-4.2.1, F_p(T)/F_y (borrador de revisión pública, ago. 2020)."""
    assert retention_factor(theta, "kp", "US") == pytest.approx(kp, abs=1e-9)
    assert abs(kp - retention_factor(theta, "kp", "EU")) < 0.011  # AISC adopta los valores del EC3


class TestConcrete:
    def test_table_5_2a_r30(self):
        r = cf.cover_for_R_rating(200, 30, "column")
        assert (r["b_min_required_mm"], r["axis_distance_a_mm"]) == (200, 32)

    @pytest.mark.parametrize("R", [200, 240])
    def test_table_5_2a_r240_is_not_tabulated_at_mu_07(self, R):
        with pytest.raises(ValueError):
            cf.cover_for_R_rating(600, R, "column")

    def test_zone_method_by_hand(self, monkeypatch):
        """w = 150 mm, 3 zonas a 700/300/100 °C y centro a 100 °C: k_c = 0,30/0,85/1,00.

        k_c,m = (1 - 0,2/3)/3·2,15 = 0,668889.
        Vigas:   a_z = 150·(1 - 0,668889) = 49,667 mm.
        Pilares: a_z = 150·(1 - 0,668889^1,3) = 61,07 mm. El exponente 1,3 de la
        ec. (B.13) no se pudo leer en la copia consultada: contrastar con la norma.
        """
        temps = {25.0: 700.0, 75.0: 300.0, 125.0: 100.0, 150.0: 100.0}
        monkeypatch.setattr(cf, "_approx_temperature_at_depth", lambda x, t, Ts: temps[round(x, 6)])
        beam = cf.zone_method(300, 300, 60, 30.0, num_zones=3, member_type="beam")
        col = cf.zone_method(300, 300, 60, 30.0, num_zones=3, member_type="column")
        assert beam["kc_m"] == pytest.approx(0.6689, abs=1e-4)
        assert beam["az_mm"] == pytest.approx(49.67, abs=0.01)
        assert col["az_mm"] == pytest.approx(150 * (1 - 0.668889 ** 1.3), abs=0.01)


class TestFireLoad:
    @pytest.mark.parametrize("use, q80", [
        ("vivienda", 948), ("oficina", 511), ("hospital", 280), ("hotel", 377),
        ("biblioteca", 1824), ("comercial", 730)])
    def test_table_e4_80_percent_fractile(self, use, q80):
        assert fire_load_density(FireLoadInput(occupancy=use)).qfk_MJ_m2 == q80

    @pytest.mark.parametrize("code, use", [("USA", "oficina"), ("AU", "oficina"), ("NSR", "oficina"), ("EU", "industria")])
    def test_values_without_source_are_refused(self, code, use):
        with pytest.raises(ValueError, match="qfk_MJ_m2"):
            fire_load_density(FireLoadInput(occupancy=use, code=code))

    def test_project_value(self):
        """Ejemplo SX042a (oficina): q_f,k = 511, δ_q1 = 1,20 y m = 1 → q_f,d = 613 MJ/m²."""
        r = fire_load_density(FireLoadInput("oficina", m_factor=1.0, delta_q1=1.2, code="NSR", qfk_MJ_m2=511.0))
        assert r.qfd_MJ_m2 == pytest.approx(613, abs=0.5)
