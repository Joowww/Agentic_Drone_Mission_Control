"""From a request in words to a planner mission, with every step recorded for the «Pasos de los agentes» panel.

1. Request: the operator's text, the place, the points marked on the map and the vehicles.
2. Supervisor (language model): reads the request and answers ONLY with tasks per vehicle that name marked
   points, sizes and heights (``REPLY_FORMAT``). It never writes coordinates or routes.
3. One step per vehicle (calculation): its tasks become a route with ``mission.py``; times and patterns.
4. Validation (calculation): limits, battery, separation by lines and by times (``separation.py``).
5. Approval: never here. Each vehicle is authorized where it flies.

A reply that names an unknown point or vehicle, or breaks the format, is refused with its reason and the
mission is left as it was; the model is told nothing is invented for it.
"""
from __future__ import annotations

import copy
import json
import math
import re

from mission_control.planner import mission as pm, separation

REPLY_FORMAT = """Responde SOLO con un objeto JSON, sin texto alrededor. Ejemplo:
{"vehicles": [
  {"id": "drone_01", "tasks": [
    {"type": "goto", "at": "A", "alt_m": 10},
    {"type": "inspect", "at": "C", "pattern": "sweep", "width_m": 60, "length_m": 40, "alt_m": 10}]},
  {"id": "drone_02", "tasks": [{"type": "orbit", "at": "D", "radius_m": 25, "alt_m": 12}]},
  {"id": "rover_01", "tasks": [{"type": "ground", "at": ["1", "2", "3"]}]}],
 "landing": ["E"],
 "questions": []}
"landing" (opcional): puntos marcados donde un dron puede aterrizar si se queda sin batería; solo si la petición
lo pide.
Tipos de tarea: goto (ir a un punto), inspect (inspeccionar una zona centrada en un punto), orbit (rodear un punto),
corridor (recorrer de un punto "from" a otro "to" con "width_m"), ground (puntos del rover).
Patrones de inspect: "sweep" (barrido en S, el normal), "crosshatch" (doble rejilla, más detalle) o "spiral" (espiral).
Opcionales de inspect: "rotation_deg" (giro de la zona) y "overlap" (solape, 0.6 por defecto).
"LUGAR" es el centro del lugar elegido (el pueblo, la parcela o la dirección buscada): úsalo cuando la petición
hable del lugar entero, por ejemplo «escanea el pueblo» = inspect en "LUGAR".
"Zigzag", "escaneo" o "barrido" = inspect con "sweep". Si una inspección no dice tamaño, no pongas width_m ni
length_m: el planificador pone uno por defecto y lo avisa.
Reglas: usa solo los puntos marcados, "LUGAR" y los vehículos de la lista. Si no hay vehículos, crea los que pida
la petición (drone_01, drone_02... y rover_01; uno si no dice cuántos); un dron nuevo se llama drone_03, drone_04...
Si falta un dato que no puedas deducir (un punto que no está marcado, un tamaño), no lo inventes: escríbelo en
"questions" y deja ese vehículo sin esa tarea. Los vehículos que la petición no nombra no aparecen en la respuesta.
Altura máxima 120 m; el rover solo va a puntos de suelo."""

SPACING_M = 20.0
DEFAULT_ALT_M = 10.0
PLACE_POINT = "LUGAR"      # the centre of the chosen place, usable as a point without marking it
DEFAULT_AREA_M = 100.0     # side of an inspection whose size the request does not give
DEFAULT_CORRIDOR_M = 20.0  # width of a corridor whose width the request does not give


def prompt(text, mission):
    marks = mission.get("marks") or {}
    vehicles = [{"id": v["id"], "kind": v["kind"], "tasks": v.get("tasks") or []} for v in mission.get("vehicles", [])]
    names = sorted(marks) + ([PLACE_POINT] if mission.get("place") and PLACE_POINT not in marks else [])
    context = {"lugar": (mission.get("place") or {}).get("name"), "puntos_marcados": names,
               "vehiculos": vehicles}
    return [{"role": "system", "content": "Planificas misiones de drones y rovers. " + REPLY_FORMAT},
            {"role": "user", "content": f"Situación: {json.dumps(context, ensure_ascii=False)}\nPetición: {text}"}]


def _mark(marks, name):
    point = marks.get(str(name))
    if point is None:
        raise ValueError(f"el punto {name!r} no está marcado en el mapa")
    return list(point)


def _points(mission):
    """The marked points, plus the place centre as PLACE_POINT unless a mark already has that name."""
    marks = dict(mission.get("marks") or {})
    place = mission.get("place")
    if place and PLACE_POINT not in marks:
        marks[PLACE_POINT] = [place["lat"], place["lon"]]
    return marks


