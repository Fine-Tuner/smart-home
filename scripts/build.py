"""Rebuild the benchmark, flow library, reduced model, and scientific report."""
from pathlib import Path
import argparse
import json
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def report():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    base = json.loads((ROOT/"artifacts/annex20-q1-r1.json").read_text())
    fine_path = ROOT/"artifacts/annex20-q1-r2.json"
    fine = json.loads(fine_path.read_text()) if fine_path.exists() else None
    figure, axes = plt.subplots(2,2,figsize=(11,7),layout="constrained")
    for i,(ax,profile) in enumerate(zip(axes.flat,base["measurement_comparison"]["profiles"])):
        samples = profile["samples"]
        vertical = len({s["x"] for s in samples}) == 1
        axis = "y" if vertical else "x"
        location = [s[axis] for s in samples]
        ax.scatter(location,[s["observed"]/.455 for s in samples],s=18,c="#263b46",label="Measured (scaled benchmark)",zorder=3)
        ax.plot(location,[s["predicted"]/.455 if s["predicted"] is not None else float('nan') for s in samples],c="#22738b",label="RANS: 4,500 cells")
        if fine:
            values = fine["measurement_comparison"]["profiles"][i]["samples"]
            ax.plot(location,[s["predicted"]/.455 if s["predicted"] is not None else float('nan') for s in values],c="#bb6843",ls="--",label="RANS: 18,000 cells")
        ax.set_title(f"{axis}-profile at {'x' if vertical else 'y'} = {samples[0]['x' if vertical else 'y']:.3g} m")
        ax.set_xlabel(f"{axis} (m; y downward from ceiling)")
        ax.set_ylabel("Signed streamwise velocity u / U0")
        ax.grid(alpha=.18)
    axes.flat[0].legend(fontsize=8)
    figure.suptitle("IEA Annex 20: measured velocity vs OpenFOAM k-epsilon RANS",fontsize=14)
    figure.savefig(ROOT/"artifacts/benchmark.png",dpi=160)
    figure.savefig(ROOT/"artifacts/benchmark.pdf")
    plt.close(figure)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--skip-cfd",action="store_true",help="Reuse existing exported CFD fields explicitly")
    parser.add_argument("--plot-only",action="store_true")
    args=parser.parse_args()
    if not args.plot_only:
        subprocess.run([sys.executable,str(ROOT/"scripts/prepare_annex20_data.py")],check=True,cwd=ROOT)
        if not args.skip_cfd:
            for flow in (.5,1,1.5):
                subprocess.run([sys.executable,"-m","airlab.cfd","--speed",str(flow)],check=True,cwd=ROOT)
            subprocess.run([sys.executable,"-m","airlab.cfd","--refinement","2"],check=True,cwd=ROOT)
        subprocess.run([sys.executable,"-m","airlab.experiment"],check=True,cwd=ROOT)
    report()

