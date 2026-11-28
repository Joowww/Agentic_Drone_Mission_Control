"""Prototype signed promotion authorization: ephemeral keys only, nothing wired into a route."""
from datetime import datetime, timedelta, timezone
import shutil
import subprocess
import uuid

import pytest

from tools import signed_policy_authorization as sa

pytestmark = pytest.mark.skipif(shutil.which('ssh-keygen') is None, reason='ssh-keygen not installed')
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def keypair(tmp_path, name):
    key = tmp_path / name
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', name, '-f', str(key)], check=True)
    return key


def sign(key, data, namespace=sa.NAMESPACE):
    target = key.parent / ('payload-' + uuid.uuid4().hex)
    target.write_bytes(data)
    subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', namespace, str(target)], check=True,
                   capture_output=True)
    return (target.parent / (target.name + '.sig')).read_bytes()


def payload(**over):
    value = {'schema': sa.SCHEMA, 'purpose': 'PASSIVE_SCOPE_POLICY_ENABLED False -> True only',
             'repository_commit': 'a' * 40,
             'files': [{'path': 'tools/simulation_lifecycle.py', 'before_sha256': 'b' * 64, 'after_sha256': 'c' * 64}],
             'patch_sha256': 'd' * 64, 'policies_after': {'PASSIVE_SCOPE_POLICY_ENABLED': True},
             'issued_at_utc': NOW.isoformat(), 'expires_at_utc': (NOW + timedelta(hours=1)).isoformat(),
             'nonce': str(uuid.uuid4()), 'operator': 'joelm'}
    value.update(over)
    return sa.canonical(value)


@pytest.fixture
def signer(tmp_path):
    key = keypair(tmp_path, 'operator')
    allowed = tmp_path / 'allowed_signers'
    allowed.write_text('joelm namespaces="%s" %s' % (sa.NAMESPACE, (tmp_path / 'operator.pub').read_text()))
    return key, allowed


def test_valid_signature_verifies_once(signer, tmp_path):
    key, allowed = signer
    data = payload()
    sig = sign(key, data)
    out = sa.verify(data, sig, allowed_signers=allowed, identity='joelm', now=NOW, ledger=tmp_path / 'ledger')
    assert out['policies_after'] == {'PASSIVE_SCOPE_POLICY_ENABLED': True}
    with pytest.raises(sa.AuthorizationRefused, match='NONCE_ALREADY_CONSUMED'):
        sa.verify(data, sig, allowed_signers=allowed, identity='joelm', now=NOW, ledger=tmp_path / 'ledger')


def test_knowing_the_request_is_not_enough(signer, tmp_path):
    """The current-style phrase, built from the request hash, is not a signature."""
    import hashlib
    _, allowed = signer
    data = payload()
    phrase = ('AUTHORIZE_POLICY_PROMOTION joelm ' + hashlib.sha256(data).hexdigest()).encode()
    with pytest.raises(sa.AuthorizationRefused, match='SIGNATURE_INVALID'):
        sa.verify(data, phrase, allowed_signers=allowed, identity='joelm', now=NOW)


def test_another_key_or_identity_or_namespace_is_refused(signer, tmp_path):
    key, allowed = signer
    other = keypair(tmp_path, 'other')
    data = payload()
    for sig in (sign(other, data), sign(key, data, namespace='git')):
        with pytest.raises(sa.AuthorizationRefused, match='SIGNATURE_INVALID'):
            sa.verify(data, sig, allowed_signers=allowed, identity='joelm', now=NOW)
    with pytest.raises(sa.AuthorizationRefused, match='OPERATOR_IS_NOT_THE_SIGNER_IDENTITY'):
        sa.verify(data, sign(key, data), allowed_signers=allowed, identity='someone', now=NOW)


def test_any_change_to_the_signed_request_is_refused(signer):
    key, allowed = signer
    data = payload()
    sig = sign(key, data)
    altered = data.replace(b'"PASSIVE_SCOPE_POLICY_ENABLED":true', b'"PASSIVE_SCOPE_POLICY_ENABLED":false')
    assert altered != data
    with pytest.raises(sa.AuthorizationRefused, match='SIGNATURE_INVALID'):
        sa.verify(altered, sig, allowed_signers=allowed, identity='joelm', now=NOW)
    with pytest.raises(sa.AuthorizationRefused, match='PAYLOAD_NOT_CANONICAL'):
        sa.verify(data + b' ', sig, allowed_signers=allowed, identity='joelm', now=NOW)


@pytest.mark.parametrize('when,reason', [(NOW + timedelta(hours=2), 'EXPIRED_OR_NOT_YET_VALID'),
                                         (NOW - timedelta(seconds=1), 'EXPIRED_OR_NOT_YET_VALID')])
def test_validity_window_is_enforced(signer, when, reason):
    key, allowed = signer
    data = payload()
    with pytest.raises(sa.AuthorizationRefused, match=reason):
        sa.verify(data, sign(key, data), allowed_signers=allowed, identity='joelm', now=when)


def test_overlong_validity_is_refused(signer):
    key, allowed = signer
    data = payload(expires_at_utc=(NOW + timedelta(days=2)).isoformat())
    with pytest.raises(sa.AuthorizationRefused, match='VALIDITY_WINDOW_INVALID'):
        sa.verify(data, sign(key, data), allowed_signers=allowed, identity='joelm', now=NOW)
