"""Prototype: attributable, verifiable authorization for a future policy promotion (NOT wired into any route).

A promotion request is a canonical JSON payload that names exactly what it authorizes (repository commit, files with
before/after hashes, patch hash, resulting policy values), when (issued/expires) and a single-use nonce. The operator
signs it with OpenSSH (`ssh-keygen -Y sign -n tfg-policy-promotion`) using a key the automation account cannot use
(hardware key with touch, or a passphrase-protected key that is not loaded in any agent). Verification uses
`ssh-keygen -Y verify` against an allowed_signers file.

Unlike the current declarations (`<PREFIX> <operator> <sha256>`), the signature cannot be built from the request:
knowing the scope is not enough, the private key is needed. What it does NOT give: protection against a process that
can rewrite this verifier, the allowed_signers file or the policy source itself. The root of trust (allowed_signers,
verifier) has to be checked at review time from a copy outside the automation's write domain.

    python -m tools.signed_policy_authorization verify <payload.json> <payload.json.sig> \
        --allowed-signers <file> --identity joelm [--ledger <dir>]
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

SCHEMA = 'tfg.policy-promotion-authorization/1'
NAMESPACE = 'tfg-policy-promotion'
MAX_VALIDITY_S = 24 * 3600
REQUIRED = {'schema', 'purpose', 'repository_commit', 'files', 'patch_sha256', 'policies_after',
            'issued_at_utc', 'expires_at_utc', 'nonce', 'operator'}


class AuthorizationRefused(ValueError):
    pass


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()


def _utc(text):
    value = datetime.fromisoformat(str(text).replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise AuthorizationRefused('TIME_WITHOUT_ZONE')
    return value


def verify(payload_bytes: bytes, signature: bytes, *, allowed_signers: Path, identity: str,
           now: datetime | None = None, ledger: Path | None = None) -> dict:
    """Return the payload only if the signature, the identity, the content and the validity window all hold.
    With a ledger, the nonce is consumed atomically (a second use is refused)."""
    now = now or datetime.now(timezone.utc)
    try:
        payload = json.loads(payload_bytes)
    except ValueError:
        raise AuthorizationRefused('PAYLOAD_NOT_JSON') from None
    if not isinstance(payload, dict) or canonical(payload) != payload_bytes:
        raise AuthorizationRefused('PAYLOAD_NOT_CANONICAL')
    if set(payload) != REQUIRED or payload['schema'] != SCHEMA:
        raise AuthorizationRefused('PAYLOAD_FIELDS')
    if payload['operator'] != identity:
        raise AuthorizationRefused('OPERATOR_IS_NOT_THE_SIGNER_IDENTITY')
    with tempfile.NamedTemporaryFile(prefix='tfg-sig-') as sig:
        sig.write(signature)
        sig.flush()
        r = subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', str(allowed_signers), '-I', identity,
                            '-n', NAMESPACE, '-s', sig.name], input=payload_bytes, capture_output=True, timeout=10)
    if r.returncode != 0:
        raise AuthorizationRefused('SIGNATURE_INVALID')
    issued, expires = _utc(payload['issued_at_utc']), _utc(payload['expires_at_utc'])
    if not issued < expires or (expires - issued).total_seconds() > MAX_VALIDITY_S:
        raise AuthorizationRefused('VALIDITY_WINDOW_INVALID')
    if not issued <= now < expires:
        raise AuthorizationRefused('EXPIRED_OR_NOT_YET_VALID')
    if ledger is not None:
        ledger.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(ledger / (hashlib.sha256(str(payload['nonce']).encode()).hexdigest() + '.json'),
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            raise AuthorizationRefused('NONCE_ALREADY_CONSUMED') from None
        with os.fdopen(fd, 'w') as f:
            json.dump({'consumed_at_utc': now.isoformat(), 'payload_sha256': hashlib.sha256(payload_bytes).hexdigest()}, f)
    return payload


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    v = sub.add_parser('verify')
    v.add_argument('payload', type=Path)
    v.add_argument('signature', type=Path)
    v.add_argument('--allowed-signers', type=Path, required=True)
    v.add_argument('--identity', required=True)
    v.add_argument('--ledger', type=Path)
    args = ap.parse_args(argv)
    try:
        out = verify(args.payload.read_bytes(), args.signature.read_bytes(), allowed_signers=args.allowed_signers,
                     identity=args.identity, ledger=args.ledger)
    except AuthorizationRefused as exc:
        print(json.dumps({'verified': False, 'reason': str(exc)}))
        return 1
    print(json.dumps({'verified': True, 'payload': out}, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
