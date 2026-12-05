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
import { batchStateLabel, dateTimeLabel } from "@/lib/labels";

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
    return <p className="text-gray-600">Loading audit</p>;
  if (loaded.kind === "error") {
    return (
      <p role="alert" className="text-red-700">
        {loaded.message}
      </p>
    );
  }
  const { audit } = loaded;
  return (
    <section className="space-y-4">
      <div>
        <h2 className="text-xl font-semibold">{audit.name}</h2>
        <p className="text-sm text-gray-600">
          Created {dateTimeLabel(audit.created_at)} by {audit.created_by}
        </p>
      </div>
      <table aria-label="Batches" className="w-full border text-left text-sm">
        <thead className="bg-gray-50">
          <tr>
            <th className="p-2">Batch</th>
            <th className="p-2">State</th>
            <th className="p-2">Providers</th>
            <th className="p-2">
              <span className="sr-only">Open</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {audit.batches.map((batch) => (
            <tr key={batch.batch_id} className="border-t">
              <td className="p-2">Batch {batch.position}</td>
              <td className="p-2">{batchStateLabel(batch.state)}</td>
              <td className="p-2">{batch.case_count}</td>
              <td className="p-2">
                <Link
                  href={`/review/${batch.batch_id}`}
                  aria-label={`Open batch ${batch.position}`}
                  className="text-blue-800 hover:underline"
                >
                  Open
                </Link>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <Link href="/" className="text-sm text-blue-800 hover:underline">
        All audits
      </Link>
    </section>
  );
}
