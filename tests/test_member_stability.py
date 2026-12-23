"""Pandeo lateral (EN 1993-1-2 §4.2.3.3) y flexocompresión (§4.2.3.5).

Fuentes de los valores de referencia, ninguno capturado del paquete:
- [VR] P. Vila Real, «EN 1993-1-2 Resistance of members and connections to fire», taller
  del JRC de 2014: ejemplo 5 (IPE 300, pandeo lateral) y ejemplo 6 (HE 340 B, pilar).
- [DIF] DIFISEK, WP5A, «Example to EN 1993 Part 1-2»: HE 300 B comprimido y HE 200 B con
  flexión y compresión.
- Cuentas a mano detalladas en cada docstring.
"""
from __future__ import annotations

import dataclasses

import pytest

from steelfire import protection_catalog
from steelfire.en_steel_temperature import (
    buckling_reduction_fire,
    check_fire_resistance_from_profile,
    critical_temperature,
    critical_temperature_buckling,
)
from steelfire.member_stability import (
    BETA_M_POINT_LOAD,
    BETA_M_UNIFORM_LOAD,
    BeamColumn,
    beam_column_check,
    beta_m_end_moments,
    critical_temperature_beam_column,
)
from steelfire.memos.critical_temperature import CriticalTempMemoInput, render_critical_temp_memo_full


class TestPublishedExamples:
    def test_vr5_unrestrained_beam(self):
        """[VR] ej. 5: IPE 300, S235, λ_LT = 1,068, W_pl = 628400 mm³, M_fi = 39,0 kNm.

        Publicado: 62,6 kNm con χ(20 °C); en la convergencia χ = 0,364, 53,8 kNm, μ₀ = 0,725 y
        θ_cr = 519 °C, iterando con la ec. (4.22). El paquete resuelve con la Tabla 3.1, que
        a esa temperatura da unos 2 °C menos.
        """
        m_20 = buckling_reduction_fire(1.068, 20.0, 235.0) * 628400 * 235e-6
        assert m_20 == pytest.approx(62.6, abs=0.3)
        m_519 = buckling_reduction_fire(1.068, 519.0, 235.0) * 628400 * 235e-6
        assert m_519 == pytest.approx(53.8, rel=0.01)   # la tabla publicada redondea k_y/k_E a 1,15
        assert critical_temperature(39.0 / m_519) == pytest.approx(519, abs=2)
        assert critical_temperature_buckling(39.0 / m_20, 1.068, 235.0) == pytest.approx(519, abs=3)

    def test_vr6_column(self):
        """[VR] ej. 6: HE 340 B, S355, λ = 0,377, A = 17090 mm², N_fi = 2161,9 kN.

        Publicado: 4932 kN con χ(20 °C) y 4708 kN con χ(598,5 °C); θ_cr = 598,5 °C por (4.22).
        Con la Tabla 3.1, k_y = 2161,9/4708 = 0,459 se alcanza a 604,6 °C a mano.
        """
        n_20 = buckling_reduction_fire(0.377, 20.0, 355.0) * 17090 * 355e-3
        n_cr = buckling_reduction_fire(0.377, 598.5, 355.0) * 17090 * 355e-3
        assert n_20 == pytest.approx(4932, rel=0.005)
        assert n_cr == pytest.approx(4708, rel=0.005)
        assert critical_temperature(2161.9 / n_cr) == pytest.approx(598.5, abs=1)
        assert critical_temperature_buckling(2161.9 / n_20, 0.377, 355.0) == pytest.approx(604.6, abs=2)

    def test_dif_column(self):
        """[DIF] HE 300 B, S235, λ = 0,21, 445 °C → χ = 0,86 y N_b,fi = 2713 kN."""
        chi = buckling_reduction_fire(0.21, 445.0, 235.0)
        assert chi == pytest.approx(0.86, abs=0.005)
        assert chi * 14900 * 235e-3 * 0.901 == pytest.approx(2713, rel=0.006)   # χ publicado con 2 cifras

    def test_dif_beam_column_factors(self):
        """[DIF] HE 200 B, S235, 540 °C: χ_y = 0,29, χ_z = 0,13, χ_LT = 0,38, μ_LT = 0,33.

        N = 96,3 kN, M_y = 24,38 kNm, A = 78,1 cm², W_pl = 642,5 cm³. El sumando
        axil publicado es 0,60 y μ_LT·N/N_b,z = 0,20. El ejemplo escribe k_LT = 0,20, pero
        por la expresión de k_LT (1 − μ_LT·N/N_b,z) sale 0,80. Su μ_y usa los coeficientes de
        un borrador anterior y no se compara.
        """
        bc = BeamColumn(n=96.3 / (78.1 * 23.5), m_y=2438 / (642.5 * 23.5), lambda_y=1.25, lambda_z=2.10,
                        lambda_LT=1.02, fy_MPa=235.0, beta_M_y=1.3, beta_M_LT=1.3)
        r = beam_column_check(bc, 540.0)
        assert r.chi_y == pytest.approx(0.29, abs=0.005)
        assert r.chi_z == pytest.approx(0.13, abs=0.005)
        assert r.chi_LT == pytest.approx(0.38, abs=0.005)
        assert r.mu_LT == pytest.approx(0.33, abs=0.005)
        axial = bc.n / (r.chi_z * 0.656)
        assert axial == pytest.approx(0.60, abs=0.03)
        assert r.k_LT == pytest.approx(0.80, abs=0.01)


