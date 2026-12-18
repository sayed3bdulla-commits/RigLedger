import { useId, type ReactNode } from "react";

/** A surface with a heading: an optional small muted eyebrow above the title («نبض الأرباح»), an
 *  optional muted hint under it and actions on the far side. With a title it is a region named by
 *  it. `className` adds a page's own class; `id` is an anchor to scroll to. */
export function Panel({ id, eyebrow, title, hint, actions, className, children }: {
  id?: string; eyebrow?: ReactNode; title?: ReactNode; hint?: ReactNode; actions?: ReactNode;
  className?: string; children: ReactNode;
}) {
  const titleId = useId();
  const head = eyebrow || title || hint || actions;
  return (
    <section className={className ? `gp-panel ${className}` : "gp-panel"} id={id} aria-labelledby={title ? titleId : undefined}>
      {head && (
        <div className="gp-panel-head">
          <div className="gp-panel-headings">
            {eyebrow && <p className="gp-eyebrow">{eyebrow}</p>}
            {title && <h2 className="gp-panel-title" id={titleId}>{title}</h2>}
            {hint && <div className="gp-hint">{hint}</div>}
          </div>
          {actions && <div className="gp-panel-actions">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  );
}
