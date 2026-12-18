/** The product's name, drawn the same way in every language: "Rig" in ink, "Ledger" in the brand
 * gradient. A brand name is never translated, and it always reads left to right. */
export const PRODUCT_NAME = "RigLedger";

export function Wordmark({ size = "md" }: { size?: "md" | "lg" }) {
  return (
    <span className="wordmark" data-size={size} dir="ltr" aria-label={PRODUCT_NAME} role="img">
      <span className="wordmark-rig" aria-hidden>Rig</span>
      <span className="wordmark-ledger" aria-hidden>Ledger</span>
    </span>
  );
}

/** The logo tile: three ledger columns rising like a rig's cards, the last one the newest. */
export function LogoMark({ size = 32 }: { size?: number }) {
  return (
    <span className="app-brand-mark" style={{ inlineSize: size, blockSize: size }} aria-hidden>
      <svg viewBox="0 0 24 24" width={size * 0.6} height={size * 0.6} fill="none">
        <rect x="3" y="11" width="4.2" height="10" rx="1.4" fill="currentColor" opacity="0.55" />
        <rect x="9.9" y="6.5" width="4.2" height="14.5" rx="1.4" fill="currentColor" opacity="0.8" />
        <rect x="16.8" y="3" width="4.2" height="18" rx="1.4" fill="currentColor" />
      </svg>
    </span>
  );
}
