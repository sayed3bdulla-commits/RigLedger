import type { ReactNode } from "react";

/** The top of a page: a small muted eyebrow («مساحة العمل»), the title (the page's only h1), one
 *  short line under it (the owner: the essence only, never a paragraph) and actions on the far side. */
export function PageHeader({ eyebrow, title, subtitle, actions }: {
  eyebrow?: ReactNode; title: ReactNode; subtitle?: ReactNode; actions?: ReactNode;
}) {
  return (
    <header className="gp-page-head">
      <div className="gp-page-head-text">
        {eyebrow && <p className="gp-eyebrow">{eyebrow}</p>}
        <h1 className="gp-page-title">{title}</h1>
        {subtitle && <p className="gp-page-sub">{subtitle}</p>}
      </div>
      {actions && <div className="gp-page-actions">{actions}</div>}
    </header>
  );
}
