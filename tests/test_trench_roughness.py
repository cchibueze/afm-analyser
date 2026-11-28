"""Synthetic checks for optional trench edge and roughness calculations."""

from __future__ import annotations

import numpy as np
import pytest

from afm_analysis.models import ImageData
from afm_analysis.reporting import RunReporter
from afm_analysis.requests import Request, validate_request
from afm_analysis.selection import select_candidates
from afm_analysis.trench_roughness import calculate_selected_trench_roughness
from afm_analysis.trenches import analyze_trenches


def _zigzag_trench(*, varying_width: bool = False) -> ImageData:
    rows, columns = 80, 180
    heights = np.full((rows, columns), 50.0)
    zigzag = np.asarray([2 if (column // 12) % 2 else -2 for column in range(columns)])
    top = 25 + zigzag
    widths = np.asarray(
        [23 + (2 * ((column // 20) % 3) if varying_width else 0) for column in range(columns)]
    )
    bottom = top + widths
    for column in range(columns):
        for row in range(rows):
            if top[column] <= row <= bottom[column]:
                heights[row, column] = 10.0
            elif row < top[column]:
                heights[row, column] = 10.0 + min((top[column] - row) / 4.0, 1.0) * 40.0
            else:
                heights[row, column] = 10.0 + min((row - bottom[column]) / 4.0, 1.0) * 40.0
    return ImageData(
        heights_nm=heights,
        width_nm=columns - 1,
        length_nm=rows - 1,
        width_pixels=columns,
        length_pixels=rows,
        pixel_pitch_x_nm=1.0,
        pixel_pitch_y_nm=1.0,
    )


def _roughness_for(image: ImageData, tmp_path) -> list:
    request = validate_request(Request(calculate_cd=True))
    detected = analyze_trenches(image, request)
    selected = select_candidates(image, request, detected, [], [])
    with RunReporter(tmp_path / "roughness.log") as reporter:
        return calculate_selected_trench_roughness(image, selected.trenches, reporter)


def test_constant_width_zigzag_has_known_cd_and_low_lwr(tmp_path) -> None:
    trenches = _roughness_for(_zigzag_trench(), tmp_path)

    assert len(trenches) == 1
    trench = trenches[0]
    assert trench.roughness_station_count is not None
    assert trench.roughness_station_count >= 3
    assert trench.cd_nm == pytest.approx(27.0, abs=1.0)
    assert trench.ler_side_1_nm is not None and trench.ler_side_1_nm > 0
    assert trench.ler_side_2_nm is not None and trench.ler_side_2_nm > 0
    assert trench.lwr_nm == pytest.approx(0.0, abs=0.5)


def test_varying_width_zigzag_has_increased_lwr(tmp_path) -> None:
    trenches = _roughness_for(_zigzag_trench(varying_width=True), tmp_path)

    assert len(trenches) == 1
    trench = trenches[0]
    assert trench.cd_nm == pytest.approx(29.0, abs=1.5)
    assert trench.lwr_nm is not None and trench.lwr_nm > 2.0
