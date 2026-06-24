from __future__ import annotations

import hashlib
import html
from pathlib import Path
from typing import Any

import folium
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from process_data_package import parse_data_package_zip, parse_polyline, rows_to_geopackage


MARKER_COLUMNS = ["Name", "Type", "lat", "lon", "date"]
IMAGE_COLUMNS = ["Description", "lat", "lon", "heading", "_image_file", "_image_data_uri"]
ROUTE_COLUMNS = ["name", "description", "polyline"]

MAP_CSS = """
<style>
.loi-icon,
.image-icon {
    align-items: center;
    border: 2px solid #ffffff;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.35);
    color: #ffffff;
    display: flex;
    font-family: Arial, sans-serif;
    font-size: 10px;
    font-weight: 700;
    height: 34px;
    justify-content: center;
    line-height: 1;
    text-align: center;
    width: 34px;
}
.loi-icon {
    border-radius: 9px;
}
.loi-icon svg {
    fill: none;
    height: 23px;
    stroke: #ffffff;
    stroke-linecap: round;
    stroke-linejoin: round;
    stroke-width: 2;
    width: 23px;
}
.image-icon {
    background: #0f766e;
    border-radius: 50%;
    flex-direction: column;
}
.image-icon__count {
    font-size: 14px;
}
.image-icon__label {
    font-size: 8px;
    margin-top: 1px;
}
.atak-tooltip {
    font-family: Arial, sans-serif;
    font-size: 12px;
    line-height: 1.35;
}
.leaflet-popup-content {
    max-height: 440px;
    overflow-y: auto;
}
.image-popup {
    font-family: Arial, sans-serif;
    max-height: 420px;
    max-width: 390px;
    overflow-x: hidden;
    overflow-y: auto;
    padding-right: 6px;
}
.image-popup__item {
    border-bottom: 1px solid #e2e8f0;
    margin-bottom: 10px;
    padding-bottom: 10px;
}
.image-popup__item:last-child {
    border-bottom: 0;
    margin-bottom: 0;
    padding-bottom: 0;
}
.image-popup img {
    border-radius: 6px;
    display: block;
    margin-top: 6px;
    max-height: 170px;
    max-width: 330px;
}
.route-popup {
    font-family: Arial, sans-serif;
    max-width: 320px;
}
</style>
"""


def _initialise_toggle(key: str) -> None:
    if key not in st.session_state:
        st.session_state[key] = True


def _layer_toggles() -> None:
    col_markers, col_images, col_routes = st.columns(3)
    with col_markers:
        st.toggle("Markers", key="show_markers")
    with col_images:
        st.toggle("Images", key="show_images")
    with col_routes:
        st.toggle("Routes", key="show_routes")


def _data_frame(records: list[dict[str, Any]], columns: list[str]) -> pd.DataFrame:
    frame = pd.DataFrame(records)
    for column in columns:
        if column not in frame:
            frame[column] = ""
    return frame[columns]


def _package_key(file_name: str, package_bytes: bytes) -> str:
    digest = hashlib.sha256(package_bytes).hexdigest()[:12]
    return f"{file_name}:{len(package_bytes)}:{digest}"


def _load_package(file_name: str, package_bytes: bytes) -> None:
    package_key = _package_key(file_name, package_bytes)
    if st.session_state.get("package_key") == package_key:
        return

    parsed = parse_data_package_zip(package_bytes)
    st.session_state.package_key = package_key
    st.session_state.package_name = Path(file_name).stem or "data-package"
    st.session_state.markers_df = _data_frame(parsed["markers"], MARKER_COLUMNS)
    st.session_state.images_df = _data_frame(parsed["images"], IMAGE_COLUMNS)
    st.session_state.routes_df = _data_frame(parsed["routes"], ROUTE_COLUMNS)


def _safe(value: Any) -> str:
    if value is None:
        return ""
    if pd.isna(value):
        return ""
    return html.escape(str(value))


