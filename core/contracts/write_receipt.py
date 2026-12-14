"""Value constructors for the opt-in, versioned command/read protocol."""

WRITE_SCHEMA = 'ledger.write.v1'
OBSERVATION_SCHEMA = 'ledger.read-observation.v1'


def scope(ledger, kind, identifier):
    return dict(ledger=ledger, target=dict(kind=kind, id=identifier))


def receipt(binding, intent, command, *, outcome, effect, execution_id=None,
            revision=None, invalidations=(), error=None):
    return dict(schema=WRITE_SCHEMA, **binding, intent_id=intent, command=command,
                outcome=outcome, effect=effect, execution_id=execution_id,
                revision=revision, invalidations=list(invalidations), error=error)


def observation(binding, revision, covers=()):
    return dict(schema=OBSERVATION_SCHEMA, **binding, revision=revision,
                disposition='present', covers=list(covers))


def coverage(result):
    return {name: result[name] for name in ('intent_id', 'command', 'execution_id', 'revision')}


def invalidation(domain, scope_id, revision):
    return dict(domain=domain, scope=scope_id, revision=revision)
