"""Resume the exact agreement after the appropriate WE-SELL sign-in."""

import re
from secrets import token_urlsafe
from urllib.parse import urlsplit

from flask import abort, flash, g, redirect, render_template, request, session, url_for

DEALER_PENDING = "wesell_dealer_agreement_pending"
OWNER_PENDING = "wesell_owner_agreement_pending"
DEALER_DETAIL = "wesell_dealer_agreement"
DEALER_SIGN_IN = "wesell_dealer_agreement_sign_in"
OWNER_DETAIL = "owner_portal.wesell_agreements_detail"
OWNER_SIGN_IN = "owner_portal.login"


def agreement_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{32}", value) else None


def install_browser_routes(app, owner_portal, db, private):
    @app.get("/dealer/agreements/<identifier>/sign-in")
    def wesell_dealer_agreement_sign_in(identifier):
        if not agreement_id(identifier):
            abort(404)
        user = g.get("user")
        if user and user["role"] == "dealer":
            return private(redirect(url_for(DEALER_DETAIL, agreement_id=identifier), code=303))
        session[DEALER_PENDING] = identifier
        token = session.get("csrf")
        if not isinstance(token, str) or not token:
            token = session["csrf"] = token_urlsafe(32)
        return private(render_template("wesell/agreement_dealer_sign_in.html", token=token,
                                       identifier=identifier))

    @app.before_request
    def route_dealership_agreement():
        endpoint = request.endpoint
        if endpoint in {DEALER_DETAIL, "wesell_dealer_agreement_file"} and request.method in {"GET", "HEAD"}:
            identifier = agreement_id((request.view_args or {}).get("agreement_id"))
            user = g.get("user")
            if identifier and (not user or user["role"] != "dealer"):
                return private(redirect(url_for(DEALER_SIGN_IN, identifier=identifier), code=303))
        if endpoint == "login" and request.method == "POST":
            identifier = agreement_id(request.form.get("agreement_resume"))
            if identifier and identifier == session.get(DEALER_PENDING):
                g.wesell_dealer_agreement_resume = identifier

    @app.after_request
    def finish_dealership_agreement_sign_in(response):
        identifier = g.get("wesell_dealer_agreement_resume")
        if not identifier or response.status_code >= 400:
            return response
        # The existing login clears the prior session on authentication success.
        # Use its authenticated account, then leave dealership access checks to the agreement view.
        if 300 <= response.status_code < 400 and not session.get(DEALER_PENDING) and session.get("uid"):
            user = db().execute("SELECT role FROM users WHERE id=?", (session["uid"],)).fetchone()
            if user and user["role"] == "dealer":
                return private(redirect(url_for(DEALER_DETAIL, agreement_id=identifier), code=303))
            flash("Sign in with the dealership account that received this agreement.", "error")
        return private(redirect(url_for(DEALER_SIGN_IN, identifier=identifier), code=303))

    @owner_portal.before_request
    def remember_owner_agreement():
        if request.endpoint == OWNER_SIGN_IN:
            g.wesell_owner_agreement_resume = agreement_id(session.get(OWNER_PENDING))

    @owner_portal.after_request
    def finish_owner_agreement_sign_in(response):
        endpoint = request.endpoint
        if 300 <= response.status_code < 400 and response.location:
            if endpoint == OWNER_DETAIL and request.method in {"GET", "HEAD"}:
                identifier = agreement_id((request.view_args or {}).get("agreement_id"))
                if identifier and urlsplit(response.location).path == url_for(OWNER_SIGN_IN):
                    session[OWNER_PENDING] = identifier
                    return private(response)
            if endpoint == OWNER_SIGN_IN and session.get("we_sell_owner") is True:
                identifier = g.get("wesell_owner_agreement_resume")
                if identifier:
                    session.pop(OWNER_PENDING, None)
                    return private(redirect(url_for(OWNER_DETAIL, agreement_id=identifier), code=303))
        return response
