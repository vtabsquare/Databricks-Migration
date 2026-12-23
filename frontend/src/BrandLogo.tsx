import React from "react";

interface BrandLogoProps {
  size?: number;
  className?: string;
}

/**
 * Unified AI Migration Studio brand mark (3D glassmorphism logo).
 */
export const BrandLogo: React.FC<BrandLogoProps> = ({ size = 36, className = "" }) => {
  const radius = Math.round(size * 0.28);

  return (
    <img
      src="/brand-logo.jpg"
      alt="AI Migration Studio Logo"
      width={size}
      height={size}
      className={className}
      style={{
        width: size,
        height: size,
        objectFit: "cover",
        borderRadius: radius,
        display: "block",
        flexShrink: 0,
        background: "#ffffff",
        boxShadow: "0 2px 10px rgba(79, 70, 229, 0.28)",
        border: "1px solid rgba(255, 255, 255, 0.65)",
      }}
    />
  );
};

export default BrandLogo;
