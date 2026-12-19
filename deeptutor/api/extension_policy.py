"""Server-side release gate shared by campus extension APIs."""
from fastapi import HTTPException

from deeptutor.multi_user.campus import campus


def require_extensions():
    if campus():
        raise HTTPException(status_code=403, detail="Campus extensions disabled")
