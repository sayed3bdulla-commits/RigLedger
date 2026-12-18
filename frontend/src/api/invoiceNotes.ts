import { api } from "./client";
import type { Section } from "../section";

/** A picture on an invoice note: kept small by the server (WebP, at most 1600 px a side). */
export interface NoteImage { id: number; width: number; height: number; bytes: number }
/** The owner's note on a partner's month invoice: why the figures are what they are. */
export interface InvoiceNoteData { text: string | null; updated_at: string | null; images: NoteImage[] }
export interface NoteKey { kind: Section; partnerId: number; month: string }

const query = (k: NoteKey) => `kind=${k.kind}&partner_id=${k.partnerId}&month=${k.month}`;
const body = (k: NoteKey) => ({ kind: k.kind, partner_id: k.partnerId, month: k.month });

export const notesApi = {
  get: (k: NoteKey) => api<InvoiceNoteData>(`/api/invoice-notes?${query(k)}`),
  setText: (k: NoteKey, text: string) => api<InvoiceNoteData>("/api/invoice-notes", { method: "PUT", body: { ...body(k), text } }),
  /** `data`: the picture as base64 (already shrunk in the browser; the server shrinks it again). */
  addImage: (k: NoteKey, data: string) => api<NoteImage>("/api/invoice-notes/images", { method: "POST", body: { ...body(k), data } }),
  removeImage: (id: number) => api<void>(`/api/invoice-notes/images/${id}`, { method: "DELETE" }),
  imageUrl: (id: number, size: "thumb" | "full" = "thumb") => `/api/invoice-notes/images/${id}?size=${size}`,
  storage: () => api<{ images: number; notes: number; bytes: number }>("/api/invoice-notes/storage"),
  clearImages: () => api<{ deleted: number }>("/api/invoice-notes/images", { method: "DELETE" }),
};
