/**
 * Address autocomplete for booking pickup/dropoff (P3).
 *
 * Live mode: debounced Nominatim search (lib/places — 900 ms debounce,
 * >=1.1 s between requests, cached, Ghana/Accra-biased) with attribution.
 * Mock mode: SAMPLE suggestions from the preset pilot areas, no network.
 * Selecting a suggestion sets the booking pin/coords + address/area via
 * onSelect; the manual address/landmark inputs and map pin stay available
 * and editable afterwards — search is a shortcut, never a requirement.
 */
import { useEffect, useId, useRef, useState } from "react";
import { API_MODE } from "../api";
import { NOMINATIM_ATTRIBUTION } from "../lib/geocode";
import {
  createAddressSearcher, MIN_SEARCH_QUERY_LENGTH, normalizeQuery,
  sampleAddressSuggestions, type AddressSuggestion,
} from "../lib/places";

// One shared searcher: debounce + cache + rate limit across both fields,
// so pickup and dropoff typing can never double up Nominatim requests.
const searcher = createAddressSearcher({
  baseUrl: import.meta.env.VITE_NOMINATIM_SEARCH_URL,
});

type Status = "idle" | "loading" | "done" | "unavailable";

export interface AddressSearchProps {
  label: string;
  placeholder: string;
  onSelect: (suggestion: AddressSuggestion) => void;
}

export default function AddressSearch(props: AddressSearchProps) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const listId = `address-search-${uid}`;
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<AddressSuggestion[]>([]);
  const [status, setStatus] = useState<Status>("idle");
  const [open, setOpen] = useState(false);
  const [highlight, setHighlight] = useState(-1);
  const seq = useRef(0);
  // Set when a selection fills the box, so that fill does not re-search.
  const suppress = useRef(false);

  useEffect(() => {
    if (suppress.current) { suppress.current = false; return; }
    const mySeq = ++seq.current;
    if (normalizeQuery(query).length < MIN_SEARCH_QUERY_LENGTH) {
      setResults([]); setStatus("idle"); setOpen(false); setHighlight(-1);
      // Also cancels any queued (not yet sent) search in the searcher.
      void searcher.search(query);
      return;
    }
    setStatus("loading");
    if (API_MODE === "mock") {
      setResults(sampleAddressSuggestions(query)); // SAMPLE, no network
      setStatus("done"); setOpen(true); setHighlight(-1);
      return;
    }
    void searcher.search(query).then((found) => {
      if (seq.current !== mySeq) return; // user typed on: stale result
      if (found === null) {
        setResults([]); setStatus("unavailable");
      } else {
        setResults(found); setStatus("done");
      }
      setOpen(true); setHighlight(-1);
    });
  }, [query]);

  function choose(suggestion: AddressSuggestion) {
    suppress.current = true;
    seq.current += 1;
    setQuery(suggestion.addressText);
    setResults([]); setStatus("idle"); setOpen(false); setHighlight(-1);
    props.onSelect(suggestion);
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!results.length) return;
      e.preventDefault();
      setOpen(true);
      setHighlight((h) => {
        const next = e.key === "ArrowDown" ? h + 1 : h - 1;
        return (next + results.length) % results.length;
      });
    } else if (e.key === "Enter" && open && results.length) {
      e.preventDefault();
      choose(results[highlight >= 0 ? highlight : 0]);
    } else if (e.key === "Escape") {
      setOpen(false); setHighlight(-1);
    }
  }

  const showList = open && results.length > 0;
  const searched = normalizeQuery(query).length >= MIN_SEARCH_QUERY_LENGTH;

  return (
    <div className="address-search">
      <label htmlFor={listId}>{props.label}</label>
      <input
        id={listId}
        value={query}
        placeholder={props.placeholder}
        autoComplete="off"
        role="combobox"
        aria-expanded={showList}
        aria-controls={`${listId}-list`}
        aria-activedescendant={
          highlight >= 0 ? `${listId}-opt-${highlight}` : undefined}
        onChange={(e) => setQuery(e.target.value)}
        onFocus={() => { if (results.length) setOpen(true); }}
        onBlur={() => { setOpen(false); setHighlight(-1); }}
        onKeyDown={onKeyDown} />
      {showList && (
        <ul className="address-search-list" role="listbox" id={`${listId}-list`}>
          {results.map((r, i) => (
            <li key={r.id}
              id={`${listId}-opt-${i}`}
              role="option"
              aria-selected={i === highlight}
              className={i === highlight ? "on" : ""}
              // mousedown (not click) so selection lands before blur.
              onMouseDown={(e) => { e.preventDefault(); choose(r); }}
              onMouseEnter={() => setHighlight(i)}>
              {r.label}
            </li>
          ))}
        </ul>
      )}
      {searched && status === "loading" && (
        <p className="hint" aria-live="polite">Searching addresses…</p>)}
      {searched && status === "done" && results.length === 0 && (
        <p className="hint" aria-live="polite">
          No matches found. Drop the pin on the map and type the address
          and a nearby landmark below instead.
        </p>)}
      {searched && status === "unavailable" && (
        <p className="hint" aria-live="polite">
          Address search is unavailable right now. Drop the pin on the map
          and type the address and a nearby landmark below instead.
        </p>)}
      {results.some((r) => r.source === "nominatim") && (
        <p className="hint">{NOMINATIM_ATTRIBUTION}</p>)}
      {API_MODE === "mock" && searched && (
        <p className="hint">SAMPLE search (mock mode): preset pilot areas only.</p>)}
    </div>
  );
}
