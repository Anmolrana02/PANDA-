// Home (spec P2 B1): the audit list.
import { AuditList } from "@/components/audits/AuditList";

export default function Home() {
  return (
    <main className="mx-auto w-full max-w-[1440px]">
      <AuditList />
    </main>
  );
}
