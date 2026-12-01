# AFM Surface Feature Analysis — Initial Software Design

## 1. Purpose and scope

This document describes the software design for the requirements in [`requirements.md`](requirements.md). It covers a command-line Python program that reads a general AFM height-table CSV, analyzes a 2D height grid, writes requested results and operational outputs, and provides a desktop viewer for visual inspection.

The analysis scope is trenches, pits, and bumps in a 2D measured height grid. The desktop viewer presents that grid as a projected 2D map or a 3D surface; it does not represent stacked-wafer data or calculate new scientific measurements. Confidence values, vendor-specific input formats, and a general plugin system remain outside scope.

The approved scientific definitions are recorded in [`requirements.md`](requirements.md). Production analysis should implement those definitions and validate them against the approved reference cases. Exploratory prototypes remain evidence about possible techniques, not authoritative scientific behavior unless a rule was explicitly adopted.

## 2. Design summary

The production code uses a `src`-layout Python package, with tests under `tests/` and project configuration in `pyproject.toml`. Keep modules focused on the agreed responsibilities. The package includes request models and validation, CSV input, feature analysis and selection, operational reporting, a plain-text results writer, shared analysis orchestration, CLI orchestration, and a desktop GUI. `.inp` parsing remains future work. Exploratory scripts remain in `prototypes/` and are not the production architecture.

Keep scientific calculations separate from file parsing and report formatting. Use explicit data passed between stages rather than making analysis depend on CSV/INP syntax or output paths. Set up operational reporting at the beginning of a run so progress, warnings, and errors can be recorded throughout input handling and analysis. Write final results and requested plots when the relevant analysis data is available.

Use nanometers (nm) and square nanometers (nm²) as internal and current result units. User-defined result-unit conversion is staged for later product versions.

## 3. Responsibilities and boundaries

These responsibilities describe the production component boundaries, not a requirement for one module or class per responsibility. Modules should be introduced where they provide a clear cohesive home for implemented behavior.

| Responsibility | Owns | Does not own |
|---|---|---|
| CLI orchestration | Accepting the input paths, setting up the run, calling the stages, and determining run completion. | Scientific definitions or file-format parsing details. |
| Shared analysis orchestration | Reading a CSV, calling the requested feature detectors, selecting/remeasuring candidates, and returning calibrated image data with selected results. | CLI argument parsing, GUI widgets, output formatting, and scientific definitions beyond calling the analysis components. |
| Desktop GUI | Loading a selected CSV through shared analysis, displaying 2D/3D views, synchronizing feature selection, and showing feature details. | Reimplementing scientific calculations or parsing the results text file. |
| CSV input | Reading metadata and the height matrix; validating the shape and values needed to form image data. | Feature detection or measurement. |
| INP request input | Reading request keywords and optional specifications. | Scientific algorithms. |
| Request models and validation | Representing feature-specific thresholds and validated selections; applying documented defaults, including trench-only selection and the trench length-to-width constraint. | Duplicating defaults in detectors or output code. |
| Run reporting | Recording progress, warnings, and errors throughout the run in the logfile and, when requested, making those details available for inclusion in results. | Scientific calculations or feature measurements. |
| Candidate analysis | Preprocessing heights, detecting requested candidates, measuring required properties, and applying the approved boundary and local-reference rules. Detection and measurements use their specified filtered/smoothed image representations. | CSV/INP syntax, logfile paths, and report formatting. |
| Overlap selection | Grouping overlapping candidates of the same type and resolving cross-type overlaps using the agreed rule. | Candidate generation or result serialization. |
| Results and plots | Writing type-indexed features, counts, measurements, calculation choices, logfile location, optional operational details, and requested plots. | Recomputing scientific measurements. |

Do not introduce a general detector interface, plugin registry, dependency-injection mechanism, or multiple output backends without a concrete requirement. If the feature algorithms become substantial, they can be separated into functions or modules while retaining the data boundaries described below.

## 4. Principal data and interfaces

The following are conceptual values passed between stages. Their final Python representation and exact fields depend on the file-format and scientific decisions that remain open.

