#!/usr/bin/env python3
"""
Automated listing queue processor for the Denso Rental Tracker repository.

Zero external dependencies required (uses Python 3 standard library only).

What it does:
1. Reads `listings.json` and `incoming_listings.json`.
2. Deduplicates incoming items against existing listings by:
   - Normalized URL (lowercase, stripped trailing slash/query noise), OR
   - Normalized street address + city.
3. Enriches missing commute data (off-peak drive time & distance to
   24777 Denso Drive, Southfield, MI 48033) using OpenStreetMap Nominatim
   geocoding + the free OSRM routing API (graceful fallback on errors).
4. Marks newly added listings with `"isNew": true` and `"addedDate": "YYYY-MM-DD"`.
5. Validates JSON integrity, writes updated `listings.json` (with refreshed
   `lastUpdated`), and clears processed entries from `incoming_listings.json`.

Usage:
    python3 scripts/update_listings.py
    python3 scripts/update_listings.py --no-geocode
    python3 scripts/update_listings.py --dry-run
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
LISTINGS_PATH = REPO_ROOT / "listings.json"
INCOMING_PATH = REPO_ROOT / "incoming_listings.json"

COMMUTE_ANCHOR = "24777 Denso Drive, Southfield, MI 48033"
ANCHOR_LAT = 42.4734
ANCHOR_LON = -83.2974

USER_AGENT = "DensoRentalTrackerBot/1.0 (https://github.com/rental-tracker; personal-use)"
HTTP_TIMEOUT_SEC = 12


def normalize_url(url: str) -> str:
    """Normalize a URL for reliable deduplication."""
    if not url:
        return ""
    raw = url.strip()
    try:
        parsed = urllib.parse.urlparse(raw)
        host = parsed.netloc.lower().removeprefix("www.")
        path = re.sub(r"/+$", "", parsed.path.lower())
        return f"{host}{path}"
    except Exception:
        return raw.lower().rstrip("/")


def normalize_address_key(address: str, city: str) -> str:
    """Normalize street address + city for fallback deduplication."""
    def clean(val: str) -> str:
        s = (val or "").lower()
        s = re.sub(r"[^a-z0-9\s]", " ", s)
        replacements = {
            "drive": "dr",
            "road": "rd",
            "street": "st",
            "avenue": "ave",
            "boulevard": "blvd",
            "apartment": "apt",
            "suite": "ste",
        }
        tokens = [replacements.get(tok, tok) for tok in s.split()]
        return " ".join(tokens)

    addr_c = clean(address)
    city_c = clean(city)
    if not addr_c:
        return ""
    return f"{addr_c}|{city_c}"


def make_slug(name: str, fallback: str = "listing") -> str:
    """Generate a URL-safe ID slug from a listing name."""
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return s[:48] if s else fallback


def make_maps_directions_url(origin_address: str) -> str:
    """Return a Google Maps driving directions URL to 24777 Denso Dr."""
    return (
        "https://www.google.com/maps/dir/?api=1"
        f"&origin={urllib.parse.quote(origin_address)}"
        f"&destination={urllib.parse.quote(COMMUTE_ANCHOR)}"
        "&travelmode=driving"
    )


def http_get_json(url: str) -> Optional[Any]:
    """Perform a polite GET request returning parsed JSON, or None on failure."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:
            if resp.status != 200:
                return None
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"  [warn] HTTP/JSON error for {url}: {exc}", file=sys.stderr)
        return None


def geocode_address(address: str, city: str) -> Optional[Tuple[float, float]]:
    """Geocode an address via OpenStreetMap Nominatim (respects 1 req/sec policy)."""
    query = address.strip()
    if city and city.lower() not in query.lower():
        query = f"{query}, {city}, MI"
    elif "mi" not in query.lower():
        query = f"{query}, MI"

    params = urllib.parse.urlencode({"q": query, "format": "json", "limit": 1})
    url = f"https://nominatim.openstreetmap.org/search?{params}"
    data = http_get_json(url)
    time.sleep(1.1)  # Nominatim rate limit: max 1 request/sec

    if isinstance(data, list) and data:
        try:
            return float(data[0]["lat"]), float(data[0]["lon"])
        except (KeyError, ValueError, TypeError):
            return None
    return None


