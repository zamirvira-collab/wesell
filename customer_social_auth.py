import cars_agreements
from wesell_sites import is_travelers
from flask import render_template
import re
import secrets
import psycopg2

from contextlib import closing
from flask import (
    Blueprint, redirect, url_for, flash,
    session, current_app, request
)
from werkzeug.security import generate_password_hash
from social_auth import provider_client
from authlib.common.security import generate_token

customer_social = Blueprint(
    "customer_social", __name__
)

PROVIDERS = ("google", "facebook")


@customer_social.route("/customer/auth/<provider>", methods=["GET","POST"])
def start(provider):

    if provider not in PROVIDERS:
        return "Unsupported provider", 404

    client = provider_client(provider)

    if client is None:
        flash("Social sign-in is not configured.", "error")
        return redirect(url_for("customer_login"))

    if not is_travelers():
        if request.method == "GET":
            # Store the listing ID across the existing agreement review and OAuth.
            session.pop("ws_inquiry_oauth_vehicle", None)
            if request.args.get("inquiry_vehicle"):
                from app import _ws_inquiry_vehicle
                car = _ws_inquiry_vehicle(request.args.get("inquiry_vehicle"))
                if car:
                    session["ws_inquiry_oauth_vehicle"] = car["id"]
            return render_template("cars_social_review.html", provider=provider)
        cars_agreements.require_acceptance()
        session["cars_social_version"] = cars_agreements.VERSION
    session["customer_social_provider"] = provider

    callback = url_for(
        "customer_social.callback",
        provider=provider,
        _external=True,
        _scheme="http" if request.host in (
            "127.0.0.1:5001", "localhost:5001"
        ) else "https"
    )

    try:
        if provider == "google":
            return client.authorize_redirect(
                callback,
                nonce=generate_token(32),
                prompt="select_account"
            )

        return client.authorize_redirect(callback)

    except Exception:
        session.pop("customer_social_provider", None)
        flash("Unable to start social sign-in.", "error")
        return redirect(url_for("customer_login"))


@customer_social.get("/customer/auth/<provider>/callback")
def callback(provider):

    inquiry_vehicle_id = session.pop("ws_inquiry_oauth_vehicle", None)
    version = session.pop("cars_social_version", None)
    if not is_travelers() and version != cars_agreements.VERSION:
        return redirect(url_for("customer_social.start", provider=provider, inquiry_vehicle=inquiry_vehicle_id))
    expected = session.pop(
        "customer_social_provider", None
    )

    if provider not in PROVIDERS or expected != provider:
        return "Invalid authentication session.", 400

    client = provider_client(provider)

    if client is None:
        return "Provider unavailable.", 503

    try:
        token = client.authorize_access_token()

        if provider == "google":
            profile = token.get("userinfo")

            if not profile:
                raise ValueError("Missing Google identity")

            if profile.get("email_verified") is not True:
                raise ValueError("Unverified Google email")

            provider_id = str(profile.get("sub") or "")

        else:
            response = client.get(
                "me",
                params={"fields": "id,name,email"},
                token=token
            )
            response.raise_for_status()
            profile = response.json()
            provider_id = str(profile.get("id") or "")

        if not provider_id:
            raise ValueError("Missing provider identity")

        email = str(
            profile.get("email") or ""
        ).strip().lower()

        name = str(
            profile.get("name") or "WE-SELL Customer"
        ).strip()[:100]

        from app import connect_main_db

        with closing(connect_main_db()) as conn:

            existing = conn.execute("""
                SELECT u.id, u.role, u.customer_suspended_at, u.customer_session_version
                FROM customer_social_identities s
                JOIN users u ON u.id = s.user_id
                WHERE s.provider = ?
                AND s.provider_id = ?
            """, (provider, provider_id)).fetchone()

            if existing:

                if existing["role"] != "buyer":
                    return "Customer access only.", 403

                if existing["customer_suspended_at"] is not None:
                    flash('This WE-SELL account is suspended. Contact WE-SELL Support to request a review.', "error")
                    return redirect(url_for("customer_login"))
                user_id = existing["id"]
                customer_session_version = existing["customer_session_version"]

            else:

                # Facebook email ownership must be
                # independently verified before signup.
                if provider == "facebook":
                    flash(
                        "Facebook registration requires "
                        "email verification.",
                        "error"
                    )
                    return redirect(
                        url_for("customer_register")
                    )

                if (
                    len(email) > 254
                    or not re.fullmatch(
                        r"[^@\s]+@[^@\s]+\.[^@\s]+",
                        email
                    )
                ):
                    raise ValueError("Invalid email")

                duplicate = conn.execute("""
                    SELECT id FROM users
                    WHERE LOWER(email) = ?
                """, (email,)).fetchone()

                if duplicate:
                    flash(
                        "An account already uses this email. "
                        "Please sign in with your password.",
                        "error"
                    )
                    return redirect(
                        url_for("customer_login", inquiry_vehicle=inquiry_vehicle_id)
                    )

                row = conn.execute("""
                    INSERT INTO users(
                        email, password_hash, name, role
                    )
                    VALUES (?, ?, ?, 'buyer')
                    RETURNING id
                """, (
                    email,
                    generate_password_hash(
                        secrets.token_urlsafe(48)
                    ),
                    name
                )).fetchone()

                user_id = row["id"]
                customer_session_version = 0

                conn.execute("""
                    INSERT INTO customer_social_identities(
                        provider, provider_id, user_id
                    )
                    VALUES (?, ?, ?)
                """, (
                    provider, provider_id, user_id
                ))

            if not is_travelers():
                cars_agreements.social_receipt(conn, user_id, version)
            conn.commit()

        destination = url_for("buyer_dashboard")
        if inquiry_vehicle_id:
            from app import _ws_inquiry_vehicle, _ws_inquiry_destination
            destination = _ws_inquiry_destination(
                _ws_inquiry_vehicle(inquiry_vehicle_id), "buyer_dashboard"
            )
        session.clear()
        session["uid"] = user_id
        session["customer_session_version"] = customer_session_version

        flash(
            "Welcome to WE-SELL!",
            "success"
        )

        return redirect(destination)

    except psycopg2.IntegrityError:
        flash(
            "This account is already registered.",
            "error"
        )

    except Exception as exc:
        current_app.logger.warning(
            "Customer social authentication failed: %s",
            type(exc).__name__
        )
        flash("Social sign-in failed. Try again.", "error")

    return redirect(url_for("customer_login", inquiry_vehicle=inquiry_vehicle_id))
