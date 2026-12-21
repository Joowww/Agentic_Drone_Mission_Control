"""Operator console behind the home page: runs the steps of the demo on this computer, one at a time.

It is only active when the viewer starts with ``--console``; otherwise the viewer stays read-only. Every step is a
fixed command run without a shell, and the operator's text travels as a single argument.

- Approvals stay human and one per vehicle: each one carries the operator's own statement and goes through
  ``supervisor approve``, exactly as when typed in a terminal.
- The flight starts only through ``tools/demo_integrada.sh fly``. That script refuses to start until every vehicle of
  the execution has its approval.
- Sending to Opik is opt-in for each flight.
- Credentials are read from ``~/.config/tfg`` at call time and handed to the child process only. They are never
  returned, logged or written.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.request

from mission_control.interfaces.web.live import Telemetry
from mission_control.planner import agents as planner_agents, geocode, mission as planner_mission
from mission_control.planner import separation as planner_separation, store as planner_store
from mission_control.planner import airspace as planner_airspace
from mission_control.planner import terrain as planner_terrain
from mission_control.tracing.export.opik_bridge import WORKSPACE as OPIK_WORKSPACE
from mission_control.paths import PROJECT_ROOT

ROOT = PROJECT_ROOT
PY = str(ROOT / ".venv" / "bin" / "python")
HOME = Path.home()
SUP_OUT = Path(os.environ.get("TFG_SUPERVISOR_OUT", HOME / "tfg-supervisor-runs" / "out"))
RUNS_OUT = Path(os.environ.get("OUT", HOME / "tfg-multivehicle-demo-runs"))
SCENARIOS = {
    "sitl_joint_native_v1": {"label": "Zona de pruebas · 2 drones y 1 rover",
                             "path": ROOT / "multiagent" / "fixtures" / "supervisor" / "sitl_joint_native.scenario.json",
                             "simulators": ["sitl"]},
    "swarm_4d_s2_gazebo": {"label": "Flota Gazebo · 4 drones y 1 rover",
                           "path": Path(os.environ.get("TFG_GAZEBO_SCENARIO", HOME / "tfg-supervisor-runs" / "scenarios" /
                                                       "gazebo_4d_s2" / "swarm_4d_s2_gazebo.scenario.json")),
                           "simulators": ["gazebo", "gazebo-gui", "sitl"]},
}
DEFAULT_SCENARIO = "sitl_joint_native_v1"
SIMULATORS = {"sitl": "ArduPilot SITL", "gazebo": "Gazebo sin ventana", "gazebo-gui": "Gazebo con ventana"}
CREDENTIALS = HOME / ".config" / "tfg"
OLLAMA = "http://127.0.0.1:11435"
HERMES_PROFILES = {"ollama-local": "tfg-monitor-local", "aida-qwen": "tfg-monitor-aida", "eetac": "tfg-monitor-eetac"}
SITL_CONTAINER = "tfg-multivehicle-sitl"
GAZEBO_CONTAINER = "tfg-ardupilot-gazebo"
CAGE = "33x72x15"
EETAC_OPT_IN = "raonador.upc.edu"
MIN_STATEMENT = 20

MODELS = {
    "ollama-local": {"label": "Local · Qwen3 4B (Ollama)", "credential": None},
    "aida-qwen": {"label": "AIDA · Qwen", "credential": ("AIDA_TOKEN", "aida_token")},
    # eetac-llm serves 32k tokens of context and Hermes needs 64k for tool use: it plans, but cannot chat
    "eetac": {"label": "EETAC · eetac-llm", "credential": ("EETAC_API_KEY", "eetac_api_key"), "chat": False},
}
PRESETS = [
    {"label": "Vehículos disponibles", "text": "¿Qué vehículos tienes disponibles para una misión?"},
    {"label": "Inspección con dos drones y un rover",
     "text": "Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y "
             "el rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver "
             "al origen."},
]
MISSION_ID = re.compile(r"^SUP-[0-9TZ]+-[0-9a-f]{10}$")
UPLOAD_ID = re.compile(r"^IMP-[0-9a-f]{12}$")
PLAN_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,80}\.plan$")
MAX_PLANS, MAX_PLAN_BYTES = 8, 1_000_000
EXECUTION_ID = re.compile(r"^EXE-[0-9a-f]{12}$")
OPERATOR = re.compile(r"^[a-z][a-z0-9_.-]{1,31}$")


class ConsoleError(Exception):
    """A request the console refuses; the message is shown to the operator as is."""

    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


@dataclass
class Job:
    id: str
    kind: str
    title: str
    started: float = field(default_factory=time.time)
    ended: float | None = None
    code: int | None = None
    lines: list[str] = field(default_factory=list)
    result: dict = field(default_factory=dict)

    def view(self, tail: int = 400) -> dict:
        return {"id": self.id, "kind": self.kind, "title": self.title, "running": self.ended is None,
                "code": self.code, "started": _iso(self.started), "ended": _iso(self.ended),
                "seconds": round((self.ended or time.time()) - self.started, 1), "log": self.lines[-tail:],
                "result": self.result}


def _iso(t):
    return None if t is None else datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Console:
    def __init__(self, runner=None):
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.runner = runner or self._popen
        self.live = Telemetry(RUNS_OUT / "telemetry")

    # ------------------------------------------------------------------ state
    def status(self) -> dict:
        return {
            "ollama": _ollama(),
            "hermes": shutil.which("hermes") is not None,
            "models": [{"id": k, "label": v["label"], "credential": _has_credential(k), "chat": v.get("chat", True)}
                       for k, v in MODELS.items()],
            "opik": _has_opik(),
            "opik_url": f"https://www.comet.com/opik/{OPIK_WORKSPACE}/projects",
            "sitl": _container_running(SITL_CONTAINER),
            "presets": PRESETS,
            "scenarios": [{"id": k, "label": v["label"], "available": v["path"].is_file(), "simulators": v["simulators"]}
                          for k, v in SCENARIOS.items()],
            "simulators": SIMULATORS,
            "gazebo": _container_running(GAZEBO_CONTAINER),
            "busy": self._running() is not None and self._running().view(tail=0),
            "operator": os.environ.get("USER", "operador"),
        }

    def missions(self, limit: int = 8, executions: bool = False) -> list[dict]:
        dirs = sorted((d for d in SUP_OUT.glob("SUP-*") if MISSION_ID.match(d.name)), reverse=True)[:limit]
        out = [self._summary(d) for d in dirs]
        if executions:
            for m in out:
                m["executions"] = _executions(m["mission_id"])
        return out

    def mission(self, mission_id: str, execution_id: str | None = None) -> dict:
        d = self._mission_dir(mission_id)
        view = self._summary(d)
        view["plan_check"] = self._last_plan_check(mission_id)
        if execution_id:
            if not EXECUTION_ID.match(execution_id):
                raise ConsoleError("Identificador de ejecución no válido.")
            work = self._work_dir(d, execution_id)
            view["execution_id"] = execution_id
            view["prepared"] = work.is_dir()
            for v in view["vehicles"]:
                v["approval"] = _approval(work, v["vehicle_id"], execution_id) if work.is_dir() else None
            view["ready_to_fly"] = view["prepared"] and all(v["approval"] and not v["approval"]["expired"]
                                                            for v in view["vehicles"])
            view["run"] = _run_result(view["mission_id"], execution_id)
        return view

    def opik_export(self, mission_id: str, execution_id: str) -> dict:
        """Writes the exact bodies Opik would receive for this run (traces, spans and scores) without sending them;
        the operator downloads the file and can import it by hand. Sending stays the opt-in box of the flight."""
        self._mission_dir(mission_id)
        if not EXECUTION_ID.match(execution_id or ""):
            raise ConsoleError("Identificador de ejecución no válido.")
        out = _opik_exports() / f"{execution_id}.json"
        argv = [PY, "-m", "mission_control.tracing.export.opik_run", "dry-run", mission_id, execution_id, "--out", str(out)]
        return self._start("opik_export", "Exportación para Opik (sin enviar)", argv,
                           finish=lambda job: job.result.update(execution_id=execution_id, ready=out.is_file()))

    def opik_file(self, execution_id: str) -> bytes:
        if not EXECUTION_ID.match(execution_id or ""):
            raise ConsoleError("Identificador de ejecución no válido.")
        f = _opik_exports() / f"{execution_id}.json"
        if not f.is_file():
            raise ConsoleError("Todavía no hay exportación de esta ejecución.", 404)
        return f.read_bytes()

    def telemetry(self, execution_id: str) -> dict:
        if not EXECUTION_ID.match(execution_id or ""):
            raise ConsoleError("Identificador de ejecución no válido.")
        return self.live.view(execution_id)

    def job(self, job_id: str) -> dict:
        if job_id not in self.jobs:
            raise ConsoleError("No existe esa tarea.", 404)
        return self.jobs[job_id].view()

    @staticmethod
    def new_execution_id() -> str:
        return "EXE-" + secrets.token_hex(6)

    # ---------------------------------------------------------------- actions
    def start_ollama(self) -> dict:
        return self._start("ollama", "Arrancar el modelo local",
                           [str(ROOT / "deploy" / "hermes_local_demo" / "ollama_demo_instance.sh"), "start"])

    def chat(self, text: str, model: str, session: str | None = None, vpn: bool = False,
             scenario: str | None = None) -> dict:
        text = _text(text)
        if not MODELS.get(model, {}).get("chat", True):
            raise ConsoleError(f"{MODELS[model]['label']} no puede conversar con Hermes (32k de contexto, Hermes pide 64k): "
                               "usa «Planificar sin conversación».")
        env = self._model_env(model, vpn, scenario)
        argv = ["hermes", "-p", HERMES_PROFILES[model], "chat", "-q", text, "--oneshot", "-Q"]
        if session:
            if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", session):
                raise ConsoleError("Sesión de Hermes no válida.")
            argv += ["--resume", session]
        before = {d.name for d in SUP_OUT.glob("SUP-*")}
        return self._start("chat", "Hermes", argv, env=env, cwd=HOME,
                           finish=lambda job: self._after_chat(job, before))

    def plan(self, text: str, model: str, vpn: bool = False, scenario: str | None = None) -> dict:
        text = _text(text)
        argv = [PY, "-m", "mission_control", "supervisor", "plan", "--scenario", str(_scenario(scenario)["path"]),
                "--out", str(SUP_OUT), "--llm-intent", "--text", text]
        return self._start("plan", "Planificar sin Hermes", argv, env=self._model_env(model, vpn, scenario),
                           finish=self._after_plan)

    def plan_check(self, mission_id: str) -> dict:
        d = self._mission_dir(mission_id)
        plans = sorted(str(p) for p in (d / "plans").glob("drone_*.plan"))
        if not plans:
            raise ConsoleError("Esta misión no tiene planes de dron.")
        return self._start("plan_check", "Comprobar los planes para el DroneLab",
                           [PY, "-m", "mission_control", "plan-check", *plans, "--cage", CAGE],
                           finish=lambda job: job.result.update(mission_id=mission_id, verdict=_verdict(job.lines)))

    def prepare(self, mission_id: str, execution_id: str) -> dict:
        """The execution folder the approvals are written to (the same copy demo.sh makes)."""
        d = self._mission_dir(mission_id)
        if not EXECUTION_ID.match(execution_id):
            raise ConsoleError("Identificador de ejecución no válido.")
        work = self._work_dir(d, execution_id)
        if not work.is_dir():
            work.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(d, work)
            for f in (work / "approvals").glob("*.approval.json"):   # approvals of other executions never travel
                if ((_load(f).get("session") or {}).get("session_id")) != execution_id:
                    f.unlink()
        return self.mission(mission_id, execution_id)

    def approve(self, mission_id: str, execution_id: str, vehicle: str, operator: str, statement: str) -> dict:
        view = self.mission(mission_id, execution_id)
        if not view["prepared"]:
            raise ConsoleError("Prepara antes la ejecución.")
        if vehicle not in {v["vehicle_id"] for v in view["vehicles"]}:
            raise ConsoleError("Ese vehículo no forma parte de la misión.")
        if not OPERATOR.match(operator or ""):
            raise ConsoleError("Nombre de operador no válido (minúsculas, sin espacios).")
        statement = " ".join((statement or "").split())
        if len(statement) < MIN_STATEMENT:
            raise ConsoleError(f"Escribe qué has revisado de este plan (mínimo {MIN_STATEMENT} caracteres).")
        work = self._work_dir(self._mission_dir(mission_id), execution_id)
        argv = [PY, "-m", "mission_control", "supervisor", "approve", "--mode", "OPERATIONAL", "--mission", str(work),
                "--vehicle", vehicle, "--operator", operator, "--session", execution_id, "--valid-minutes", "30",
                "--statement", statement]
        return self._start("approve", f"Aprobación de {vehicle}", argv,
                           finish=lambda job: job.result.update(vehicle=vehicle))

    def fly(self, mission_id: str, execution_id: str, operator: str, opik: bool, simulator: str = "sitl") -> dict:
        view = self.mission(mission_id, execution_id)
        if simulator not in view["simulators"]:
            raise ConsoleError("Esta misión no se puede volar con ese simulador.")
        if simulator != "sitl" and not _container_running(GAZEBO_CONTAINER):
            raise ConsoleError("El contenedor de Gazebo no está en marcha.", 409)
        if not view["ready_to_fly"]:
            raise ConsoleError("Falta la aprobación de algún vehículo.", 409)
        if not OPERATOR.match(operator or ""):
            raise ConsoleError("Nombre de operador no válido (minúsculas, sin espacios).")
        argv = ["bash", str(ROOT / "tools" / "demo_integrada.sh"), "fly", str(self._mission_dir(mission_id))]
        if opik:
            argv.append("--opik")
        env = {**os.environ, "EXECUTION_ID": execution_id, "OPERATOR": operator, "SIMULATOR": simulator}
        return self._start("fly", f"Vuelo en {SIMULATORS[simulator]}", argv, env=env,
                           finish=lambda job: job.result.update(_flight_result(job.lines), opik=opik, simulator=simulator))

    def import_check(self, files) -> dict:
        """Keeps the operator's .plan files and says, for each, whether that exact file already has an approval.

        An approval belongs to one execution and expires; it is only offered again when every file is covered by
        approvals of the SAME execution that are still valid. Nothing is planned, approved or started here."""
        if not isinstance(files, list) or not 0 < len(files) <= MAX_PLANS:
            raise ConsoleError(f"Elige entre 1 y {MAX_PLANS} archivos .plan.")
        upload = "IMP-" + secrets.token_hex(6)
        folder = _imports() / upload
        checked, names = [], set()
        for f in files:
            name, text = (f or {}).get("name"), (f or {}).get("text")
            if not isinstance(name, str) or not PLAN_NAME.match(name) or name in names:
                raise ConsoleError(f"Nombre de archivo no válido: {name!r} (solo .plan, sin repetir).")
            if not isinstance(text, str) or len(text.encode()) > MAX_PLAN_BYTES:
                raise ConsoleError(f"{name}: archivo vacío o demasiado grande.")
            try:
                doc = json.loads(text)
            except ValueError:
                raise ConsoleError(f"{name}: no es un JSON válido.") from None
            if not isinstance(doc, dict) or doc.get("fileType") != "Plan":
                raise ConsoleError(f"{name}: no es un plan de QGroundControl (fileType Plan).")
            names.add(name)
            raw = text.encode()
            checked.append({"name": name, "raw": raw, "sha256": hashlib.sha256(raw).hexdigest()})
        folder.mkdir(parents=True)
        for c in checked:
            (folder / c["name"]).write_bytes(c.pop("raw"))
        now = datetime.now(timezone.utc)
        known = _approvals_by_plan()
        for c in checked:
            c["approvals"] = known.get(c["sha256"], [])
        common = None
        for c in checked:
            valid = {(a["mission_id"], a["execution_id"]) for a in c["approvals"] if a["valid_until"] > now.isoformat()}
            common = valid if common is None else common & valid
        authorized = None
        if common:
            mid, exe = sorted(common)[-1]
            if (SUP_OUT / mid / "manifest.json").is_file():
                until = min(a["valid_until"] for c in checked for a in c["approvals"]
                            if (a["mission_id"], a["execution_id"]) == (mid, exe))
                authorized = {"mission_id": mid, "execution_id": exe, "valid_until": until}
        return {"upload": upload, "files": checked, "authorized": authorized}

    def import_plans(self, upload: str, scenario: str | None = None) -> dict:
        if not UPLOAD_ID.match(upload or "") or not (_imports() / upload).is_dir():
            raise ConsoleError("No existe esa importación.", 404)
        plans = sorted((_imports() / upload).glob("*.plan"))
        argv = [PY, "-m", "mission_control", "supervisor", "plan", "--scenario", str(_scenario(scenario)["path"]),
                "--out", str(SUP_OUT)]
        for p in plans:
            argv += ["--qgc-plan", str(p)]
        return self._start("import", "Importar los .plan", argv, finish=self._after_import)

    @staticmethod
    def _after_import(job):
        Console._after_plan(job)
        text = "\n".join(job.lines)
        try:
            out = json.loads(text[text.find("{"):])
        except ValueError:
            out = {}
        reasons = [r if isinstance(r, str) else (r.get("detail") or r.get("kind") or str(r))
                   for r in (out.get("reasons") or []) + (out.get("findings") or [])]
        job.result.update(status=out.get("status"), reasons=reasons[:8])

    # --------------------------------------------------------------- planner
    @staticmethod
    def planner_place(text: str) -> list[dict]:
        try:
            return geocode.search(text)
        except ValueError as exc:
            raise ConsoleError(str(exc)) from None
        except OSError:
            raise ConsoleError("No se puede buscar el lugar sin internet: escribe sus coordenadas (lat, lon).", 503) from None

    @staticmethod
    def planner_check(mission) -> dict:
        """Routes, times, warnings and separation of a mission as it is drawn; nothing is saved."""
        try:
            summary = planner_mission.summary(mission)
            routes = {v["id"]: [list(p) for p in planner_mission.geo_route(mission, v)] for v in mission["vehicles"]}
            times = {v["id"]: [round(t[0], 1) for t in planner_mission.timeline(v, planner_mission.route(mission, v))]
                     for v in mission["vehicles"]}
            return {"ok": True, "summary": summary, "routes": routes, "times": times,
                    "separation": planner_separation.check(mission), "steps": planner_agents.steps("", mission)}
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            return {"ok": False, "error": str(exc)}

    @staticmethod
    def planner_terrain(mission) -> dict:
        """Ground and obstacles under each drone route (ICGC); needs internet, nothing is saved."""
        try:
            return planner_terrain.check(mission)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            return {"ok": False, "error": str(exc)}

    @staticmethod
    def planner_airspace(mission) -> dict:
        """ENAIRE UAS zones crossed by each drone route; needs internet, nothing is saved."""
        try:
            return planner_airspace.check(mission)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            return {"ok": False, "error": str(exc)}

    @staticmethod
    def planner_save(mission, mission_id: str | None = None) -> dict:
        """Saves a new version and its .plan files; refused while two vehicles meet at the same moment."""
        check = Console.planner_check(mission)
        if not check["ok"]:
            raise ConsoleError(check["error"])
        if check["separation"]["conflicts"]:
            raise ConsoleError("Hay vehículos que coinciden en el mismo sitio a la vez: corrígelo antes de exportar.", 409)
        try:
            mission_id, version = planner_store.save(mission, mission_id)
            folder, files = planner_store.write_plans(mission_id, version)
        except (ValueError, FileNotFoundError) as exc:
            raise ConsoleError(str(exc)) from None
        return {"id": mission_id, "version": version, "folder": str(folder), "files": files}

    @staticmethod
    def planner_missions() -> list[dict]:
        return planner_store.listing()

    @staticmethod
    def planner_mission(mission_id: str, version: int | None = None) -> dict:
        try:
            mission, version = planner_store.load(mission_id, version)
        except (ValueError, FileNotFoundError):
            raise ConsoleError("No existe esa misión.", 404) from None
        return {"id": mission_id, "version": version, "versions": planner_store.versions(mission_id),
                "mission": mission}

    def planner_chat(self, text: str, model: str, vpn: bool, mission) -> dict:
        """One model call in its own process; the result is the edited mission and the agents' steps."""
        text = _text(text)
        if not isinstance(mission, dict):
            raise ConsoleError("Falta la misión.")
        if model == "ollama-local" and not _ollama()["up"]:
            raise ConsoleError("El modelo local no está en marcha (Ollama parado). Arráncalo con el botón "
                               "«Arrancar» de «Misiones en simulación» o elige AIDA o EETAC.", 409)
        work = SUP_OUT.parent / "planner-chat"
        work.mkdir(parents=True, exist_ok=True)
        path = work / f"{secrets.token_hex(6)}.json"
        path.write_text(json.dumps(mission, ensure_ascii=False))
        argv = [PY, "-m", "mission_control.planner", "chat", "--mission", str(path), "--text", text]

        def finish(job):
            path.unlink(missing_ok=True)
            out = next((ln for ln in reversed(job.lines) if ln.startswith("{")), "{}")
            try:
                job.result.update(json.loads(out))
            except ValueError:
                job.result.update(ok=False, error="respuesta ilegible")
        return self._start("planner_chat", "Supervisor del Planner", argv, env=self._model_env(model, vpn), finish=finish)

    # --------------------------------------------------------------- helpers
    def _running(self) -> Job | None:
        return next((j for j in self.jobs.values() if j.ended is None), None)

    def _start(self, kind, title, argv, *, env=None, cwd=None, finish=None) -> dict:
        with self.lock:
            if self._running():
                raise ConsoleError("Hay otra tarea en marcha; espera a que termine.", 409)
            job = Job(id=secrets.token_hex(4), kind=kind, title=title)
            self.jobs[job.id] = job
        threading.Thread(target=self._run, args=(job, argv, env, cwd or ROOT, finish), daemon=True).start()
        return job.view()

    def _run(self, job, argv, env, cwd, finish):
        try:
            job.code = self.runner(argv, env or os.environ.copy(), cwd, job.lines.append)
            if finish:
                finish(job)
        except Exception as exc:  # noqa: BLE001 - shown to the operator, never raised into the server
            job.lines.append(f"[consola] {type(exc).__name__}: {exc}")
            job.code = job.code if job.code is not None else -1
        finally:
            job.ended = time.time()

    @staticmethod
    def _popen(argv, env, cwd, emit) -> int:
        proc = subprocess.Popen(argv, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,  # noqa: S603
                                stdin=subprocess.DEVNULL, text=True, bufsize=1)
        for line in proc.stdout:
            emit(line.rstrip("\n"))
        return proc.wait()

    def _model_env(self, model: str, vpn: bool, scenario: str | None = None) -> dict:
        if model not in MODELS:
            raise ConsoleError("Modelo no válido.")
        env = {**os.environ, "TFG_LLM_PROVIDER": model, "TFG_OLLAMA_BASE_URL": OLLAMA,
               "TFG_SUPERVISOR_SCENARIO": str(_scenario(scenario)["path"])}
        cred = MODELS[model]["credential"]
        if cred:
            var, name = cred
            path = CREDENTIALS / name
            if not path.is_file():
                raise ConsoleError(f"No hay credencial de {MODELS[model]['label']} en ~/.config/tfg/{name}.")
            env[var] = path.read_text().strip()
        if model == "eetac":
            if not vpn:
                raise ConsoleError("EETAC solo responde por HTTP: confirma que estás conectado a la VPN UPCLink.")
            env["EETAC_ALLOW_HTTP_OVER_VPN"] = EETAC_OPT_IN
        return env

    def _after_chat(self, job, before):
        session = next((ln.split(":", 1)[1].strip() for ln in job.lines if ln.startswith("session_id:")), None)
        job.lines[:] = [ln for ln in job.lines if not ln.startswith("session_id:")]
        new = sorted(d.name for d in SUP_OUT.glob("SUP-*") if d.name not in before and MISSION_ID.match(d.name))
        job.result.update(session=session, reply="\n".join(job.lines).strip(), mission_id=new[-1] if new else None)

    @staticmethod
    def _after_plan(job):
        text = "\n".join(job.lines)
        start = text.find("{")
        try:
            out = json.loads(text[start:]) if start >= 0 else {}
        except ValueError:
            out = {}
        mission_dir = out.get("mission_dir")
        job.result.update(mission_id=Path(mission_dir).name if mission_dir else None)

    def _last_plan_check(self, mission_id):
        done = [j for j in self.jobs.values() if j.kind == "plan_check" and j.ended and
                j.result.get("mission_id") == mission_id]
        return done[-1].result.get("verdict") if done else None

    @staticmethod
    def _mission_dir(mission_id: str) -> Path:
        if not MISSION_ID.match(mission_id or "") or not (SUP_OUT / mission_id / "manifest.json").is_file():
            raise ConsoleError("No existe esa misión.", 404)
        return SUP_OUT / mission_id

    @staticmethod
    def _work_dir(mission_dir: Path, execution_id: str) -> Path:
        mid = _load(mission_dir / "manifest.json").get("mission_id", mission_dir.name)
        return RUNS_OUT / "missions" / f"{mid}__{execution_id}"

    @staticmethod
    def _summary(d: Path) -> dict:
        m = _load(d / "manifest.json")
        vehicles = []
        for v in m.get("vehicles", []):
            vehicles.append({"vehicle_id": v["vehicle_id"], "role": v.get("role"), "validation": v.get("validation"),
                             **_plan_summary(d / (v.get("plan") or {}).get("path", ""))})
        req = _load(d / "request.json")
        prov = req.get("intent_provenance") or {}
        dec = _load(d / "decisions.json")
        dec = dec if isinstance(dec, list) else dec.get("decisions", []) if isinstance(dec, dict) else []
        inferred = [{"field": x.get("field"), "value": x.get("value")} for x in dec
                    if isinstance(x, dict) and x.get("decision") == "MODEL_INFERRED"]
        sc = SCENARIOS.get(m.get("scenario_id"))
        return {"mission_id": d.name, "created": _when(d.name), "request": req.get("text"),
                "inferred": inferred,
                "scenario": sc["label"] if sc else m.get("scenario_id"), "simulators": sc["simulators"] if sc else ["sitl"],
                "model": prov.get("provider"),
                "vehicles": vehicles}