def compute_drive_osrm(lat: float, lon: float) -> Optional[Tuple[int, str]]:
    """Compute off-peak driving duration (min) and distance (mi) via OSRM."""
    url = (
        f"https://router.project-osrm.org/route/v1/driving/"
        f"{lon},{lat};{ANCHOR_LON},{ANCHOR_LAT}?overview=false"
    )
    data = http_get_json(url)
    if not isinstance(data, dict) or data.get("code") != "Ok":
        return None
    routes = data.get("routes") or []
    if not routes:
        return None
    try:
        duration_sec = float(routes[0]["duration"])
        distance_m = float(routes[0]["distance"])
        drive_min = max(1, round(duration_sec / 60))
        drive_mi = distance_m / 1609.344
        return drive_min, f"{drive_mi:.1f} mi"
    except (KeyError, ValueError, TypeError):
        return None


def normalize_incoming_item(
    raw: Dict[str, Any],
    existing_ids: set[str],
    today_str: str,
    enable_geocode: bool,
) -> Dict[str, Any]:
    """Convert an incoming candidate dictionary into the listings.json schema."""
    name = str(raw.get("name") or raw.get("title") or "New Rental Listing").strip()
    city = str(raw.get("city") or raw.get("area") or "Southfield").strip()
    area = str(raw.get("area") or city).strip()
    address = str(raw.get("address") or f"{name}, {city}, MI").strip()
    url = str(raw.get("url") or "").strip()

    base_id = str(raw.get("id") or make_slug(name))
    unique_id = base_id
    counter = 2
    while unique_id in existing_ids:
        unique_id = f"{base_id}-{counter}"
        counter += 1
    existing_ids.add(unique_id)

    try:
        rent = int(re.sub(r"[^\d]", "", str(raw.get("rent", 0))) or 0)
    except ValueError:
        rent = 0

    try:
        beds = int(raw.get("beds", 2))
    except (ValueError, TypeError):
        beds = 2

    try:
        baths = float(raw.get("baths", 2))
    except (ValueError, TypeError):
        baths = 2.0

    try:
        sqft = int(raw.get("sqft", 1050))
    except (ValueError, TypeError):
        sqft = 1050

    drive_min = raw.get("driveMin")
    drive_dist = raw.get("driveDist")
    drive_range = raw.get("driveRange")
    drive_route = raw.get("driveRoute") or "Verify route"

    if (drive_min is None or drive_dist is None) and enable_geocode:
        lat = raw.get("lat")
        lon = raw.get("lon")
        if lat is None or lon is None:
            coords = geocode_address(address, city)
            if coords:
                lat, lon = coords
        if lat is not None and lon is not None:
            try:
                routed = compute_drive_osrm(float(lat), float(lon))
                if routed:
                    drive_min, drive_dist = routed
                    drive_range = f"{drive_min}–{drive_min + 8} min"
                    drive_route = "OSRM estimate"
            except (ValueError, TypeError):
                pass

    if drive_min is None:
        drive_min = 20
    if not drive_dist:
        drive_dist = "Verify"
    if not drive_range:
        drive_range = f"{drive_min}–{drive_min + 8} min"

    def normalize_status(val: Any) -> str:
        s = str(val or "Verify").strip().capitalize()
        return s if s in ("Confirmed", "Verify", "No") else "Verify"

    return {
        "id": unique_id,
        "name": name,
        "address": address,
        "city": city,
        "area": area,
        "type": str(raw.get("type") or "Apartment").strip(),
        "rent": rent if rent > 0 else 1750,
        "rentNote": str(raw.get("rentNote") or "From incoming alert — verify exact rent & fees").strip(),
        "beds": beds,
        "baths": int(baths) if baths.is_integer() else baths,
        "sqft": sqft,
        "driveMin": int(drive_min),
        "driveRange": str(drive_range),
        "driveDist": str(drive_dist),
        "driveRoute": str(drive_route),
        "driveUrl": str(raw.get("driveUrl") or make_maps_directions_url(address)),
        "source": str(raw.get("source") or "Email Alert / Manual").strip(),
        "url": url,
        "wd": normalize_status(raw.get("wd")),
        "wdDetail": str(raw.get("wdDetail") or "Verify in-unit washer & dryer on tour"),
        "parking": normalize_status(raw.get("parking")),
        "parkingDetail": str(raw.get("parkingDetail") or "Verify garage or covered parking & fee"),
        "kitchen": normalize_status(raw.get("kitchen")),
        "kitchenDetail": str(raw.get("kitchenDetail") or "Verify central AC & kitchen finishes"),
        "bathNote": str(raw.get("bathNote") or "Verify on tour: confirm en-suite/attached bathroom layout."),
        "availability": str(raw.get("availability") or f"Added {today_str} — verify availability"),
        "highlights": str(raw.get("highlights") or "New candidate from incoming queue"),
        "isNew": True,
        "addedDate": today_str,
    }


