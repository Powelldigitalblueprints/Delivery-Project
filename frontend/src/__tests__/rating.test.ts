import { describe, expect, it } from "vitest";
import { canRateOrder, formatRatingAggregate, isValidStars } from "../lib/rating";
import { createMockApi } from "../api/mock";

describe("rating helpers", () => {
  it("only DELIVERED orders can be rated", () => {
    expect(canRateOrder("DELIVERED")).toBe(true);
    for (const s of ["EN_ROUTE", "RETURNED", "CANCELLED_BY_SENDER", "SEARCHING"])
      expect(canRateOrder(s)).toBe(false);
  });
  it("stars are integers 1-5", () => {
    expect([1, 3, 5].every(isValidStars)).toBe(true);
    expect([0, 6, 2.5].some(isValidStars)).toBe(false);
  });
  it("aggregate is honest when there are no ratings", () => {
    expect(formatRatingAggregate(null, 0)).toBeNull();
    expect(formatRatingAggregate(undefined, undefined)).toBeNull();
    expect(formatRatingAggregate(5, 1)).toBe("5.0 ★ (1 rating)");
    expect(formatRatingAggregate(4.33, 3)).toBe("4.3 ★ (3 ratings)");
  });
});

describe("mock rating api", () => {
  it("rates a delivered order once, then updates in place", async () => {
    const api = createMockApi();
    const orders = await api.listOrders();
    const delivered = orders.find((o) => o.status === "DELIVERED");
    expect(delivered).toBeTruthy();
    const taskId = delivered!.delivery_task_id;
    expect(await api.getRating(taskId)).toBeNull();
    const first = await api.rateDelivery(taskId, 5, "Fast");
    expect(first.stars).toBe(5);
    const updated = await api.rateDelivery(taskId, 4, null);
    expect(updated.id).toBe(first.id);
    expect((await api.getRating(taskId))?.stars).toBe(4);
  });
  it("rejects rating a non-delivered order", async () => {
    const api = createMockApi();
    const orders = await api.listOrders();
    const active = orders.find((o) => o.status !== "DELIVERED");
    if (active)
      await expect(api.rateDelivery(active.delivery_task_id, 5))
        .rejects.toThrow(/delivered/);
  });
});
