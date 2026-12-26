/**
 * Leaflet + OpenStreetMap map (F2). This module — and Leaflet itself — is
 * lazy-loaded via React.lazy from the booking/tracking pages, so the
 * initial bundle stays lean; Leaflet CSS rides in this chunk too.
 *
 * Tiles: OSM standard layer with attribution (usage policy: low-volume
 * pilot use; set VITE_TILE_URL/VITE_TILE_ATTRIBUTION to a dedicated tile
 * provider or self-hosted tiles before scale). Pins are divIcons, so no
 * marker image assets are bundled or fetched.
 */
import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import "./map.css";
import { PILOT_POLYGON } from "../../lib/geofence";
import { displayRoute, type LatLng } from "../../lib/geo";

export type PinId = "pickup" | "dropoff";

export interface MapViewProps {
  pickup?: LatLng | null;
  dropoff?: LatLng | null;
  rider?: LatLng | null;
  riderStale?: boolean;
  /** GPS accuracy radius (m) drawn around the rider pin. */
  riderAccuracyM?: number | null;
  /** Pin that a map tap moves (booking). Null = read-only (tracking). */
  activePin?: PinId | null;
  onPinChange?: (pin: PinId, position: LatLng) => void;
  onPinSelect?: (pin: PinId) => void;
  /** Manual rider pin (pilot fallback when GPS is wrong): tap/drag moves R. */
  onRiderPinChange?: (position: LatLng) => void;
  showZone?: boolean;
  showRoute?: boolean;
  heightPx?: number;
  ariaLabel: string;
}

const TILE_URL = import.meta.env.VITE_TILE_URL ??
  "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const TILE_ATTRIBUTION = import.meta.env.VITE_TILE_ATTRIBUTION ??
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';

/** Pilot-zone centre (Cantonments) — default view before pins are known. */
const PILOT_CENTRE: L.LatLngExpression = [5.578, -0.172];

function pinIcon(kind: PinId | "rider", active: boolean, stale = false): L.DivIcon {
  const letter = kind === "pickup" ? "P" : kind === "dropoff" ? "D" : "R";
  const cls = `yp-pin yp-pin-${kind}${active ? " yp-pin-active" : ""}${stale ? " yp-pin-stale" : ""}`;
  return L.divIcon({
    className: "yp-pin-wrap",
    html: `<span class="${cls}" aria-hidden="true"><span>${letter}</span></span>`,
    iconSize: [34, 34],
    iconAnchor: [17, 30],
  });
}