- **Image data:** a 2D grid of measured surface heights plus metadata describing pixel dimensions, physical width and row-axis length, and stated units. CSV metadata rows use `# Key,value`; the required keys are `ImageWidth`, `ImageHeight`, `ImageWidthPixel`, `ImageHeightPixel`, and `ImageDataUnit`. Blank lines and comment rows may precede the matrix; the first non-comment row begins it, and comments after that point are invalid. The declared unit (`m` or `nm`) applies to both extents and all matrix heights. Width and height are the physical extents along the matrix column and row axes. Each extent runs from the first through last grid point, so pitch is extent divided by pixel count minus one; pixel counts must be at least two, and matrix dimensions must match the declared counts. The physical row-axis extent is represented internally as `length_nm`, distinct from the per-point `heights_nm` values. Analysis receives calibrated physical spacing and heights in nm.
- **Parsed request:** operator-specified feature types, thresholds, detail level, plot request, and whether operational details should also appear in the results file. User-defined result-unit selection is staged for later product versions.
- **Effective request:** validated request with documented defaults applied. Thresholds are represented in nm; area values use nm². The local-reference shell is fixed at 11×11 pixels in the initial implementation; operator configuration is deferred to a future increment. Bump and pit thresholds have separate models so their fields and behavior can evolve independently. The optional `--CD` request enables trench LER, LWR, and CD calculations and is valid only when trenches are selected.
- **Feature candidate/result:** feature type, region representation, required measurements, and centroid coordinates. When `--CD` is requested, selected trench results also carry the two wall LER values, LWR, and CD. Their internal analysis context includes the associated candidate mask and local reference. Results report the centroid as zero-based x/y pixel indices and x/y coordinates in nm, together with the image dimensions in rows and columns and physical X/Y extents in nm. The result writer receives its output path from its caller.
- **Run reporter:** a lightweight way for stages to record progress, warnings, and errors as the run proceeds. It should be initialized by the CLI and passed explicitly to stages that need to report. Scientific code should not write directly to files or know logfile formatting.
- **Analysis result:** selected features and their measurements, together with enough effective-request information to describe calculation choices in the results file.

At a high level, the interfaces are:

1. The CLI parses its options or the GUI creates the agreed all-feature default request.
2. Both entry points call shared analysis with a CSV path and validated effective request.
3. Shared analysis reads the CSV, detects and measures requested candidates, groups/selects them, and returns `ImageData` and `SelectedCandidates`.
4. The CLI handles operational reporting, optional trench roughness, result-file writing, and requested plots.
5. The GUI renders the returned image and results and handles interactive selection and detail windows.

Run reporting is available throughout these steps, rather than being a final-only output stage. File writers remain outside scientific analysis.

The GUI and CLI share the read-and-analyze pipeline rather than calling one another. The CLI retains ownership of its command-line behavior and file outputs. The GUI retains ownership of its window and interactive visualization. Both receive the same analysis result models, so the GUI does not reconstruct results from formatted text.

```text
CLI options ──> CLI entry point ──┐
                                 ├──> shared analysis ──> ImageData + SelectedCandidates
GUI file picker ─> GUI entry ────┘                               │
                    │                                            ├──> CLI results/log/plot
                    └── GUI controls/views <─────────────────────┘
```

The package exposes `afm-analysis` and `afm-analysis-gui` as separate script entry points in `pyproject.toml`. Package installation generates small environment-specific launchers that call `afm_analysis.cli:main` and `afm_analysis.gui:main`, respectively. The GUI uses PySide6 and Matplotlib's Qt canvas; CLI execution does not import the GUI module or create desktop widgets.

The viewer embeds Matplotlib in a PySide6 window. Its 2D image and feature annotations share one in-plane rotation transform, so labels remain registered to the image. Mouse-wheel scrolling and native touchpad pinch gestures zoom the views. The 3D surface uses the same measured heights and feature results. Dropdown and label selections refer to type-indexed entries in `SelectedCandidates`; clicking a label opens a details window formatted from its result model. An analysis-results window uses the existing results formatter to expose the complete result summary without writing or re-reading a file.

## 5. Data flow

```text
CLI starts run and sets up output paths and run reporter
  ├── CSV reader ──> image data and calibrated metadata ─────────────┐
  ├── INP reader ──> validated request with defaults ────────────────┤
  │                                                                  v
  │                                                  candidate detection and
  │                                                  scientific measurements
  │                                                                  │
  │                                                overlap grouping/selection
  │                                                                  │
  └── run reporter <── progress, warnings, and errors                 v
                                               results and requested plots

Run reporter ──> logfile throughout the run
             └─> results file too, when requested
```

The plain-text result writer is connected to the CLI analysis pipeline and accepts its output path from its caller. The logfile is written during the run at a path derived from the selected output name, so operational information is preserved even if later analysis or output fails. Scientific analysis output is not printed to the console; CLI diagnostics and logfile setup or writing failures may be printed to standard error.

## 6. Scientific analysis and overlap rules

Candidate analysis shall follow the approved scientific rules in [`requirements.md`](requirements.md):