class TestHandCalculation:
    """500 °C (k_y = 0,78, k_E = 0,60), S275, λ = 0,5/0,9/0,7, n = 0,15, m_y = 0,20, m_z = 0,05.

    λ_θ = λ·1,140175 → 0,570088 / 1,026158 / 0,798123;  χ = 0,693386 / 0,456951 / 0,570372
    μ_y = (2·1,3 − 5)·0,570088 + 0,44·1,3 + 0,29 = −0,506211
    μ_z = (1,2·1,1 − 3)·1,026158 + 0,71·1,1 − 0,29 = −1,232945
    μ_LT = 0,15·1,026158·1,3 − 0,15 = 0,050101
    N/N_b,y = 0,15/(0,693386·0,78) = 0,277348;  N/N_b,z = 0,15/(0,456951·0,78) = 0,420851
    k_y = 1,140395;  k_z = 1,518885;  k_LT = 0,978915
    (4.21a) = 0,420851 + 1,140395·0,20/0,78 + 1,518885·0,05/0,78 = 0,810623
    (4.21b) = 0,420851 + 0,978915·0,20/(0,570372·0,78) + 1,518885·0,05/0,78 = 0,958285
    """

    BC = BeamColumn(n=0.15, m_y=0.20, m_z=0.05, lambda_y=0.5, lambda_z=0.9, lambda_LT=0.7,
                    fy_MPa=275.0, beta_M_y=1.3, beta_M_z=1.1, beta_M_LT=1.3)

    def test_factors_and_interaction(self):
        r = beam_column_check(self.BC, 500.0)
        got = (r.mu_y, r.mu_z, r.mu_LT, r.k_y, r.k_z, r.k_LT, r.eq_421a, r.eq_421b)
        ref = (-0.506211, -1.232945, 0.050101, 1.140395, 1.518885, 0.978915, 0.810623, 0.958285)
        assert got == pytest.approx(ref, abs=2e-5)
        assert r.utilization == r.eq_421b

    def test_restrained_member_only_uses_421a(self):
        r = beam_column_check(dataclasses.replace(self.BC, lambda_LT=0.0), 500.0)
        assert r.eq_421b is None
        assert r.utilization == pytest.approx(0.810623, abs=2e-5)

    def test_factor_limits(self):
        """k_y y k_z ≤ 3; μ_y y μ_z ≤ 0,8; μ_LT ≤ 0,9; k_LT ≤ 1."""
        r = beam_column_check(BeamColumn(n=0.5, m_y=0.1, m_z=0.1, lambda_y=1.1, lambda_z=2.0, lambda_LT=0.5,
                                         fy_MPa=235.0), 20.0)
        assert (r.k_y, r.k_z) == (3.0, 3.0)
        r = beam_column_check(BeamColumn(n=0.1, m_y=0.1, lambda_y=0.1, lambda_z=3.0, lambda_LT=0.5, fy_MPa=235.0,
                                         beta_M_y=2.5, beta_M_z=2.5, beta_M_LT=2.5), 20.0)
        assert (r.mu_y, r.mu_z, r.mu_LT) == (0.8, 0.8, 0.9)
        r = beam_column_check(BeamColumn(n=0.1, m_y=0.1, lambda_y=0.1, lambda_z=0.1, lambda_LT=0.5, fy_MPa=235.0), 20.0)
        assert r.k_LT == 1.0

    def test_beta_m(self):
        assert [beta_m_end_moments(p) for p in (1.0, 0.0, -1.0)] == pytest.approx([1.1, 1.8, 2.5])
        assert (BETA_M_UNIFORM_LOAD, BETA_M_POINT_LOAD) == (1.3, 1.4)
        with pytest.raises(ValueError):
            beta_m_end_moments(1.5)


