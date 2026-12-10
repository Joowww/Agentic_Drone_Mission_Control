"""Operator review and signing flow for tfg.operator-authorization/1.

    python -m operator_console review --mission DIR --action APPROVE_START --vehicle drone_01 \\
           --execution EXE-... [--plan-version N] [--valid-for 900] --out REVIEW_DIR
    python -m operator_console review --mission DIR --action HOLD|RELEASE --execution EXE-... [--target-nonce N] --out REVIEW_DIR
    python -m operator_console sign --review REVIEW_DIR --key /path/outside/the/project --operator-id ID --out FILE
    python -m operator_console keygen --out /path/outside/the/project      (encrypted, 0600; prints the PUBLIC entry)

``review`` writes what the operator must read (review.md) and the unsigned request (request.json) bound to the hash of
that text. ``sign`` shows the review again, refuses to run without an interactive terminal, asks the operator to type
the exact confirmation phrase and the key passphrase, and only then signs. Nothing is signed automatically.

The terminal check and the typed phrase protect against accidental signing; they are NOT a security boundary. The
boundary is key custody: a key readable by the executor's user is readable by its agents. While
``operator_auth.deployment_status()`` reports blockers, every envelope is marked EXPERIMENTAL and no consumer accepts it.
"""
from __future__ import annotations
from mission_control.paths import PROJECT_ROOT

import argparse
import base64
from datetime import datetime, timedelta, timezone
import getpass
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from mission_control.authorization import operator_auth as oa
from mission_control.execution.sitl_fleet import mission_fleet

ROOT = PROJECT_ROOT
CONSEQUENCES = {
    "APPROVE_START": ["Autoriza UN inicio de este vehículo, con este plan y este manifiesto, en esta ejecución.",
                      "Se consume al iniciar: no sirve para otra ejecución, otro manifiesto, otra versión ni otro vehículo.",
                      "No sustituye a la admisión en vivo, a las dependencias ni a los failsafes de ArduPilot.",
                      "Con una retención activa sobre el manifiesto, el inicio se rechaza igualmente."],
    "HOLD": ["Bloquea los NUEVOS inicios de este manifiesto en esta ejecución, para todos sus vehículos.",
             "No envía órdenes ni afecta a un vehículo que ya está ejecutando; no cambia los failsafes.",
             "Persiste entre procesos; solo una liberación firmada que nombre esta retención la retira."],
    "RELEASE": ["Retira la retención indicada (target_nonce). Los inicios vuelven a depender de sus propias aprobaciones.",
                "No aprueba nada por sí misma."],
}


def _sha_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def phrase(request: dict) -> str:
    return f"FIRMO {request['action']} {request['mission_id']} {request['manifest_sha256'][:12]}"


