"""Build (or rebuild) the FEM response surface in the Allsolve cloud.

Usage:  ../.venv/bin/python build_surface.py [--ice-mm 10] [--quick]
"""

import argparse

from engine.fem import Design, SweepSpec, build_surface

parser = argparse.ArgumentParser()
parser.add_argument("--ice-mm", type=float, default=10)
parser.add_argument("--quick", action="store_true", help="tiny sweep for testing the pipeline")
args = parser.parse_args()

spec = SweepSpec(phis=[60], hs=[40, 160], t_end=600) if args.quick else SweepSpec()
build_surface(Design(t_ice=args.ice_mm / 1000), spec)
