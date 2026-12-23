"""Pandeo lateral y flexocompresión en incendio (EN 1993-1-2 §4.2.3.3 y §4.2.3.5).

La viga es el ejemplo 5 de P. Vila Real (taller del JRC, 2014): IPE 300, S235, L = 5 m sin
arriostrar, θ_cr publicada 519 °C. La flexocompresión usa los datos del HE 200 B de DIFISEK
WP5A a 540 °C.

Ejecutar:  python examples/beam_column_and_lateral_buckling_en1993_1_2.py
"""
from steelfire.en_steel_temperature import (
    buckling_reduction_fire,
    critical_temperature,
    critical_temperature_buckling,
)
from steelfire.member_stability import (
    BETA_M_UNIFORM_LOAD,
    BeamColumn,
    beam_column_check,
    critical_temperature_beam_column,
)


def main() -> None:
    m_pl = 628400 * 235e-6                                    # kNm
    m_b = buckling_reduction_fire(1.068, 20.0, 235.0) * m_pl
    print("IPE 300 con M_fi = 39,0 kNm")
    print(f"  arriostrada:     θ_cr = {critical_temperature(39.0 / m_pl):.0f} °C")
    print(f"  sin arriostrar:  θ_cr = {critical_temperature_buckling(39.0 / m_b, 1.068, 235.0):.0f} °C")

    member = BeamColumn(
        n=96.3 / (78.1 * 23.5), m_y=2438 / (642.5 * 23.5), lambda_y=1.25, lambda_z=2.10, lambda_LT=1.05,
        fy_MPa=235.0, beta_M_y=BETA_M_UNIFORM_LOAD, beta_M_LT=BETA_M_UNIFORM_LOAD)
    r = beam_column_check(member, 540.0)
    print("\nHE 200 B con N = 96,3 kN y M_y = 24,4 kNm a 540 °C")
    print(f"  χ_y = {r.chi_y:.2f}  χ_z = {r.chi_z:.2f}  χ_LT = {r.chi_LT:.2f}  k_y = {r.k_y:.2f}  k_LT = {r.k_LT:.2f}")
    print(f"  (4.21a) = {r.eq_421a:.2f}   (4.21b) = {r.eq_421b:.2f}   (límite 1)")
    print(f"  θ_cr = {critical_temperature_beam_column(member):.0f} °C")


if __name__ == "__main__":
    main()