def build_review(mission_dir: Path, *, action: str, execution_id: str, plan_version: int = 1, vehicle_id: str | None = None,
                 target_nonce: str | None = None, valid_for_s: int = 900, statement: str = "") -> tuple[str, dict]:
    if action not in oa.ACTIONS or not 0 < valid_for_s <= oa.MAX_VALIDITY_S:
        raise ValueError("action / validity")
    mission_dir = Path(mission_dir)
    man = json.loads((mission_dir / "manifest.json").read_bytes())
    if action == "APPROVE_START":
        exp = oa.expected_start(man, vehicle_id, execution_id=execution_id, plan_version=plan_version)
        if exp is None:
            raise ValueError(f"{vehicle_id} not in the manifest")
        scope = exp["scope"]
    else:
        scope = {"kind": "MANIFEST"}
    if (action == "RELEASE") != bool(target_nonce):
        raise ValueError("a RELEASE names the nonce of the hold it releases, and only a RELEASE does")
    lines = [f"# Revisión de operador: {action}", "",
             f"- Misión: `{man['mission_id']}`", f"- Manifiesto (SHA-256 completo): `{man['manifest_sha256']}`",
             f"- Versión del plan: {plan_version}", f"- Ejecución: `{execution_id}`",
             f"- Validez solicitada: {valid_for_s} s desde la firma (máximo {oa.MAX_VALIDITY_S} s)"]
    vehicles = [v for v in man["vehicles"] if action != "APPROVE_START" or v["vehicle_id"] == vehicle_id]
    lines += ["", "## Vehículos y planes afectados", "",
              "| Vehículo | Clase | SYSID | Tarea | Plan | SHA-256 del plan | Validación |", "|---|---|---|---|---|---|---|"]
    for v in vehicles:
        b = mission_fleet(mission_dir).get(v["vehicle_id"], {})
        lines.append(f"| {v['vehicle_id']} | {v['vehicle_class']} | {b.get('sysid', '?')} | {v['task_id']} | {v['plan']['path']} | "
                     f"`{v['plan']['sha256']}` | {v.get('validation')} |")
        mission = json.loads((mission_dir / v["plan"]["path"]).read_bytes())["mission"]
        nav = [i for i in mission["items"] if i.get("command") in (16, 20, 21, 22)]
        lines.append(f"|  | ítems de navegación: {len(nav)}; último comando: {nav[-1]['command'] if nav else '—'}; "
                     f"home {mission['plannedHomePosition'][:2]} |  |  |  |  |  |")
    lines += ["", "## Restricciones", "", f"- Dependencias: {json.dumps(man.get('dependencies', []), ensure_ascii=False)}"]
    reg = mission_dir / "registry.json"
    if reg.exists():
        lines.append(f"- Registro de capacidades (SHA-256): `{hashlib.sha256(reg.read_bytes()).hexdigest()}`")
    lines += ["- Admisión en vivo, dependencias y failsafes de ArduPilot siguen aplicándose; esta firma no los sustituye.",
              "", "## Consecuencias", ""] + [f"- {c}" for c in CONSEQUENCES[action]]
    if target_nonce:
        lines.append(f"- Retención que se libera: `{target_nonce}`")
    status = oa.deployment_status()
    lines += ["", "## Estado de la habilitación", "",
              f"- Autorización operativa: **{status['operational_authorization']}**"] + [f"- Bloqueo: {b}" for b in status["blockers"]]
    if statement:
        lines += ["", "## Declaración", "", statement]
    text = "\n".join(lines) + "\n"
    request = {"contract_version": 1, "action": action, "mission_id": man["mission_id"], "execution_id": execution_id,
               "manifest_sha256": man["manifest_sha256"], "plan_version": plan_version, "scope": scope,
               "target_nonce": target_nonce, "statement": statement or f"{action} {man['mission_id']}",
               "review_sha256": _sha_text(text), "valid_for_s": valid_for_s}
    return text, request


def sign_request(request: dict, review_text: str, private_key: Ed25519PrivateKey, *, operator_id: str, confirmation: str,
                 now: datetime | None = None) -> dict:
    """The only place a signature is produced. ``confirmation`` must be the exact phrase the operator typed."""
    if confirmation != phrase(request):
        raise PermissionError("CONFIRMATION_PHRASE_MISMATCH: nothing signed")
    if _sha_text(review_text) != request["review_sha256"]:
        raise PermissionError("REVIEW_CHANGED_SINCE_REQUEST: nothing signed")
    now = now or datetime.now(timezone.utc)
    raw = private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    kid = oa.key_id(raw)
    payload = {k: v for k, v in request.items() if k != "valid_for_s"} | {
        "operator": {"id": operator_id, "key_id": kid}, "nonce": secrets.token_hex(32),
        "issued_at": oa.utc_ts(now), "expires_at": oa.utc_ts(now + timedelta(seconds=request["valid_for_s"]))}
    sig = private_key.sign(oa.canonical(payload))
    return {"schema": oa.SCHEMA, "payload": payload,
            "signature": {"alg": "Ed25519", "key_id": kid, "value": base64.b64encode(sig).decode()}}


def public_entry(private_or_public, *, operator_id: str, actions=oa.ACTIONS) -> dict:
    pub = private_or_public.public_key() if hasattr(private_or_public, "public_key") else private_or_public
    raw = pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return {"id": operator_id, "key_id": oa.key_id(raw), "public_key": base64.b64encode(raw).decode(), "actions": list(actions)}