- Preprocess trenches by replacing heights with absolute image-wide Z-score greater than 3 by the image-wide mean. For bumps and pits, replace heights that differ by more than 1000 nm from the mean of their centered 11×11-pixel neighborhood with that local mean; exclude the point being filtered and use available neighborhood pixels at image edges. Apply Gaussian smoothing at sigma 1 pixel after filtering. Use the filtered-and-smoothed image for detection, and the filtered, unsmoothed image for measurements. Bump and pit gradients use one-pixel differences with calibrated physical pixel spacing; trench detection need not calculate gradients.
- Use a fixed 11×11-pixel shell for each candidate's local reference in the initial implementation; operator configuration is deferred to a future increment. Exclude footprint points, retain shell values at or above the image-wide median, and average them. If none remain, use the median of the filtered image. This applies to all feature types.
- A trench footprint contains points whose depth below the local reference is at least the requested minimum trench depth. Trench depth is local reference minus mean filtered height over the footprint; length and width use region-moment axes with V2's rectangular correction.
- Optional trench roughness analysis retains the Otsu candidate mask and local reference through overlap selection. For each selected trench, sample stations at one calibrated pixel-pitch interval along its major-axis centerline and sample perpendicular profiles at one calibrated pixel-pitch interval. At each station, round the centerline position to the nearest pixel with a consistent tie rule and average the clipped 3×3 neighborhood in the filtered, unsmoothed image. The half-depth edge level is the mean of this station bottom height and the trench local reference. The candidate mask limits profile searches; the nearest crossing of the half-depth level on each side is located by linear interpolation. Stations without two crossings are omitted. SVD/PCA wall trend normals define LER as three times the sample standard deviation (N−1) of normal residuals. Sign-aligned wall normals define a corrected width normal; projected paired widths give CD as their mean and LWR as three times their sample standard deviation (N−1). Fewer than three valid paired stations makes the properties unavailable and produces an operational warning. The crossing-position method is kept modular; linear interpolation is the only implemented method.
- Bump seeds use the intersection of `local_maxima` and `h_maxima` with h = 4.8 nm; pit seeds use the intersection of `local_minima` and `h_minima` with h = 4.8 nm. Bump and pit boundaries grow from these extrema on the detection image. After the steep flank, the first outward point where slope falls below 20% grade defines the boundary; retain the connected interior, including low-slope seed areas. Merge same-type candidates whose grown footprints touch under 8-connectivity.
- Bump/pit area is pixel-cell count times calibrated pixel pitches, clipping cells at image edges. Their diameter threshold uses equivalent-area diameter. Their aspect ratio is the region-moment major axis divided by minor axis and must be below 1.5. Centered-height reference measurements average a 3×3 neighborhood around the bump maximum or pit minimum, including the extremum pixel and clipping at image edges.
- Minimum thresholds pass at equality. Group connected same-type footprints, recompute measurements from each merged footprint, then apply thresholds. Compare unrounded measurements and round only for display.

Overlap selection is a distinct responsibility. Same-type footprints touching by an edge or corner merge transitively. For different-type footprints, calculate intersection-over-union from their projected XY areas using calibrated pixel pitches and edge-clipped pixel cells. Suppress the lower-priority whole feature only when that ratio is at least 80%; lower ratios, including contact without shared area, retain both. Priority is trench, then pit, then bump. Selected results are returned in separate trench, pit, and bump lists, each sorted by centroid; priority governs suppression rather than ordering across those lists. Software tests can check behavior against defined examples, but passing tests alone does not establish scientific correctness.

## 7. Requirements coverage

| Requirement area | Design response |
|---|---|
| 2D height grid and measurement metadata (REQ-001–004) | Calibrated image data represents the measured surface; the GUI's 3D surface is a visualization of that same grid. |
| Input formats and operator choices (REQ-010–019) | The CSV metadata syntax, required keys, supported units, matrix dimensions, and pixel-pitch convention are specified in REQ-010–012. A dedicated future input responsibility will parse INP requests; request validation applies documented defaults. |
| Feature definitions and measurements (REQ-020–028) | Scientific analysis follows approved preprocessing, boundary, local-reference, measurement, and aspect-ratio rules. Internal units are nm and nm², with result conversion at output. |
| Optional trench properties | The `--CD` request calculates and reports both wall LER values, LWR, and CD for selected trenches; it is not enabled by default. |
| Grouping and priority (REQ-030–033) | Separate overlap selection merges 8-connected same-type footprints and suppresses lower-priority whole features when mixed-type intersection-over-union is at least 80%, using trench, pit, bump priority. Selected outputs are separated into feature-specific centroid-ordered lists. |
| Results, logs, plots, and console behavior (REQ-040–048) | Results and plots are file outputs; run reporting writes operational messages during the run; optional messages are included in results by request; no confidence values or console analysis output. |
| Workflow, machine independence, and scientific validation (REQ-050–053) | CLI orchestrates general height-table input. Tests support software behavior; approved reference cases and additional independent data assess scientific validity. |
| Desktop viewer (REQ-060–068) | A separate GUI entry point calls shared analysis and renders the returned image/results in interactive 2D and 3D views, with a complete formatted result summary. |

