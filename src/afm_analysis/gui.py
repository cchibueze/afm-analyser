"""Qt desktop viewer for AFM height images and measured features."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Any

os.environ.setdefault("MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "afm-analysis-matplotlib"))

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.transforms import Affine2D
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTabWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from afm_analysis.analysis import AnalysisOutput, analyze_csv
from afm_analysis.models import (
    BumpResult,
    EffectiveRequest,
    FeatureType,
    ImageData,
    PitResult,
    TrenchResult,
)
from afm_analysis.requests import Request, validate_request
from afm_analysis.results_writer import format_results

FeatureResult = TrenchResult | PitResult | BumpResult
_COLORS = {"trench": "#e34a4a", "pit": "#11a8a0", "bump": "#e28a25"}


class InteractiveCanvas(FigureCanvasQTAgg):
    """Matplotlib canvas that forwards native touchpad pinch gestures."""

    pinch_callback: Any = None

    def __init__(self, figure: Figure) -> None:
        super().__init__(figure)
        self.grabGesture(Qt.GestureType.PinchGesture)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Gesture:
            gesture_event = event  # Qt's gesture event is exposed dynamically by PySide.
            pinch = gesture_event.gesture(Qt.GestureType.PinchGesture)
            if pinch is not None and self.pinch_callback is not None:
                self.pinch_callback(float(pinch.scaleFactor()))
                event.accept()
                return True
        return super().event(event)


def default_gui_request() -> EffectiveRequest:
    """Return the GUI's all-feature request with documented thresholds."""
    return validate_request(
        Request(feature_types=(FeatureType.TRENCH, FeatureType.PIT, FeatureType.BUMP))
    )


def format_feature_details(feature_type: str, feature: FeatureResult, image: ImageData) -> str:
    """Format the existing result model for a small on-screen details window."""
    x_nm = feature.centroid_x_pixel * image.pixel_pitch_x_nm
    y_nm = feature.centroid_y_pixel * image.pixel_pitch_y_nm
    lines = [
        f"{feature_type.title()} result",
        (
            f"Centroid: x={feature.centroid_x_pixel:.6g}, "
            f"y={feature.centroid_y_pixel:.6g} pixels (0-based)"
        ),
        f"Position: x={x_nm:.6g} nm, y={y_nm:.6g} nm",
    ]
    if isinstance(feature, TrenchResult):
        lines.extend(
            [
                f"Length: {feature.length_nm:.6g} nm",
                f"Width: {feature.width_nm:.6g} nm",
                f"Depth: {feature.depth_nm:.6g} nm",
            ]
        )
        for name, value in (
            ("LER side 1", feature.ler_side_1_nm),
            ("LER side 2", feature.ler_side_2_nm),
            ("LWR", feature.lwr_nm),
            ("CD", feature.cd_nm),
        ):
            if value is not None:
                lines.append(f"{name}: {value:.6g} nm")
    elif isinstance(feature, PitResult):
        lines.extend(
            [
                f"Projected area: {feature.area_nm2:.6g} nm²",
                f"Equivalent diameter: {feature.diameter_nm:.6g} nm",
                f"Maximum depth: {feature.maximum_depth_nm:.6g} nm",
                f"Centered height: {feature.centered_height_nm:.6g} nm",
                f"Aspect ratio: {feature.aspect_ratio:.6g}",
            ]
        )
    else:
        lines.extend(
            [
                f"Projected area: {feature.area_nm2:.6g} nm²",
                f"Equivalent diameter: {feature.diameter_nm:.6g} nm",
                f"Maximum height: {feature.maximum_height_nm:.6g} nm",
                f"Centered height: {feature.centered_height_nm:.6g} nm",
                f"Aspect ratio: {feature.aspect_ratio:.6g}",
            ]
        )
    return "\n".join(lines)


