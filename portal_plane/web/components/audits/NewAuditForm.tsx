"use client";
// New audit: search Gold, add providers to a cart (at most 100, each once),
// name the audit, create it (spec P2 B2). On an error the API's message is
// shown and nothing typed is lost; on success the audit page opens.

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import {
  api as realApi,
  errorMessage,
  type PandaApi,
  type ProviderSummary,
} from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Notice } from "@/components/ui/Notice";

export const MAX_CART = 100; // the API's limit (P1 B2)

export function NewAuditForm({ api = realApi }: { api?: PandaApi }) {
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<ProviderSummary[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [cart, setCart] = useState<ProviderSummary[]>([]);
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const inCart = new Set(cart.map((provider) => provider.npi));
  const full = cart.length >= MAX_CART;
  const canCreate = name.trim() !== "" && cart.length > 0 && !creating;

  async function onSearch(event: FormEvent) {
    event.preventDefault();
    setSearching(true);
    setError(null);
    try {
      setResults(await api.searchProviders(query.trim()));
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setSearching(false);
    }
  }

  function add(provider: ProviderSummary) {
    setCart((now) =>
      now.length >= MAX_CART || now.some((item) => item.npi === provider.npi)
        ? now
        : [...now, provider],
    );
  }

  function remove(npi: string) {
    setCart((now) => now.filter((item) => item.npi !== npi));
  }

  async function onCreate(event: FormEvent) {
    event.preventDefault();
    if (!canCreate) return;
    setCreating(true);
    setError(null);
    try {
      const audit = await api.createAudit({
        name: name.trim(),
        npis: cart.map((provider) => provider.npi),
      });
      router.push(`/audits/${audit.audit_id}`);
    } catch (caught) {
      setError(errorMessage(caught));
      setCreating(false);
    }
  }

  return (
    <div className="space-y-4">
      <h2 className="font-display text-2xl font-bold">New audit</h2>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Find providers" className="space-y-4">
          <form onSubmit={onSearch} className="flex gap-2" role="search">
            <label htmlFor="provider-search" className="sr-only">
              Search providers
            </label>
            <input
              id="provider-search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="NPI digits or part of a name"
              className="min-h-11 rounded-[10px] border border-line-strong bg-white px-3 text-sm focus-visible:border-teal min-w-0 flex-1"
            />
            <Button type="submit" variant="secondary" disabled={searching}>
              Search
            </Button>
          </form>

          {results !== null && results.length === 0 && (
            <p className="text-sm text-muted">No providers found</p>
          )}
          {results !== null && results.length > 0 && (
            <div className="overflow-x-auto">
              <table
                aria-label="Search results"
                className="w-full text-left text-sm"
              >
                <thead className="text-xs text-muted">
                  <tr>
                    <th className="py-2 pr-3 font-medium">Name</th>
                    <th className="py-2 pr-3 font-medium">NPI</th>
                    <th className="py-2 pr-3 font-medium">Type</th>
                    <th className="py-2 pr-3 font-medium">Locations</th>
                    <th className="py-2">
                      <span className="sr-only">Add</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {results.map((provider) => {
                    const added = inCart.has(provider.npi);
                    return (
                      <tr key={provider.npi} className="border-t border-line">
                        <td className="py-2 pr-3 font-medium">
                          {provider.name || provider.npi}
                        </td>
                        <td className="py-2 pr-3">{provider.npi}</td>
                        <td className="py-2 pr-3">
                          {provider.npi_type ?? "-"}
                        </td>
                        <td className="py-2 pr-3">{provider.location_count}</td>
                        <td className="py-2 text-right">
                          <Button
                            variant="secondary"
                            onClick={() => add(provider)}
                            disabled={added || full}
                          >
                            {added ? "Added" : "Add"}
                          </Button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card title="This audit">
          <form onSubmit={onCreate} className="space-y-4">
            <div className="flex flex-col gap-1">
              <label htmlFor="audit-name" className="text-sm font-medium">
                Audit name
              </label>
              <input
                id="audit-name"
                value={name}
                maxLength={200}
                onChange={(event) => setName(event.target.value)}
                className="min-h-11 rounded-[10px] border border-line-strong bg-white px-3 text-sm focus-visible:border-teal"
              />
            </div>
            <h3 className="text-sm font-semibold">
              Providers in this audit ({cart.length} of at most {MAX_CART})
            </h3>
            {full && (
              <p className="text-sm text-warn">
                An audit holds at most {MAX_CART} providers.
              </p>
            )}
            {cart.length === 0 ? (
              <p className="text-sm text-muted">
                None yet: search and add providers.
              </p>
            ) : (
              <ul
                aria-label="Providers in this audit"
                className="divide-y divide-line rounded-[10px] border border-line"
              >
                {cart.map((provider) => (
                  <li
                    key={provider.npi}
                    className="flex items-center justify-between gap-2 px-3 py-2 text-sm"
                  >
                    <span>
                      {provider.name || provider.npi}{" "}
                      <span className="text-muted">{provider.npi}</span>
                    </span>
                    <Button
                      variant="secondary"
                      onClick={() => remove(provider.npi)}
                      aria-label={`Remove ${provider.name || provider.npi}`}
                    >
                      Remove
                    </Button>
                  </li>
                ))}
              </ul>
            )}
            {error && <Notice tone="error">{error}</Notice>}
            <Button type="submit" disabled={!canCreate} className="w-full">
              Create audit
            </Button>
          </form>
        </Card>
      </div>
    </div>
  );
}