class TestCriticalTemperature:
    def test_reaches_unity(self):
        bc = TestHandCalculation.BC
        t = critical_temperature_beam_column(bc)
        assert 500.0 < t < 520.0
        assert beam_column_check(bc, t).utilization == pytest.approx(1.0, abs=1e-6)

    def test_pure_compression_is_the_column(self):
        bc = BeamColumn(n=0.3, lambda_y=0.4, lambda_z=0.8, lambda_LT=0.0, fy_MPa=275.0)
        mu_0 = 0.3 / 0.569373   # χ(20 °C) a mano para λ = 0,8 y S275
        assert critical_temperature_beam_column(bc) == pytest.approx(
            critical_temperature_buckling(mu_0, 0.8, 275.0), abs=0.05)

    def test_pure_bending_restrained_is_table_3_1(self):
        """Solo m_y = 0,78 arriostrada: falla donde k_y = 0,78, a 500 °C (Tabla 3.1)."""
        bc = BeamColumn(n=0.0, m_y=0.78, lambda_y=0.4, lambda_z=0.8, lambda_LT=0.0, fy_MPa=275.0)
        assert critical_temperature_beam_column(bc) == pytest.approx(500.0, abs=0.01)

    def test_member_failing_at_20C_aborts(self):
        with pytest.raises(ValueError, match="20 °C"):
            critical_temperature_beam_column(
                BeamColumn(n=0.6, m_y=0.6, lambda_y=0.5, lambda_z=1.0, lambda_LT=0.5, fy_MPa=275.0))

    @pytest.mark.parametrize("change", [
        {"n": -0.1}, {"m_y": -0.1}, {"lambda_z": -1.0}, {"fy_MPa": 0.0}, {"n": float("nan")}, {"beta_M_y": 0.9}])
    def test_invalid_input_aborts(self, change):
        with pytest.raises(ValueError):
            dataclasses.replace(TestHandCalculation.BC, **change)


