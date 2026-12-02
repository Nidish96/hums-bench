#!/usr/bin/env python3
"""Convenience launcher: python run_hums.py [project.hums.json] [--log file.h5] [--start]"""
import sys

from hums.app import main

if __name__ == "__main__":
    sys.exit(main())
