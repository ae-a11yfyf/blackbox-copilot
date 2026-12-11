"""Battery selection widget and flight -> battery assignment, shared by both tabs."""

from __future__ import annotations

from typing import Optional

import streamlit as st

from core.battery_store import Fleet, FleetError, ensure_battery, load_fleet, record_flight, save_fleet
from core.fleet import flight_record
from pipeline import AnalysisResult

NONE_LABEL = "— Non renseignée —"
NEW_LABEL = "➕ Nouvelle batterie…"
MESSAGE_KEY = "battery_message"


def current_fleet() -> Fleet:
    fleet, warning = load_fleet()
    if warning:
        st.warning(warning, icon="⚠️")
    return fleet


def battery_picker(fleet: Fleet, prefix: str, label: str = "🔋 Batterie utilisée pour ce vol (optionnel)") -> None:
    """Render the picker; read the choice later with `picked_battery(prefix)`."""
    options = [NONE_LABEL, *fleet.names, NEW_LABEL]
    choice = st.selectbox(label, options, key=f"{prefix}_choice",
                          help="Associez le vol à une batterie pour suivre son vieillissement dans l'onglet Batteries.")
    if choice == NEW_LABEL:
        st.text_input("Nom de la nouvelle batterie", key=f"{prefix}_new", placeholder="ex : LiPo #3", max_chars=40)


def picked_battery(prefix: str) -> Optional[str]:
    choice = st.session_state.get(f"{prefix}_choice")
    if choice in (None, NONE_LABEL):
        return None
    if choice == NEW_LABEL:
        name = (st.session_state.get(f"{prefix}_new") or "").strip()
        return name or None
    return choice


def assign_flight(result: AnalysisResult, digest: str, battery_name: str) -> str:
    """Record the analysed flight for `battery_name` (creating it if new). Returns a
    user message; raises FleetError on invalid input."""
    fleet, _ = load_fleet()
    detected_cells = result.profile.cells or None
    fleet = ensure_battery(fleet, battery_name, cells=detected_cells)
    battery = next(b for b in fleet.batteries if b.name.lower() == battery_name.strip().lower())
    if battery.cells and detected_cells and battery.cells != detected_cells:
        raise FleetError(f"« {battery.name} » est enregistrée en {battery.cells}S, mais ce vol a été fait "
                         f"avec une {detected_cells}S : vérifiez la batterie choisie.")
    record = flight_record(result.log, result.profile, result.signals.battery, battery.name, digest)
    if record is None:
        raise FleetError("Ce log ne contient pas de mesure de tension exploitable : vol non enregistré.")
    save_fleet(record_flight(fleet, record))
    return f"Vol enregistré pour la batterie « {battery.name} »."


def try_assign(result: AnalysisResult, digest: str, battery_name: Optional[str]) -> None:
    """Assign if a battery was chosen and store the outcome message for display."""
    if not battery_name:
        return
    try:
        st.session_state[MESSAGE_KEY] = ("success", assign_flight(result, digest, battery_name))
    except FleetError as exc:
        st.session_state[MESSAGE_KEY] = ("error", str(exc))
    except OSError as exc:
        st.session_state[MESSAGE_KEY] = ("error", f"Impossible d'écrire data/batteries.json ({exc.strerror}).")


def show_message() -> None:
    message = st.session_state.pop(MESSAGE_KEY, None)
    if message:
        kind, text = message
        (st.success if kind == "success" else st.error)(text, icon="🔋" if kind == "success" else "🚫")


def assignment_block(result: AnalysisResult, digest: str) -> None:
    """On the results screen: show which battery the flight belongs to, or let the pilot pick one."""
    show_message()
    fleet = current_fleet()
    owner = fleet.battery_for_log(digest)
    title = f"🔋 Batterie de ce vol : {owner}" if owner else "🔋 Associer ce vol à une batterie (optionnel)"
    with st.expander(title, expanded=False):
        battery_picker(fleet, "post", label="Batterie" if not owner else "Changer de batterie")
        if st.button("Enregistrer pour cette batterie", key="post_assign"):
            name = picked_battery("post")
            if name is None:
                st.warning("Choisissez ou nommez une batterie.", icon="⚠️")
            else:
                try_assign(result, digest, name)
                st.rerun()
