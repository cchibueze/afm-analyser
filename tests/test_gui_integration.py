"""Integration checks for the GUI's shared analysis and displayed result data."""

import os
import tomllib
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from matplotlib.backend_bases import MouseEvent
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from afm_analysis.analysis import AnalysisOutput, analyze_csv
from afm_analysis.gui import AFMImageViewer, default_gui_request, format_feature_details
from afm_analysis.models import SelectedCandidates

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def trench_analysis():
    return analyze_csv(PROJECT_ROOT / "data/two-trenches.csv", default_gui_request())


@pytest.fixture
def viewer(qt_app: QApplication, trench_analysis):
    window = AFMImageViewer()
    window._set_analysis(trench_analysis)
    window.show()
    qt_app.processEvents()
    yield window
    window.close()
    qt_app.processEvents()


def test_gui_command_is_registered_separately_from_cli() -> None:
    with (PROJECT_ROOT / "pyproject.toml").open("rb") as project_file:
        project = tomllib.load(project_file)

    assert project["project"]["scripts"]["afm-analysis-gui"] == "afm_analysis.gui:main"
    assert project["project"]["scripts"]["afm-analysis"] == "afm_analysis.cli:main"


def test_gui_default_request_analyzes_all_three_feature_types() -> None:
    request = default_gui_request()

    assert {feature.value for feature in request.feature_types} == {"trench", "pit", "bump"}
    assert request.trench_thresholds is not None
    assert request.trench_thresholds.depth_nm == 5.0
    assert request.bump_thresholds is not None
    assert request.bump_thresholds.height_nm == 4.0
    assert request.pit_thresholds is not None
    assert request.pit_thresholds.depth_nm == 4.0


def test_gui_analysis_uses_production_pipeline_for_reference_images() -> None:
    for filename in ("two-trenches.csv", "bump.csv", "pit.csv"):
        output = analyze_csv(PROJECT_ROOT / "data" / filename, default_gui_request())
        assert output.image.heights_nm.ndim == 2
        assert output.image.heights_nm.shape == (
            output.image.length_pixels,
            output.image.width_pixels,
        )
        assert output.selected is not None
    assert (
        len(
            analyze_csv(
                PROJECT_ROOT / "data/two-trenches.csv", default_gui_request()
            ).selected.trenches
        )
        == 2
    )
    assert (
        len(analyze_csv(PROJECT_ROOT / "data/bump.csv", default_gui_request()).selected.bumps) == 1
    )
    assert len(analyze_csv(PROJECT_ROOT / "data/pit.csv", default_gui_request()).selected.pits) == 1


def test_feature_details_show_result_measurements_and_calibrated_position() -> None:
    output = analyze_csv(PROJECT_ROOT / "data/bump.csv", default_gui_request())
    feature = output.selected.bumps[0]

    details = format_feature_details("bump", feature, output.image)

    assert "Bump result" in details
    assert "Centroid:" in details
    assert "Position:" in details
    assert f"Projected area: {feature.area_nm2:.6g} nm²" in details
    assert f"Maximum height: {feature.maximum_height_nm:.6g} nm" in details


def test_window_empty_state_resizing_dropdown_and_keyboard(viewer, qt_app) -> None:
    assert viewer.windowTitle() == "AFM Image Viewer"
    assert viewer.axis_2d.get_title() == "Measured height (nm)"
    assert viewer.axis_3d.get_title() == "Measured height surface"
    assert viewer.comboboxes["bump"].currentText() == "No features"
    assert viewer.comboboxes["pit"].count() == len(viewer.feature_lists["pit"])
    trench_combo = viewer.comboboxes["trench"]
    assert trench_combo.count() == 2
    trench_combo.showPopup()
    qt_app.processEvents()
    assert trench_combo.view().isVisible()
    trench_combo.hidePopup()

    trench_combo.setFocus()
    trench_combo.setCurrentIndex(0)
    QTest.keyClick(trench_combo, Qt.Key.Key_Down)
    assert trench_combo.currentIndex() == 1
    assert viewer.selected_key == ("trench", 1)

    original_canvas_width = viewer.canvas_2d.width()
    viewer.resize(1450, 900)
    qt_app.processEvents()
    assert viewer.canvas_2d.width() > original_canvas_width


def test_empty_state_before_loading_image(qt_app) -> None:
    window = AFMImageViewer()
    assert any("Choose a CSV file" in artist.get_text() for artist in window.axis_2d.texts)
    assert any("Choose a CSV file" in artist.get_text() for artist in window.axis_3d.texts)
    window.close()
    qt_app.processEvents()


def test_empty_feature_lists_show_no_features(qt_app, trench_analysis) -> None:
    window = AFMImageViewer()
    window._set_analysis(
        AnalysisOutput(
            image=trench_analysis.image,
            selected=SelectedCandidates(trenches=[], pits=[], bumps=[]),
        )
    )
    assert all(combo.currentText() == "No features" for combo in window.comboboxes.values())
    window.close()
    qt_app.processEvents()


