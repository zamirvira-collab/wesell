#!/usr/bin/env python3
"""Publish WE-SELL snapshots from a local provider feed adapter."""
import argparse
import csv
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ENDPOINTS = {
    "dealership": ("/we-sell-admin/inventory-sync/dealership/{feed}", 1024 * 1024),
    "rental": ("/rental-sync/api/v1/inventory", 1024 * 1024),
    "rental-photos": ("/rental-sync/api/v1/vehicle-photos", 17_000_000),
}
CSV_REQUIRED = {"external_id", "vin", "year", "make", "model", "price", "mileage", "status"}
CSV_OPTIONAL = {"trim", "image_url", "description", "zip_code", "condition"}


class NoRedirect(HTTPRedirectHandler):
    """Never send a feed token to a different endpoint via redirects."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class DeliveryError(ValueError):
    def __init__(self, message, retry=False):
        super().__init__(message)
        self.retry = retry


def packet(options, raw):
    if options.file.suffix.lower() == ".csv":
        if options.kind != "dealership" or not options.revision or options.watch:
            raise ValueError("CSV publishing requires dealership, --revision and one-shot mode.")
        rows = csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""))
        keys = rows.fieldnames or []
        if len(keys) != len(set(keys)) or not CSV_REQUIRED <= set(keys) or set(keys) - CSV_REQUIRED - CSV_OPTIONAL:
            raise ValueError("CSV headings do not match the WE-SELL dealership format.")
        vehicles = []
        for index, row in enumerate(rows, 2):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"CSV line {index}: incorrect column count.")
            try:
                for key in ("year", "price", "mileage"):
                    row[key] = int(row[key])
            except ValueError:
                raise ValueError(f"CSV line {index}: year, price and mileage must be integers.") from None
            vehicles.append(row)
        payload = {"mode": "full", "revision": options.revision, "vehicles": vehicles}
    else:
        if options.revision:
            raise ValueError("Set revision in the JSON file; --revision is only for CSV.")
        payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Expected a JSON object.")
    if options.kind in {"dealership", "rental"}:
        if type(payload.get("revision")) is not int or not 1 <= payload["revision"] < 2**63:
            raise ValueError("Use a positive integer revision below 2^63.")
        if not isinstance(payload.get("vehicles"), list):
            raise ValueError("Expected a vehicles array.")
        if not payload["vehicles"]:
            if not options.allow_empty:
                raise ValueError("Empty snapshot blocked. Use --allow-empty only for a confirmed empty full feed.")
            if options.kind == "dealership":
                payload["confirm_empty"] = True
        if options.kind == "dealership" and payload.get("mode") != "full":
            raise ValueError("An approved full dealership feed must explicitly set mode to full.")
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def destination(options):
    parsed = urlsplit(options.base_url)
    if (not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or parsed.path not in ("", "/")):
        raise ValueError("Enter a WE-SELL base URL with no path, credentials or query.")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1", "localhost")):
        raise ValueError("Use HTTPS outside your local test environment.")
    endpoint = ENDPOINTS[options.kind][0]
    if options.kind == "dealership" and not re.fullmatch(r"WS[0-9]{10,19}", options.feed_id):
        raise ValueError("A WE-SELL dealership feed ID is required.")
    return options.base_url.rstrip("/") + endpoint.format(feed=options.feed_id)


def deliver(url, token, payload):
    request = Request(url, data=payload, method="POST",
                      headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=25) as response:
            result = json.loads(response.read(8193))
    except HTTPError as error:
        with error:
            try:
                data = json.loads(error.read(4096))
                detail = data.get("error", "") if isinstance(data, dict) else ""
            except (ValueError, UnicodeError):
                detail = ""
        description = str(detail).replace(token, "[redacted]")[:240]
        raise DeliveryError(f"WE-SELL returned HTTP {error.code}. {description}",
                            retry=error.code == 429 or error.code >= 500) from None
    except (URLError, TimeoutError, OSError):
        raise DeliveryError("Could not reach WE-SELL over the network.", retry=True) from None
    except (ValueError, UnicodeError):
        raise DeliveryError("WE-SELL returned an unexpected response.") from None
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise DeliveryError("WE-SELL did not acknowledge the snapshot.")
    summary = {key: result[key] for key in ("revision", "imported", "photo_revision", "photos", "absent_hidden", "replayed")
               if key in result and type(result[key]) in (int, bool)}
    print("Accepted " + json.dumps(summary), flush=True)


def publish(options):
    token = os.environ.get("WESELL_SYNC_TOKEN", "")
    if not re.fullmatch(r"[0-9a-f]{64}", token):
        raise ValueError("Set WESELL_SYNC_TOKEN in this process environment.")
    url = destination(options)
    limit = ENDPOINTS[options.kind][1]
    last_hash = None
    retry_delay = options.interval
    while True:
        digest = None
        delay = options.interval
        try:
            with options.file.open("rb") as stream:
                raw = stream.read(limit + 1)
            digest = sha256(raw).hexdigest()
            if digest != last_hash:
                if len(raw) > limit:
                    raise ValueError("Snapshot exceeds the API size limit.")
                encoded = packet(options, raw)
                if len(encoded) > limit:
                    raise ValueError("Encoded snapshot exceeds the API size limit.")
                deliver(url, token, encoded)
                last_hash = digest
                retry_delay = options.interval
        except (DeliveryError, OSError, ValueError) as error:
            if not options.watch:
                raise
            print(f"Sync deferred: {error}", file=sys.stderr, flush=True)
            if isinstance(error, DeliveryError) and error.retry:
                delay = retry_delay
                retry_delay = min(retry_delay * 2, 300)
            elif digest is not None and not isinstance(error, OSError):
                last_hash = digest
        if not options.watch:
            return
        time.sleep(delay)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=tuple(ENDPOINTS))
    parser.add_argument("file", type=Path)
    parser.add_argument("--base-url", default="http://127.0.0.1:5001")
    parser.add_argument("--feed-id", default="")
    parser.add_argument("--revision", type=int, help="Revision for a one-shot dealership CSV.")
    parser.add_argument("--watch", action="store_true", help="Publish each changed JSON snapshot.")
    parser.add_argument("--interval", type=int, default=20, choices=range(5, 301), metavar="5-300")
    parser.add_argument("--allow-empty", action="store_true", help="Permit an intentionally empty full snapshot.")
    options = parser.parse_args()
    if options.watch and options.file.suffix.lower() == ".csv":
        parser.error("--watch requires a revisioned JSON file.")
    try:
        publish(options)
    except (ValueError, OSError) as error:
        print(f"Sync stopped: {error}", file=sys.stderr)
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