class AFMImageViewer(QMainWindow):
    """Interactive desktop window backed by the production analysis results."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("AFM Image Viewer")
        self.setMinimumSize(850, 520)
        self.resize(1180, 760)

        self.image: ImageData | None = None
        self.selected: Any = None
        self.request = default_gui_request()
        self.feature_lists: dict[str, list[FeatureResult]] = {
            "trench": [],
            "pit": [],
            "bump": [],
        }
        self.label_artists: dict[tuple[str, int], list[Any]] = {}
        self.selected_key: tuple[str, int] | None = None
        self.details_window: QDialog | None = None
        self.details_key: tuple[str, int] | None = None
        self.summary_window: QDialog | None = None
        self.tooltip_text = ""
        self.rotation_degrees = 0.0
        self.zoom = 1.0
        self.drag_origin: tuple[float, float] | None = None
        self.rotation_transform: Affine2D | None = None

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        header = QLabel("AFM Image Viewer")
        header.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.setStyleSheet("font-size: 18px; font-weight: bold; padding: 6px;")
        layout.addWidget(header)

        controls = QHBoxLayout()
        open_button = QPushButton("Open CSV…")
        open_button.clicked.connect(self.open_csv)
        controls.addWidget(open_button)
        self.path_label = QLabel("No image loaded")
        controls.addWidget(self.path_label, 1)
        layout.addLayout(controls)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter, 1)
        viewer_panel = QWidget()
        viewer_layout = QVBoxLayout(viewer_panel)
        self.tabs = QTabWidget()
        viewer_layout.addWidget(self.tabs)
        splitter.addWidget(viewer_panel)

        self.figure_2d = Figure(figsize=(6, 5), dpi=100)
        self.axis_2d = self.figure_2d.add_subplot(111)
        self.canvas_2d = InteractiveCanvas(self.figure_2d)
        self.canvas_2d.pinch_callback = self._on_pinch_2d
        self.tabs.addTab(self.canvas_2d, "2D Display")
        self.figure_3d = Figure(figsize=(6, 5), dpi=100)
        self.axis_3d = self.figure_3d.add_subplot(111, projection="3d")
        self.canvas_3d = InteractiveCanvas(self.figure_3d)
        self.canvas_3d.pinch_callback = self._on_pinch_3d
        self.tabs.addTab(self.canvas_3d, "3D Display")

        menu_panel = QWidget()
        menu_layout = QVBoxLayout(menu_panel)
        menu_title = QLabel("Menu")
        menu_title.setStyleSheet("font-size: 15px; font-weight: bold;")
        menu_layout.addWidget(menu_title)
        self.comboboxes: dict[str, QComboBox] = {}
        self.combo_values: dict[str, list[str]] = {}
        self._selection_guard = False
        for feature_type, plural in (("bump", "Bumps"), ("pit", "Pits"), ("trench", "Trenches")):
            menu_layout.addWidget(QLabel(f"{plural}:"))
            combo = QComboBox()
            combo.setObjectName(f"{feature_type}Selector")
            combo.setAccessibleName(f"{plural} feature")
            combo.addItem("No features")
            combo.currentIndexChanged.connect(
                lambda index, kind=feature_type: self._combo_selected(kind, index)
            )
            self.comboboxes[feature_type] = combo
            self.combo_values[feature_type] = []
            menu_layout.addWidget(combo)
        menu_layout.addStretch(1)
        self.summary_button = QPushButton("Analysis results…")
        self.summary_button.setEnabled(False)
        self.summary_button.clicked.connect(self._show_summary)
        menu_layout.addWidget(self.summary_button)
        splitter.addWidget(menu_panel)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)

        self.statusBar().showMessage("Choose a CSV file to begin.")
        self.canvas_2d.mpl_connect("pick_event", self._on_pick)
        self.canvas_2d.mpl_connect("motion_notify_event", self._on_2d_motion)
        self.canvas_2d.mpl_connect("button_press_event", self._on_2d_press)
        self.canvas_2d.mpl_connect("button_release_event", self._on_2d_release)
        self.canvas_2d.mpl_connect("scroll_event", self._on_scroll_2d)
        self.canvas_3d.mpl_connect("pick_event", self._on_pick)
        self.canvas_3d.mpl_connect("motion_notify_event", self._on_3d_motion)
        self.canvas_3d.mpl_connect("scroll_event", self._on_scroll_3d)
        self._show_empty_views()

    def open_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open AFM height CSV",
            "",
            "CSV files (*.csv);;All files (*)",
        )
        if path:
            self.load_csv(path)

    def load_csv(self, path: str | Path) -> None:
        """Run the shared pipeline and refresh the view from its result models."""
        try:
            self.request = default_gui_request()
            output = analyze_csv(path, self.request)
        except (ImportError, OSError, ValueError, RuntimeError) as error:
            self.statusBar().showMessage(f"Unable to analyze image: {error}")
            QMessageBox.critical(self, "AFM analysis failed", str(error))
            return
        self._set_analysis(output)
        self.path_label.setText(str(path))
        self.statusBar().showMessage("Analysis complete. Hover over a label; click for results.")

    def _set_analysis(self, output: AnalysisOutput) -> None:
        self.image = output.image
        self.selected = output.selected
        self.feature_lists = {
            "trench": list(output.selected.trenches),
            "pit": list(output.selected.pits),
            "bump": list(output.selected.bumps),
        }
        self.selected_key = None
        self.rotation_degrees = 0.0
        self.zoom = 1.0
        for feature_type, features in self.feature_lists.items():
            values = [f"No. {index}" for index in range(1, len(features) + 1)]
            self.combo_values[feature_type] = values
            combo = self.comboboxes[feature_type]
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(values or ["No features"])
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self._close_details()
        if self.summary_window is not None:
            self.summary_window.close()
        self.summary_window = None
        self.summary_button.setEnabled(True)
        self._render_views()

    def _show_empty_views(self) -> None:
        for axis, canvas in ((self.axis_2d, self.canvas_2d), (self.axis_3d, self.canvas_3d)):
            axis.clear()
            if axis is self.axis_3d:
                axis.text2D(
                    0.5,
                    0.5,
                    "Choose a CSV file to inspect an AFM image",
                    transform=axis.transAxes,
                    ha="center",
                    va="center",
                )
            else:
                axis.text(
                    0.5,
                    0.5,
                    "Choose a CSV file to inspect an AFM image",
                    transform=axis.transAxes,
                    ha="center",
                    va="center",
                )
            canvas.draw_idle()

    def _render_views(self) -> None:
        if self.image is None or self.selected is None:
            self._show_empty_views()
            return
        self.label_artists.clear()
        image = self.image
        heights = image.heights_nm
        rows, columns = heights.shape
        center_x, center_y = (columns - 1) / 2.0, (rows - 1) / 2.0

        self.axis_2d.clear()
        self.rotation_transform = Affine2D().rotate_deg_around(
            center_x, center_y, self.rotation_degrees
        )
        transform = self.rotation_transform + self.axis_2d.transData
        self.axis_2d.imshow(
            heights,
            cmap="viridis",
            origin="upper",
            extent=(-0.5, columns - 0.5, rows - 0.5, -0.5),
            transform=transform,
        )
        self.axis_2d.set_title("Measured height (nm)")
        self.axis_2d.set_xlabel("X pixel")
        self.axis_2d.set_ylabel("Y pixel")
        for feature_type, features in self.feature_lists.items():
            color = _COLORS[feature_type]
            for index, feature in enumerate(features, start=1):
                contours = self.axis_2d.contour(
                    feature.footprint.astype(float),
                    levels=[0.5],
                    colors=[color],
                    linewidths=1.0,
                    origin="upper",
                    extent=(-0.5, columns - 0.5, rows - 0.5, -0.5),
                    transform=transform,
                )
                contours.set_transform(transform)
                label_artist = self.axis_2d.text(
                    feature.centroid_x_pixel,
                    feature.centroid_y_pixel,
                    f"{feature_type.title()} {index}",
                    color="white",
                    ha="center",
                    va="center",
                    fontsize=8,
                    picker=True,
                    transform=transform,
                    bbox={"facecolor": color, "alpha": 0.75, "edgecolor": "none", "pad": 2},
                )
                label_artist._feature_key = (feature_type, index - 1)
                self.label_artists.setdefault((feature_type, index - 1), []).append(label_artist)
        self._set_2d_limits()
        self.axis_2d.set_aspect("auto")

        self.axis_3d.clear()
        x_values = np.arange(columns) * image.pixel_pitch_x_nm
        y_values = np.arange(rows) * image.pixel_pitch_y_nm
        x_grid, y_grid = np.meshgrid(x_values, y_values)
        self.axis_3d.plot_surface(
            x_grid, y_grid, heights, cmap="viridis", linewidth=0, antialiased=True
        )
        self.axis_3d.set_title("Measured height surface")
        self.axis_3d.set_xlabel("X (nm)")
        self.axis_3d.set_ylabel("Y (nm)")
        self.axis_3d.set_zlabel("Height (nm)")
        base_height = float(heights.min())
        for feature_type, features in self.feature_lists.items():
            for index, feature in enumerate(features, start=1):
                x_nm = feature.centroid_x_pixel * image.pixel_pitch_x_nm
                y_nm = feature.centroid_y_pixel * image.pixel_pitch_y_nm
                row = min(max(int(round(feature.centroid_y_pixel)), 0), rows - 1)
                column = min(max(int(round(feature.centroid_x_pixel)), 0), columns - 1)
                label_artist = self.axis_3d.text(
                    x_nm,
                    y_nm,
                    float(heights[row, column]),
                    f"{feature_type.title()} {index}",
                    color=_COLORS[feature_type],
                    fontsize=8,
                    picker=True,
                )
                label_artist._feature_key = (feature_type, index - 1)
                self.label_artists.setdefault((feature_type, index - 1), []).append(label_artist)
                self.axis_3d.contour(
                    x_grid,
                    y_grid,
                    feature.footprint.astype(float),
                    levels=[0.5],
                    zdir="z",
                    offset=base_height,
                    colors=[_COLORS[feature_type]],
                    linewidths=0.8,
                )
        self.canvas_2d.draw_idle()
        self.canvas_3d.draw_idle()
        self._update_highlight()

    def _set_2d_limits(self) -> None:
        if self.image is None:
            return
        rows, columns = self.image.heights_nm.shape
        center_x, center_y = (columns - 1) / 2.0, (rows - 1) / 2.0
        import math

        angle = math.radians(self.rotation_degrees)
        half_width = (abs(math.cos(angle)) * columns + abs(math.sin(angle)) * rows) / (
            2 * self.zoom
        )
        half_height = (abs(math.sin(angle)) * columns + abs(math.cos(angle)) * rows) / (
            2 * self.zoom
        )
        self.axis_2d.set_xlim(center_x - half_width, center_x + half_width)
        self.axis_2d.set_ylim(center_y + half_height, center_y - half_height)

    def _on_2d_press(self, event: Any) -> None:
        if event.inaxes is self.axis_2d and event.button == 1:
            self.drag_origin = (event.x, event.y)

    def _on_2d_motion(self, event: Any) -> None:
        self._show_hover(event, self.axis_2d)
        if self.drag_origin is None or event.inaxes is not self.axis_2d:
            return
        delta = event.x - self.drag_origin[0]
        self.drag_origin = (event.x, event.y)
        self.rotation_degrees = (self.rotation_degrees + delta * 0.5) % 360.0
        center_x = (self.image.width_pixels - 1) / 2.0
        center_y = (self.image.length_pixels - 1) / 2.0
        self.rotation_transform.clear().rotate_deg_around(center_x, center_y, self.rotation_degrees)
        self._set_2d_limits()
        self.canvas_2d.draw_idle()

    def _on_2d_release(self, _event: Any) -> None:
        self.drag_origin = None

    def _on_3d_motion(self, event: Any) -> None:
        self._show_hover(event, self.axis_3d)

    def _show_hover(self, event: Any, axis: Any) -> None:
        hovered = None
        if event.inaxes is axis:
            artists = [
                artist
                for values in self.label_artists.values()
                for artist in values
                if artist.axes is axis
            ]
            for artist in artists:
                contains, _ = artist.contains(event)
                if contains:
                    hovered = artist
                    break
        if hovered is None:
            self.tooltip_text = ""
            QToolTip.hideText()
            return
        self.tooltip_text = hovered.get_text()
        QToolTip.showText(QCursor.pos(), self.tooltip_text, self)

    def _on_pick(self, event: Any) -> None:
        key = getattr(event.artist, "_feature_key", None)
        if key is not None:
            self._select_feature(key, open_details=True, mouse_event=event.mouseevent)

    def _combo_selected(self, feature_type: str, index: int) -> None:
        if self._selection_guard or index < 0 or not self.combo_values[feature_type]:
            return
        self._select_feature((feature_type, index), open_details=False)

    def _select_feature(
        self,
        key: tuple[str, int],
        *,
        open_details: bool,
        mouse_event: Any = None,
    ) -> None:
        if key[1] < 0 or key[1] >= len(self.feature_lists[key[0]]):
            return
        self.selected_key = key
        self._selection_guard = True
        self.comboboxes[key[0]].setCurrentIndex(key[1])
        self._selection_guard = False
        self._update_highlight()
        if open_details:
            if self.details_key == key and self.details_window is not None:
                self._close_details()
            else:
                self._show_details(key, mouse_event)

    def _update_highlight(self) -> None:
        for key, artists in self.label_artists.items():
            for artist in artists:
                artist.set_fontweight("bold" if key == self.selected_key else "normal")
                artist.set_alpha(1.0 if key == self.selected_key else 0.8)
        self.canvas_2d.draw_idle()
        self.canvas_3d.draw_idle()

    def _show_details(self, key: tuple[str, int], mouse_event: Any = None) -> None:
        self._close_details()
        feature_type, index = key
        feature = self.feature_lists[feature_type][index]
        dialog = QDialog(self, Qt.WindowType.Tool)
        dialog.setWindowTitle(f"{feature_type.title()} {index + 1} Results")
        dialog.setMinimumSize(360, 220)
        layout = QVBoxLayout(dialog)
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText(format_feature_details(feature_type, feature, self.image))
        layout.addWidget(details)
        self.details_window = dialog
        self.details_key = key
        dialog.finished.connect(lambda _result, closed=dialog: self._clear_details(closed))
        if mouse_event is not None:
            canvas = self.canvas_2d if mouse_event.inaxes is self.axis_2d else self.canvas_3d
            position = canvas.mapToGlobal(
                QPoint(int(mouse_event.x + 15), int(canvas.height() - mouse_event.y))
            )
            dialog.move(position)
        dialog.show()

    def _show_summary(self) -> None:
        if self.image is None or self.selected is None:
            return
        if self.summary_window is not None:
            self.summary_window.close()
        dialog = QDialog(self, Qt.WindowType.Tool)
        dialog.setWindowTitle("AFM Analysis Results")
        dialog.resize(620, 560)
        layout = QVBoxLayout(dialog)
        results = QPlainTextEdit()
        results.setReadOnly(True)
        results.setPlainText(
            format_results(
                self.image,
                self.request,
                self.selected,
                "Not written by the GUI",
            )
        )
        layout.addWidget(results)
        self.summary_window = dialog
        dialog.show()

    def _close_details(self) -> None:
        dialog = self.details_window
        self.details_window = None
        self.details_key = None
        if dialog is not None:
            dialog.close()

    def _clear_details(self, dialog: QDialog) -> None:
        if self.details_window is dialog:
            self.details_window = None
            self.details_key = None

    def _on_scroll_2d(self, event: Any) -> None:
        if event.button == "up":
            self.zoom = min(self.zoom * 1.2, 20.0)
        elif event.button == "down":
            self.zoom = max(self.zoom / 1.2, 0.2)
        self._set_2d_limits()
        self.canvas_2d.draw_idle()

    def _on_scroll_3d(self, event: Any) -> None:
        factor = 0.85 if event.button == "up" else 1.18
        self._zoom_3d(factor)

    def _on_pinch_2d(self, scale_factor: float) -> None:
        if scale_factor <= 0:
            return
        self.zoom = min(max(self.zoom * scale_factor, 0.2), 20.0)
        self._set_2d_limits()
        self.canvas_2d.draw_idle()

    def _on_pinch_3d(self, scale_factor: float) -> None:
        if scale_factor <= 0:
            return
        self._zoom_3d(1.0 / scale_factor)

    def _zoom_3d(self, factor: float) -> None:
        x_low, x_high = self.axis_3d.get_xlim3d()
        x_center = (x_low + x_high) / 2.0
        x_half = (x_high - x_low) * factor / 2.0
        y_low, y_high = self.axis_3d.get_ylim3d()
        y_center = (y_low + y_high) / 2.0
        y_half = (y_high - y_low) * factor / 2.0
        self.axis_3d.set_xlim3d(x_center - x_half, x_center + x_half)
        self.axis_3d.set_ylim3d(y_center - y_half, y_center + y_half)
        self.canvas_3d.draw_idle()


def main() -> int:
    """Start the AFM desktop image viewer."""
    application = QApplication.instance() or QApplication(sys.argv)
    viewer = AFMImageViewer()
    viewer.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
