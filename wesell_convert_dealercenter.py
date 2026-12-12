#!/usr/bin/env python3
"""Convert a complete DealerCenter OAP export into WE-SELL dealership JSON.

Place this script beside wesell_partner_sync.py in the WE-SELL project.
Review the JSON before publishing it with wesell_publish_inventory.py.
"""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

from wesell_partner_sync import MAX_BODY, MAX_REVISION, MAX_ROWS, normalize_snapshot


REQUIRED_HEADERS = (
    "AccountID", "StockNumber", "VIN", "Year", "Make", "Model",
    "SpecialPrice", "Odometer",
)
DELIMITERS = {".csv": (",", "|"), ".txt": ("|", ",")}


def number(row, key):
    value = row[key]
    if not re.fullmatch(r"[0-9]{1,8}", value):
        raise ValueError(f"{key} must be a whole number with up to eight digits.")
    return int(value)


def read_export(source, account, condition, encoding, strict_account=False):
    delimiter, photo_separator = DELIMITERS[source.suffix.lower()]
    vehicles, source_rows = [], []
    with source.open(encoding=encoding, newline="") as stream:
        reader = csv.reader(stream, delimiter=delimiter, strict=True)
        raw_header = next(reader, [])
        header = [name.strip() for name in raw_header]
        if len(set(header)) != len(header):
            raise ValueError("The export contains duplicate column headings.")
        missing = [name for name in REQUIRED_HEADERS if name not in header]
        if missing:
            raise ValueError(f"Missing export columns: {', '.join(missing)}.")

        for values in reader:
            line = reader.line_num
            if not values or (len(values) == 1 and not values[0].strip()):
                continue
            if len(values) != len(header):
                raise ValueError(f"Export row ending at line {line}: incorrect column count.")
            row = dict(zip(header, (value.strip() for value in values)))
            if not row["AccountID"]:
                raise ValueError(f"Export row ending at line {line}: AccountID is blank.")
            if row["AccountID"] != account:
                if strict_account:
                    raise ValueError("Unexpected AccountID in dealership file.")
                continue
            if len(vehicles) == MAX_ROWS:
                raise ValueError(f"WE-SELL supports at most {MAX_ROWS} vehicles per export.")
            try:
                vehicle = {
                    "external_id": row["StockNumber"],
                    "vin": row["VIN"].upper(),
                    "year": number(row, "Year"),
                    "make": row["Make"],
                    "model": row["Model"],
                    "price": number(row, "SpecialPrice"),
                    "mileage": number(row, "Odometer"),
                    "trim": row.get("Trim", ""),
                    "image_url": row.get("PhotoURLs", "").partition(photo_separator)[0].strip(),
                    "description": row.get("WebAdDescription", ""),
                    "zip_code": row.get("Zip", ""),
                    "condition": condition,
                    "status": "active",
                }
            except ValueError as error:
                raise ValueError(f"Export row ending at line {line}: {error}") from None
            if strict_account:
                if not vehicle["price"]:
                    raise ValueError("Zero price requires review.")
                vehicle["photo_urls"] = list(dict.fromkeys(url.strip() for url in row.get("PhotoURLs","").split(photo_separator) if url.strip()))
                vehicle["image_url"] = next(iter(vehicle["photo_urls"]), "")
                kind = (row.get("NewUsed") or row.get("Condition") or condition).strip().lower()
                vehicle["condition"] = {"n":"new","u":"used"}.get(kind,kind)
                state = (row.get("Status") or row.get("InventoryStatus") or "active").strip().lower()
                vehicle["status"] = {"in inventory":"active","available":"active"}.get(state,state)
            vehicles.append(vehicle)
            source_rows.append(line)
    return vehicles, source_rows


def convert(options):
    if options.input.suffix.lower() not in DELIMITERS:
        raise ValueError("Use a DealerCenter .csv or pipe-delimited .txt export.")
    if options.output.suffix.lower() != ".json":
        raise ValueError("Choose an output filename ending in .json.")
    if not options.account_id.strip():
        raise ValueError("Provide the exact AccountID for the dealership.")
    if not 1 <= options.revision <= MAX_REVISION:
        raise ValueError(f"Revision must be between 1 and {MAX_REVISION}.")

    vehicles, source_rows = read_export(
        options.input, options.account_id.strip(), options.condition, options.encoding
    )
    if not vehicles:
        raise ValueError("No vehicles matched the AccountID. Empty exports are blocked.")
    payload = {"mode": "full", "revision": options.revision, "vehicles": vehicles}
    try:
        normalize_snapshot(payload)
    except ValueError as error:
        row_error = re.fullmatch(r"Vehicle ([0-9]+): (.+)", str(error))
        if row_error:
            line = source_rows[int(row_error.group(1)) - 1]
            raise ValueError(
                f"Export row ending at line {line}: {row_error.group(2)}"
            ) from None
        raise

    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_BODY:
        raise ValueError("The converted snapshot exceeds the WE-SELL request size limit.")
    output = options.output
    temporary = None
    try:
        with NamedTemporaryFile(dir=output.parent, prefix=".dealercenter-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f"Validated {len(vehicles)} vehicles for revision {options.revision}. Wrote {output}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="DealerCenter .csv or .txt export")
    parser.add_argument("output", type=Path, help="WE-SELL .json output file")
    parser.add_argument("--account-id", required=True, help="DealerCenter AccountID from the export")
    parser.add_argument("--revision", required=True, type=int, help="Next WE-SELL revision")
    parser.add_argument("--condition", required=True, choices=("new", "used"),
                        help="Condition of the vehicles in this pilot feed")
    parser.add_argument("--full-export", required=True, action="store_true",
                        help="Confirm this is a complete snapshot of active inventory")
    parser.add_argument("--encoding", choices=("utf-8-sig", "cp1252"), default="utf-8-sig",
                        help="Source file encoding (default: UTF-8 with optional BOM)")
    options = parser.parse_args()
    if options.input.resolve() == options.output.resolve():
        parser.error("Input and output must be different files.")
    try:
        convert(options)
    except (ValueError, OSError, csv.Error) as error:
        print(f"Conversion stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
