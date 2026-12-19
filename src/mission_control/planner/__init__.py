"""SafeFlight Planner: missions as an ordered list of tasks per vehicle, anywhere on the map.

A mission is plain data (``mission.py``): a place, and for each drone or rover its home and its tasks
(go to a point, inspect an area with a pattern, orbit a point, follow a corridor; ground points for a
rover). From it the planner derives the route of every vehicle, the times, the separation between
vehicles over time and one QGroundControl ``.plan`` per vehicle. Everything is deterministic; a language
model may fill the mission, never the routes.
"""
