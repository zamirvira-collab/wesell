"""Read-only public inventory API for the WE-SELL Dealership app."""

import re

from cars_distance import nearby_filter

from flask import Blueprint, jsonify, request, url_for


def register_mobile_dealership(app, connect, zip_coordinates, distance_miles):
    api = Blueprint("wesell_mobile_dealership", __name__, url_prefix="/api/v1/dealership")
    active = " FROM vehicles v JOIN dealers d ON d.id=v.dealer_id WHERE v.active=1 AND d.approved=1"
    columns = """SELECT v.id, v.dealer_id, v.year, v.make, v.model, v.trim, v.price, v.mileage,
        v.condition, v.image_url, v.dc_photos, v.description, d.name AS dealer_name, d.city"""
    ordering = {
        "recent": "v.created_at DESC, v.id DESC",
        "price_low": "v.price ASC, v.id DESC",
        "price_high": "v.price DESC, v.id DESC",
        "mileage": "v.mileage ASC, v.id DESC",
        "year": "v.year DESC, v.id DESC",
    }

    def public_listing(row):
        return {
            "id": row["id"],
            "dealer_id": row["dealer_id"],
            "year": row["year"],
            "make": row["make"],
            "model": row["model"],
            "trim": row["trim"] or "",
            "price": row["price"],
            "mileage": row["mileage"],
            "condition": row["condition"],
            "photo_urls": row["dc_photos"] or ([row["image_url"]] if row["image_url"] else []),
            "image_url": row["image_url"] or None,
            "description": row["description"] or "",
            "dealer_name": row["dealer_name"],
            "city": row["city"] or "",
            "web_path": url_for("vehicle", vid=row["id"]),
        }

    @api.get("/options")
    def options():
        condition = request.args.get("condition", "used")
        if condition not in {"new", "used"}:
            return jsonify(error="Choose new or used inventory."), 400
        rows = connect().execute(
            "SELECT DISTINCT v.make, v.model" + active
            + " AND v.condition=? ORDER BY v.make, v.model",
            (condition,),
        ).fetchall()
        models = {}
        for row in rows:
            if row["make"] and row["model"]:
                models.setdefault(row["make"], []).append(row["model"])
        return jsonify(makes=sorted(models, key=str.casefold), models=models)

    @api.get("/dealers")
    def directory():
        postal = request.args.get("zip", "").strip()
        if postal and not re.fullmatch(r"[0-9]{5}", postal):
            return jsonify(error="Enter a valid five-digit ZIP code."), 400
        conn = connect()
        params = []
        if postal:
            filters = active + " AND v.condition IN ('new','used')"
            area = nearby_filter(conn, filters, [], postal, 50, zip_coordinates, distance_miles)
            if area is None:
                return jsonify(error="ZIP code could not be located."), 422
            filters += area[0]
            params = area[1]
        else:
            filters = (" FROM dealers d LEFT JOIN vehicles v ON v.dealer_id=d.id"
                       " AND v.active=1 AND v.condition IN ('new','used') WHERE d.approved=1")
        rows = conn.execute("SELECT d.id, d.name, d.city, COUNT(v.id) AS listings" + filters
                            + " GROUP BY d.id, d.name, d.city ORDER BY LOWER(d.name), d.id", params)
        return jsonify(dealers=[dict(id=r["id"], name=r["name"], city=r["city"] or "",
                                     listings=r["listings"]) for r in rows])

    @api.get("/inventory")
    def inventory():
        condition = request.args.get("condition", "used")
        postal = request.args.get("zip", "").strip()
        budget = request.args.get("budget", "").strip()
        page = request.args.get("page", "1")
        if condition not in {"new", "used"}:
            return jsonify(error="Choose new or used inventory."), 400
        if postal and not re.fullmatch(r"[0-9]{5}", postal):
            return jsonify(error="Enter a valid five-digit ZIP code."), 400
        if budget and not re.fullmatch(r"[0-9]{1,9}", budget):
            return jsonify(error="Enter your budget in whole dollars."), 400
        if not re.fullmatch(r"[0-9]{1,7}", page) or int(page) < 1:
            return jsonify(error="Invalid results page."), 400

        params = [condition]
        filters = active + " AND v.condition=?"
        if "dealer_id" in request.args:
            dealer = request.args["dealer_id"]
            if not re.fullmatch(r"[1-9][0-9]{0,9}", dealer) or int(dealer) > 2147483647:
                return jsonify(error="Invalid dealership."), 400
            filters += " AND d.id=?"
            params.append(int(dealer))
        for field in ("make", "model"):
            value = request.args.get(field, "").strip()
            if "\x00" in value:
                return jsonify(error="Invalid make or model."), 400
            if len(value) > 100:
                return jsonify(error="Make or model is too long."), 400
            if value:
                filters += f" AND LOWER(TRIM(v.{field}))=LOWER(?)"
                params.append(value)
        if budget:
            filters += " AND v.price<=?"
            params.append(int(budget))

        per_page = 24
        page = int(page)
        offset = (page - 1) * per_page
        order = " ORDER BY " + ordering.get(request.args.get("sort"), ordering["recent"])
        connection = connect()
        if postal:
            area = nearby_filter(connection, filters, params, postal, 50, zip_coordinates, distance_miles)
            if area is None:
                return jsonify(error="This ZIP code could not be located. Check the ZIP or search without it."), 422
            filters += area[0]
            params.extend(area[1])
        total = connection.execute("SELECT COUNT(*) AS total" + filters, params).fetchone()["total"]
        rows = connection.execute(columns + filters + order + " LIMIT ? OFFSET ?",
                                  params + [per_page, offset]).fetchall()
        return jsonify(items=[public_listing(row) for row in rows], total=total, page=page,
                       has_more=offset + per_page < total)

    @api.get("/inventory/<int:vehicle_id>")
    def listing(vehicle_id):
        if vehicle_id > 2147483647:
            return jsonify(error="This vehicle is no longer available."), 404
        row = connect().execute(columns + active + " AND v.condition IN ('new','used') AND v.id=?", (vehicle_id,)).fetchone()
        if row is None:
            return jsonify(error="This vehicle is no longer available."), 404
        return jsonify(public_listing(row))

    app.register_blueprint(api)
