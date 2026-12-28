/** Sender rider-rating helpers (1-5 stars, after DELIVERED only). */

export const RATING_STARS = [1, 2, 3, 4, 5] as const;

export function isValidStars(value: number): boolean {
  return Number.isInteger(value) && value >= 1 && value <= 5;
}

/** Only a delivered order can be rated; returned/cancelled cannot. */
export function canRateOrder(status: string): boolean {
  return status === "DELIVERED";
}

/**
 * Honest aggregate label: no score is shown until a rider actually
 * has ratings — never invent an average.
 */
export function formatRatingAggregate(
  average: number | null | undefined,
  count: number | null | undefined,
): string | null {
  if (average == null || !count) return null;
  return `${average.toFixed(1)} ★ (${count} rating${count === 1 ? "" : "s"})`;
}
