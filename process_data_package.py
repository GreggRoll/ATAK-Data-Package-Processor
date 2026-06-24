#!/usr/bin/env python3
"""Parse ATAK data packages into map/table data and geodatabase exports."""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import sqlite3
import struct
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image
from PIL.ExifTags import GPSTAGS, TAGS


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp"}
WGS84_SRS_ID = 4326


def serialize_value(value: Any) -> Any:
    """Convert PIL IFDRational and similar objects to JSON-serializable types."""
    if hasattr(value, "__float__"):
        return float(value)
    if isinstance(value, (tuple, list)):
        return [serialize_value(v) for v in value]
    if isinstance(value, dict):
        return {k: serialize_value(v) for k, v in value.items()}
    return value


def tag_name(tag_id: int) -> str | int:
    return TAGS.get(tag_id, tag_id)


def gps_tag_name(gps_id: int) -> str | int:
    return GPSTAGS.get(gps_id, gps_id)


def extract_image_info(image_source: str | Path | BytesIO) -> dict[str, Any]:
    """Extract the image fields needed by the app from a path or file-like object."""
    with Image.open(image_source) as img:
        image_info: dict[str, Any] = {
            "format": img.format,
            "mode": img.mode,
            "size": img.size,
        }

        exif_reader = getattr(img, "_getexif", None)
        exif_data = exif_reader() if callable(exif_reader) else None
        if exif_data:
            for tag_id, value in exif_data.items():
                name = tag_name(tag_id)
                if isinstance(value, dict):
                    for sub_id, sub_value in value.items():
                        image_info[f"{name}_{gps_tag_name(sub_id)}"] = serialize_value(sub_value)
                else:
                    image_info[str(name)] = serialize_value(value)

    return {
        "ImageDescription": image_info.get("ImageDescription", ""),
        "GPSInfo_GPSImgDirection": image_info.get("GPSInfo_GPSImgDirection"),
        "DateTime": image_info.get("DateTime"),
        "DateTimeOriginal": image_info.get("DateTimeOriginal"),
    }


def image_thumbnail_data_uri(image_bytes: bytes, max_size: tuple[int, int] = (360, 260)) -> str:
    """Return a compact JPEG data URI for map popups."""
    try:
        with Image.open(BytesIO(image_bytes)) as img:
            img.thumbnail(max_size)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            output = BytesIO()
            img.save(output, format="JPEG", quality=82, optimize=True)
    except Exception:
        return ""

    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def local_name(tag: str) -> str:
    """Return an XML tag name without a namespace."""
    return tag.rsplit("}", 1)[-1].lower()


def child_by_name(element: ET.Element | None, name: str) -> ET.Element | None:
    if element is None:
        return None
    name = name.lower()
    for child in element:
        if local_name(child.tag) == name:
            return child
    return None


def children_by_name(element: ET.Element | None, name: str) -> list[ET.Element]:
    if element is None:
        return []
    name = name.lower()
    return [child for child in element if local_name(child.tag) == name]


def parameter_value(content: ET.Element, parameter_name: str) -> str | None:
    parameter_name = parameter_name.lower()
    for parameter in children_by_name(content, "parameter"):
        if parameter.attrib.get("name", "").lower() == parameter_name:
            return parameter.attrib.get("value")
    return None


