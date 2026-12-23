// SPDX-License-Identifier: Apache-2.0
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { WorkbenchIcon } from "../components/Icons";
import {
  AgentAvatar,
  Badge,
  Button,
  EmptyState,
  Field,
  IconButton,
  ListRow,
  Menu,
  PlaceholderBar,
  Popover,
  RelativeTime,
  StatusMark,
  Tabs,
  Toast,
} from "../ui";
import "../ui/primitives.css";

const SAMPLE_NOW = Date.parse("2026-12-23T00:10:00Z");
const SAMPLE_AGO = "2026-12-23T00:05:00Z";
const SAMPLE_STARTED = "2026-12-23T00:06:15Z";

/**
 * Hidden `#gallery` route rendering every shared primitive in `web/src/ui/` and its states (#226).
 * Kept out of the rail, spaces registry, and command palette.
 */
export function GalleryPage() {
  const { t } = useTranslation();
  const [tab, setTab] = useState("overview");
  const [pressed, setPressed] = useState(true);

  return (
    <main className="ui-gallery" aria-labelledby="gallery-title">
      <header className="ui-gallery-header">
        <h1 id="gallery-title">{t("gallery.title")}</h1>
        <p>{t("gallery.subtitle")}</p>
      </header>

      <section className="ui-gallery-section" aria-labelledby="gallery-buttons">
        <h2 id="gallery-buttons">{t("gallery.sections.buttons")}</h2>
        <div className="ui-gallery-row">
          <Button>{t("gallery.states.default")}</Button>
          <Button data-state="hover">{t("gallery.states.hover")}</Button>
          <Button data-state="focus">{t("gallery.states.focus")}</Button>
          <Button data-state="pressed" aria-pressed={pressed} onClick={() => setPressed((value) => !value)}>
            {t("gallery.states.pressed")}
          </Button>
          <Button disabled>{t("gallery.states.disabled")}</Button>
          <Button loading>{t("gallery.states.loading")}</Button>
          <Button variant="primary">{t("gallery.variants.primary")}</Button>
          <Button variant="danger">{t("gallery.variants.danger")}</Button>
          <Button variant="ghost">{t("gallery.variants.ghost")}</Button>
          <Button size="compact">{t("gallery.variants.compact")}</Button>
          <Button variant="primary" href="#claims">
            {t("gallery.variants.link")}
          </Button>
        </div>
        <div className="ui-gallery-row">
          <IconButton label={t("gallery.states.default")}>
            <WorkbenchIcon name="search" />
          </IconButton>
          <IconButton label={t("gallery.states.hover")} data-state="hover">
            <WorkbenchIcon name="search" />
          </IconButton>
          <IconButton label={t("gallery.states.focus")} data-state="focus">
            <WorkbenchIcon name="search" />
          </IconButton>
          <IconButton label={t("gallery.states.pressed")} pressed={pressed} onClick={() => setPressed((v) => !v)}>
            <WorkbenchIcon name="settings" />
          </IconButton>
          <IconButton label={t("gallery.states.disabled")} disabled>
            <WorkbenchIcon name="settings" />
          </IconButton>
        </div>
      </section>

      <section className="ui-gallery-section" aria-labelledby="gallery-badges">
        <h2 id="gallery-badges">{t("gallery.sections.badges")}</h2>
        <div className="ui-gallery-row">
          <Badge>{t("gallery.tones.neutral")}</Badge>
          <Badge tone="accent">{t("gallery.tones.accent")}</Badge>
          <Badge tone="ok">{t("gallery.tones.ok")}</Badge>
          <Badge tone="review">{t("gallery.tones.review")}</Badge>
          <Badge tone="bad">{t("gallery.tones.bad")}</Badge>
        </div>
        <div className="ui-gallery-row">
          <StatusMark kind="claim" value="open" named />
          <StatusMark kind="claim" value="proved" named />
          <StatusMark kind="task" value="running" named />
          <StatusMark kind="task" value="delivered" named />
          <StatusMark kind="task" value="failed" named />
          <RelativeTime at={SAMPLE_AGO} now={SAMPLE_NOW} />
          <RelativeTime at={SAMPLE_STARTED} now={SAMPLE_NOW} elapsed />
        </div>
      </section>

      <section className="ui-gallery-section" aria-labelledby="gallery-fields">
        <h2 id="gallery-fields">{t("gallery.sections.fields")}</h2>
        <div className="ui-gallery-fields">
          <Field label={t("gallery.fields.normal")} hint={t("gallery.fields.hint")}>
            {(props) => <input {...props} type="text" defaultValue={t("gallery.fields.sample")} />}
          </Field>
          <Field label={t("gallery.fields.error")} error={t("gallery.fields.errorMessage")}>
            {(props) => <input {...props} type="text" defaultValue={t("gallery.fields.invalid")} />}
          </Field>
        </div>
      </section>

      <section className="ui-gallery-section" aria-labelledby="gallery-tabs">
        <h2 id="gallery-tabs">{t("gallery.sections.tabs")}</h2>
        <Tabs
          label={t("gallery.sections.tabs")}
          value={tab}
          onChange={setTab}
          items={[
            { id: "overview", label: t("gallery.tabs.overview") },
            { id: "states", label: t("gallery.tabs.states") },
            { id: "disabled", label: t("gallery.states.disabled"), disabled: true },
          ]}
        >
          <p>{tab === "overview" ? t("gallery.tabs.overviewBody") : t("gallery.tabs.statesBody")}</p>
        </Tabs>
      </section>

      <section className="ui-gallery-section" aria-labelledby="gallery-empty">
        <h2 id="gallery-empty">{t("gallery.sections.feedback")}</h2>
        <PlaceholderBar variant="line" width="180px" />
        <EmptyState
          title={t("gallery.empty.title")}
          reason={t("gallery.empty.reason")}
          action={{ label: t("gallery.empty.action"), href: "#claims" }}
        />
        <ListRow
          statusKind="task"
          statusValue="delivered"
          title={t("gallery.fields.sample")}
          detail={t("gallery.fields.hint")}
          avatar={<AgentAvatar avatar="spark" name={t("gallery.fields.sample")} />}
          at={SAMPLE_AGO}
          now={SAMPLE_NOW}
        />
        <div className="ui-gallery-row">
          <Menu
            label={t("gallery.floating.menu")}
            groups={[
              {
                options: [
                  { id: "open", label: t("gallery.floating.open") },
                  { id: "duplicate", label: t("gallery.floating.duplicate") },
                ],
              },
            ]}
          />
          <Popover label={t("gallery.floating.popover")} panelId="gallery-popover" popup="dialog">
            {() => <p className="ui-gallery-popover-body">{t("gallery.floating.popoverBody")}</p>}
          </Popover>
        </div>
        <div className="ui-gallery-row">
          <Toast
            tone="info"
            message={t("gallery.toast.info")}
            dismissLabel={t("graphActions.dismiss")}
            onDismiss={() => {}}
          />
          <Toast
            tone="success"
            message={t("gallery.toast.success")}
            dismissLabel={t("graphActions.dismiss")}
            onDismiss={() => {}}
          />
          <Toast
            tone="error"
            message={t("gallery.toast.error")}
            action={{ label: t("gallery.toast.retry"), onAction: () => {} }}
            dismissLabel={t("graphActions.dismiss")}
            onDismiss={() => {}}
          />
        </div>
      </section>
    </main>
  );
}
