import hashlib
import hmac
import time

WINDOW = 7 * 24 * 60 * 60
MIN_VIEWERS = 3


def install_schema(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS wesell_vehicle_interest (
            vehicle_id BIGINT NOT NULL,
            viewer_key TEXT NOT NULL,
            viewed_at BIGINT NOT NULL,
            PRIMARY KEY (vehicle_id, viewer_key)
        )
    """)

    connection.execute("""
        CREATE INDEX IF NOT EXISTS
        wesell_vehicle_interest_time_idx
        ON wesell_vehicle_interest(viewed_at)
    """)


def record_interest(connection, vehicle_id, customer_id, secret, now=None):
    if isinstance(secret, str):
        secret = secret.encode()

    if not secret or not customer_id:
        return

    now = int(time.time() if now is None else now)
    vehicle_id = int(vehicle_id)

    key = hmac.new(
        secret,
        f"vehicle-interest:{vehicle_id}:{customer_id}".encode(),
        hashlib.sha256
    ).hexdigest()

    connection.execute("""
        INSERT INTO wesell_vehicle_interest
            (vehicle_id, viewer_key, viewed_at)
        SELECT v.id, ?, ?
        FROM vehicles v
        JOIN dealers d ON d.id=v.dealer_id
        WHERE v.id=? AND v.active=1 AND d.approved=1
        ON CONFLICT (vehicle_id, viewer_key)
        DO UPDATE SET viewed_at=excluded.viewed_at
        WHERE excluded.viewed_at >
              wesell_vehicle_interest.viewed_at
    """, (key, now, vehicle_id))


def popular_vehicles(connection, now=None):
    now = int(time.time() if now is None else now)

    return connection.execute("""
        SELECT v.id, v.year, v.make, v.model,
               v.price, v.mileage, v.image_url,
               d.name AS dealer_name
        FROM wesell_vehicle_interest i
        JOIN vehicles v ON v.id=i.vehicle_id
        JOIN dealers d ON d.id=v.dealer_id
        WHERE i.viewed_at >= ?
          AND v.active=1 AND d.approved=1
        GROUP BY v.id, v.year, v.make, v.model,
                 v.price, v.mileage, v.image_url, d.name
        HAVING COUNT(*) >= ?
        ORDER BY COUNT(*) DESC, MAX(i.viewed_at) DESC, v.id DESC
        LIMIT 8
    """, (now - WINDOW, MIN_VIEWERS)).fetchall()


def prune_interest(connection, now=None):
    now = int(time.time() if now is None else now)

    connection.execute("""
        DELETE FROM wesell_vehicle_interest
        WHERE viewed_at < ?
    """, (now - WINDOW,))
