# ATAK Data Package Processor

This project processes ATAK (Android Tactical Assault Kit) data package exports to extract and organize image metadata and location data into a structured JSON format.

## Description

The main script `process_data_package.py` parses an extracted ATAK data package folder, extracts EXIF metadata from images, and combines it with Cursor on Target (CoT) location data to create a JSON file containing routes and image points.

Key features:
- Extracts image metadata including format, size, EXIF data (GPS coordinates, timestamps, etc.)
- Parses CoT XML files for location and callsign information
- Organizes data into QuicPix and MultiPix categories
- Generates routes based on parent callsigns

## Requirements

- Python 3.10+
- Streamlit
- pandas
- Folium
- Pillow

## Installation

1. Ensure Python 3.10+ is installed
2. Install required dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Clone or download the project files

## Usage

### Streamlit app

Run the app:

```bash
streamlit run streamlit_app.py
```

Then drop in a data package ZIP such as `DP-FULL.zip`. The app builds:

- a LOI table from `isp-routes` marker COT files
- an Images table from QuickPic and MultiPix image COT/image pairs
- a Routes table from route COT files
- a map with toggles for markers, images, and routes
- LOI type icons and grouped image markers with image previews
- a GeoPackage (`.gpkg`) geodatabase export from the edited table values

### Command-line JSON export

Run the script from the command line:

```bash
python process_data_package.py [options]
```

### Arguments

- `package_path`: Path to the extracted data package folder (default: "DP-ARTLY11")
- `-o, --output`: Output JSON file path (default: "data_package_points.json")
- `--absolute-images`: Use absolute filesystem paths for images instead of manifest zipEntry paths
- `--include-empty-cot`: Include CoT markers even when no images reference them

### Example

```bash
python process_data_package.py DP-ARTLY11 -o output.json --absolute-images
```

## Output Format

The output JSON contains two main sections:

- `Routes`: Array of route objects with callsign and points
- `Points`: Object with "QuicPix" and "MultiPix" arrays containing point data

Each point includes:
- Latitude and longitude
- Callsign
- Array of images with paths and metadata

## Files

- `process_data_package.py`: Main processing script
- `data_package_points.json`: Example output file
- `DP-ARTLY11/`: Sample data package folder
- Various notebooks for data exploration and processing

## Notes

- The script expects the data package to have a `MANIFEST/manifest.xml` file
- Images are identified by common extensions (.jpg, .jpeg, .png, etc.)
- EXIF data is extracted and converted to JSON-serializable formats
