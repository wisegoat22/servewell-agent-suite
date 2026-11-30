import type { AnchorHTMLAttributes, Ref } from "react";
import { Link } from "react-router";

// Astryx links and buttons with an href render through this, so pages move without a full reload.
// Links to the platform stand-in and links that open a new tab stay plain anchors.

type Props = AnchorHTMLAttributes<HTMLAnchorElement> & { href?: string; ref?: Ref<HTMLAnchorElement> };

export function RouterLink({ href = "", ref, ...rest }: Props) {
  if (/^https?:/.test(href) || href.startsWith("/platform/") || rest.target === "_blank") {
    return <a ref={ref} href={href} {...rest} />;
  }
  return <Link ref={ref} to={href} {...rest} />;
}
