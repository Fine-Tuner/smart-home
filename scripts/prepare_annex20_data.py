"""Extract the public Annex 20 LDV XLS without modifying its source values.

Run from the project root:
    uv run --no-project --with xlrd python scripts/prepare_annex20_data.py

Geometry and normalization are transcribed from Nielsen (1990), PDF pages
2-4, 6, 9, and 11. The source PDF is scanned, so those pages were read visually.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import xlrd


ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "annex20" / "raw"
DESTINATION = ROOT / "data" / "annex20" / "measurements.json"


def clean(value: float) -> float:
    """Discard binary float display noise, retaining all source decimal digits."""
    return round(float(value), 12)


def main() -> None:
    sources = json.loads((RAW / "provenance.json").read_text())
    for source in sources:
        content = (RAW / source["file"]).read_bytes()
        assert len(content) == source["bytes"], source["file"]
        assert hashlib.sha256(content).hexdigest() == source["sha256"], source["file"]

    workbook = xlrd.open_workbook(RAW / "benchmark-measurements.xls")
    assert workbook.sheet_names() == ["Sheet1"]
    sheet = workbook.sheet_by_name("Sheet1")
    assert sheet.nrows == 70 and sheet.ncols == 8
    H, L, W, h, t, U0, nu = 3.0, 9.0, 3.0, 0.168, 0.48, 0.455, 15.3e-6
    k0 = 1.5 * (0.04 * U0) ** 2
    ell0 = h / 10
    epsilon0 = k0**1.5 / ell0
    definitions = [
        ("vertical_x_H", "x = H", "y", H, 11, 36, 1, "B12:D36", "x=H", 8, 9, 9, 5),
        ("vertical_x_2H", "x = 2H", "y", 2 * H, 11, 36, 5, "F12:H36", "x=2H", 8, 9, 9, 5),
        ("horizontal_near_ceiling", "y = h/2", "x", h / 2, 42, 70, 1, "B43:D70", "y=h/2", 39, 40, 11, 7),
        ("horizontal_near_floor", "y = H-h/2", "x", H - h / 2, 42, 70, 5, "F43:H70", "y=H-h/2", 39, 40, 11, 7),
    ]
    profiles = []
    for ident, label, axis, fixed, start, end, col, cells, source_label, label_row, header_row, pdf_page, figure in definitions:
        assert sheet.cell_value(label_row, col) == source_label
        assert sheet.cell_value(label_row, col + 1) == "Re=5000"
        samples = []
        for row in range(start, end):
            coordinate, mean, rms = [clean(sheet.cell_value(row, col + offset)) for offset in range(3)]
            x = coordinate * H if axis == "x" else fixed
            y = coordinate * H if axis == "y" else fixed
            assert 0 <= x <= L and 0 <= y <= H and rms >= 0
            samples.append({
                "source_row": row + 1,
                "x_over_H": clean(x / H),
                "y_over_H": clean(y / H),
                "z_over_W": 0.0,
                "u_mean_over_U0": mean,
                "u_rms_over_U0": rms,
                "x_m": clean(x),
                "y_m": clean(y),
                "z_m": 0.0,
                "height_above_floor_m": clean(H - y),
                "u_mean_m_s": clean(mean * U0),
                "u_rms_m_s": clean(rms * U0),
            })
        profiles.append({
            "id": ident,
            "label": label,
            "axis": axis,
            "location": {"fixed_axis": "x" if axis == "y" else "y", "fixed_position_m": clean(fixed), "z_m": 0.0},
            "source": {"sheet": "Sheet1", "cell_range": cells, "raw_coordinate_header": sheet.cell_value(header_row, col), "report_pdf_page": pdf_page, "report_figure": figure},
            "samples": samples,
        })
    assert [len(profile["samples"]) for profile in profiles] == [25, 25, 28, 28]
    data = {
        "schema_version": 1,
        "title": "IEA Annex 20 case 2D1: isothermal LDV mean and RMS streamwise velocity profiles",
        "sources": sources,
        "reference": {"author": "Peter V. Nielsen", "title": "Specification of a Two-Dimensional Test Case", "date": "1990-11", "report": "R9040 / Research Item No. 1.45", "official_page": "https://www.en.build.aau.dk/web/cfd-benchmarks/two-dimensional-benchmark-test"},
        "geometry": {"H_m": H, "L_m": L, "W_m": W, "h_m": h, "t_m": t, "W_over_H": 1.0, "inlet": {"plane": "x=0", "y_range_m": [0.0, h], "z_range_m": [-W / 2, W / 2]}, "outlet": {"plane": "x=L", "y_range_m": [H - t, H], "z_range_m": [-W / 2, W / 2]}},
        "inlet": {"U0_m_s": U0, "kinematic_viscosity_m2_s": nu, "reference_temperature_C": 20.0, "Re_nominal": 5000, "Re_from_rounded_parameters": h * U0 / nu, "turbulence_intensity": 0.04, "k_m2_s2": k0, "length_scale_m": ell0, "epsilon_m2_s3": epsilon0, "k_formula": "1.5 * (0.04 * U0)^2", "epsilon_formula": "k^1.5 / (h/10)", "epsilon_note": "The original report formula does not include a C_mu^0.75 factor."},
        "coordinate_system": {"origin": "Centre of the inlet wall at ceiling height", "x": "Along the room from supply wall to return wall", "y": "Downward from the ceiling", "z": "Across room width; z=0 is the central symmetry plane", "mean_component": "Signed streamwise u, positive in the +x supply direction; not velocity magnitude", "rms_component": "sqrt(mean(u_prime^2)), a streamwise velocity fluctuation; not total turbulent kinetic energy", "floor_up_conversion": "Y_up = H - y; streamwise u is unchanged. If transforming a full velocity vector, v_up = -v_down."},
        "experiment": {"method": "Laser-Doppler anemometry", "actual_model_H_m": 0.0893, "actual_model_W_over_H": 1.0, "measurement_plane_z_over_W": 0.0, "report_pages_pdf": [6, 9, 11], "normalization": "XLS coordinates are x/H or y/H; mean and RMS are normalized by the inlet velocity u0.", "scale_note": "SI coordinates and velocities in this JSON are equivalent benchmark values using H=3m and u0=0.455m/s. The experiment was a smaller geometrically similar model, not direct full-scale measurements."},
        "cautions": [
            "XLS coordinate headers say 'y=x/H' in all four tables. Vertical tables are interpreted as y/H and horizontal tables as x/H using report Figures 5 and 7 and the stated sampling lines.",
            "The original report notes slight three-dimensionality and an inlet profile affected by transverse contraction. Uniform inlet values reproduce the specified numerical benchmark, not every detail of the physical inlet.",
            "Wall functions, wall roughness, outlet pressure/backflow treatment, initial flow and solver/turbulence-model settings are implementation choices, not prescribed here as measured boundary conditions.",
            "Only mean and RMS streamwise velocity profiles are supplied in this workbook. No full velocity vectors, CO2, temperature or whole-volume fields are fabricated.",
            "A strict 2D empty-boundary extrusion does not model the no-slip side walls of the W/H=1 experimental room.",
        ],
        "sample_count": sum(len(profile["samples"]) for profile in profiles),
        "profiles": profiles,
    }
    DESTINATION.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    print(f"Wrote {DESTINATION.relative_to(ROOT)}: {data['sample_count']} samples in {len(profiles)} profiles")
    print(f"k0={k0:.12g}, epsilon0={epsilon0:.12g}, Re={data['inlet']['Re_from_rounded_parameters']:.8g}")


if __name__ == "__main__":
    main()