# ------------------------------------------------------------------------------------------------ small readers
def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _when(mission_id: str) -> str | None:
    m = re.match(r"SUP-(\d{8})T(\d{6})Z", mission_id)
    if not m:
        return None
    d, t = m.groups()
    return f"{d[:4]}-{d[4:6]}-{d[6:]} {t[:2]}:{t[2:4]}:{t[4:]} UTC"


def _plan_summary(path: Path) -> dict:
    items = (_load(path).get("mission") or {}).get("items") or []
    cmds = [i.get("command") for i in items]
    alts = sorted({i["params"][6] for i in items if i.get("command") in (16, 22) and len(i.get("params", [])) > 6})
    speeds = [i["params"][1] for i in items if i.get("command") == 178 and len(i.get("params", [])) > 1]
    home = (_load(path).get("mission") or {}).get("plannedHomePosition") or []
    route = [[i["params"][4], i["params"][5], i["params"][6], i.get("command")] for i in items
             if i.get("command") in (16, 21, 22) and len(i.get("params", [])) > 6
             and i["params"][4] is not None and i["params"][5] is not None]
    return {"waypoints": cmds.count(16), "takeoff": 22 in cmds, "land": 21 in cmds,
            "altitudes_m": alts, "speed_mps": speeds[0] if speeds else None,
            "home": home[:2] if len(home) >= 2 else None, "route": route}