def _task(raw, marks):
    kind = raw.get("type")
    keep = {k: raw[k] for k in ("alt_m", "pattern", "width_m", "length_m", "rotation_deg", "overlap", "radius_m",
                                "label") if k in raw}
    if kind == "goto":
        return {"type": "goto", "point": _mark(marks, raw.get("at")), "label": str(raw.get("at")), **keep}
    if kind == "inspect":
        return {"type": kind, "center": _mark(marks, raw.get("at")), "label": str(raw.get("at")),
                "pattern": "sweep", **keep}
    if kind == "orbit":
        return {"type": kind, "center": _mark(marks, raw.get("at")), "label": str(raw.get("at")), **keep}
    if kind == "corridor":
        return {"type": "corridor", "start": _mark(marks, raw.get("from")), "end": _mark(marks, raw.get("to")),
                "label": f"{raw.get('from')}-{raw.get('to')}", **keep}
    if kind == "ground":
        names = raw.get("at") if isinstance(raw.get("at"), list) else [raw.get("at")]
        return {"type": "ground", "points": [_mark(marks, n) for n in names], "labels": [str(n) for n in names],
                "label": ", ".join(map(str, names))}
    raise ValueError(f"tarea desconocida {kind!r}")


def _new_home(mission, kind):
    """Next to the last vehicle of that kind, SPACING_M east; or south of the place centre."""
    same = [v["home"] for v in mission["vehicles"] if v["kind"] == kind] or [v["home"] for v in mission["vehicles"]]
    lat, lon = same[-1] if same else (mission["place"]["lat"] - 40 / 111320, mission["place"]["lon"])
    return [lat, lon + SPACING_M / (111320 * math.cos(math.radians(lat)))]


def _fill_heights(vehicle, notes):
    """A flying task without height takes the height of another task of the same drone, else DEFAULT_ALT_M;
    every filled height is reported so the operator sees it."""
    known = [t["alt_m"] for t in vehicle["tasks"] if isinstance(t.get("alt_m"), (int, float))]
    for t in vehicle["tasks"]:
        if t["type"] != "ground" and not isinstance(t.get("alt_m"), (int, float)):
            t["alt_m"] = known[0] if known else DEFAULT_ALT_M
            notes.append(f"{vehicle['id']}: sin altura para {t.get('label')}, he puesto {t['alt_m']:g} m")


def _fill_sizes(vehicle, notes):
    """An inspection without size gets DEFAULT_AREA_M per side, a corridor without width DEFAULT_CORRIDOR_M;
    every filled size is reported so the operator sees it."""
    for t in vehicle["tasks"]:
        if t["type"] == "inspect" and not all(isinstance(t.get(k), (int, float)) for k in ("width_m", "length_m")):
            t["width_m"] = t["length_m"] = DEFAULT_AREA_M
            notes.append(f"{vehicle['id']}: sin tamaño para {t.get('label')}, he puesto "
                         f"{DEFAULT_AREA_M:g} × {DEFAULT_AREA_M:g} m")
        if t["type"] == "corridor" and not isinstance(t.get("width_m"), (int, float)):
            t["width_m"] = DEFAULT_CORRIDOR_M
            notes.append(f"{vehicle['id']}: sin anchura para {t.get('label')}, he puesto {DEFAULT_CORRIDOR_M:g} m")


def has_tasks(reply):
    """Whether a model reply gives at least one vehicle something to do."""
    return isinstance(reply, dict) and isinstance(reply.get("vehicles"), list) and any(
        isinstance(v, dict) and v.get("tasks") for v in reply["vehicles"])


def apply(reply, mission, notes=None):
    """A new mission with the reply's tasks; the given one is not changed. Raises ValueError with the reason.
    Heights filled in are appended to ``notes``."""
    notes = [] if notes is None else notes
    if not isinstance(reply, dict) or not isinstance(reply.get("vehicles"), list):
        raise ValueError("la respuesta no tiene la lista de vehículos")
    out = copy.deepcopy(mission)
    marks = _points(out)
    by_id = {v["id"]: v for v in out["vehicles"]}
    for raw in reply["vehicles"]:
        match = re.fullmatch(r"(drone|rover)_*0*(\d{1,2})", str(raw.get("id") or "").strip().lower())
        if not match or match[2] == "0":
            raise ValueError(f"vehículo no válido {raw.get('id')!r}")
        vid = f"{match[1]}_{int(match[2]):02d}"
        kind = "rover" if vid.startswith("rover_") else "drone"
        if vid not in by_id:
            if len(out["vehicles"]) >= pm.MAX_VEHICLES:
                raise ValueError(f"como mucho {pm.MAX_VEHICLES} vehículos")
            by_id[vid] = {"id": vid, "kind": kind, "home": _new_home(out, kind),
                          "speed_mps": 0.5 if kind == "rover" else 3.0, "tasks": []}
            out["vehicles"].append(by_id[vid])
        tasks = [_task(t, marks) for t in raw.get("tasks") or []]
        place_name = (out.get("place") or {}).get("name")
        for t in tasks:
            if t.get("label") == PLACE_POINT and PLACE_POINT not in (out.get("marks") or {}) and place_name:
                t["label"] = place_name
        if tasks:
            by_id[vid]["tasks"] = tasks
            _fill_heights(by_id[vid], notes)
            _fill_sizes(by_id[vid], notes)
    out["vehicles"] = [v for v in out["vehicles"] if v.get("tasks")]
    names = reply.get("landing") or []
    if not isinstance(names, list):
        raise ValueError("los puntos de aterrizaje deben ser una lista de puntos marcados")
    landing = out.setdefault("landing", [])
    for name in names:
        point = _mark(marks, name)
        if point not in landing:
            landing.append(point)
            notes.append(f"punto de aterrizaje en {name}")
    pm.validate(out)
    return out


