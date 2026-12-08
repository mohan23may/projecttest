// next/link for the artifact build: a real <a href> (a hash URL, so it still works if the click is not intercepted)
// whose plain left clicks go through the in-memory router.
import { AnchorHTMLAttributes, forwardRef } from "react";
import { navigate } from "../router";

type Props = Omit<AnchorHTMLAttributes<HTMLAnchorElement>, "href"> & {
  href: string | { pathname?: string }; prefetch?: boolean; replace?: boolean; scroll?: boolean };

const Link = forwardRef<HTMLAnchorElement, Props>(function Link(
  { href, prefetch: _prefetch, replace, scroll: _scroll, onClick, children, ...rest }, ref) {
  const to = typeof href === "string" ? href : href.pathname ?? "/";
  const external = /^[a-z]+:/i.test(to);
  return (
    <a ref={ref} href={external ? to : `#${to}`} {...rest}
      onClick={(e) => {
        onClick?.(e);
        if (external || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        navigate(to, !!replace);
      }}>
      {children}
    </a>
  );
});

export default Link;
