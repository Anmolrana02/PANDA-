// One audit's batches (spec P2 B3). AuditDetail reads the id from the URL, so it
// sits inside <Suspense>: with Cache Components a dynamic route needs that.
import { Suspense } from "react";

import { AuditDetail } from "@/components/audits/AuditDetail";

export default function AuditPage() {
  return (
    <main className="mx-auto w-full max-w-4xl p-8">
      <Suspense fallback={<p className="text-gray-600">Loading audit</p>}>
        <AuditDetail />
      </Suspense>
    </main>
  );
}
