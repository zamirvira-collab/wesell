"""Public site selection. Session and authorization logic stay in Flask."""
from flask import request


def is_travelers():
    host = request.host.split(":", 1)[0].lower().rstrip(".")
    return host in {"travelers.gowesell.com", "www.travelers.gowesell.com"}
