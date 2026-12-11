"""End-to-end UI tests: every tab and every action button of the real Streamlit app,
driven with streamlit.testing.v1.AppTest (no browser needed). Each test uses its own
temporary data folder, never the user's data/batteries.json.

Uploads and the clipboard cannot be driven by AppTest: they are covered by the parser
tests (CSV, binary frames, truncated logs) and were checked in a real browser."""

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import paths

APP = str(Path(__file__).resolve().parents[1] / "app.py")
TOP_TABS = ["🛸 Analyse Blackbox — Filtres, PID & Moteurs", "⚖️ Comparer deux vols",
            "🔋 Gestionnaire Batteries & Voltage", "✅ Checklist vol"]
RESULT_TABS = ["🩺 Diagnostic & correctif", "🗺️ Phases, moteurs & oscillations", "📡 Lien radio & sécurité",
               "🔬 Analyse Approfondie (Expert)", "📤 Export"]
NEW_BATTERY = "➕ Nouvelle batterie…"


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.DATA_DIR_ENV, str(tmp_path))
    return tmp_path


def _app() -> AppTest:
    at = AppTest.from_file(APP, default_timeout=300).run()
    assert not at.exception, at.exception
    return at


def _click(at: AppTest, label: str) -> AppTest:
    matches = [b for b in at.button if b.label == label]
    assert matches, f"button {label!r} not found in {[b.label for b in at.button]}"
    matches[0].click().run()
    assert not at.exception, at.exception
    return at


def _load_demo(at: AppTest) -> AppTest:
    return _click(at, "✨ Charger un vol de démonstration (Tiny Whoop 1S)")


def _fleet(data_dir: Path) -> dict:
    return json.loads((data_dir / "batteries.json").read_text(encoding="utf-8"))


def _text(at: AppTest) -> str:
    return "\n".join(m.value for m in at.markdown)


# --------------------------------------------------------------------------- analysis tab

def test_landing_shows_every_top_level_tab(data_dir):
    at = _app()
    assert [t.label for t in at.tabs] == TOP_TABS
    assert any(b.label.startswith("✨ Charger un vol") for b in at.button)
    assert len(at.get("file_uploader")) == 3  # analysis + comparison A and B


def test_demo_button_renders_every_result_tab(data_dir):
    at = _load_demo(_app())
    labels = [t.label for t in at.tabs]
    assert all(tab in labels for tab in TOP_TABS + RESULT_TABS)
    assert "Tiny Whoop / Micro 1S détecté" in _text(at)
    assert len(at.get("plotly_chart")) >= 16
    cli = [c.value for c in at.code if c.value.startswith("# Blackbox Co-Pilot")][0]
    assert cli.strip().endswith("save")
    assert [d.proto.label for d in at.get("download_button")] == [
        "⬇️ Télécharger (.txt)", "⬇️ Rapport Markdown (.md)", "⬇️ Données JSON (.json)"]
    copy = at.get("iframe")[0].proto.srcdoc
    assert "Copier le bloc CLI" in copy and "navigator.clipboard" in copy
    report = [c.value for c in at.code if c.language == "markdown"][0]
    assert report.startswith("# Blackbox Co-Pilot — rapport de vol")


def test_new_log_button_returns_to_the_landing_page(data_dir):
    at = _click(_load_demo(_app()), "↩ Nouveau log")
    assert any(b.label.startswith("✨ Charger un vol") for b in at.button)
    assert "Diagnostic Tuning" not in _text(at)


def test_battery_chosen_before_import_records_the_flight(data_dir):
    at = _app()
    at.selectbox(key="pre_choice").set_value(NEW_BATTERY).run()
    at.text_input(key="pre_new").set_value("LiPo #1").run()
    at = _load_demo(at)
    assert any("LiPo #1" in s.value for s in at.success)
    fleet = _fleet(data_dir)
    assert [b["name"] for b in fleet["batteries"]] == ["LiPo #1"] and len(fleet["flights"]) == 1


def test_flight_assignment_after_import_and_reassignment(data_dir):
    at = _load_demo(_app())
    _click(at, "Enregistrer pour cette batterie")
    assert any("Choisissez" in w.value for w in at.warning)  # nothing selected yet: guided, no crash
    at.selectbox(key="post_choice").set_value(NEW_BATTERY).run()
    at.text_input(key="post_new").set_value("LiPo #2").run()
    _click(at, "Enregistrer pour cette batterie")
    assert _fleet(data_dir)["flights"][0]["battery"] == "LiPo #2"
    assert any(e.label == "🔋 Batterie de ce vol : LiPo #2" for e in at.expander)


def test_wrong_cell_count_is_refused(data_dir):
    from core.battery_store import Fleet, add_battery, save_fleet
    save_fleet(add_battery(Fleet(), "Pack 6S", cells=6), data_dir / "batteries.json")
    at = _load_demo(_app())
    at.selectbox(key="post_choice").set_value("Pack 6S").run()
    _click(at, "Enregistrer pour cette batterie")
    assert any("6S" in e.value and "1S" in e.value for e in at.error)
    assert not _fleet(data_dir)["flights"]


# --------------------------------------------------------------------------- comparison tab

def test_comparison_buttons(data_dir):
    at = _app()
    use_current = [b for b in at.button if b.label == "Utiliser le vol analysé comme A"][0]
    assert use_current.disabled  # no analysis yet
    _click(at, "✨ Charger la démo avant / après")
    assert "Résultat de la comparaison" in _text(at)
    assert len(at.get("plotly_chart")) == 4
    _click(at, "↩ Réinitialiser")
    assert "Résultat de la comparaison" not in _text(at)
    assert any("Chargez deux logs" in i.value for i in at.info)


def test_use_analysed_flight_as_a(data_dir):
    at = _load_demo(_app())
    _click(at, "Utiliser le vol analysé comme A")
    assert any("vol_demo_tiny_whoop_1S.bbl" in s.value for s in at.success)


# --------------------------------------------------------------------------- batteries tab

def test_battery_forms(data_dir):
    at = _app()
    name_input = [t for t in at.text_input if t.label == "Nom"][0]
    name_input.set_value("<script>")
    _click(at, "Ajouter")
    assert any("Nom invalide" in e.value for e in at.error)
    [t for t in at.text_input if t.label == "Nom"][0].set_value("LiPo #3")
    [n for n in at.number_input if n.label == "Cellules (S)"][0].set_value(1)
    _click(at, "Ajouter")
    assert [b["name"] for b in _fleet(data_dir)["batteries"]] == ["LiPo #3"]
    volts = [n for n in at.number_input if n.label.startswith("Tension totale")][0]
    volts.set_value(9.0)  # impossible for a 1S
    _click(at, "Enregistrer")
    assert any("improbable" in e.value for e in at.error)
    [n for n in at.number_input if n.label.startswith("Tension totale")][0].set_value(3.81)
    _click(at, "Enregistrer")
    assert _fleet(data_dir)["rest_readings"][0]["voltage_v"] == 3.81


def test_battery_tab_shows_the_analysed_flight_voltage(data_dir):
    at = _load_demo(_app())
    labels = [m.label for m in at.metric]
    assert {"Tension de départ", "Min. sous charge", "Repos fin de vol"} <= set(labels)


# --------------------------------------------------------------------------- checklist tab

def test_checklist_checkboxes_and_coverage(data_dir):
    at = _app()
    for box in at.checkbox[:2]:
        box.check()
    at.run()
    assert not at.exception
    assert any(p.proto.text == "2/5" for p in at.get("progress"))
    at = _load_demo(at)
    assert "Couverture du protocole" in _text(at) and "100<small> %" in _text(at)