def describe_task(task):
    kind = task["type"]
    where = task.get("label") or ""
    if kind == "goto":
        return f"ir a {where} a {task['alt_m']:g} m"
    if kind == "inspect":
        names = {"sweep": "barrido en S", "crosshatch": "doble rejilla", "spiral": "espiral"}
        name = names.get(task["pattern"], task["pattern"])
        return f"{name} de {task['width_m']:g} × {task['length_m']:g} m en {where}"
    if kind == "orbit":
        return f"órbita de {task['radius_m']:g} m en {where}"
    if kind == "corridor":
        return f"corredor {where} de {task['width_m']:g} m"
    return f"puntos de suelo {where}"


def steps(text, mission, model=None, questions=()):
    """The panel's steps for a mission that is already valid."""
    summary = pm.summary(mission)
    check = separation.check(mission)
    names = {v["id"]: f"Agente del {'Rover' if v['kind'] == 'rover' else 'Dron'} {v['id'].split('_')[-1].lstrip('0')}"
             for v in mission["vehicles"]}
    out = [{"title": "Petición", "by": "operador", "detail": text or "misión editada a mano"}]
    if model:
        drones = sum(v["kind"] == "drone" for v in mission["vehicles"])
        rovers = len(mission["vehicles"]) - drones
        out.append({"title": "Supervisor", "by": model,
                    "detail": f"{drones} drones y {rovers} rover; reparte las tareas. "
                              + (" Dudas y avisos: " + "; ".join(questions) if questions else "")})
    for v in mission["vehicles"]:
        s = summary[v["id"]]
        tasks = "; ".join(describe_task(t) for t in v["tasks"])
        out.append({"title": names[v["id"]], "by": "cálculo",
                    "detail": f"{tasks} · {s['length_m']:.0f} m · {s['flight_s'] / 60:.0f} min"
                              + ("" if not s["warnings"] else " · " + "; ".join(s["warnings"]))})
    if check["conflicts"]:
        c = check["conflicts"][0]
        result = f"{c['a']} y {c['b']} coinciden a {c['distance_m']} m en el minuto {c['t'] / 60:.1f}"
        if check["suggestion"]:
            fix = check["suggestion"]
            result += f"; se arregla si {fix['vehicle']} sale {fix['extra_s']:.0f} s más tarde"
    elif check["crossings"]:
        result = "las rutas se cruzan en el mapa pero no a la vez"
    else:
        result = "sin cruces"
    landing = len(mission.get("landing") or [])
    result += f"; {landing} puntos de aterrizaje" if landing else "; sin puntos de aterrizaje"
    out.append({"title": "Validación", "by": "cálculo", "detail": f"límites, batería y separación: {result}"})
    out.append({"title": "Aprobación", "by": "operador", "detail": "pendiente: cada vehículo se autoriza por separado"})
    return out


def interpret(text, mission, client):
    """(new mission, steps, questions) from the model's reply; raises ValueError when the reply is unusable.
    A reply that gives no vehicle any task leaves the mission as it was: steps is None and the questions say
    what the model needs."""
    from mission_control.planning.inference.interpreters import extract_json
    response, record = client.complete(prompt(text, mission), purpose="planner_mission")
    reply = extract_json(response.text)
    if not isinstance(reply, dict):
        raise ValueError("el modelo no ha devuelto un JSON")
    questions = [str(q) for q in reply.get("questions") or []][:5]
    if not has_tasks(reply):
        return mission, None, questions or ["no he encontrado ninguna tarea en la petición: di qué vehículo, "
                                            "qué hace y dónde (un punto marcado o el lugar)"]
    new = apply(reply, mission, questions)
    return new, steps(text, new, f"{record['provider']} · {record['model']}", questions), questions