## 8. Alternatives and trade-offs

### Prototype script versus production package

The exploratory single scripts were useful for learning and workflow refinement. The production package establishes focused module boundaries incrementally so request validation can be tested independently and later responsibilities do not become coupled to file syntax or output paths. The trade-off is a small amount of packaging structure up front; adding modules only as responsibilities are implemented avoids speculative abstractions.

### Separate detector class or module per feature

Separate feature implementations can make distinct algorithms easier to understand if they become large or evolve independently. Starting with the simplest organization that keeps each algorithm understandable avoids parallel boilerplate and speculative interfaces. A shared abstraction should be introduced only if the actual algorithms demonstrate meaningful common behavior.

### Logging only after analysis versus throughout the run

Final-only logging would lose progress and warnings produced during input handling or candidate generation, and could lose useful context if a run fails. Initialize the run reporter at startup and allow stages to report operational events. Keep that reporter lightweight; a general event framework is unnecessary unless actual requirements demand it.

### Overlap inside detectors versus a selection step

Embedding all overlap behavior in each detector might appear simpler for one feature type, but it obscures the explicit cross-type priority rule. A separate selection responsibility makes the rule visible and changeable without prescribing a generic selection framework.

### Internal and output units

Carrying varied units through scientific calculations would increase conversion and comparison complexity. Converting to nm and nm² at the boundaries gives thresholds and measurements a consistent basis. The initial production input conversion supports meters and nanometers; the CSV declared unit applies to image width, row-axis length, and the height values in the matrix. The existing CSV keys `ImageHeight` and `ImageHeightPixel` describe the row-axis physical extent and its pixel count; internally these are `length_nm` and `length_pixels`. Other result-unit choices remain to be specified before output conversion is implemented.

## 9. Assumptions, risks, and open decisions

The following are not resolved by this design and must not be silently guessed during implementation:

1. **INP grammar:** Keywords, optional values, duplicate requests, and malformed input behavior.
2. **Outputs:** Meaning of detail levels, required plot types/content, and behavior on partial output failure.
3. **Operational behavior:** Error versus warning definitions, logfile format, handling of invalid/incomplete files, and CLI exit codes. Scientific analysis output stays off the console; CLI diagnostics and logfile setup or writing failures may be printed to standard error.
4. **Environment and validation:** Python 3.13 and later are supported; the installation environment and additional independent scientific validation datasets/tolerances remain to be specified. The approved reference cases and expected ranges are in [`requirements.md`](requirements.md).

The largest risk is treating algorithmic choices as implementation details when they affect scientific meaning. Those choices should be documented and checked against reference data before claims of scientific correctness.

## 10. Incremental implementation sequence

1. Agree CSV and INP formats, external units, invalid-input behavior, and CLI output/exit conventions.
2. Build the production package incrementally, with explicit data passed between input, analysis, selection, reporting, and output responsibilities. Keep exploratory prototypes separate.
3. Implement request models, validation, and documented defaults; test those defaults and validation rules. Add file parsing only after its syntax is agreed.
4. Implement the approved scientific definitions and validate each feature path against the reference examples in [`requirements.md`](requirements.md); add independent scientific reference data when supplied.
5. Implement same-type grouping and cross-type priority using 8-connectivity, the approved 80% intersection-over-union cutoff, whole-feature suppression, and feature-specific centroid-ordered outputs.
6. Add lightweight operational reporting to the CLI and pass the reporter explicitly to pipeline stages as they are implemented. Write progress, warnings, and errors to a plain-text logfile; allow CLI diagnostics and logfile failures on standard error while keeping scientific analysis output off the console.
7. Connect the implemented results writer to the CLI analysis pipeline with the selected result path and logfile location; add requested plots in a later increment.
8. Share CSV reading, detector execution, and candidate selection between CLI and GUI while keeping their output handling separate.
9. Add the separate desktop GUI entry point and interactive 2D/3D inspection views using existing result models.
10. Add integration checks for the shared pipeline, GUI interactions that can be tested without a visible desktop, and retain CLI end-to-end checks. Compare scientific outputs to supplied reference data and constructed synthetic cases.
11. Add or refine modules only where implemented responsibilities or independent testing needs justify those boundaries.

This sequence is incremental: input/output contracts can be established early, while scientific rules remain explicit decisions rather than assumptions hidden in code.
