#!/usr/bin/env python3
"""AIO Hub entry point: four cooperating engines (brain, research, tools, reasoning) behind one launcher.
Standard library only, so it runs on a portable/embedded Python from a USB drive."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from aiohub.cli import main
if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