def _approval(work: Path, vehicle: str, execution_id: str) -> dict | None:
    rec = _load(work / "approvals" / f"{vehicle}.approval.json")
    if (rec.get("schema") != "tfg.multiagent.plan-approval/1" or rec.get("source") != "OPERATOR_CLI"
            or (rec.get("session") or {}).get("session_id") != execution_id):
        return None
    ends = [t for t in (rec.get("expires_at_utc"), (rec.get("session") or {}).get("expires_at_utc")) if t]
    expires = min(ends) if ends else None
    return {"operator": (rec.get("approved_by") or {}).get("id"), "statement": rec.get("statement"),
            "at": rec.get("approved_at_utc"), "expires": expires,
            "expired": bool(expires) and _parse(expires) <= datetime.now(timezone.utc)}


def _parse(iso: str) -> datetime:
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _scenario(scenario_id: str | None) -> dict:
    sc = SCENARIOS.get(scenario_id or DEFAULT_SCENARIO)
    if sc is None:
        raise ConsoleError("Escenario no válido.")
    if not sc["path"].is_file():
        raise ConsoleError(f"No se encuentra el escenario {sc['label']}.")
    return sc


def _imports() -> Path:
    return SUP_OUT.parent / "imports"


def _executions(mission_id: str) -> list[dict]:
    """Every execution prepared for this mission (newest first), with its flight result when there is one."""
    out = []
    for work in sorted((RUNS_OUT / "missions").glob(f"{mission_id}__EXE-*"), key=lambda p: p.stat().st_mtime, reverse=True):
        exe = work.name.split("__", 1)[1]
        if not EXECUTION_ID.match(exe):
            continue
        approved = sorted(f.name.split(".")[0] for f in (work / "approvals").glob("*.approval.json")
                          if _approval(work, f.name.split(".")[0], exe))
        out.append({"execution_id": exe, "approved": approved, "run": _run_result(mission_id, exe)})
    return out


