"""
iso834.py - Fire modelling and temperature calculations for steel.
"""
import math

class FireEvaluator:
    def __init__(
        self,
        time_minutes: float,
        section_factor_amv: float,
        is_protected: bool = False,
        use_en1993_exact_c_a: bool = True,
        protection_thickness_m: float | None = None,
        protection_lambda_W_mK: float | None = None,
        protection_c_J_kgK: float | None = None,
        protection_rho_kg_m3: float | None = None,
    ):
        """
        :param time_minutes: Time of fire exposure in minutes.
        :param section_factor_amv: Massivity factor Am/V in m^-1 (e.g. 150).
        :param is_protected: True if section is protected with fire-resistant materials.
        :param use_en1993_exact_c_a: If True (default), integrates EN 1993-1-2 §4.2.5. False keeps
            the old rough estimator, which has no normative basis and never gives a verdict.
        :param protection_*: insulation properties, all four or none. Without them a protected
            section is computed with an assumed 15 mm board and gets no verdict.
        """
        self.time_minutes = time_minutes
        self.section_factor = section_factor_amv
        self.is_protected = is_protected
        self.use_en1993_exact_c_a = use_en1993_exact_c_a
        props = (protection_thickness_m, protection_lambda_W_mK, protection_c_J_kgK, protection_rho_kg_m3)
        given = [p for p in props if p is not None]
        if given and (len(given) != 4 or not is_protected or min(given) <= 0.0):
            raise ValueError("protection properties: give all four, positive, with is_protected=True")
        self.protection_declared = len(given) == 4
        self._protection = props if self.protection_declared else (0.015, 0.12, 1100.0, 400.0)
        
    def gas_temperature(self) -> float:
        """
        Calculates the gas temperature (Theta_g) using standard ISO 834 curve.
        Theta_g = 20 + 345 * log10(8 * t_minutes + 1)
        """
        return 20.0 + 345.0 * math.log10(8.0 * self.time_minutes + 1.0)
        
    def steel_temperature(self) -> float:
        """
        Steel temperature (Theta_a) calculation.
        By default delegates to EN 1993-1-2 §4.2.5 incremental solver.
        """
        if self.use_en1993_exact_c_a:
            from .en_steel_temperature import ProtectedSteel, UnprotectedSteel, steel_temperature_at
            if self.is_protected:
                sec = ProtectedSteel(
                    Am_V_1_m=self.section_factor,
                    dp_m=self._protection[0],
                    lambda_p=self._protection[1],
                    cp=self._protection[2],
                    rho_p=self._protection[3],
                )
            else:
                sec = UnprotectedSteel(Am_V_1_m=self.section_factor, ksh=1.0)
            return float(steel_temperature_at(sec, duration_min=self.time_minutes))

        t_g = self.gas_temperature()
        if self.is_protected:
            # Protected steel heats up much slower
            reduction = 0.2
            return 20.0 + (t_g - 20.0) * reduction * (self.section_factor / 200.0)
        else:
            # Unprotected steel closely follows gas temp after a while for high Am/V
            efficiency = min(1.0, self.section_factor / 100.0)
            return 20.0 + (t_g - 20.0) * efficiency * 0.9

    def yield_reduction_factor(self) -> float:
        """
        Reduction factor for effective yield strength k_{y,theta} based on EN 1993-1-2.
        Delegates to :func:`ky_from_temperature` (full Table 3.1, 20-1200 C).
        """
        return ky_from_temperature(self.steel_temperature())

    def evaluation_report(self) -> dict:
        t_g = self.gas_temperature()
        t_s = self.steel_temperature()
        ky = self.yield_reduction_factor()
        
        # "OK"/"DANGER" es solo el umbral k_y = 0,5, no una comprobacion del elemento.
        if not self.use_en1993_exact_c_a or (self.is_protected and not self.protection_declared):
            status = "NO_VERIFICADO"
        else:
            status = "DANGER" if ky < 0.5 else "OK"

        return {
            "time_minutes": self.time_minutes,
            "gas_temperature_C": round(t_g, 1),
            "steel_temperature_C": round(t_s, 1),
            "yield_reduction_factor_ky": round(ky, 3),
            "status": status
        }


# EN 1993-1-2 Tabla 3.1 — k_y,theta (nodos oficiales, interpolacion lineal).
# La version anterior de este mapeo devolvia una CONSTANTE 0.05 por encima de
# 800 C: discontinua en 800 C (0.11 -> 0.05 por un epsilon) y del lado INSEGURO
# en 1100-1200 C, donde la tabla real da 0.02 y 0.00. Cazado por la campana de
# goldens (que ya habia vendorizado la tabla completa en test_thermal_iter.py)
# y corregido con test dedicado (tests/test_iso834_ky_table.py).
_KY_TABLE_31 = (
    (20.0, 1.00), (400.0, 1.00), (500.0, 0.78), (600.0, 0.47), (700.0, 0.23),
    (800.0, 0.11), (900.0, 0.06), (1000.0, 0.04), (1100.0, 0.02), (1200.0, 0.00),
)


def ky_from_temperature(t_C: float) -> float:
    """k_y,theta de EN 1993-1-2 Tabla 3.1 por interpolacion lineal (20-1200 C).

    Por debajo de 20 C devuelve 1.0; a partir de 1200 C devuelve 0.0.
    """
    t = float(t_C)
    if t <= _KY_TABLE_31[0][0]:
        return _KY_TABLE_31[0][1]
    for (t0, k0), (t1, k1) in zip(_KY_TABLE_31, _KY_TABLE_31[1:]):
        if t <= t1:
            return k0 + (k1 - k0) * (t - t0) / (t1 - t0)
    return 0.0