class TestProfileCheck:
    KW = dict(Am_V_m_inv=115.0, load_ratio_mu0=0.80, required_rating="R60", preferred_protection_type="board")

    def test_lateral_buckling_turns_a_false_pass_into_fail(self):
        restrained = check_fire_resistance_from_profile("HEB 300", **self.KW)
        free = check_fire_resistance_from_profile("HEB 300", lambda_LT=0.8, fy_MPa=275.0, **self.KW)
        assert restrained.is_safe is True
        assert free.is_safe is False
        assert "4.2.3.3" in free.notes[0]

    def test_lateral_buckling_without_fy_has_no_verdict(self):
        r = check_fire_resistance_from_profile("HEB 300", lambda_LT=0.8, **self.KW)
        assert r.is_safe is None and r.theta_crit_C is None

    def test_beam_column(self):
        bc = TestHandCalculation.BC
        r = check_fire_resistance_from_profile("HEB 300", member_type="beam_column", beam_column=bc, **self.KW)
        assert r.theta_crit_C == pytest.approx(critical_temperature_beam_column(bc))
        assert r.load_ratio_mu0 == pytest.approx(beam_column_check(bc, 20.0).utilization)
        assert "4.2.3.5" in r.notes[0]

    def test_beam_column_without_data_has_no_verdict(self):
        r = check_fire_resistance_from_profile("HEB 300", member_type="beam_column", **self.KW)
        assert r.is_safe is None and r.verification_status == "NO_VERIFICADO"

    def test_beam_column_data_with_other_type_aborts(self):
        with pytest.raises(ValueError):
            check_fire_resistance_from_profile("HEB 300", beam_column=TestHandCalculation.BC, **self.KW)

    @pytest.mark.parametrize("steel_temperature_C, safe", [(None, None), (550.0, None), (400.0, True)])
    def test_certified_coating_needs_the_test_steel_temperature(self, monkeypatch, steel_temperature_C, safe):
        """Un ensayo a 550 °C de acero no cubre un elemento que pandea antes de llegar a 550 °C."""
        row = protection_catalog.CertifiedRating(200.0, 2.0, "R60", "ensayo ficticio", steel_temperature_C)
        monkeypatch.setattr(protection_catalog, "CATALOG", [
            dataclasses.replace(p, certified_ratings=(row,)) if p.type == "intumescent" else p
            for p in protection_catalog.CATALOG])
        r = check_fire_resistance_from_profile(
            "HEB 300", 115.0, 0.80, "R60", "intumescent", lambda_LT=0.8, fy_MPa=275.0)
        assert 400.0 < r.theta_crit_C < 550.0
        assert r.is_safe is safe


class TestMemoAndApi:
    def test_memo_lateral_buckling(self):
        r = render_critical_temp_memo_full(CriticalTempMemoInput(load_ratio=39.0 / 62.6, lambda_LT=1.068, fy_MPa=235.0))
        assert r.theta_cr_C == pytest.approx(519, abs=4)   # Tabla 3.1 frente a (4.22), y χ redondeado
        assert "LT" in r.markdown

    def test_memo_beam_column(self):
        r = render_critical_temp_memo_full(
            CriticalTempMemoInput(member_type="beam_column", beam_column=TestHandCalculation.BC))
        assert 500.0 < r.theta_cr_C < 520.0
        assert "4.21" in r.markdown

    @pytest.mark.parametrize("kw", [{"member_type": "beam_column"}, {"lambda_LT": 0.8}])
    def test_memo_without_data_has_no_verdict(self, kw):
        r = render_critical_temp_memo_full(CriticalTempMemoInput(**kw), fire_resistance_min=5.0)
        assert r.pass_check is None and "NO VERIFICADO" in r.markdown

    def test_api(self):
        pytest.importorskip("httpx")
        testclient = pytest.importorskip("fastapi.testclient")
        from steelfire.api.app import create_app
        client = testclient.TestClient(create_app())
        url = "/api/fire/check-profile"
        base = {"section_name": "HEB 300", "Am_V_m_inv": 115.0, "preferred_protection_type": "board"}
        bc = {"n": 0.15, "m_y": 0.20, "m_z": 0.05, "lambda_y": 0.5, "lambda_z": 0.9, "lambda_LT": 0.7,
              "fy_MPa": 275.0, "beta_M_y": 1.3, "beta_M_z": 1.1, "beta_M_LT": 1.3}
        res = client.post(url, json={**base, "member_type": "beam_column", "beam_column": bc})
        assert res.status_code == 200
        assert 500.0 < res.json()["theta_crit_C"] < 520.0
        res = client.post(url, json={**base, "load_ratio_mu0": 0.8, "lambda_LT": 0.8, "fy_MPa": 275.0})
        assert res.json()["is_safe"] is False
        res = client.post(url, json={**base, "member_type": "beam_column", "beam_column": {**bc, "n": 0.9}})
        assert res.status_code == 400
