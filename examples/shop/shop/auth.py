"""Roles and permission checks."""

from functools import wraps

from flask import abort, g

ROLES = {"customer": 0, "staff": 1, "owner": 9}


def role_required(role):
    """Allow the route only for users whose role is at least `role`."""

    def decorate(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if g.get("user") is None:
                abort(401)
            if ROLES[g.user["role"]] < ROLES[role]:
                abort(403)
            return view(*args, **kwargs)

        return wrapper

    return decorate


def is_owner(user):
    """The owner may do everything, including deleting other users."""
    return user["role"] == "owner"
