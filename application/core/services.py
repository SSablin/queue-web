from core.models import AuditLog


def record_audit_event(*, actor, action, obj, payload=None):
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        object_type=obj._meta.label_lower,
        object_id=str(obj.pk),
        payload=payload or {},
    )
