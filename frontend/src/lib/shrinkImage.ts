/** The longest side a picture is sent at: the server keeps at most 1600 px, so more is waste. */
const SEND_SIDE = 2000;
/** What the server takes, before base64 (7 MB). */
export const MAX_SEND = 7 * 1024 * 1024;

function toBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1] ?? "");
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

async function redraw(file: Blob): Promise<Blob | null> {
  if (typeof createImageBitmap !== "function" || typeof document === "undefined") return null;
  const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  const scale = Math.min(1, SEND_SIDE / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close?.();
  const encode = (type: string) => new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, type, 0.85));
  // WebP where the browser writes it (Safari doesn't: JPEG there).
  const webp = await encode("image/webp");
  return webp && webp.type === "image/webp" ? webp : encode("image/jpeg");
}

/** A picture made small before it is sent (a phone photo of 5 MB goes as a few hundred KB), as
 *  base64. Where the browser can't redraw it, it goes as it is, if not too big. */
export async function shrinkImage(file: Blob): Promise<string> {
  let small: Blob | null = null;
  try {
    small = await redraw(file);
  } catch {
    small = null;
  }
  const sent = small && small.size < file.size ? small : file;
  if (sent.size > MAX_SEND) throw new Error("image_too_large");
  return toBase64(sent);
}
