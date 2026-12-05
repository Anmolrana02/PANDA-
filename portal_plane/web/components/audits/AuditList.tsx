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
import { batchStateLabel, dateTimeLabel } from "@/lib/labels";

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

  return (
    <section className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-xl font-semibold">Audits</h2>
        <Link
          href="/audits/new"
          className="rounded bg-blue-700 px-3 py-2 text-sm font-medium text-white hover:bg-blue-800"
        >
          New audit
        </Link>
      </div>
      {loaded.kind === "loading" && (
        <p className="text-gray-600">Loading audits</p>
      )}
      {loaded.kind === "error" && (
        <p role="alert" className="text-red-700">
          {loaded.message}
        </p>
      )}
      {loaded.kind === "ready" && loaded.audits.length === 0 && (
        <p className="text-gray-600">No audits yet</p>
      )}
      {loaded.kind === "ready" && loaded.audits.length > 0 && (
        <ul className="divide-y rounded border">
          {loaded.audits.map((audit) => (
            <li
              key={audit.audit_id}
              aria-label={`Audit ${audit.name}`}
              className="flex flex-wrap items-center gap-x-4 gap-y-2 p-3"
            >
              <Link
                href={`/audits/${audit.audit_id}`}
                className="font-medium text-blue-800 hover:underline"
              >
                {audit.name}
              </Link>
              <span className="text-sm text-gray-600">
                {dateTimeLabel(audit.created_at)}
              </span>
              <span className="text-sm text-gray-600">
                {audit.case_count} providers
              </span>
              <span className="flex flex-wrap gap-1">
                {audit.batch_states.map((state, index) => (
                  <span
                    key={index}
                    title={`Batch ${index + 1}`}
                    className="rounded bg-gray-100 px-2 py-0.5 text-xs text-gray-800"
                  >
                    {batchStateLabel(state)}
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
