"""
Role checks shared by views and services (TDD §6).

Roles are the Django groups created by routebook migration 0002.
Views check them to answer 403 early; services check them again so a
service can never be called by the wrong role, whatever the caller.
"""

SUPERVISOR_GROUP = "Supervisor"
DRIVER_GROUP = "Driver"


def _in_group(user, name):
    return bool(
        user
        and user.is_authenticated
        and user.is_active
        and user.pk is not None
        and user.groups.filter(name=name).exists()
    )


def is_supervisor(user):
    return _in_group(user, SUPERVISOR_GROUP)


def is_driver(user):
    return _in_group(user, DRIVER_GROUP)


def can_view_day(user, day):
    """Supervisors see every day; a driver sees only the days assigned to them."""
    return is_supervisor(user) or (is_driver(user) and day.driver_id == user.pk)
