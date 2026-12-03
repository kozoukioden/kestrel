export function KestrelLogo({ size = 20 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="1.5" y="1.5" width="21" height="21" rx="5" fill="#15171A" stroke="rgba(255,255,255,0.16)" strokeWidth="1.2" />
      <path d="M5.5 6H18.5L12.5 12H17.5L10.2 19V12H5.5V6Z" fill="#E85520" />
    </svg>
  );
}
