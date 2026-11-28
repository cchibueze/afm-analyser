"""Optional LER, LWR, and CD measurements for selected trenches."""

from __future__ import annotations

from dataclasses import replace
from enum import StrEnum

import numpy as np
from numpy.typing import NDArray

from afm_analysis.models import ImageData, TrenchResult
from afm_analysis.reporting import RunReporter
from afm_analysis.trenches import _filter_outliers

FloatPoint = NDArray[np.float64]
MINIMUM_STATIONS = 3


class CrossingMethod(StrEnum):
    """Position rule for a sampled profile crossing the edge level."""

    LINEAR_INTERPOLATION = "linear_interpolation"


def calculate_selected_trench_roughness(
    image: ImageData,
    trenches: list[TrenchResult],
    reporter: RunReporter,
) -> list[TrenchResult]:
    """Calculate optional roughness properties on final selected trenches."""
    filtered = _filter_outliers(image.heights_nm)
    return [_calculate_one(image, filtered, trench, reporter) for trench in trenches]


def _calculate_one(
    image: ImageData,
    filtered: NDArray[np.float64],
    trench: TrenchResult,
    reporter: RunReporter,
) -> TrenchResult:
    wall_mask = trench.wall_search_mask
    reference = trench.reference_height_nm
    if wall_mask is None or reference is None:
        reporter.warning("CD properties unavailable: trench is missing wall-search context")
        return trench

    stations = _collect_wall_points(image, filtered, wall_mask, trench.footprint, reference)
    if len(stations) < MINIMUM_STATIONS:
        reporter.warning(
            "CD properties unavailable for a trench: fewer than three valid wall stations"
        )
        return trench

    side_1 = np.asarray([pair[0] for pair in stations], dtype=np.float64)
    side_2 = np.asarray([pair[1] for pair in stations], dtype=np.float64)
    side_1_normal = _trend_normal(side_1)
    side_2_normal = _trend_normal(side_2)

    across = side_2.mean(axis=0) - side_1.mean(axis=0)
    if np.dot(side_1_normal, across) < 0:
        side_1_normal *= -1
    if np.dot(side_2_normal, across) < 0:
        side_2_normal *= -1
    corrected_normal = side_1_normal + side_2_normal
    normal_length = float(np.linalg.norm(corrected_normal))
    if normal_length <= np.finfo(float).eps:
        reporter.warning("CD properties unavailable: trench wall normals cancel")
        return trench
    corrected_normal /= normal_length

    widths = (side_2 - side_1) @ corrected_normal
    return _with_roughness(
        trench,
        ler_side_1_nm=_three_sigma(side_1, side_1_normal),
        ler_side_2_nm=_three_sigma(side_2, side_2_normal),
        lwr_nm=3.0 * float(np.std(widths, ddof=1)),
        cd_nm=float(np.mean(widths)),
        station_count=len(stations),
    )


def _with_roughness(
    trench: TrenchResult,
    *,
    ler_side_1_nm: float,
    ler_side_2_nm: float,
    lwr_nm: float,
    cd_nm: float,
    station_count: int,
) -> TrenchResult:
    return replace(
        trench,
        ler_side_1_nm=ler_side_1_nm,
        ler_side_2_nm=ler_side_2_nm,
        lwr_nm=lwr_nm,
        cd_nm=cd_nm,
        roughness_station_count=station_count,
    )


def _three_sigma(points: NDArray[np.float64], normal: NDArray[np.float64]) -> float:
    centered = points - points.mean(axis=0)
    residuals = centered @ normal
    return 3.0 * float(np.std(residuals, ddof=1))


def _trend_normal(points: NDArray[np.float64]) -> NDArray[np.float64]:
    centered = points - points.mean(axis=0)
    _, singular_values, right = np.linalg.svd(centered, full_matrices=False)
    if not len(singular_values) or singular_values[0] <= np.finfo(float).eps:
        raise ValueError("cannot estimate trench wall trend from coincident points")
    direction = right[0]
    return np.asarray([-direction[1], direction[0]], dtype=np.float64)