def _run_result(mission_id: str, execution_id: str) -> dict | None:
    rep = _load(RUNS_OUT / "runs" / f"{mission_id}__{execution_id}.verify.json")
    if not rep:
        return None
    checks = rep.get("checks") or []
    return {"run": rep.get("run"), "global": rep.get("global"), "verified": bool(rep.get("verified")),
            "ok": sum(1 for c in checks if c.get("ok")), "total": len(checks)}


def _approvals_by_plan() -> dict[str, list[dict]]:
    """plan sha256 -> the operator approvals recorded for that exact .plan, in any execution."""
    out: dict[str, list[dict]] = {}
    for f in (RUNS_OUT / "missions").glob("SUP-*__EXE-*/approvals/*.approval.json"):
        rec = _load(f)
        exe = (rec.get("session") or {}).get("session_id")
        if rec.get("schema") != "tfg.multiagent.plan-approval/1" or rec.get("source") != "OPERATOR_CLI" or not exe:
            continue
        ends = [t for t in (rec.get("expires_at_utc"), (rec.get("session") or {}).get("expires_at_utc")) if t]
        out.setdefault(rec.get("plan_sha256"), []).append({
            "mission_id": rec.get("mission_id"), "execution_id": exe, "vehicle_id": rec.get("vehicle_id"),
            "operator": (rec.get("approved_by") or {}).get("id"), "valid_until": min(ends) if ends else ""})
    return out


