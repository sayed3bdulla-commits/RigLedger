import { ActionIcon, Anchor, Button, Menu, Skeleton } from "@mantine/core";
import { IconArchive, IconArrowsExchange, IconDots, IconPencil, IconPlus, IconTrash } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState, type CSSProperties } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { projectApi, type Overview, type Project } from "../../api/project";
import { sumDecimals } from "../../api/partners";
import { PartnerName } from "../../components/PartnerCard";
import { Panel } from "../../components/ui/Panel";
import { usePartnerColor } from "../../components/ui/series";
import type { Language } from "../../i18n";
import { formatMoney, listText } from "../../lib/format";
import type { Section } from "../../section";
import { ArchivedProjects, MoveMachine, ProjectChange, type ProjectAction } from "./ProjectActions";
import { ProjectForm } from "./ProjectForm";
import { keys, n, percentText, REFRESH_MS, shows } from "./shared";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

/** Each partner's money across every project of the side, largest first. */
function partnerShares(data: Overview) {
  const by = new Map<number, { id: number; name: string; amounts: string[] }>();
  for (const p of data.projects) {
    for (const x of p.partners) {
      const row = by.get(x.id) ?? { id: x.id, name: x.name, amounts: [] };
      row.amounts.push(x.contributed_usd);
      by.set(x.id, row);
    }
  }
  return [...by.values()]
    .map((r) => ({ id: r.id, name: r.name, amount: sumDecimals(r.amounts) }))
    .filter((r) => n(r.amount) > 0)
    .sort((a, b) => a.id - b.id);
}

/** Nothing spent, nothing in it and no money ever through it: a name only. */
const isEmpty = (p: Project) => !shows(p.capital_usd) && p.rigs.length === 0 && p.device_ids.length === 0 && p.card_ids.length === 0
  && ![p.all_time.revenue, p.all_time.electricity, p.all_time.expenses, p.all_time.fees, p.all_time.net].some(shows);

/** Projects whose figures can't be trusted yet, each with what it lacks and the way to fill it in
 *  (the old dashboard's banner). Shown to those who manage. */
