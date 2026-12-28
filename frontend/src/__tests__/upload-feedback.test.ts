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

describe("server-side upload proxy", () => {
  afterEach(() => vi.unstubAllGlobals());
  function stub(handler:(url:string,init?:RequestInit)=>Promise<unknown>) {
    const calls:{url:string,init?:RequestInit}[]=[];
    vi.stubGlobal("localStorage",{getItem:()=>"token",setItem:()=>{},removeItem:()=>{}});
    vi.stubGlobal("fetch",vi.fn(async(url:string,init?:RequestInit)=>{calls.push({url,init});return handler(url,init);}));
    return calls;
  }
  it("posts multipart with inferred mime, no presigned PUT", async()=>{
    const calls=stub(async()=>({ok:true,status:201,json:async()=>({storage_key:"rider_document/k.pdf"})}));
    const api=createLiveApi("https://api.example/api/v1");
    await expect(api.uploadRiderDocument(new File(["x"],"NATIONAL ID.pdf",{type:""}))).resolves.toBe("rider_document/k.pdf");
    expect(calls).toHaveLength(1); expect(calls[0].url).toContain("/uploads");
    const form=calls[0].init?.body as FormData;
    expect(form.get("purpose")).toBe("RIDER_DOCUMENT");
    expect((form.get("file") as File).type).toBe("application/pdf");
    expect((calls[0].init?.headers as any)["Content-Type"]).toBeUndefined();
  });
  it("surfaces clear server storage error code", async()=>{
    stub(async()=>({ok:false,status:502,json:async()=>({detail:{code:"STORAGE_UPLOAD_REJECTED",detail:"Storage rejected the upload.",provider_code:"AccessDenied",provider_message:"Access Denied.",provider_status:403}})}));
    const api=createLiveApi("https://api.example/api/v1");
    await expect(api.uploadProofPhoto(new File(["x"],"door.jpg",{type:"image/jpeg"})))
      .rejects.toMatchObject({status:502,code:"STORAGE_UPLOAD_REJECTED",
        providerCode:"AccessDenied",providerMessage:"Access Denied.",
        providerStatus:403,
        message:"Storage rejected the upload. (provider_code: AccessDenied — Access Denied., HTTP 403)"});
  });
});