def _verdict(lines: list[str]) -> str | None:
    return next((ln.split(":", 1)[1].split("(")[0].strip() for ln in lines if ln.startswith("Veredicto:")), None)


def _flight_result(lines: list[str]) -> dict:
    out = {}
    for ln in lines:
        if ln.startswith("verify:"):
            out["verify"] = ln.split(":", 1)[1].strip()
        elif ln.startswith("run:"):
            out["run"] = Path(ln.split(":", 1)[1].strip()).name
    return out


def _text(text: str) -> str:
    text = (text or "").strip()
    if not text:
        raise ConsoleError("Escribe una petición.")
    if len(text) > 2000:
        raise ConsoleError("La petición es demasiado larga (máximo 2000 caracteres).")
    return text


def _ollama() -> dict:
    try:
        with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=1.5) as r:  # noqa: S310 - fixed loopback URL
            return {"up": True, "models": [m["name"] for m in json.loads(r.read()).get("models", [])]}
    except (OSError, ValueError):
        return {"up": False, "models": []}


def _has_credential(model: str) -> bool | None:
    cred = MODELS[model]["credential"]
    return None if cred is None else (CREDENTIALS / cred[1]).is_file()


def _opik_exports() -> Path:
    return RUNS_OUT / "opik" / "exports"


def _has_opik() -> bool:
    return bool(os.environ.get("OPIK_API_KEY")) or (HOME / ".opik.config").is_file()


def _container_running(name: str) -> bool | None:
    try:
        out = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", name], capture_output=True,  # noqa: S603,S607
                             text=True, timeout=4)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() == "true" if out.returncode == 0 else False
