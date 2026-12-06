// The review workspace for one batch (spec P2 Part C). BatchCaseWorkspace reads
// the id from the URL, so it sits inside <Suspense>: with Cache Components a
// dynamic route needs that.
import Link from "next/link";
import { Suspense } from "react";

import { BatchCaseWorkspace } from "@/components/review-batch/BatchCaseWorkspace";

export default function ReviewPage() {
  return (
    <main className="mx-auto w-full max-w-screen-2xl space-y-4 p-6">
      <Link href="/" className="text-sm text-blue-800 hover:underline">
        All audits
      </Link>
      <Suspense fallback={<p className="text-gray-600">Loading batch</p>}>
        <BatchCaseWorkspace />
      </Suspense>
    </main>
  );
}