def load_json_file(path: Path, expected_type: type) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"Missing required file: {path}")
    content = path.read_text(encoding="utf-8").strip()
    if not content:
        return [] if expected_type is list else {}
    data = json.loads(content)
    if not isinstance(data, expected_type):
        raise ValueError(f"{path.name} must contain a JSON {expected_type.__name__}.")
    return data


def atomic_write_json(path: Path, data: Any) -> None:
    """Serialize and validate JSON before writing to disk."""
    serialized = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    # Double-check round-trip validity before overwriting
    json.loads(serialized)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(serialized, encoding="utf-8")
    tmp_path.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge incoming_listings.json into listings.json")
    parser.add_argument("--no-geocode", action="store_true", help="Skip Nominatim/OSRM drive-time lookup")
    parser.add_argument("--dry-run", action="store_true", help="Report changes without writing files")
    args = parser.parse_args()

    try:
        db = load_json_file(LISTINGS_PATH, dict)
        incoming = load_json_file(INCOMING_PATH, list)
    except Exception as exc:
        print(f"[error] Failed to load JSON files: {exc}", file=sys.stderr)
        return 1

    listings: List[Dict[str, Any]] = db.get("listings")
    if not isinstance(listings, list):
        print("[error] listings.json is missing a valid 'listings' array.", file=sys.stderr)
        return 1

    today_str = dt.date.today().isoformat()

    if not incoming:
        print(f"No incoming listings to process. Existing count: {len(listings)} (lastUpdated: {db.get('lastUpdated')}).")
        return 0

    existing_urls = {normalize_url(item.get("url", "")) for item in listings if item.get("url")}
    existing_addrs = {
        normalize_address_key(item.get("address", ""), item.get("city", ""))
        for item in listings
        if item.get("address")
    }
    existing_ids = {str(item.get("id", "")) for item in listings if item.get("id")}

    added_count = 0
    skipped_dupes = 0

    for raw in incoming:
        if not isinstance(raw, dict):
            print("  [skip] Non-object entry in incoming_listings.json")
            continue

        norm_url = normalize_url(str(raw.get("url") or ""))
        norm_addr = normalize_address_key(str(raw.get("address") or ""), str(raw.get("city") or ""))

        if (norm_url and norm_url in existing_urls) or (norm_addr and norm_addr in existing_addrs):
            skipped_dupes += 1
            print(f"  [dupe] Skipped existing listing: {raw.get('name') or raw.get('url')}")
            continue

        new_item = normalize_incoming_item(
            raw=raw,
            existing_ids=existing_ids,
            today_str=today_str,
            enable_geocode=not args.no_geocode,
        )
        listings.insert(0, new_item)
        if norm_url:
            existing_urls.add(norm_url)
        if norm_addr:
            existing_addrs.add(norm_addr)
        added_count += 1
        print(f"  [add] {new_item['name']} ({new_item['city']}, ${new_item['rent']}/mo, ~{new_item['driveMin']} min)")

    db["lastUpdated"] = today_str
    db["commuteAnchor"] = COMMUTE_ANCHOR
    db["listings"] = listings

    print(f"Summary: added {added_count}, skipped {skipped_dupes} duplicate(s). Total listings: {len(listings)}.")

    if args.dry_run:
        print("Dry run enabled — no files modified.")
        return 0

    atomic_write_json(LISTINGS_PATH, db)
    atomic_write_json(INCOMING_PATH, [])
    print(f"Saved {LISTINGS_PATH.name} and cleared {INCOMING_PATH.name}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
