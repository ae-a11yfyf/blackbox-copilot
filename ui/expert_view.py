"""Expert tab: every chart with its before/after overlay and its 3-line explanation."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from pipeline import AnalysisResult
from ui import charts, pedagogy
from ui.components import chart, section


def _metric_row(result: AnalysisResult) -> None:
    s, profile, filters = result.signals, result.profile, result.prediction.filters
    cols = st.columns(4)
    lag_after = filters.lag_after_ms if filters else None
    cols[0].metric("Retard filtres (gyro)", f"{s.phase_lag.lag_ms:.1f} ms" if s.phase_lag else "n/d",
                   delta=f"{lag_after - s.phase_lag.lag_ms:+.2f} ms après" if lag_after is not None and s.phase_lag else None,
                   delta_color="inverse", help=f"Cible < {profile.latency_target_ms} ms (gyro brut vs filtré)")
    cols[1].metric("Bruit terme D (>150 Hz)", f"{s.dterm_noise.rms:.1f}" if s.dterm_noise else "n/d",
                   help=f"Bas ≤ {profile.dterm_noise_low} • élevé ≥ {profile.dterm_noise_high}")
    cols[2].metric("Résonance châssis", f"{s.resonance.freq_hz:.0f} Hz" if s.resonance else "aucune")
    sat = s.power.saturation_pct if s.power else None
    cols[3].metric("Saturation moteurs", f"{sat:.1f} %" if sat is not None else "n/d",
                   help="Part du vol (hors plein gaz) avec un moteur à 98 % ou plus")


def render(result: AnalysisResult) -> None:
    s, profile, pred = result.signals, result.profile, result.prediction
    _metric_row(result)
    if not result.log.has_raw_gyro:
        st.info("Gyro brut absent (debug_mode ≠ GYRO_SCALED) : seul le gyro filtré est tracé. "
                "Activez `set debug_mode = GYRO_SCALED` pour le prochain vol.", icon="ℹ️")

    section("01 · Filtres", "bruit, latence, propwash")
    if s.spectrum:
        chart(charts.gyro_spectrum(s.spectrum, profile, s.resonance, pred.filters), "x_gyro",
              pedagogy.gyro_spectrum(result))
        chart(charts.dterm_spectrum(s.spectrum, pred.filters), "x_dterm", pedagogy.dterm_spectrum(result))
    if s.spectrogram:
        chart(charts.throttle_spectrogram(s.spectrogram), "x_spectro", pedagogy.spectrogram(result))

    section("02 · Boucle PID & FeedForward", "réactivité, dépassement, rebond")
    if s.steps:
        chart(charts.step_response(s.steps, profile, pred.steps), "x_step", pedagogy.step_response(result))
    else:
        st.caption("Step response indisponible sur ce log (voir le diagnostic).")

    section("03 · Puissance & batterie", "tension sous charge")
    if s.battery:
        chart(charts.voltage_sag(s.battery), "x_voltage", pedagogy.voltage_sag(s.battery, result.cli))

    if s.motors:
        section("Secondaire · Mécanique moteurs", "n'influence pas les corrections")
        chart(charts.motor_noise(s.motors), "x_motors", pedagogy.motor_noise(s.motors))

    with st.expander("Configuration lue dans le log"):
        config = pd.DataFrame(sorted(result.log.config.items()), columns=["Paramètre", "Valeur"])
        st.dataframe(config, hide_index=True)