function MissingFigures({ projects, section, onFix }: { projects: Project[]; section: Section; onFix: (p: Project) => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const lacking = projects.filter((p) => p.incomplete);
  if (lacking.length === 0) return null;
  return (
    <Panel className="ov-missing" title={t("overviewPage.capital.missing_title")}>
      <ul className="ov-missing-list">
        {lacking.map((p) => (
          <li key={p.id}>
            <span><b dir="auto">{p.name}</b>{" "}
              {!!p.missing?.length && t("project.incomplete_missing", { items: listText(p.missing.map((m) => t(`project.missing_${m}${section === "asic" && m === "purchase_price" ? "_asic" : ""}`)), lang) })}</span>
            <Button size="compact-sm" variant="default" onClick={() => onFix(p)}
              aria-label={t("overviewPage.capital.fix_of", { name: p.name })}>{t("project.incomplete_fix")}</Button>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

/** «رأس المال»: what was spent on all the side's projects, one strip of each partner's share of it,
 *  and the projects with their part. Those who manage partners add, edit, move a machine between
 *  projects and remove from here. */
export function Capital({ section, manage }: { section: Section; manage: boolean }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const color = usePartnerColor();
  const money = (v: string) => formatMoney(v, lang);
  const [form, setForm] = useState<{ project: Project | null } | null>(null);
  const [changing, setChanging] = useState<{ project: Project; action: ProjectAction } | null>(null);
  const [archivedOpen, setArchivedOpen] = useState(false);
  const [moving, setMoving] = useState<Project | null>(null);
  const q = useQuery({ queryKey: keys.projects(section), queryFn: () => projectApi.overview(section), refetchInterval: REFRESH_MS });
  const data = q.data;
  // «المؤرشفة (n)»: the count comes with the list; the archived list itself is read when it is opened
  // (or for the count, from a server that doesn't give it). A server without them shows no link.
  const archived = useQuery({
    queryKey: [...keys.projects(section), "archived"], queryFn: () => projectApi.archived(section), retry: false,
    enabled: archivedOpen || (!!data && data.archived_count === undefined),
  });
  const archivedList = archived.data?.projects ?? [];
  const archivedCount = data?.archived_count ?? archivedList.length;
  const projects = (data?.projects ?? []).filter((p) => !p.archived_at);
  // Empty projects stay off the list; those who manage can show them, to fill in or delete.
  const [showEmpty, setShowEmpty] = useState(false);
  const empties = projects.filter(isEmpty);
  const listed = manage && showEmpty ? projects : projects.filter((p) => !isEmpty(p));
  const nothing = projects.length === empties.length && !(manage && empties.length > 0);
  const total = n(data?.capital_usd);
  const shares = data ? partnerShares(data) : [];
  const pct = (v: string) => (total > 0 ? percentText((n(v) / total) * 100) : "—");
  // A partner keeps one colour, by ascending id (never by rank), however many partners there are.
  const colourOf = (id: number) => color(shares.findIndex((s) => s.id === id));

  const add = manage && (
    <Button size="xs" leftSection={<IconPlus size={15} aria-hidden />} onClick={() => setForm({ project: null })}>
      {t("overviewPage.capital.add")}
    </Button>
  );

  return (
    <>
      {manage && data && <MissingFigures section={section} projects={projects} onFix={(p) => setForm({ project: p })} />}
      <Panel className="ov-capital" title={t("overviewPage.capital.title")} actions={add || undefined}>
        <ErrorAlert error={q.error} />
        {q.isPending && <Skeleton height={120} radius="md" />}
        {data && nothing && <p className="gp-hint ov-empty">{t("overviewPage.capital.empty")}</p>}
        {data && nothing && archivedCount > 0 && (
          <Anchor component="button" type="button" size="sm" onClick={() => setArchivedOpen(true)}>
            {t("overviewPage.capital.archived_link", { count: archivedCount })}
          </Anchor>
        )}
        {data && !nothing && (
          <div className="ov-capital-body">
            <div className="ov-capital-total">
              <span className="gp-hint">{t("overviewPage.capital.total")}</span>
              <b className="gp-num" dir="ltr">{money(data.capital_usd)}</b>
            </div>

            {shares.length > 0 && total > 0 && (
              <div className="ov-shares">
                <div className="ov-shares-strip" role="img"
                  aria-label={t("overviewPage.capital.strip_label", { list: listText(shares.map((s) => `${s.name} ${pct(s.amount)}`), lang) })}>
                  {shares.map((s) => (
                    <span key={s.id} style={{ flexGrow: n(s.amount), "--part": colourOf(s.id) } as CSSProperties} title={`${s.name} ${pct(s.amount)}`} />
                  ))}
                </div>
                <ul className="ov-shares-list" aria-label={t("overviewPage.capital.shares")}>
                  {shares.map((s) => (
                    <li key={s.id}>
                      <span className="gp-swatch" style={{ background: colourOf(s.id) }} aria-hidden />
                      <PartnerName id={s.id} name={s.name} />
                      <b className="gp-num">{pct(s.amount)}</b>
                      <span className="gp-num gp-hint" dir="ltr">{money(s.amount)}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {listed.length > 0 && <ul className="ov-projects" aria-label={t("overviewPage.capital.projects")}>
              {listed.map((p) => {
                const canMove = p.rigs.length > 0 && projects.length > 1;
                const deleted = !!p.deleted_at;
                return (
                  <li key={p.id} data-deleted={deleted || undefined}>
                    <b className="ov-project-name" dir="auto">
                      {p.name}
                      {/* Deleted for good, still here while it owes its partners or its electricity. */}
                      {deleted && <span className="ov-deleted-tag">{t("overviewPage.capital.deleted_tag")}</span>}
                    </b>
                    <span className="gp-num" dir="ltr">{money(p.capital_usd)}</span>
                    <span className="gp-num gp-hint">{pct(p.capital_usd)}</span>
                    <span className="ov-project-bar" aria-hidden><i style={{ inlineSize: total > 0 ? `${Math.min((n(p.capital_usd) / total) * 100, 100)}%` : 0 }} /></span>
                    {manage && !deleted ? (
                      <Menu position="bottom-end" withinPortal>
                        <Menu.Target>
                          <ActionIcon variant="subtle" color="gray" aria-label={t("overviewPage.capital.menu", { name: p.name })}>
                            <IconDots size={16} />
                          </ActionIcon>
                        </Menu.Target>
                        <Menu.Dropdown>
                          <Menu.Item leftSection={<IconPencil size={15} />} onClick={() => setForm({ project: p })}>
                            {t("overviewPage.capital.edit")}
                          </Menu.Item>
                          {canMove && (
                            <Menu.Item leftSection={<IconArrowsExchange size={15} />} onClick={() => setMoving(p)}>
                              {t("overviewPage.capital.move")}
                            </Menu.Item>
                          )}
                          <Menu.Item leftSection={<IconArchive size={15} />} onClick={() => setChanging({ project: p, action: "archive" })}>
                            {t("overviewPage.capital.archive")}
                          </Menu.Item>
                          <Menu.Divider />
                          <Menu.Item color="bad" leftSection={<IconTrash size={15} />} onClick={() => setChanging({ project: p, action: "delete" })}>
                            {t("overviewPage.capital.delete")}
                          </Menu.Item>
                        </Menu.Dropdown>
                      </Menu>
                    ) : <span aria-hidden />}
                  </li>
                );
              })}
            </ul>}
            {((manage && empties.length > 0) || archivedCount > 0) && (
              <div className="ov-capital-links">
                {manage && empties.length > 0 && (
                  <Anchor component="button" type="button" size="sm" className="ov-empties" aria-expanded={showEmpty} onClick={() => setShowEmpty((v) => !v)}>
                    {t(showEmpty ? "overviewPage.capital.empties_hide" : "overviewPage.capital.empties_show", { count: empties.length })}
                  </Anchor>
                )}
                {archivedCount > 0 && (
                  <Anchor component="button" type="button" size="sm" onClick={() => setArchivedOpen(true)}>
                    {t("overviewPage.capital.archived_link", { count: archivedCount })}
                  </Anchor>
                )}
              </div>
            )}

            {data.unassigned.length > 0 && (
              <p className="ov-warn-line">{t("overviewPage.capital.unassigned", { count: data.unassigned.length, names: listText(data.unassigned.map((u) => u.name), lang) })}</p>
            )}
            {!data.has_tariff && (
              <p className="gp-hint"><Anchor component={Link} to="/settings?tab=electricity" size="sm">{t("project.set_tariff")}</Anchor></p>
            )}
          </div>
        )}
      </Panel>
      {data && (
        <ProjectForm opened={form !== null} project={form?.project ?? null} overview={data} section={section} onClose={() => setForm(null)} />
      )}
      <ProjectChange project={changing?.project ?? null} action={changing?.action ?? "archive"} onClose={() => setChanging(null)} />
      <ArchivedProjects opened={archivedOpen} projects={archivedList} manage={manage} onClose={() => setArchivedOpen(false)} />
      <MoveMachine project={moving} projects={projects} onClose={() => setMoving(null)} />
    </>
  );
}