def check_key_file(path: Path) -> None:
    path = Path(path).resolve()
    if ROOT in path.parents:
        raise PermissionError("KEY_INSIDE_PROJECT: private keys never live in the repository or its evidence")
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise PermissionError("KEY_FILE_PERMISSIONS: must be 0600 (no group or other access)")


def load_key(path: Path, passphrase: bytes) -> Ed25519PrivateKey:
    check_key_file(path)
    data = Path(path).read_bytes()
    try:
        serialization.load_pem_private_key(data, password=None)
        raise PermissionError("UNENCRYPTED_KEY: an operator key must be passphrase-protected")
    except TypeError:
        pass                                           # encrypted: a password is required, as expected
    key = serialization.load_pem_private_key(data, password=passphrase)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("NOT_AN_ED25519_KEY")
    return key


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("review")
    r.add_argument("--mission", type=Path, required=True)
    r.add_argument("--action", choices=oa.ACTIONS, required=True)
    r.add_argument("--execution", required=True)
    r.add_argument("--vehicle")
    r.add_argument("--plan-version", type=int, default=1)
    r.add_argument("--target-nonce")
    r.add_argument("--valid-for", type=int, default=900)
    r.add_argument("--statement", default="")
    r.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("sign")
    s.add_argument("--review", type=Path, required=True)
    s.add_argument("--key", type=Path, required=True)
    s.add_argument("--operator-id", required=True)
    s.add_argument("--out", type=Path, required=True)
    k = sub.add_parser("keygen")
    k.add_argument("--out", type=Path, required=True)
    k.add_argument("--operator-id", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "review":
        text, req = build_review(a.mission, action=a.action, execution_id=a.execution, plan_version=a.plan_version,
                                 vehicle_id=a.vehicle, target_nonce=a.target_nonce, valid_for_s=a.valid_for, statement=a.statement)
        a.out.mkdir(parents=True, exist_ok=False)
        (a.out / "review.md").write_text(text)
        (a.out / "request.json").write_text(json.dumps(req, indent=2, sort_keys=True))
        print(text)
        print(f"Para firmar: python -m operator_console sign --review {a.out} --key <clave> --operator-id <id> --out <fichero>")
        return 0
    if not sys.stdin.isatty():
        print("REFUSED: signing and key generation need an interactive terminal operated by a person", file=sys.stderr)
        return 3
    if a.cmd == "keygen":
        out = a.out.resolve()
        if ROOT in out.parents or out.exists():
            print("REFUSED: the key must not exist yet and must be outside the project", file=sys.stderr)
            return 3
        pw = getpass.getpass("Frase de paso de la clave: ").encode()
        if len(pw) < 12 or pw != getpass.getpass("Repítela: ").encode():
            print("REFUSED: passphrase too short or not repeated", file=sys.stderr)
            return 3
        key = Ed25519PrivateKey.generate()
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.BestAvailableEncryption(pw)))
        print(json.dumps(public_entry(key, operator_id=a.operator_id), indent=2))
        print("Añade SOLO esta entrada pública al almacén de confianza (fuera del proyecto, propiedad de otra cuenta).")
        return 0
    text = (a.review / "review.md").read_text()
    req = json.loads((a.review / "request.json").read_bytes())
    print(text)
    status = oa.deployment_status()
    if not status["enabled"]:
        print("MODO EXPERIMENTAL: la autorización operativa está DESHABILITADA en este equipo; ningún consumidor aceptará "
              "esta firma:\n  - " + "\n  - ".join(status["blockers"]))
    typed = input(f"Escribe exactamente «{phrase(req)}» para firmar (cualquier otra cosa cancela): ")
    if typed != phrase(req):
        print("Cancelado: no se ha firmado nada.")
        return 1
    key = load_key(a.key, getpass.getpass("Frase de paso: ").encode())
    env = sign_request(req, text, key, operator_id=a.operator_id, confirmation=typed)
    fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w") as f:
        json.dump(env, f, indent=2, sort_keys=True)
    print(f"Firmado: nonce {env['payload']['nonce']} · caduca {env['payload']['expires_at']}"
          + (" · EXPERIMENTAL" if not status["enabled"] else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
