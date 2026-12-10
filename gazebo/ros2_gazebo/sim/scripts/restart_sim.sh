#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
cd "$PROJECT_DIR"
PYTHONPATH="$PROJECT_DIR:$PROJECT_DIR/src:$PROJECT_DIR/gazebo${PYTHONPATH:+:$PYTHONPATH}" exec "$PROJECT_DIR/.venv/bin/python" -m ros2_gazebo.simulation_lifecycle restart "$@"
