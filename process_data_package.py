#!/usr/bin/env python3
"""Build image point JSON from an ATAK data package folder."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from PIL import Image
import os
from PIL.ExifTags import TAGS, GPSTAGS

def serialize_value(value):
    """Convert PIL IFDRational and similar objects to JSON-serializable types."""
    if hasattr(value, '__float__'):
        return float(value)
    elif isinstance(value, (tuple, list)):
        return [serialize_value(v) for v in value]
    elif isinstance(value, dict):
        return {k: serialize_value(v) for k, v in value.items()}
    else:
        return value

def tag_name(tag_id):
    return TAGS.get(tag_id, tag_id)

def gps_tag_name(gps_id):
    return GPSTAGS.get(gps_id, gps_id)

def extract_image_info(image_path):
# Open the image

    img = Image.open(image_path)

    image_info = {
        "format": img.format,
        "mode": img.mode,
        "size": img.size,
    }

    exif_data = img._getexif()

    if exif_data:
        for tag_id, value in exif_data.items():
            name = tag_name(tag_id)
            if isinstance(value, dict):
                for sub_id, sub_value in value.items():
                    image_info[f"{name}_{gps_tag_name(sub_id)}"] = serialize_value(sub_value)
            else:
                image_info[name] = serialize_value(value)
    # print(image_info)
    return {
            "ImageDescription": image_info.get('ImageDescription', ''),
            "GPSInfo_GPSImgDirection": image_info.get('GPSInfo_GPSImgDirection'),
            "DateTime": image_info.get('DateTime'),
            "DateTimeOriginal": image_info.get('DateTimeOriginal'),
        }


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp"}


def local_name(tag: str) -> str:
    """Return an XML tag name without a namespace."""
    return tag.rsplit("}", 1)[-1].lower()


def child_by_name(element: ET.Element, name: str) -> ET.Element | None:
    name = name.lower()
    for child in element:
        if local_name(child.tag) == name:
            return child
    return None


def children_by_name(element: ET.Element, name: str) -> list[ET.Element]:
    name = name.lower()
    return [child for child in element if local_name(child.tag) == name]


def parameter_value(content: ET.Element, parameter_name: str) -> str | None:
    parameter_name = parameter_name.lower()
    for parameter in children_by_name(content, "parameter"):
        if parameter.attrib.get("name", "").lower() == parameter_name:
            return parameter.attrib.get("value")
    return None


def parse_manifest(manifest_path: Path) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Return COT zip entries and image zip entries keyed by UID."""
    root = ET.parse(manifest_path).getroot()
    contents = child_by_name(root, "contents")
    if contents is None:
        raise ValueError(f"No <Contents> element found in {manifest_path}")

    cot_entries_by_uid: dict[str, str] = {}
    image_entries_by_uid: dict[str, list[str]] = defaultdict(list)

    for content in children_by_name(contents, "content"):
        if content.attrib.get("ignore", "false").lower() == "true":
            continue

        zip_entry = content.attrib.get("zipEntry")
        uid = parameter_value(content, "uid")
        if not zip_entry or not uid:
            continue

        suffix = Path(zip_entry).suffix.lower()
        normalized_entry = zip_entry.replace("\\", "/")
        if suffix == ".cot":
            cot_entries_by_uid[uid] = normalized_entry
        elif suffix in IMAGE_EXTENSIONS:
            image_entries_by_uid[uid].append(normalized_entry)

    return cot_entries_by_uid, dict(image_entries_by_uid)


def parse_cot(cot_path: Path) -> dict[str, Any]:
    root = ET.parse(cot_path).getroot()
    point = child_by_name(root, "point")
    detail = child_by_name(root, "detail")

    if point is None:
        raise ValueError(f"No <point> element found in {cot_path}")

    contact = child_by_name(detail, "contact") if detail is not None else None
    link = child_by_name(detail, "link") if detail is not None else None

    return {
        "uid": root.attrib.get("uid", cot_path.stem),
        "type": root.attrib.get("type", ""),
        "lat": float(point.attrib["lat"]),
        "lon": float(point.attrib["lon"]),
        "callsign": (contact.attrib.get("callsign") if contact is not None else None)
        or root.attrib.get("uid", cot_path.stem),
        "parent_callsign": link.attrib.get("parent_callsign") if link is not None else None,
    }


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


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create route and image point JSON from an ATAK data package folder."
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
