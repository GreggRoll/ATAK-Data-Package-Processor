# ATAK Data Package Processor

Convert ATAK data package ZIP files into an interactive map, editable tables, image previews, and a GeoPackage export.

![ATAK Data Package Processor](assets/demo.png)

## What It Does

This Streamlit app processes ATAK data packages such as `DP-FULL.zip` and extracts three operational layers:

- `LOI`: markers from `isp-routes` CoT files
- `Images`: QuickPic and MultiPix image locations, headings, descriptions, and previews
- `Routes`: route CoT files with route name, description, and polyline geometry

The app lets you review the package visually, edit extracted fields, toggle map layers on and off, inspect grouped images on the map, and export the edited result as a GeoPackage (`.gpkg`).

## Features

- Drag-and-drop ZIP upload for ATAK data packages
- Interactive map with toggles for markers, images, and routes
- LOI type icons for common marker types such as hospital, police, school, gas, restricted, and LOI
- Grouped image markers when multiple images share the same latitude and longitude
- Scrollable image popups for MultiPix groups
- Editable tables for LOI, Images, and Routes
- GeoPackage export with separate `LOI`, `images`, and `routes` layers
- Legacy command-line JSON export from extracted package folders

## Input Data

The app expects an ATAK data package ZIP with a manifest at:

```text
MANIFEST/manifest.xml
```

Typical package entries include:

```text
isp-routes-school-.../isp-routes-school-....cot
multipix-.../multipix-....cot
some-image-folder/multipix_....jpg
route-folder/route.cot
```

If an ATAK device cannot export a package larger than 15 MB, copy the package folder directly from the device and zip it on your computer. On a Samsung Galaxy Tab S8, the folder is commonly under:

```text
This PC\Galaxy Tab S8\Internal storage\atak\tools\datapackage
```

## Installation

Use Python 3.10 or newer.

```bash
pip install -r requirements.txt
```

Dependencies:

- `streamlit`
- `pandas`
- `folium`
- `pillow`

## Run The App

```bash
streamlit run streamlit_app.py
```

Then open the local Streamlit URL and upload a data package ZIP, for example:

```text
DP-FULL.zip
```

## App Workflow

1. Upload an ATAK data package ZIP.
2. Use the top toggles to show or hide Markers, Images, and Routes.
3. Review the map.
4. Click image markers to view previews. MultiPix images with the same coordinate are grouped together.
5. Edit the extracted table fields as needed.
6. Click `Export geodatabase (.gpkg)` to download the edited output.

## Extracted Tables

### LOI

Markers from `isp-routes` CoT files become the `LOI` table.

| Field | Source |
| --- | --- |
| `Name` | Defaults to marker type/callsign; editable |
| `Type` | `event/detail/contact/@callsign` |
| `lat` | `event/point/@lat` |
| `lon` | `event/point/@lon` |
| `date` | `event/@time` or `event/@start` |

### Images

QuickPic and MultiPix image entries become the `Images` table. MultiPix rows can share the same `lat`, `lon`, and description while keeping separate headings.

| Field | Source |
| --- | --- |
| `Description` | Image EXIF description, CoT remarks, or CoT callsign |
| `lat` | Image-linked CoT `event/point/@lat` |
| `lon` | Image-linked CoT `event/point/@lon` |
| `heading` | Image EXIF GPS image direction, falling back to CoT sensor azimuth |

Image previews are used by the map only and are not exported as table fields.

### Routes

Route CoT files become the `Routes` table.

| Field | Source |
| --- | --- |
| `name` | Route CoT contact callsign |
| `description` | Route remarks or route attributes |
| `polyline` | Route child link points formatted as `lat,lon; lat,lon` |

## Export

The export button creates a GeoPackage (`.gpkg`) with three feature layers:

- `LOI`: point features
- `images`: point features
- `routes`: line features

The exported geometries use WGS 84 latitude/longitude coordinates (`EPSG:4326`).

## Legacy CLI JSON Export

The original command-line processor still works for extracted package folders.

```bash
python process_data_package.py [package_path] --output data_package_points.json
```

Options:

- `package_path`: extracted package folder, defaults to `DP-ARTLY11`
- `-o, --output`: output JSON path, defaults to `data_package_points.json`
- `--absolute-images`: write absolute image paths instead of manifest-relative paths
- `--include-empty-cot`: include CoT markers even when no images reference them

Example:

```bash
python process_data_package.py DP-FULL -o data_package_points.json --absolute-images
```

## Project Files

- `streamlit_app.py`: Streamlit user interface and map rendering
- `process_data_package.py`: CoT parsing, image metadata extraction, ZIP processing, and GeoPackage export
- `requirements.txt`: Python dependencies
- `assets/demo.png`: README screenshot
- `DP-FULL.zip` / `DP-MANTA.zip`: sample data packages when present locally

## Notes

- The app reads uploaded ZIP files directly; you do not need to extract them first.
- Invalid or missing coordinates are skipped on the map and exported with null geometry where applicable.
- Image thumbnails are generated in memory for map popups.
- GeoPackage export does not embed the original image files.
