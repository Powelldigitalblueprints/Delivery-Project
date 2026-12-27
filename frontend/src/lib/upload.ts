/** Mime inference for presigned uploads.
 *
 * Some phones/browsers report an empty `file.type` (or octet-stream)
 * for PDFs and photos picked from storage; the backend presign and
 * document-submit allowlists would then reject a perfectly good file.
 * Infer from the extension in that case. A real reported type always
 * wins, so a mislabelled file is still rejected server-side.
 */
const EXTENSION_MIME: Record<string, string> = {
  pdf: "application/pdf",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  png: "image/png",
  webp: "image/webp",
};

export function inferUploadMimeType(file: { name: string; type: string }): string {
  const reported = (file.type || "").trim().toLowerCase();
  if (reported && reported !== "application/octet-stream") return reported;
  const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
  return EXTENSION_MIME[ext] ?? (reported || "application/octet-stream");
}
