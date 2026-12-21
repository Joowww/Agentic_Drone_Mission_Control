# SafeFlight Planner in a container: the web page to draw missions and export their .plan files.
#
#   docker compose up            (from the repository root, with compose.yaml there)
#   open http://127.0.0.1:8765
#
# Only the Planner and the mission list are meant to work here: flights, SITL, Gazebo and the local model
# are not in the image. Saved missions go to /data, a folder of the host (planner_missions/).
FROM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/opt/tfg/src:/opt/tfg/gazebo \
    HOME=/data TFG_PLANNER_OUT=/data/planner TFG_SUPERVISOR_OUT=/data/out

WORKDIR /opt/tfg
COPY requirements.txt .
RUN grep -v '^pytest' requirements.txt > /tmp/requirements.txt \
    && pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt
COPY src/ src/
# Plain Python helpers of the Gazebo package (file locks, JSON writes); no ROS or Gazebo comes with them.
COPY gazebo/ gazebo/

USER 1000:1000
EXPOSE 8765
CMD ["python", "-m", "mission_control.interfaces.web.server", "--console", "--host", "0.0.0.0", "--port", "8765"]