export default function MapView(props: MapViewProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layersRef = useRef<L.LayerGroup | null>(null);
  const fittedRef = useRef(false);
  // Latest callbacks/props for Leaflet event handlers bound once.
  const propsRef = useRef(props);
  propsRef.current = props;

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = L.map(containerRef.current, {
      center: PILOT_CENTRE, zoom: 13,
      scrollWheelZoom: false, // page scroll wins; pinch/buttons still zoom
      attributionControl: true,
    });
    L.tileLayer(TILE_URL, { attribution: TILE_ATTRIBUTION, maxZoom: 19 }).addTo(map);
    layersRef.current = L.layerGroup().addTo(map);
    map.on("click", (e: L.LeafletMouseEvent) => {
      const p = propsRef.current;
      if (p.onRiderPinChange)
        p.onRiderPinChange({ latitude: e.latlng.lat, longitude: e.latlng.lng });
      else if (p.activePin && p.onPinChange)
        p.onPinChange(p.activePin, { latitude: e.latlng.lat, longitude: e.latlng.lng });
    });
    mapRef.current = map;
    return () => { map.remove(); mapRef.current = null; layersRef.current = null; fittedRef.current = false; };
  }, []);

  const { pickup, dropoff, rider, riderStale, riderAccuracyM, activePin, showZone, showRoute } = props;
  useEffect(() => {
    const map = mapRef.current;
    const layers = layersRef.current;
    if (!map || !layers) return;
    layers.clearLayers();

    if (showZone) {
      L.polygon(PILOT_POLYGON.map(([lat, lng]) => [lat, lng] as L.LatLngExpression), {
        color: "#0b5d3b", weight: 2, dashArray: "6 5",
        fillColor: "#0b5d3b", fillOpacity: 0.07,
      }).addTo(layers).bindTooltip("YenkoPa pilot zone", { sticky: true });
    }
    if (showRoute && pickup && dropoff) {
      L.polyline(displayRoute(pickup, dropoff).map(
        (p) => [p.latitude, p.longitude] as L.LatLngExpression), {
        color: "#0b5d3b", weight: 4, opacity: 0.75, dashArray: "1 7", lineCap: "round",
      }).addTo(layers);
    }
    const addPin = (kind: PinId | "rider", pos: LatLng | null | undefined,
      title: string, stale = false) => {
      if (!pos) return;
      const draggable = kind === "rider"
        ? !!propsRef.current.onRiderPinChange
        : !!propsRef.current.onPinChange;
      const marker = L.marker([pos.latitude, pos.longitude], {
        icon: pinIcon(kind, activePin === kind, stale),
        draggable, title, keyboard: true,
        alt: title,
      }).addTo(layers);
      marker.bindTooltip(title, { direction: "top", offset: [0, -28] });
      if (kind !== "rider") {
        marker.on("click", () => propsRef.current.onPinSelect?.(kind));
        marker.on("dragend", () => {
          const ll = marker.getLatLng();
          propsRef.current.onPinChange?.(kind, { latitude: ll.lat, longitude: ll.lng });
        });
      } else if (propsRef.current.onRiderPinChange) {
        marker.on("dragend", () => {
          const ll = marker.getLatLng();
          propsRef.current.onRiderPinChange?.(
            { latitude: ll.lat, longitude: ll.lng });
        });
      }
    };
    addPin("pickup", pickup, "Pickup (P)");
    addPin("dropoff", dropoff, "Dropoff (D)");
    if (rider && riderAccuracyM != null && riderAccuracyM > 0)
      L.circle([rider.latitude, rider.longitude], {
        radius: riderAccuracyM, color: "#b45309", weight: 1,
        fillColor: "#b45309", fillOpacity: 0.12,
      }).addTo(layers);
    addPin("rider", rider, riderStale ? "Rider (R) — signal delayed" : "Rider (R)", riderStale);

    // Fit once when we first have something to frame; never yank the view
    // while the user is dragging a pin or watching the rider move.
    if (!fittedRef.current) {
      const points = [pickup, dropoff, rider].filter(Boolean) as LatLng[];
      if (points.length > 1) {
        map.fitBounds(L.latLngBounds(points.map(
          (p) => [p.latitude, p.longitude] as L.LatLngExpression)).pad(0.18));
        fittedRef.current = true;
      } else if (points.length === 1) {
        map.setView([points[0].latitude, points[0].longitude], 14);
        fittedRef.current = true;
      }
    }
  }, [pickup, dropoff, rider, riderStale, riderAccuracyM, activePin, showZone, showRoute, props.onRiderPinChange]);

  const recentre = () => {
    const map = mapRef.current;
    if (!map) return;
    const points = [props.pickup, props.dropoff, props.rider].filter(Boolean) as LatLng[];
    if (points.length > 1)
      map.fitBounds(L.latLngBounds(points.map(
        (p) => [p.latitude, p.longitude] as L.LatLngExpression)).pad(0.18));
    else if (points.length === 1)
      map.setView([points[0].latitude, points[0].longitude], 14);
    else map.setView(PILOT_CENTRE, 13);
  };

  return (
    <div className="yp-map-shell">
      <div ref={containerRef} className="yp-map" role="application"
        aria-label={props.ariaLabel}
        style={{ height: props.heightPx ?? 320 }} />
      <button type="button" className="yp-map-recentre" onClick={recentre}>
        Recentre
      </button>
    </div>
  );
}
