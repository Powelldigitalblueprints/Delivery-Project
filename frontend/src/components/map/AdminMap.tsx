/** F4 admin live map: many riders + task pins (Leaflet/OSM, lazy chunk
 *  shared with F2 MapView). Read-only; click a task pin to select it. */
import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import "./map.css";
import { PILOT_POLYGON } from "../../lib/geofence";
import type { BoardRider, BoardTask } from "../../lib/admin";

const TILE_URL = import.meta.env.VITE_TILE_URL ??
  "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const TILE_ATTRIBUTION = import.meta.env.VITE_TILE_ATTRIBUTION ??
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';

const icon = (cls: string, letter: string) => L.divIcon({
  className: "yp-pin-wrap",
  html: `<span class="yp-pin ${cls}" aria-hidden="true"><span>${letter}</span></span>`,
  iconSize: [34, 34], iconAnchor: [17, 30],
});

export default function AdminMap({ riders, tasks, selectedTaskId, onSelectTask }: {
  riders: BoardRider[]; tasks: BoardTask[];
  selectedTaskId: string | null; onSelectTask: (taskId: string) => void;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layersRef = useRef<L.LayerGroup | null>(null);
  const selectRef = useRef(onSelectTask);
  selectRef.current = onSelectTask;

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = L.map(containerRef.current, {
      center: [5.578, -0.172], zoom: 13, scrollWheelZoom: false,
    });
    L.tileLayer(TILE_URL, { attribution: TILE_ATTRIBUTION, maxZoom: 19 }).addTo(map);
    L.polygon(PILOT_POLYGON.map((p) => [p[0], p[1]] as [number, number]),
      { color: "#0b5d3b", weight: 2, fillOpacity: 0.05 }).addTo(map);
    layersRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;
    return () => { map.remove(); mapRef.current = null; layersRef.current = null; };
  }, []);

  useEffect(() => {
    const layers = layersRef.current;
    if (!layers) return;
    layers.clearLayers();
    const now = Date.now();
    for (const t of tasks) {
      const sel = t.taskId === selectedTaskId;
      L.polyline([[t.pickup.latitude, t.pickup.longitude],
        [t.dropoff.latitude, t.dropoff.longitude]],
        { color: sel ? "#b3261e" : "#0b5d3b", weight: sel ? 4 : 2,
          dashArray: "6 6" }).addTo(layers);
      L.marker([t.pickup.latitude, t.pickup.longitude],
        { icon: icon("yp-pin-pickup", "P") })
        .bindTooltip(`${t.reference} pickup · ${t.pickupArea}`)
        .on("click", () => selectRef.current(t.taskId)).addTo(layers);
      L.marker([t.dropoff.latitude, t.dropoff.longitude],
        { icon: icon("yp-pin-dropoff", "D") })
        .bindTooltip(`${t.reference} dropoff · ${t.dropoffArea} · ${t.status}`)
        .on("click", () => selectRef.current(t.taskId)).addTo(layers);
    }
    for (const r of riders) {
      if (!r.isOnline || r.latitude == null || r.longitude == null) continue;
      const stale = !r.lastLocationAt
        || now - Date.parse(r.lastLocationAt) > 60e3;
      L.marker([r.latitude, r.longitude],
        { icon: icon(`yp-pin-rider${stale ? " yp-pin-stale" : ""}`, "R") })
        .bindTooltip(`${r.name}${stale ? " (stale fix)" : ""}` +
          (r.activeTaskReference ? ` · ${r.activeTaskReference}` : " · idle"))
        .addTo(layers);
    }
  }, [riders, tasks, selectedTaskId]);

  return <div ref={containerRef} className="admin-map" role="application"
    aria-label="Admin live map: riders and delivery tasks in the pilot zone" />;
}