def parse_manifest_root(root: ET.Element) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Return COT zip entries and image zip entries keyed by UID."""
    contents = child_by_name(root, "contents")
    if contents is None:
        raise ValueError("No <Contents> element found in manifest")

    cot_entries_by_uid: dict[str, str] = {}
    image_entries_by_uid: dict[str, list[str]] = defaultdict(list)

    for content in children_by_name(contents, "content"):
        if content.attrib.get("ignore", "false").lower() == "true":
            continue

        zip_entry = content.attrib.get("zipEntry")
        uid = parameter_value(content, "uid")
        if not zip_entry or not uid:
            continue

        normalized_entry = normalize_zip_entry(zip_entry)
        suffix = Path(normalized_entry).suffix.lower()
        if suffix == ".cot":
            cot_entries_by_uid[uid] = normalized_entry
        elif suffix in IMAGE_EXTENSIONS:
            image_entries_by_uid[uid].append(normalized_entry)

    return cot_entries_by_uid, dict(image_entries_by_uid)


def parse_manifest(manifest_path: Path) -> tuple[dict[str, str], dict[str, list[str]]]:
    return parse_manifest_root(ET.parse(manifest_path).getroot())


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(result):
        return None
    return result


def _element_text(element: ET.Element | None) -> str:
    if element is None or element.text is None:
        return ""
    return element.text.strip()


def _first_attr(elements: Iterable[ET.Element], attr_name: str) -> str:
    for element in elements:
        value = element.attrib.get(attr_name)
        if value:
            return value
    return ""


def _parse_route_points(detail: ET.Element | None) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    for link in children_by_name(detail, "link"):
        point_text = link.attrib.get("point")
        if not point_text:
            continue

        parts = [part.strip() for part in point_text.split(",")]
        if len(parts) < 2:
            continue

        lat = _float_or_none(parts[0])
        lon = _float_or_none(parts[1])
        if lat is None or lon is None:
            continue

        points.append((lat, lon))
    return points


def _route_description(detail: ET.Element | None) -> str:
    remarks = _element_text(child_by_name(detail, "remarks"))
    if remarks:
        return remarks

    link_attr = child_by_name(detail, "link_attr")
    if link_attr is None:
        return ""

    description_parts = [
        link_attr.attrib.get("routetype", ""),
        link_attr.attrib.get("method", ""),
        link_attr.attrib.get("direction", ""),
    ]
    return " ".join(part for part in description_parts if part).strip()


def parse_cot_root(root: ET.Element, fallback_uid: str = "") -> dict[str, Any]:
    point = child_by_name(root, "point")
    detail = child_by_name(root, "detail")

    if point is None:
        raise ValueError(f"No <point> element found in COT {fallback_uid or root.attrib.get('uid', '')}")

    contact = child_by_name(detail, "contact")
    sensor = child_by_name(detail, "sensor")
    links = children_by_name(detail, "link")

    uid = root.attrib.get("uid") or fallback_uid
    callsign = (contact.attrib.get("callsign") if contact is not None else None) or uid
    route_points = _parse_route_points(detail)

    return {
        "uid": uid,
        "type": root.attrib.get("type", ""),
        "lat": float(point.attrib["lat"]),
        "lon": float(point.attrib["lon"]),
        "date": root.attrib.get("time") or root.attrib.get("start") or "",
        "callsign": callsign,
        "parent_callsign": _first_attr(links, "parent_callsign"),
        "remarks": _element_text(child_by_name(detail, "remarks")),
        "sensor_azimuth": _float_or_none(sensor.attrib.get("azimuth")) if sensor is not None else None,
        "route_points": route_points,
        "route_description": _route_description(detail),
    }


def parse_cot(cot_path: Path) -> dict[str, Any]:
    return parse_cot_root(ET.parse(cot_path).getroot(), cot_path.stem)


def point_bucket(cot_info: dict[str, Any]) -> str:
    text = f"{cot_info['uid']} {cot_info['type']} {cot_info['callsign']}".lower()
    return "MultiPix" if "multipix" in text else "QuicPix"


def image_path(package_path: Path, zip_entry: str, absolute: bool) -> str:
    path = package_path / Path(zip_entry)
    if absolute:
        return str(path.resolve())
    return zip_entry


def image_item(package_path: Path, zip_entry: str, absolute: bool) -> dict[str, Any]:
    path = package_path / Path(zip_entry)
    return {
        "path": image_path(package_path, zip_entry, absolute),
        "image_info": extract_image_info(path),
    }


def build_output(
    package_path: Path,
    absolute_images: bool = False,
    include_empty_cot: bool = False,
) -> dict[str, Any]:
    """Build the original JSON format from an extracted package folder."""
    manifest_path = package_path / "MANIFEST" / "manifest.xml"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    cot_entries_by_uid, image_entries_by_uid = parse_manifest(manifest_path)
    points = {"QuicPix": [], "MultiPix": []}
    routes_by_callsign: dict[str, dict[str, Any]] = {}

    for uid, cot_entry in cot_entries_by_uid.items():
        cot_path = package_path / Path(cot_entry)
        if not cot_path.exists():
            raise FileNotFoundError(f"COT listed in manifest was not found: {cot_path}")

        cot_info = parse_cot(cot_path)
        images = [
            image_item(package_path, entry, absolute_images)
            for entry in image_entries_by_uid.get(uid, [])
        ]
        if not images and not include_empty_cot:
            continue

        point_item = {
            "lat": cot_info["lat"],
            "lon": cot_info["lon"],
            "callsign": cot_info["callsign"],
            "images": images,
        }
        points[point_bucket(cot_info)].append(point_item)

        route_callsign = cot_info["parent_callsign"] or cot_info["callsign"]
        route = routes_by_callsign.setdefault(
            route_callsign,
            {"callsign": route_callsign, "points": []},
        )
        route["points"].append(
            {
                "lat": cot_info["lat"],
                "lon": cot_info["lon"],
                "images": images,
            }
        )

    return {
        "Routes": list(routes_by_callsign.values()),
        "Points": points,
    }


def normalize_zip_entry(zip_entry: str) -> str:
    return zip_entry.replace("\\", "/").lstrip("./")


def _zip_name_lookup(package: ZipFile) -> dict[str, str]:
    return {normalize_zip_entry(name): name for name in package.namelist() if not name.endswith("/")}


def _find_manifest_entry(name_lookup: dict[str, str]) -> str:
    manifests = [
        normalized_name
        for normalized_name in name_lookup
        if normalized_name.lower().endswith("manifest/manifest.xml")
    ]
    if not manifests:
        raise FileNotFoundError("No MANIFEST/manifest.xml entry found in the ZIP")
    return sorted(manifests, key=len)[0]


def _resolve_package_entry(
    zip_entry: str,
    manifest_prefix: str,
    name_lookup: dict[str, str],
) -> str:
    normalized_entry = normalize_zip_entry(zip_entry)
    candidates = [normalized_entry]
    if manifest_prefix:
        candidates.insert(0, f"{manifest_prefix}{normalized_entry}")

    for candidate in candidates:
        if candidate in name_lookup:
            return name_lookup[candidate]

    lowered = normalized_entry.lower()
    for normalized_name, original_name in name_lookup.items():
        if normalized_name.lower().endswith(lowered):
            return original_name

    raise FileNotFoundError(f"ZIP entry listed in manifest was not found: {zip_entry}")


def _is_marker_cot(cot_entry: str, cot_info: dict[str, Any]) -> bool:
    text = f"{cot_entry} {cot_info['uid']}".lower()
    return "isp-routes" in text and not cot_info["type"].startswith("b-m-r")


def _is_route_cot(cot_info: dict[str, Any]) -> bool:
    return cot_info["type"] == "b-m-r" or bool(cot_info["route_points"])


def _image_description(image_info: dict[str, Any], cot_info: dict[str, Any]) -> str:
    return (
        str(image_info.get("ImageDescription") or "").strip()
        or cot_info.get("remarks", "")
        or cot_info.get("callsign", "")
    )


def _image_heading(image_info: dict[str, Any], cot_info: dict[str, Any]) -> float | str:
    heading = _float_or_none(image_info.get("GPSInfo_GPSImgDirection"))
    if heading is not None:
        return heading
    heading = _float_or_none(cot_info.get("sensor_azimuth"))
    if heading is not None:
        return heading
    return ""


def format_polyline(points: Iterable[tuple[float, float]]) -> str:
    """Format route points as editable 'lat,lon; lat,lon' text."""
    return "; ".join(f"{lat:.7f},{lon:.7f}" for lat, lon in points)


def parse_polyline(polyline: Any) -> list[tuple[float, float]]:
    """Parse editable polyline text back into (lat, lon) tuples."""
    if polyline is None:
        return []

    text = str(polyline).strip()
    if not text:
        return []

    # Also accept JSON-ish coordinate lists pasted by a user.
    if text.startswith("["):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list):
            points: list[tuple[float, float]] = []
            for item in parsed:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    first = _float_or_none(item[0])
                    second = _float_or_none(item[1])
                    if first is not None and second is not None:
                        points.append((first, second))
            return points

    points = []
    for segment in text.replace("|", ";").split(";"):
        segment = segment.strip()
        if not segment:
            continue
        parts = [part.strip() for part in segment.split(",")]
        if len(parts) < 2:
            parts = [part.strip() for part in segment.split()]
        if len(parts) < 2:
            continue

        lat = _float_or_none(parts[0])
        lon = _float_or_none(parts[1])
        if lat is None or lon is None:
            continue
        points.append((lat, lon))
    return points


def parse_data_package_zip(zip_bytes: bytes) -> dict[str, list[dict[str, Any]]]:
    """Parse an ATAK data package ZIP into editable LOI, image, and route rows."""
    with ZipFile(BytesIO(zip_bytes)) as package:
        name_lookup = _zip_name_lookup(package)
        manifest_entry = _find_manifest_entry(name_lookup)
        manifest_prefix = manifest_entry[: -len("MANIFEST/manifest.xml")]
        manifest_root = ET.fromstring(package.read(name_lookup[manifest_entry]))
        cot_entries_by_uid, image_entries_by_uid = parse_manifest_root(manifest_root)

        markers: list[dict[str, Any]] = []
        images: list[dict[str, Any]] = []
        routes: list[dict[str, Any]] = []

        for uid, cot_entry in cot_entries_by_uid.items():
            cot_zip_name = _resolve_package_entry(cot_entry, manifest_prefix, name_lookup)
            cot_info = parse_cot_root(ET.fromstring(package.read(cot_zip_name)), uid)

            if _is_marker_cot(cot_entry, cot_info):
                marker_type = cot_info["callsign"] or cot_info["type"]
                markers.append(
                    {
                        "Name": marker_type,
                        "Type": marker_type,
                        "lat": cot_info["lat"],
                        "lon": cot_info["lon"],
                        "date": cot_info["date"],
                    }
                )

            if _is_route_cot(cot_info):
                routes.append(
                    {
                        "name": cot_info["callsign"],
                        "description": cot_info["route_description"],
                        "polyline": format_polyline(cot_info["route_points"]),
                    }
                )

            for image_entry in image_entries_by_uid.get(uid, []):
                image_zip_name = _resolve_package_entry(image_entry, manifest_prefix, name_lookup)
                image_bytes = package.read(image_zip_name)
                try:
                    image_info = extract_image_info(BytesIO(image_bytes))
                except Exception:
                    image_info = {}
                images.append(
                    {
                        "Description": _image_description(image_info, cot_info),
                        "lat": cot_info["lat"],
                        "lon": cot_info["lon"],
                        "heading": _image_heading(image_info, cot_info),
                        "_image_file": Path(image_entry).name,
                        "_image_data_uri": image_thumbnail_data_uri(image_bytes),
                    }
                )

    return {
        "markers": markers,
        "images": images,
        "routes": routes,
    }


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _gpkg_header() -> bytes:
    return b"GP" + bytes([0, 1]) + struct.pack("<i", WGS84_SRS_ID)


def _gpkg_point(lon: float, lat: float) -> bytes:
    return _gpkg_header() + struct.pack("<BI2d", 1, 1, lon, lat)


def _gpkg_linestring(points: list[tuple[float, float]]) -> bytes:
    wkb = struct.pack("<BII", 1, 2, len(points))
    for lat, lon in points:
        wkb += struct.pack("<2d", lon, lat)
    return _gpkg_header() + wkb


def _bounded_point(lat: Any, lon: Any) -> tuple[float, float] | None:
    parsed_lat = _float_or_none(lat)
    parsed_lon = _float_or_none(lon)
    if parsed_lat is None or parsed_lon is None:
        return None
    if not -90 <= parsed_lat <= 90 or not -180 <= parsed_lon <= 180:
        return None
    return parsed_lat, parsed_lon


def _point_bounds(rows: Iterable[dict[str, Any]]) -> tuple[float, float, float, float] | None:
    coords = []
    for row in rows:
        point = _bounded_point(row.get("lat"), row.get("lon"))
        if point:
            lat, lon = point
            coords.append((lon, lat))
    return _bounds(coords)


def _route_bounds(rows: Iterable[dict[str, Any]]) -> tuple[float, float, float, float] | None:
    coords = []
    for row in rows:
        for lat, lon in parse_polyline(row.get("polyline")):
            coords.append((lon, lat))
    return _bounds(coords)


def _bounds(coords: list[tuple[float, float]]) -> tuple[float, float, float, float] | None:
    if not coords:
        return None
    xs = [coord[0] for coord in coords]
    ys = [coord[1] for coord in coords]
    return min(xs), min(ys), max(xs), max(ys)


def _add_gpkg_contents(
    conn: sqlite3.Connection,
    table_name: str,
    geometry_type: str,
    bounds: tuple[float, float, float, float] | None,
) -> None:
    min_x, min_y, max_x, max_y = bounds if bounds else (None, None, None, None)
    timestamp = _utc_timestamp()
    conn.execute(
        """
        INSERT INTO gpkg_contents
            (table_name, data_type, identifier, description, last_change, min_x, min_y, max_x, max_y, srs_id)
        VALUES (?, 'features', ?, '', ?, ?, ?, ?, ?, ?)
        """,
        (table_name, table_name, timestamp, min_x, min_y, max_x, max_y, WGS84_SRS_ID),
    )
    conn.execute(
        """
        INSERT INTO gpkg_geometry_columns
            (table_name, column_name, geometry_type_name, srs_id, z, m)
        VALUES (?, 'geom', ?, ?, 0, 0)
        """,
        (table_name, geometry_type, WGS84_SRS_ID),
    )


def _initialise_gpkg(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA application_id = 1196444487")
    conn.execute("PRAGMA user_version = 10400")
    conn.executescript(
        """
        CREATE TABLE gpkg_spatial_ref_sys (
            srs_name TEXT NOT NULL,
            srs_id INTEGER NOT NULL PRIMARY KEY,
            organization TEXT NOT NULL,
            organization_coordsys_id INTEGER NOT NULL,
            definition TEXT NOT NULL,
            description TEXT
        );

        CREATE TABLE gpkg_contents (
            table_name TEXT NOT NULL PRIMARY KEY,
            data_type TEXT NOT NULL,
            identifier TEXT UNIQUE,
            description TEXT DEFAULT '',
            last_change DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            min_x DOUBLE,
            min_y DOUBLE,
            max_x DOUBLE,
            max_y DOUBLE,
            srs_id INTEGER,
            CONSTRAINT fk_gc_r_srs_id FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys(srs_id)
        );

        CREATE TABLE gpkg_geometry_columns (
            table_name TEXT NOT NULL,
            column_name TEXT NOT NULL,
            geometry_type_name TEXT NOT NULL,
            srs_id INTEGER NOT NULL,
            z TINYINT NOT NULL,
            m TINYINT NOT NULL,
            PRIMARY KEY (table_name, column_name),
            CONSTRAINT fk_gc_tn FOREIGN KEY (table_name) REFERENCES gpkg_contents(table_name),
            CONSTRAINT fk_gc_srs FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys(srs_id)
        );
        """
    )
    conn.executemany(
        """
        INSERT INTO gpkg_spatial_ref_sys
            (srs_name, srs_id, organization, organization_coordsys_id, definition, description)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        [
            ("Undefined Cartesian SRS", -1, "NONE", -1, "undefined", "undefined cartesian coordinate reference system"),
            ("Undefined Geographic SRS", 0, "NONE", 0, "undefined", "undefined geographic coordinate reference system"),
            (
                "WGS 84 geodetic",
                WGS84_SRS_ID,
                "EPSG",
                WGS84_SRS_ID,
                'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
                'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]',
                "longitude/latitude coordinates in decimal degrees",
            ),
        ],
    )


