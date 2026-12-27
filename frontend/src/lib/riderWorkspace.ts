export type RiderTab = "dashboard" | "offers" | "active" | "earnings" | "profile";
export const RIDER_TABS: { id: RiderTab; label: string }[] = [
  { id: "dashboard", label: "Dashboard" }, { id: "offers", label: "Offers" },
  { id: "active", label: "Active delivery" }, { id: "earnings", label: "Earnings" },
  { id: "profile", label: "Profile" },
];
export function riderTabFromSearch(search: string): RiderTab {
  const t = new URLSearchParams(search).get("tab");
  return RIDER_TABS.some((x) => x.id === t) ? (t as RiderTab) : "dashboard";
}
/** The one thing the rider must do next, in plain words (brief §4C). */
export function riderNextAction(input: {
  online: boolean; hasOffer: boolean; jobStatus: string | null;
  approved: boolean; hasVehicle: boolean; stale: boolean;
}): string {
  if (input.jobStatus) {
    switch (input.jobStatus) {
      case "ASSIGNED": return "Navigate to pickup, then tap Arriving pickup";
      case "ARRIVING_PICKUP": return "Ask the sender for the pickup code";
      case "PICKED_UP": return "Tap Depart — en route to the recipient";
      case "EN_ROUTE": return "Navigate to the recipient";
      case "ARRIVING_DROPOFF": return "Collect payment and enter the delivery PIN";
      case "UNABLE_TO_DELIVER": return "Keep the package safe — waiting for sender instruction";
      case "RETURNING": return "Return the package and enter the sender code";
      default: return "Finish this delivery";
    }
  }
  if (input.hasOffer) return "Accept or decline the offer before it expires";
  if (!input.approved) return "Complete onboarding and wait for approval";
  if (!input.hasVehicle) return "Add an active vehicle to receive offers";
  if (!input.online) return "Go online to receive offers";
  if (input.stale) return "Fix your location — offers need a fix under 60s old";
  return "Stay online with this screen on — waiting for offers";
}
