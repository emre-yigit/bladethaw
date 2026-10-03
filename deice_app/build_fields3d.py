"""Run the 3D Allsolve sweep and cache the heat-map frames.

Usage: ../.venv/bin/python build_fields3d.py [phi_deg] [gap_mm]
"""
import sys

from engine.fem3d import build_fields

phi = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0
gap = float(sys.argv[2]) / 1000 if len(sys.argv) > 2 else 0.02
build_fields(phi=phi, gap=gap)