def _create_feature_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE "LOI" (
            fid INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
            geom BLOB,
            "Name" TEXT,
            "Type" TEXT,
            lat REAL,
            lon REAL,
            date TEXT
        );

        CREATE TABLE images (
            fid INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
            geom BLOB,
            Description TEXT,
            lat REAL,
            lon REAL,
            heading REAL
        );

        CREATE TABLE routes (
            fid INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
            geom BLOB,
            name TEXT,
            description TEXT,
            polyline TEXT
        );
        """
    )


def _insert_marker_rows(conn: sqlite3.Connection, rows: Iterable[dict[str, Any]]) -> None:
    for row in rows:
        point = _bounded_point(row.get("lat"), row.get("lon"))
        geom = _gpkg_point(point[1], point[0]) if point else None
        conn.execute(
            'INSERT INTO "LOI" (geom, "Name", "Type", lat, lon, date) VALUES (?, ?, ?, ?, ?, ?)',
            (
                geom,
                row.get("Name", ""),
                row.get("Type", ""),
                _float_or_none(row.get("lat")),
                _float_or_none(row.get("lon")),
                row.get("date", ""),
            ),
        )


def _insert_image_rows(conn: sqlite3.Connection, rows: Iterable[dict[str, Any]]) -> None:
    for row in rows:
        point = _bounded_point(row.get("lat"), row.get("lon"))
        geom = _gpkg_point(point[1], point[0]) if point else None
        conn.execute(
            "INSERT INTO images (geom, Description, lat, lon, heading) VALUES (?, ?, ?, ?, ?)",
            (
                geom,
                row.get("Description", ""),
                _float_or_none(row.get("lat")),
                _float_or_none(row.get("lon")),
                _float_or_none(row.get("heading")),
            ),
        )


def _insert_route_rows(conn: sqlite3.Connection, rows: Iterable[dict[str, Any]]) -> None:
    for row in rows:
        points = parse_polyline(row.get("polyline"))
        geom = _gpkg_linestring(points) if len(points) >= 2 else None
        conn.execute(
            "INSERT INTO routes (geom, name, description, polyline) VALUES (?, ?, ?, ?)",
            (
                geom,
                row.get("name", ""),
                row.get("description", ""),
                row.get("polyline", ""),
            ),
        )


def rows_to_geopackage(
    markers: Iterable[dict[str, Any]],
    images: Iterable[dict[str, Any]],
    routes: Iterable[dict[str, Any]],
) -> bytes:
    """Create a GeoPackage geodatabase from edited table rows."""
    marker_rows = list(markers)
    image_rows = list(images)
    route_rows = list(routes)

    handle = tempfile.NamedTemporaryFile(delete=False, suffix=".gpkg")
    gpkg_path = Path(handle.name)
    handle.close()

    try:
        conn = sqlite3.connect(gpkg_path)
        try:
            _initialise_gpkg(conn)
            _create_feature_tables(conn)
            _add_gpkg_contents(conn, "LOI", "POINT", _point_bounds(marker_rows))
            _add_gpkg_contents(conn, "images", "POINT", _point_bounds(image_rows))
            _add_gpkg_contents(conn, "routes", "LINESTRING", _route_bounds(route_rows))
            _insert_marker_rows(conn, marker_rows)
            _insert_image_rows(conn, image_rows)
            _insert_route_rows(conn, route_rows)
            conn.commit()
        finally:
            conn.close()

        return gpkg_path.read_bytes()
    finally:
        try:
            os.remove(gpkg_path)
        except OSError:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create route and image point JSON from an extracted ATAK data package folder."
    )
    parser.add_argument(
        "package_path",
        nargs="?",
        default="DP-ARTLY11",
        help="Path to the extracted data package folder. Default: DP-ARTLY11",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="data_package_points.json",
        help="Output JSON path. Default: data_package_points.json",
    )
    parser.add_argument(
        "--absolute-images",
        action="store_true",
        help="Write absolute filesystem image paths instead of manifest zipEntry paths.",
    )
    parser.add_argument(
        "--include-empty-cot",
        action="store_true",
        help="Include COT markers even when no images reference them.",
    )
    args = parser.parse_args()

    package_path = Path(args.package_path)
    output = build_output(
        package_path,
        absolute_images=args.absolute_images,
        include_empty_cot=args.include_empty_cot,
    )

    output_path = Path(args.output)
    output_path.write_text(json.dumps(output, indent=4), encoding="utf-8")
    print(f"Wrote {output_path}")


if __name__ == "__main__":
    main()