def _number(value: Any) -> float | None:
    parsed = pd.to_numeric(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return float(parsed)


def _valid_point(row: dict[str, Any]) -> tuple[float, float] | None:
    lat = _number(row.get("lat"))
    lon = _number(row.get("lon"))
    if lat is None or lon is None:
        return None
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        return None
    return lat, lon


def _tooltip(label: Any, description: Any) -> folium.Tooltip:
    return folium.Tooltip(
        f'<div class="atak-tooltip">{_safe(label)}<br>{_safe(description)}</div>',
        sticky=True,
    )


def _loi_style(loi_type: Any) -> tuple[str, str]:
    value = str(loi_type or "").lower()
    if "hospital" in value:
        return "hospital", "#dc2626"
    if "police" in value:
        return "police", "#2563eb"
    if "school" in value:
        return "school", "#4d7c0f"
    if "gas" in value or "fuel" in value:
        return "gas", "#d97706"
    if "restricted" in value:
        return "restricted", "#7c2d12"
    if "loi" in value:
        return "loi", "#7c3aed"

    return "default", "#475569"


def _loi_svg(symbol: str) -> str:
    svgs = {
        "hospital": '<svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
        "police": '<svg viewBox="0 0 24 24"><path d="M12 3l7 3v5c0 5-3.5 8-7 10-3.5-2-7-5-7-10V6l7-3z"/><path d="M12 8v6M9 11h6"/></svg>',
        "school": '<svg viewBox="0 0 24 24"><path d="M3 10l9-5 9 5-9 5-9-5z"/><path d="M6 12v5l6 3 6-3v-5"/></svg>',
        "gas": '<svg viewBox="0 0 24 24"><path d="M7 21V5h8v16"/><path d="M6 21h10"/><path d="M9 8h4"/><path d="M15 8h2l2 2v7a2 2 0 0 1-4 0v-4"/></svg>',
        "restricted": '<svg viewBox="0 0 24 24"><path d="M12 3l10 18H2L12 3z"/><path d="M12 9v5M12 17h.01"/></svg>',
        "loi": '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4"/></svg>',
        "default": '<svg viewBox="0 0 24 24"><path d="M12 21s7-5.2 7-11a7 7 0 0 0-14 0c0 5.8 7 11 7 11z"/><circle cx="12" cy="10" r="2.5"/></svg>',
    }
    return svgs.get(symbol, svgs["default"])


def _loi_icon(loi_type: Any) -> folium.DivIcon:
    symbol, color = _loi_style(loi_type)
    return folium.DivIcon(
        html=f'<div class="loi-icon" style="background:{color};">{_loi_svg(symbol)}</div>',
        icon_size=(34, 34),
        icon_anchor=(17, 17),
    )


def _image_icon(count: int) -> folium.DivIcon:
    return folium.DivIcon(
        html=(
            '<div class="image-icon">'
            f'<span class="image-icon__count">{count}</span>'
            '<span class="image-icon__label">IMG</span>'
            "</div>"
        ),
        icon_size=(34, 34),
        icon_anchor=(17, 17),
    )


def _popup_line(label: str, value: Any) -> str:
    safe_value = _safe(value)
    if not safe_value:
        return ""
    return f"<div><strong>{html.escape(label)}:</strong> {safe_value}</div>"


def _marker_popup(row: dict[str, Any]) -> folium.Popup:
    content = (
        '<div class="route-popup">'
        f"<strong>{_safe(row.get('Name'))}</strong>"
        f"{_popup_line('Type', row.get('Type'))}"
        f"{_popup_line('Date', row.get('date'))}"
        "</div>"
    )
    return folium.Popup(content, max_width=340)


def _route_popup(row: dict[str, Any], point_count: int) -> folium.Popup:
    content = (
        '<div class="route-popup">'
        f"<strong>{_safe(row.get('name'))}</strong>"
        f"{_popup_line('Description', row.get('description'))}"
        f"{_popup_line('Vertices', point_count)}"
        "</div>"
    )
    return folium.Popup(content, max_width=340)


def _image_group_key(row: dict[str, Any]) -> tuple[float, float] | None:
    point = _valid_point(row)
    if point is None:
        return None
    lat, lon = point
    return round(lat, 7), round(lon, 7)


def _image_groups(frame: pd.DataFrame) -> dict[tuple[float, float], list[dict[str, Any]]]:
    groups: dict[tuple[float, float], list[dict[str, Any]]] = {}
    for row in frame.to_dict("records"):
        key = _image_group_key(row)
        if key is None:
            continue
        groups.setdefault(key, []).append(row)
    return groups


def _image_group_label(rows: list[dict[str, Any]]) -> tuple[str, str]:
    descriptions = [str(row.get("Description", "")).strip() for row in rows if str(row.get("Description", "")).strip()]
    unique_descriptions = list(dict.fromkeys(descriptions))
    if len(rows) == 1:
        label = descriptions[0] if descriptions else "Image"
        return label, label
    if len(unique_descriptions) == 1:
        return unique_descriptions[0], unique_descriptions[0]
    return f"{len(rows)} images", ", ".join(unique_descriptions[:3])


def _image_group_popup(rows: list[dict[str, Any]]) -> folium.Popup:
    items = []
    for row in rows:
        image_html = ""
        image_uri = str(row.get("_image_data_uri", "") or "")
        if image_uri:
            image_html = f'<img src="{html.escape(image_uri)}" alt="{_safe(row.get("Description"))}">'
        details = (
            '<div class="image-popup__item">'
            f"<strong>{_safe(row.get('Description') or 'Image')}</strong>"
            f"{_popup_line('Heading', row.get('heading'))}"
            f"{_popup_line('File', row.get('_image_file'))}"
            f"{image_html}"
            "</div>"
        )
        items.append(details)

    content = '<div class="image-popup">' + "".join(items) + "</div>"
    return folium.Popup(content, max_width=420, max_height=450)


def _map_center(coords: list[tuple[float, float]]) -> tuple[float, float]:
    if not coords:
        return 39.5, -98.35
    return sum(lat for lat, _ in coords) / len(coords), sum(lon for _, lon in coords) / len(coords)


def _fit_bounds(map_obj: folium.Map, coords: list[tuple[float, float]]) -> None:
    if not coords:
        return
    min_lat = min(lat for lat, _ in coords)
    max_lat = max(lat for lat, _ in coords)
    min_lon = min(lon for _, lon in coords)
    max_lon = max(lon for _, lon in coords)
    if min_lat == max_lat and min_lon == max_lon:
        map_obj.location = [min_lat, min_lon]
        map_obj.options["zoom"] = 16
        return
    map_obj.fit_bounds([[min_lat, min_lon], [max_lat, max_lon]], padding=(24, 24))


def _build_map(markers_df: pd.DataFrame, images_df: pd.DataFrame, routes_df: pd.DataFrame) -> folium.Map | None:
    coords: list[tuple[float, float]] = []

    for frame in (markers_df, images_df):
        for row in frame.to_dict("records"):
            point = _valid_point(row)
            if point:
                coords.append(point)

    for row in routes_df.to_dict("records"):
        coords.extend(parse_polyline(row.get("polyline")))

    map_obj = folium.Map(
        location=_map_center(coords),
        zoom_start=13 if coords else 4,
        tiles="CartoDB positron",
        control_scale=True,
    )
    map_obj.get_root().header.add_child(folium.Element(MAP_CSS))

    selected_layer_count = 0

    if st.session_state.show_routes:
        route_group = folium.FeatureGroup(name="Routes", show=True)
        for row in routes_df.to_dict("records"):
            points = parse_polyline(row.get("polyline"))
            if len(points) < 2:
                continue
            selected_layer_count += 1
            label = row.get("name") or "Route"
            description = row.get("description") or label
            folium.PolyLine(
                locations=points,
                color="#2563eb",
                weight=5,
                opacity=0.82,
                tooltip=_tooltip(label, description),
                popup=_route_popup(row, len(points)),
            ).add_to(route_group)
        route_group.add_to(map_obj)

    if st.session_state.show_markers:
        marker_group = folium.FeatureGroup(name="LOI", show=True)
        for row in markers_df.to_dict("records"):
            point = _valid_point(row)
            if point is None:
                continue
            selected_layer_count += 1
            label = row.get("Name") or row.get("Type") or "LOI"
            description = row.get("Type") or label
            folium.Marker(
                location=point,
                icon=_loi_icon(description),
                tooltip=_tooltip(label, description),
                popup=_marker_popup(row),
            ).add_to(marker_group)
        marker_group.add_to(map_obj)

    if st.session_state.show_images:
        image_group = folium.FeatureGroup(name="Images", show=True)
        for (lat, lon), rows in _image_groups(images_df).items():
            selected_layer_count += 1
            label, description = _image_group_label(rows)
            folium.Marker(
                location=(lat, lon),
                icon=_image_icon(len(rows)),
                tooltip=_tooltip(label, description),
                popup=_image_group_popup(rows),
            ).add_to(image_group)
        image_group.add_to(map_obj)

    folium.LayerControl(collapsed=True).add_to(map_obj)
    _fit_bounds(map_obj, coords)

    if selected_layer_count == 0:
        return None
    return map_obj


def _render_map(map_obj: folium.Map) -> None:
    components.html(map_obj.get_root().render(), height=660, scrolling=False)


def _editor_key(name: str) -> str:
    return f"{name}_{st.session_state.get('package_key', 'empty')}"


def _export_rows(frame: pd.DataFrame, columns: list[str]) -> list[dict[str, Any]]:
    return frame[[column for column in columns if column in frame]].to_dict("records")


def main() -> None:
    st.set_page_config(page_title="ATAK Data Package Processor", layout="wide")

    _initialise_toggle("show_markers")
    _initialise_toggle("show_images")
    _initialise_toggle("show_routes")

    st.title("ATAK Data Package Processor")
    _layer_toggles()

    uploaded_file = st.file_uploader("Drop an ATAK data package ZIP", type=["zip"])
    if uploaded_file is None:
        st.info("Upload a package such as DP-FULL.zip to build the map, editable tables, and geodatabase export.")
        return

    try:
        package_bytes = uploaded_file.getvalue()
        _load_package(uploaded_file.name, package_bytes)
    except Exception as exc:
        st.error(f"Could not process this data package: {exc}")
        return

    map_obj = _build_map(st.session_state.markers_df, st.session_state.images_df, st.session_state.routes_df)
    if map_obj is None:
        st.info("No selected map layers have valid geometry.")
    else:
        _render_map(map_obj)

    st.subheader("LOI")
    st.session_state.markers_df = st.data_editor(
        st.session_state.markers_df,
        key=_editor_key("markers_editor"),
        hide_index=True,
        use_container_width=True,
        num_rows="dynamic",
        column_config={
            "lat": st.column_config.NumberColumn("lat", format="%.7f"),
            "lon": st.column_config.NumberColumn("lon", format="%.7f"),
        },
    )

    st.subheader("Images")
    st.session_state.images_df = st.data_editor(
        st.session_state.images_df,
        key=_editor_key("images_editor"),
        hide_index=True,
        use_container_width=True,
        num_rows="dynamic",
        column_config={
            "lat": st.column_config.NumberColumn("lat", format="%.7f"),
            "lon": st.column_config.NumberColumn("lon", format="%.7f"),
            "heading": st.column_config.NumberColumn("heading", format="%.2f"),
            "_image_file": None,
            "_image_data_uri": None,
        },
    )

    st.subheader("Routes")
    st.session_state.routes_df = st.data_editor(
        st.session_state.routes_df,
        key=_editor_key("routes_editor"),
        hide_index=True,
        use_container_width=True,
        num_rows="dynamic",
    )

    export_bytes = rows_to_geopackage(
        _export_rows(st.session_state.markers_df, MARKER_COLUMNS),
        _export_rows(st.session_state.images_df, ["Description", "lat", "lon", "heading"]),
        _export_rows(st.session_state.routes_df, ROUTE_COLUMNS),
    )
    st.download_button(
        "Export geodatabase (.gpkg)",
        data=export_bytes,
        file_name=f"{st.session_state.package_name}.gpkg",
        mime="application/geopackage+sqlite3",
        use_container_width=True,
    )


if __name__ == "__main__":
    main()