def _collect_wall_points(
    image: ImageData,
    heights: NDArray[np.float64],
    wall_mask: NDArray[np.bool_],
    footprint: NDArray[np.bool_],
    reference_nm: float,
) -> list[tuple[FloatPoint, FloatPoint]]:
    if wall_mask.shape != heights.shape:
        raise ValueError("trench wall-search mask shape must match image heights")
    coordinates_yx = np.argwhere(footprint)
    if not len(coordinates_yx):
        return []

    coordinates_xy = np.column_stack(
        (
            coordinates_yx[:, 1] * image.pixel_pitch_x_nm,
            coordinates_yx[:, 0] * image.pixel_pitch_y_nm,
        )
    ).astype(np.float64)
    center = coordinates_xy.mean(axis=0)
    _, _, right = np.linalg.svd(coordinates_xy - center, full_matrices=False)
    axis = right[0].astype(np.float64)
    projections = (coordinates_xy - center) @ axis
    endpoints = np.asarray([center + projections.min() * axis, center + projections.max() * axis])
    first = min(endpoints, key=lambda point: (point[0], point[1]))
    last = endpoints[1] if np.allclose(first, endpoints[0]) else endpoints[0]
    if np.dot(last - first, axis) < 0:
        axis *= -1
    across = np.asarray([-axis[1], axis[0]], dtype=np.float64)

    lower, upper = float(projections.min()), float(projections.max())
    station_step = min(image.pixel_pitch_x_nm, image.pixel_pitch_y_nm)
    station_positions = list(np.arange(lower, upper, station_step, dtype=np.float64))
    if not station_positions or upper - station_positions[-1] > station_step * 1e-9:
        station_positions.append(upper)

    profile_step = min(image.pixel_pitch_x_nm, image.pixel_pitch_y_nm)
    mask_yx = np.argwhere(wall_mask)
    if not len(mask_yx):
        return []
    mask_xy = np.column_stack(
        (mask_yx[:, 1] * image.pixel_pitch_x_nm, mask_yx[:, 0] * image.pixel_pitch_y_nm)
    ).astype(np.float64)
    maximum_radius = float(np.max(np.linalg.norm(mask_xy - center, axis=1))) + profile_step

    pairs: list[tuple[FloatPoint, FloatPoint]] = []
    for position in station_positions:
        station = center + position * axis
        center_x_pixel = station[0] / image.pixel_pitch_x_nm
        center_y_pixel = station[1] / image.pixel_pitch_y_nm
        bottom = _centered_three_by_three_mean(heights, center_x_pixel, center_y_pixel)
        edge_level = (reference_nm + bottom) / 2.0
        points = []
        for sign in (-1.0, 1.0):
            crossing = _nearest_crossing(
                heights,
                wall_mask,
                station,
                sign * across,
                edge_level,
                maximum_radius,
                profile_step,
                CrossingMethod.LINEAR_INTERPOLATION,
                image.pixel_pitch_x_nm,
                image.pixel_pitch_y_nm,
            )
            if crossing is None:
                break
            points.append(crossing)
        if len(points) == 2:
            pairs.append((points[0], points[1]))
    return pairs


def _nearest_crossing(
    heights: NDArray[np.float64],
    wall_mask: NDArray[np.bool_],
    station: NDArray[np.float64],
    ray: NDArray[np.float64],
    target: float,
    maximum_radius: float,
    step: float,
    method: CrossingMethod,
    pitch_x: float,
    pitch_y: float,
) -> FloatPoint | None:
    samples = np.arange(0.0, maximum_radius + step, step, dtype=np.float64)
    previous_position: float | None = None
    previous_height: float | None = None
    previous_inside = False
    for distance in samples:
        point = station + distance * ray
        x_pixel, y_pixel = point[0] / pitch_x, point[1] / pitch_y
        if not (0 <= x_pixel <= heights.shape[1] - 1 and 0 <= y_pixel <= heights.shape[0] - 1):
            break
        inside = _nearest_mask_value(wall_mask, x_pixel, y_pixel)
        height = _bilinear_height(heights, x_pixel, y_pixel)
        if previous_height is not None and previous_position is not None:
            brackets = (previous_height - target) * (height - target) <= 0 and (
                previous_height != target or height != target
            )
            if brackets and (inside or previous_inside):
                if method is CrossingMethod.LINEAR_INTERPOLATION:
                    denominator = height - previous_height
                    fraction = 0.0 if denominator == 0 else (target - previous_height) / denominator
                    crossing_distance = previous_position + fraction * (
                        distance - previous_position
                    )
                    return station + crossing_distance * ray
            if previous_inside and not inside:
                break
        previous_position, previous_height, previous_inside = distance, height, inside
    return None


def _centered_three_by_three_mean(
    heights: NDArray[np.float64], x_pixel: float, y_pixel: float
) -> float:
    center_x = min(max(int(np.floor(x_pixel + 0.5)), 0), heights.shape[1] - 1)
    center_y = min(max(int(np.floor(y_pixel + 0.5)), 0), heights.shape[0] - 1)
    return float(
        np.mean(
            heights[
                max(0, center_y - 1) : center_y + 2,
                max(0, center_x - 1) : center_x + 2,
            ]
        )
    )


def _nearest_mask_value(mask: NDArray[np.bool_], x_pixel: float, y_pixel: float) -> bool:
    x_index = min(max(int(np.floor(x_pixel + 0.5)), 0), mask.shape[1] - 1)
    y_index = min(max(int(np.floor(y_pixel + 0.5)), 0), mask.shape[0] - 1)
    return bool(mask[y_index, x_index])


def _bilinear_height(heights: NDArray[np.float64], x: float, y: float) -> float:
    x0, y0 = int(np.floor(x)), int(np.floor(y))
    x1, y1 = min(x0 + 1, heights.shape[1] - 1), min(y0 + 1, heights.shape[0] - 1)
    dx, dy = x - x0, y - y0
    return float(
        heights[y0, x0] * (1 - dx) * (1 - dy)
        + heights[y0, x1] * dx * (1 - dy)
        + heights[y1, x0] * (1 - dx) * dy
        + heights[y1, x1] * dx * dy
    )
