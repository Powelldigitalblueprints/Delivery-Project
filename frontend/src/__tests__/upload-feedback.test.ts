import { afterEach, describe, expect, it, vi } from "vitest";
import { createLiveApi } from "../api/client";
import { inferUploadMimeType } from "../lib/upload";

describe("inferUploadMimeType", () => {
  it("infers from extension when the browser reports no type", () => {
    expect(inferUploadMimeType({ name: "NATIONAL ID.pdf", type: "" }))
      .toBe("application/pdf");
    expect(inferUploadMimeType({ name: "photo_123_y.jpg", type: "" }))
      .toBe("image/jpeg");
    expect(inferUploadMimeType({ name: "card.JPEG", type: "application/octet-stream" }))
      .toBe("image/jpeg");
    expect(inferUploadMimeType({ name: "card.png", type: "" })).toBe("image/png");
    expect(inferUploadMimeType({ name: "card.webp", type: "" })).toBe("image/webp");
  });
  it("keeps a real reported type (server still validates)", () => {
    expect(inferUploadMimeType({ name: "x.pdf", type: "image/png" }))
      .toBe("image/png");
    expect(inferUploadMimeType({ name: "x.bin", type: "" }))
      .toBe("application/octet-stream");
  });
});

describe("presignAndPut feedback", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubFetch(put: () => Promise<unknown>) {
    const calls: { url: string; body?: string }[] = [];
    vi.stubGlobal("localStorage", { getItem: () => "token", setItem: () => {},
      removeItem: () => {} });
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, body: init?.body as string });
      if (url.includes("/uploads/presign")) return {
        ok: true, status: 200,
        json: async () => ({ storage_key: "rider-document/k.pdf",
          upload_url: "https://storage.example/put", method: "PUT",
          headers: { "Content-Type": "application/pdf" } }) };
      return put();
    }));
    return calls;
  }

  it("presigns with inferred mime and returns the key on PUT success", async () => {
    const calls = stubFetch(async () => ({ ok: true, status: 200 }));
    const api = createLiveApi("https://api.example/api/v1");
    const file = new File(["x"], "NATIONAL ID.pdf", { type: "" });
    await expect(api.uploadRiderDocument(file)).resolves.toBe("rider-document/k.pdf");
    expect(JSON.parse(calls[0].body ?? "{}").mime_type).toBe("application/pdf");
  });

  it("names a CORS/network PUT rejection plainly", async () => {
    stubFetch(async () => { throw new TypeError("Failed to fetch"); });
    const api = createLiveApi("https://api.example/api/v1");
    const file = new File(["x"], "card.jpg", { type: "image/jpeg" });
    await expect(api.uploadRiderDocument(file))
      .rejects.toThrow("Document upload blocked or failed");
  });

  it("includes the HTTP status when storage rejects the PUT", async () => {
    stubFetch(async () => ({ ok: false, status: 403 }));
    const api = createLiveApi("https://api.example/api/v1");
    const file = new File(["x"], "card.jpg", { type: "image/jpeg" });
    await expect(api.uploadRiderDocument(file))
      .rejects.toThrow("Document upload failed (HTTP 403)");
  });
});
