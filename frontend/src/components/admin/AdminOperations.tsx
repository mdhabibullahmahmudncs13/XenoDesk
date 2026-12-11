"use client";

import { useState } from "react";
import { Plus } from "lucide-react";
import { adminDelete, adminPatch, adminPost, adminPut } from "../../lib/admin/api";
import { formatDateTime } from "../../lib/admin/format";
import { useAdminQuery } from "../../lib/admin/hooks";
import { Permission } from "../../lib/admin/rbac";
import { useAdminSession } from "../../lib/admin/session";
import type {
  AnnouncementOut,
  ContentOut,
  FlagOut,
  FlagOverrideOut,
  SettingOut,
} from "../../lib/admin/types";
import { GuardedActionDialog } from "./GuardedAction";
import {
  AdminCard,
  AdminError,
  AdminSkeleton,
  AdminTable,
  NumberInput,
  Select,
  StatusBadge,
  Tag,
  TextInput,
} from "./Primitives";

/**
 * The platform operations screen.
 *
 * **Four things, one screen, because they share an audience.** Feature flags,
 * announcements, content templates and settings are all "what every tenant
 * sees", and they are all changed by the same people with the same guards.
 */
export function AdminOperations() {
  const [tab, setTab] = useState<"flags" | "announcements" | "content">("flags");

  return (
    <section className="admin-screen">
      <header className="screen-heading">
        <div>
          <p className="eyebrow">OPERATIONS</p>
          <h1>Platform operations</h1>
          <p className="muted">
            What every tenant sees — and the handful of tenants that see something different.
          </p>
        </div>
      </header>

      <div className="admin-tabs" role="tablist" aria-label="Platform operation sections">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "flags"}
          className={tab === "flags" ? "is-active" : undefined}
          onClick={() => setTab("flags")}
        >
          Feature flags
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "announcements"}
          className={tab === "announcements" ? "is-active" : undefined}
          onClick={() => setTab("announcements")}
        >
          Announcements
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "content"}
          className={tab === "content" ? "is-active" : undefined}
          onClick={() => setTab("content")}
        >
          Content
        </button>
      </div>

      {tab === "flags" && <FlagsSection />}
      {tab === "announcements" && <AnnouncementsSection />}
      {tab === "content" && <ContentSection />}
    </section>
  );
}

/** The feature flags section. */
function FlagsSection() {
  const { can } = useAdminSession();
  const { data, error, loading, reload } = useAdminQuery<FlagOut[]>("/operations/flags");
  const [creating, setCreating] = useState(false);
  const [overriding, setOverriding] = useState<FlagOut | null>(null);
  const flags = data ?? [];

  return (
    <>
      {error ? (
        <AdminError message={error} onRetry={reload} />
      ) : loading && !data ? (
        <AdminCard title="Loading">
          <AdminSkeleton rows={4} />
        </AdminCard>
      ) : (
        <AdminCard
          title="Feature flags"
          description="A tenant override beats the global value — that is how a pilot gets a feature before everyone else does."
          actions={
            can(Permission.flagsManage) ? (
              <button
                type="button"
                className="primary-action admin-button"
                onClick={() => setCreating(true)}
              >
                <Plus size={16} aria-hidden="true" />
                New flag
              </button>
            ) : undefined
          }
        >
          <AdminTable
            caption="Feature flags"
            empty="No feature flags."
            columns={[
              { key: "key", label: "Key" },
              { key: "state", label: "State", width: "110px" },
              { key: "rollout", label: "Rollout", width: "110px", align: "right" },
              { key: "updated", label: "Updated", width: "150px" },
              { key: "actions", label: "", width: "150px" },
            ]}
            rows={flags.map((flag) => ({
              key: (
                <>
                  <strong>{flag.key}</strong>
                  {flag.description && (
                    <>
                      <br />
                      <small className="admin-subtext">{flag.description}</small>
                    </>
                  )}
                </>
              ),
              state: <StatusBadge status={flag.enabled ? "active" : "inactive"} />,
              rollout: `${flag.rollout_percent}%`,
              updated: formatDateTime(flag.updated_at),
              actions: can(Permission.flagsManage) ? (
                <span className="admin-tag-row">
                  <button
                    type="button"
                    className="admin-link-button"
                    onClick={() => void toggleFlag(flag, reload)}
                  >
                    {flag.enabled ? "Disable" : "Enable"}
                  </button>
                  <button
                    type="button"
                    className="admin-link-button"
                    onClick={() => setOverriding(flag)}
                  >
                    Override
                  </button>
                </span>
              ) : null,
            }))}
            rowKey={(row, index) => flags[index]?.id ?? String(index)}
          />
        </AdminCard>
      )}

      {creating && (
        <FlagDialog
          onClose={() => setCreating(false)}
          onSaved={() => {
            setCreating(false);
            reload();
          }}
        />
      )}
      {overriding && (
        <FlagOverrideDialog
          flag={overriding}
          onClose={() => setOverriding(null)}
          onSaved={() => {
            setOverriding(null);
            reload();
          }}
        />
      )}
    </>
  );
}

