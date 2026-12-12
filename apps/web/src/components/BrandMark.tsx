/** Three stepped bars: a test strip, the product's signature, as its mark. */
export function BrandMark() {
  return (
    <span className="brand-mark" aria-hidden>
      <svg width="12" height="12" viewBox="0 0 12 12">
        <rect x="1" y="6" width="2.5" height="5" rx="1" fill="currentColor" />
        <rect x="4.75" y="3.5" width="2.5" height="7.5" rx="1" fill="currentColor" />
        <rect x="8.5" y="1" width="2.5" height="10" rx="1" fill="currentColor" />
      </svg>
    </span>
  );
}