def test_label_pick_synchronizes_dropdown_and_toggles_details(viewer) -> None:
    key = ("trench", 0)
    artist = viewer.label_artists[key][0]
    mouse_event = SimpleNamespace(inaxes=viewer.axis_2d, x=100, y=120)
    pick_event = SimpleNamespace(artist=artist, mouseevent=mouse_event)

    viewer._on_pick(pick_event)

    assert viewer.selected_key == key
    assert viewer.comboboxes["trench"].currentIndex() == 0
    assert viewer.details_window is not None
    assert viewer.details_window.isVisible()
    assert viewer.details_window.windowFlags() & Qt.WindowType.Tool
    details = viewer.details_window.findChild(QPlainTextEdit)
    assert details is not None
    assert "Length:" in details.toPlainText()

    viewer._on_pick(pick_event)
    assert viewer.details_window is None
    assert viewer.details_key is None

    artist_3d = viewer.label_artists[key][-1]
    viewer._on_pick(
        SimpleNamespace(
            artist=artist_3d,
            mouseevent=SimpleNamespace(inaxes=viewer.axis_3d, x=90, y=100),
        )
    )
    assert viewer.comboboxes["trench"].currentIndex() == 0
    viewer._close_details()


def test_hover_tooltip_detail_position_rotation_and_zoom(viewer, qt_app) -> None:
    artist = viewer.label_artists[("trench", 0)][0]
    viewer.canvas_2d.draw()
    bounds = artist.get_window_extent(viewer.canvas_2d.get_renderer())
    mouse = MouseEvent(
        "motion_notify_event",
        viewer.canvas_2d,
        (bounds.x0 + bounds.x1) / 2,
        (bounds.y0 + bounds.y1) / 2,
    )
    viewer._show_hover(mouse, viewer.axis_2d)
    assert viewer.tooltip_text == "Trench 1"

    detail_event = SimpleNamespace(inaxes=viewer.axis_2d, x=70, y=90)
    expected_position = viewer.canvas_2d.mapToGlobal(
        QPoint(int(detail_event.x + 15), int(viewer.canvas_2d.height() - detail_event.y))
    )
    viewer._show_details(("trench", 0), detail_event)
    assert viewer.details_window.pos() == expected_position

    artist_position = artist.get_position()
    before = artist.get_transform().transform(artist_position)
    viewer._on_2d_press(SimpleNamespace(inaxes=viewer.axis_2d, button=1, x=10, y=10))
    viewer._on_2d_motion(SimpleNamespace(inaxes=viewer.axis_2d, x=50, y=10))
    after = artist.get_transform().transform(artist_position)
    assert viewer.rotation_degrees == 20.0
    assert tuple(before) != tuple(after)

    x_limits_before = viewer.axis_2d.get_xlim()
    viewer._on_scroll_2d(SimpleNamespace(button="up"))
    assert abs(x_limits_before[1] - x_limits_before[0]) > abs(
        viewer.axis_2d.get_xlim()[1] - viewer.axis_2d.get_xlim()[0]
    )

    x_limits_3d_before = viewer.axis_3d.get_xlim3d()
    viewer._on_scroll_3d(SimpleNamespace(button="up"))
    x_limits_3d_after = viewer.axis_3d.get_xlim3d()
    assert abs(x_limits_3d_after[1] - x_limits_3d_after[0]) < abs(
        x_limits_3d_before[1] - x_limits_3d_before[0]
    )
    pinch_2d_before = viewer.axis_2d.get_xlim()
    viewer._on_pinch_2d(1.5)
    pinch_2d_after = viewer.axis_2d.get_xlim()
    assert abs(pinch_2d_after[1] - pinch_2d_after[0]) < abs(pinch_2d_before[1] - pinch_2d_before[0])
    pinch_3d_before = viewer.axis_3d.get_xlim3d()
    viewer._on_pinch_3d(1.5)
    pinch_3d_after = viewer.axis_3d.get_xlim3d()
    assert abs(pinch_3d_after[1] - pinch_3d_after[0]) < abs(pinch_3d_before[1] - pinch_3d_before[0])
    qt_app.processEvents()


def test_gui_file_selection_calls_shared_analysis(viewer, trench_analysis, monkeypatch) -> None:
    import afm_analysis.gui as gui

    called = []

    def fake_analyze(path, request):
        called.append((path, request))
        return trench_analysis

    monkeypatch.setattr(gui, "analyze_csv", fake_analyze)
    viewer.load_csv("sample.csv")

    assert called[0][0] == "sample.csv"
    assert {feature.value for feature in called[0][1].feature_types} == {
        "trench",
        "bump",
        "pit",
    }
    assert viewer.path_label.text() == "sample.csv"
    assert viewer.comboboxes["trench"].count() == 2


def test_gui_summary_uses_full_results_formatter(viewer) -> None:
    viewer._show_summary()

    assert viewer.summary_window is not None
    results = viewer.summary_window.findChild(QPlainTextEdit)
    assert results is not None
    assert "Image dimensions:" in results.toPlainText()
    assert "Feature types: trench, bump, pit" in results.toPlainText()
    assert "Trenches: 2" in results.toPlainText()
    assert "Trench 1:" in results.toPlainText()
