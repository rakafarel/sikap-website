from fastapi import Request
from fastapi.responses import RedirectResponse
from werkzeug.security import generate_password_hash, check_password_hash


def require_role(request: Request, allowed_roles: tuple[str, ...]):
    if 'user_id' not in request.session:
        return RedirectResponse(url='/login', status_code=303)
    if request.session.get('role') not in allowed_roles:
        return RedirectResponse(url='/login', status_code=303)
    return None


__all__ = [
    "require_role",
    "generate_password_hash",
    "check_password_hash",
]