/** Turn a flag on or off. */
async function toggleFlag(flag: FlagOut, reload: () => void): Promise<void> {
  await adminPatch(
    `/operations/flags/${flag.id}`,
    { enabled: !flag.enabled },
    { reason: "Feature flag toggled from the admin portal." },
  );
  reload();
}

/** The new-flag dialog. */
function FlagDialog({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [key, setKey] = useState("");
  const [description, setDescription] = useState("");
  const [rollout, setRollout] = useState("100");

  return (
    <GuardedActionDialog
      title="New feature flag"
      permission={Permission.flagsManage}
      confirmLabel="Create flag"
      destructive={false}
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        await adminPost(
          "/operations/flags",
          {
            key: key.trim(),
            description: description.trim() || null,
            enabled: false,
            rollout_percent: Number(rollout) || 0,
          },
          { reason },
        );
        onSaved();
      }}
    >
      <div className="admin-field">
        <label htmlFor="flag-key">Key</label>
        <TextInput
          id="flag-key"
          value={key}
          onChange={setKey}
          placeholder="e.g. new-checkout"
          required
        />
        <small className="admin-field-hint">
          Lowercase letters, digits, dots, dashes and underscores.
        </small>
      </div>
      <div className="admin-field">
        <label htmlFor="flag-description">Description</label>
        <TextInput id="flag-description" value={description} onChange={setDescription} />
      </div>
      <div className="admin-field">
        <label htmlFor="flag-rollout">Rollout percent</label>
        <NumberInput id="flag-rollout" value={rollout} onChange={setRollout} min={0} />
      </div>
    </GuardedActionDialog>
  );
}

/** The tenant-override dialog. */
function FlagOverrideDialog({
  flag,
  onClose,
  onSaved,
}: {
  flag: FlagOut;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [businessId, setBusinessId] = useState("");
  const [enabled, setEnabled] = useState("true");
  const { data: businesses } = useAdminQuery<Array<{ id: string; name: string }>>(
    "/businesses?limit=100",
  );
  const { data: existing } = useAdminQuery<FlagOverrideOut[]>(
    `/operations/flags/${flag.id}/overrides`,
  );

  return (
    <GuardedActionDialog
      title={`Override ${flag.key}`}
      description="An override beats the global value for one tenant."
      permission={Permission.flagsManage}
      confirmLabel="Set override"
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        await adminPost(
          `/operations/flags/${flag.id}/overrides`,
          { business_id: businessId, key: flag.key, enabled: enabled === "true", reason },
          { reason },
        );
        onSaved();
      }}
    >
      <div className="admin-field">
        <label htmlFor="override-flag-tenant">Tenant</label>
        <select
          id="override-flag-tenant"
          value={businessId}
          onChange={(event) => setBusinessId(event.target.value)}
          required
        >
          <option value="">Choose a tenant…</option>
          {(businesses ?? []).map((business) => (
            <option key={business.id} value={business.id}>
              {business.name}
            </option>
          ))}
        </select>
      </div>
      <Select
        id="override-flag-enabled"
        value={enabled}
        onChange={setEnabled}
        options={[
          { value: "true", label: "Enabled for this tenant" },
          { value: "false", label: "Disabled for this tenant" },
        ]}
        label="Value"
      />
      {(existing ?? []).length > 0 && (
        <p className="admin-subtext">
          This flag already has {(existing ?? []).length} override(s).
        </p>
      )}
    </GuardedActionDialog>
  );
}

