"use client";
// One audit: its batches in order, each with an Open link to the review page
// (spec P2 B3). The page wraps this in <Suspense> because it reads the URL.

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import {
  api as realApi,
  errorMessage,
  type Audit,
  type PandaApi,
} from "@/lib/api";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Notice } from "@/components/ui/Notice";
import { batchStateLabel, batchStateTone, dateTimeLabel } from "@/lib/labels";

type Loaded =
  | { kind: "loading" }
  | { kind: "ready"; audit: Audit }
  | { kind: "error"; message: string };

export function AuditDetail({ api = realApi }: { api?: PandaApi }) {
  const { auditId } = useParams<{ auditId: string }>();
  const [loaded, setLoaded] = useState<Loaded>({ kind: "loading" });

  useEffect(() => {
    let current = true;
    api.getAudit(auditId).then(
      (audit) => current && setLoaded({ kind: "ready", audit }),
      (error: unknown) =>
        current && setLoaded({ kind: "error", message: errorMessage(error) }),
    );
    return () => {
      current = false;
    };
  }, [api, auditId]);

  if (loaded.kind === "loading")
    return <p className="text-muted">Loading audit</p>;
  if (loaded.kind === "error") {
    return <Notice tone="error">{loaded.message}</Notice>;
  }
  const { audit } = loaded;
  return (
    <section className="space-y-4">
      <div>
        <h2 className="font-display text-2xl font-bold">{audit.name}</h2>
        <p className="text-sm text-muted">
          Created {dateTimeLabel(audit.created_at)} by {audit.created_by}
        </p>
      </div>
      {/* A real table (not a card grid): the existing tests and screen readers
          rely on its rows; spec 10 R1 says tests win over the look. */}
      <Card className="overflow-x-auto p-0">
        <table aria-label="Batches" className="w-full text-left text-sm">
          <thead className="bg-mist text-xs text-muted">
            <tr>
              <th className="px-4 py-3 font-medium">Batch</th>
              <th className="px-4 py-3 font-medium">State</th>
              <th className="px-4 py-3 font-medium">Providers</th>
              <th className="px-4 py-3">
                <span className="sr-only">Open</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {audit.batches.map((batch) => (
              <tr key={batch.batch_id} className="border-t border-line">
                <td className="px-4 py-3 font-medium">
                  Batch {batch.position}
                </td>
                <td className="px-4 py-3">
                  <Badge tone={batchStateTone(batch.state)}>
                    {batchStateLabel(batch.state)}
                  </Badge>
                </td>
                <td className="px-4 py-3">{batch.case_count}</td>
                <td className="px-4 py-3 text-right">
                  <Button
                    href={`/review/${batch.batch_id}`}
                    aria-label={`Open batch ${batch.position}`}
                  >
                    Open
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      <Link href="/" className="text-sm text-teal hover:underline">
        All audits
      </Link>
    </section>
  );
}
