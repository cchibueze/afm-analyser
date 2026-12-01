"""Shared CSV-to-feature-analysis orchestration."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from afm_analysis.bumps import analyze_bumps
from afm_analysis.csv_reader import read_csv
from afm_analysis.models import EffectiveRequest, FeatureType, ImageData, SelectedCandidates
from afm_analysis.pits import analyze_pits
from afm_analysis.reporting import RunReporter
from afm_analysis.selection import select_candidates
from afm_analysis.trenches import analyze_trenches


@dataclass(frozen=True)
class AnalysisOutput:
    """Calibrated input image and selected feature measurements."""

    image: ImageData
    selected: SelectedCandidates


def analyze_csv(
    path: str | Path,
    request: EffectiveRequest,
    reporter: RunReporter | None = None,
) -> AnalysisOutput:
    """Read an AFM CSV and run the requested production analysis pipeline."""
    if reporter is not None:
        reporter.progress(f"Reading image CSV: {path}")
    image = read_csv(path)

    if reporter is not None:
        reporter.progress("Analyzing requested feature types")
    trenches = (
        analyze_trenches(image, request) if FeatureType.TRENCH in request.feature_types else []
    )
    pits = analyze_pits(image, request) if FeatureType.PIT in request.feature_types else []
    bumps = analyze_bumps(image, request) if FeatureType.BUMP in request.feature_types else []
    selected = select_candidates(image, request, trenches, pits, bumps)

    return AnalysisOutput(image=image, selected=selected)