/** The announcements section. */
function AnnouncementsSection() {
  const { can } = useAdminSession();
  const { data, error, loading, reload } = useAdminQuery<AnnouncementOut[]>(
    "/operations/announcements",
  );
  const [creating, setCreating] = useState(false);
  const announcements = data ?? [];

  return (
    <>
      {error ? (
        <AdminError message={error} onRetry={reload} />
      ) : loading && !data ? (
        <AdminCard title="Loading">
          <AdminSkeleton rows={4} />
        </AdminCard>
      ) : (
        <AdminCard
          title="Announcements"
          description="A draft never reaches a customer. Publish it when it is ready."
          actions={
            can(Permission.announcementsManage) ? (
              <button
                type="button"
                className="primary-action admin-button"
                onClick={() => setCreating(true)}
              >
                <Plus size={16} aria-hidden="true" />
                New announcement
              </button>
            ) : undefined
          }
        >
          <AdminTable
            caption="Announcements"
            empty="No announcements."
            columns={[
              { key: "title", label: "Title" },
              { key: "severity", label: "Severity", width: "110px" },
              { key: "status", label: "Status", width: "110px" },
              { key: "targets", label: "Audience", width: "120px" },
              { key: "actions", label: "", width: "110px" },
            ]}
            rows={announcements.map((announcement) => ({
              title: (
                <>
                  <strong>{announcement.title}</strong>
                  <br />
                  <small className="admin-subtext">{announcement.body.slice(0, 120)}</small>
                </>
              ),
              severity: <StatusBadge status={announcement.severity} />,
              status: <StatusBadge status={announcement.status} />,
              targets:
                announcement.target_business_ids.length === 0
                  ? "Everyone"
                  : `${announcement.target_business_ids.length} tenants`,
              actions: can(Permission.announcementsManage) ? (
                announcement.status === "published" ? (
                  <button
                    type="button"
                    className="admin-link-button"
                    onClick={() => void archive(announcement, reload)}
                  >
                    Archive
                  </button>
                ) : (
                  <button
                    type="button"
                    className="admin-link-button"
                    onClick={() => void publish(announcement, reload)}
                  >
                    Publish
                  </button>
                )
              ) : null,
            }))}
            rowKey={(row, index) => announcements[index]?.id ?? String(index)}
          />
        </AdminCard>
      )}

      {creating && (
        <AnnouncementDialog
          onClose={() => setCreating(false)}
          onSaved={() => {
            setCreating(false);
            reload();
          }}
        />
      )}
    </>
  );
}

/** Publish an announcement. */
async function publish(announcement: AnnouncementOut, reload: () => void): Promise<void> {
  await adminPost(
    `/operations/announcements/${announcement.id}/publish`,
    {},
    { reason: "Announcement published from the admin portal." },
  );
  reload();
}

/** Archive an announcement. */
async function archive(announcement: AnnouncementOut, reload: () => void): Promise<void> {
  await adminPost(
    `/operations/announcements/${announcement.id}/archive`,
    {},
    { reason: "Announcement archived from the admin portal." },
  );
  reload();
}

/** The new-announcement dialog. */
function AnnouncementDialog({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [severity, setSeverity] = useState("info");

  return (
    <GuardedActionDialog
      title="New announcement"
      permission={Permission.announcementsManage}
      confirmLabel="Create announcement"
      destructive={false}
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        await adminPost(
          "/operations/announcements",
          { title: title.trim(), body: body.trim(), severity },
          { reason },
        );
        onSaved();
      }}
    >
      <div className="admin-field">
        <label htmlFor="announcement-title">Title</label>
        <TextInput id="announcement-title" value={title} onChange={setTitle} required />
      </div>
      <div className="admin-field">
        <label htmlFor="announcement-body">Body</label>
        <textarea
          id="announcement-body"
          rows={4}
          value={body}
          onChange={(event) => setBody(event.target.value)}
          required
        />
      </div>
      <Select
        id="announcement-severity"
        value={severity}
        onChange={setSeverity}
        options={[
          { value: "info", label: "Info" },
          { value: "warning", label: "Warning" },
          { value: "critical", label: "Critical" },
        ]}
        label="Severity"
      />
    </GuardedActionDialog>
  );
}

/** The content section. */
function ContentSection() {
  const { can } = useAdminSession();
  const { data, error, loading, reload } = useAdminQuery<ContentOut[]>("/operations/content");
  const [creating, setCreating] = useState(false);
  const content = data ?? [];

  return (
    <>
      {error ? (
        <AdminError message={error} onRetry={reload} />
      ) : loading && !data ? (
        <AdminCard title="Loading">
          <AdminSkeleton rows={4} />
        </AdminCard>
      ) : (
        <AdminCard
          title="Content templates"
          description="The platform holds the template and pushes it into tenants, so one change reaches everyone."
          actions={
            can(Permission.contentManage) ? (
              <button
                type="button"
                className="primary-action admin-button"
                onClick={() => setCreating(true)}
              >
                <Plus size={16} aria-hidden="true" />
                New template
              </button>
            ) : undefined
          }
        >
          <AdminTable
            caption="Content templates"
            empty="No content templates."
            columns={[
              { key: "title", label: "Title" },
              { key: "kind", label: "Kind", width: "100px" },
              { key: "key", label: "Key", width: "180px" },
              { key: "status", label: "Status", width: "110px" },
              { key: "pushed", label: "Pushed to", width: "110px", align: "right" },
            ]}
            rows={content.map((entry) => ({
              title: <strong>{entry.title}</strong>,
              kind: <Tag>{entry.kind}</Tag>,
              key: <code>{entry.content_key}</code>,
              status: <StatusBadge status={entry.status} />,
              pushed: entry.published_to.length,
            }))}
            rowKey={(row, index) => content[index]?.id ?? String(index)}
          />
        </AdminCard>
      )}

      {creating && (
        <ContentDialog
          onClose={() => setCreating(false)}
          onSaved={() => {
            setCreating(false);
            reload();
          }}
        />
      )}
    </>
  );
}

