"use client";
// Home: every audit, in the API's order (newest first), with its batch states
// (spec P2 B1). The screen never re-sorts what the API gives (W4).

import Link from "next/link";
import { useEffect, useState } from "react";

import {
  api as realApi,
  errorMessage,
  type AuditListItem,
  type PandaApi,
} from "@/lib/api";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Notice } from "@/components/ui/Notice";
import { batchStateLabel, batchStateTone, dateTimeLabel } from "@/lib/labels";

type Loaded =
  | { kind: "loading" }
  | { kind: "ready"; audits: AuditListItem[] }
  | { kind: "error"; message: string };

export function AuditList({ api = realApi }: { api?: PandaApi }) {
  const [loaded, setLoaded] = useState<Loaded>({ kind: "loading" });

  useEffect(() => {
    let current = true;
    api.listAudits().then(
      (audits) => current && setLoaded({ kind: "ready", audits }),
      (error: unknown) =>
        current && setLoaded({ kind: "error", message: errorMessage(error) }),
    );
    return () => {
      current = false;
    };
  }, [api]);

  const isEmpty = loaded.kind === "ready" && loaded.audits.length === 0;

  return (
    <section className="space-y-4">
      <div className="flex items-center justify-between gap-3">
        <h2 className="font-display text-2xl font-bold">Audits</h2>
        {!isEmpty && <Button href="/audits/new">New audit</Button>}
      </div>
      {loaded.kind === "loading" && (
        <p className="text-muted">Loading audits</p>
      )}
      {loaded.kind === "error" && (
        <Notice tone="error">{loaded.message}</Notice>
      )}
      {loaded.kind === "ready" && loaded.audits.length === 0 && (
        <Card className="space-y-4">
          <p className="text-muted">No audits yet</p>
          <Button href="/audits/new">New audit</Button>
        </Card>
      )}
      {loaded.kind === "ready" && loaded.audits.length > 0 && (
        <ul className="space-y-3">
          {loaded.audits.map((audit) => (
            <li
              key={audit.audit_id}
              aria-label={`Audit ${audit.name}`}
              className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-[14px] border border-line bg-white p-4"
            >
              <Link
                href={`/audits/${audit.audit_id}`}
                className="font-display text-lg font-semibold text-teal hover:underline"
              >
                {audit.name}
              </Link>
              <span className="text-sm text-muted">
                {dateTimeLabel(audit.created_at)}
              </span>
              <span className="text-sm text-muted">
                {audit.case_count} providers
              </span>
              <span className="flex flex-wrap gap-1.5">
                {audit.batch_states.map((state, index) => (
                  <span key={index} title={`Batch ${index + 1}`}>
                    <Badge tone={batchStateTone(state)}>
                      {batchStateLabel(state)}
                    </Badge>
                  </span>
                ))}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