/** The new-content dialog. */
function ContentDialog({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [kind, setKind] = useState("faq");
  const [contentKey, setContentKey] = useState("");
  const [title, setTitle] = useState("");

  return (
    <GuardedActionDialog
      title="New content template"
      permission={Permission.contentManage}
      confirmLabel="Create template"
      destructive={false}
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        await adminPost(
          "/operations/content",
          { kind, content_key: contentKey.trim(), title: title.trim(), body: {} },
          { reason },
        );
        onSaved();
      }}
    >
      <Select
        id="content-kind"
        value={kind}
        onChange={setKind}
        options={[
          { value: "faq", label: "FAQ answer" },
          { value: "tour", label: "Tour step" },
        ]}
        label="Kind"
      />
      <div className="admin-field">
        <label htmlFor="content-key">Key</label>
        <TextInput id="content-key" value={contentKey} onChange={setContentKey} required />
      </div>
      <div className="admin-field">
        <label htmlFor="content-title">Title</label>
        <TextInput id="content-title" value={title} onChange={setTitle} required />
      </div>
    </GuardedActionDialog>
  );
}

/**
 * The platform settings screen.
 *
 * **These are the most dangerous knobs.** They are Super-Admin-only and each
 * one needs a fresh proof of identity, because a wrong security policy
 * affects every tenant at once.
 */
export function AdminSettings() {
  const { can } = useAdminSession();
  const { data, error, loading, reload } = useAdminQuery<SettingOut[]>("/operations/settings");
  const [editing, setEditing] = useState<SettingOut | null>(null);
  const settings = data ?? [];

  const manageable = can(Permission.platformSettingsManage);

  return (
    <section className="admin-screen">
      <header className="screen-heading">
        <div>
          <p className="eyebrow">PLATFORM</p>
          <h1>Settings</h1>
          <p className="muted">
            {manageable
              ? "Every change here affects every tenant, and each one is audited."
              : "Only a Super Admin can change these."}
          </p>
        </div>
      </header>

      {error ? (
        <AdminError message={error} onRetry={reload} />
      ) : loading && !data ? (
        <AdminCard title="Loading">
          <AdminSkeleton rows={5} />
        </AdminCard>
      ) : (
        <AdminCard>
          <AdminTable
            caption="Platform settings"
            empty="No settings."
            columns={[
              { key: "key", label: "Key" },
              { key: "value", label: "Value" },
              { key: "updated", label: "Updated", width: "160px" },
              { key: "actions", label: "", width: "90px" },
            ]}
            rows={settings.map((setting) => ({
              key: (
                <>
                  <strong>{setting.key}</strong>
                  {setting.description && (
                    <>
                      <br />
                      <small className="admin-subtext">{setting.description}</small>
                    </>
                  )}
                </>
              ),
              value: <code>{setting.value}</code>,
              updated: formatDateTime(setting.updated_at),
              actions: manageable ? (
                <button
                  type="button"
                  className="admin-link-button"
                  onClick={() => setEditing(setting)}
                >
                  Edit
                </button>
              ) : null,
            }))}
            rowKey={(row, index) => settings[index]?.key ?? String(index)}
          />
        </AdminCard>
      )}

      {editing && (
        <SettingDialog
          setting={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            reload();
          }}
        />
      )}
    </section>
  );
}

/** The edit-setting dialog. */
function SettingDialog({
  setting,
  onClose,
  onSaved,
}: {
  setting: SettingOut;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [value, setValue] = useState(setting.value);

  return (
    <GuardedActionDialog
      title={`Edit ${setting.key}`}
      description="A platform setting changes what every tenant experiences."
      permission={Permission.platformSettingsManage}
      confirmLabel="Save setting"
      onClose={onClose}
      onConfirm={async ({ reason, reauthToken }) => {
        await adminPut(
          `/operations/settings/${encodeURIComponent(setting.key)}`,
          { value },
          { reason, ...(reauthToken ? { reauthToken } : {}) },
        );
        onSaved();
      }}
    >
      <div className="admin-field">
        <label htmlFor="setting-value">Value</label>
        <textarea id="setting-value" rows={3} value={value} onChange={(event) => setValue(event.target.value)} />
        {setting.description && (
          <small className="admin-field-hint">{setting.description}</small>
        )}
      </div>
    </GuardedActionDialog>
  );
}

/** Delete a platform setting. */
export async function removeSetting(key: string): Promise<void> {
  await adminDelete(`/operations/settings/${encodeURIComponent(key)}`, {
    reason: "Platform setting removed from the admin portal.",
  });
}
