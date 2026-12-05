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
    <div className="space-y-6">
      <h2 className="text-xl font-semibold">New audit</h2>

      {error && (
        <p
          role="alert"
          className="rounded border border-red-300 bg-red-50 p-3 text-red-800"
        >
          {error}
        </p>
      )}

      <form onSubmit={onSearch} className="flex gap-2" role="search">
        <label htmlFor="provider-search" className="sr-only">
          Search providers
        </label>
        <input
          id="provider-search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="NPI digits or part of a name"
          className="w-80 rounded border px-2 py-1"
        />
        <button
          type="submit"
          disabled={searching}
          className="rounded border px-3 py-1 hover:bg-gray-50 disabled:opacity-50"
        >
          Search
        </button>
      </form>

      {results !== null && results.length === 0 && (
        <p className="text-gray-600">No providers found</p>
      )}
      {results !== null && results.length > 0 && (
        <table
          aria-label="Search results"
          className="w-full border text-left text-sm"
        >
          <thead className="bg-gray-50">
            <tr>
              <th className="p-2">Name</th>
              <th className="p-2">NPI</th>
              <th className="p-2">Type</th>
              <th className="p-2">Locations</th>
              <th className="p-2">
                <span className="sr-only">Add</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {results.map((provider) => {
              const added = inCart.has(provider.npi);
              return (
                <tr key={provider.npi} className="border-t">
                  <td className="p-2">{provider.name || provider.npi}</td>
                  <td className="p-2">{provider.npi}</td>
                  <td className="p-2">{provider.npi_type ?? "-"}</td>
                  <td className="p-2">{provider.location_count}</td>
                  <td className="p-2">
                    <button
                      type="button"
                      onClick={() => add(provider)}
                      disabled={added || full}
                      className="rounded border px-2 py-0.5 hover:bg-gray-50 disabled:opacity-50"
                    >
                      {added ? "Added" : "Add"}
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}

      <form onSubmit={onCreate} className="space-y-3">
        <h3 className="font-medium">
          Providers in this audit ({cart.length} of at most {MAX_CART})
        </h3>
        {full && (
          <p className="text-sm text-amber-800">
            An audit holds at most {MAX_CART} providers.
          </p>
        )}
        {cart.length === 0 ? (
          <p className="text-sm text-gray-600">
            None yet: search and add providers.
          </p>
        ) : (
          <ul
            aria-label="Providers in this audit"
            className="divide-y rounded border"
          >
            {cart.map((provider) => (
              <li
                key={provider.npi}
                className="flex items-center justify-between p-2 text-sm"
              >
                <span>
                  {provider.name || provider.npi}{" "}
                  <span className="text-gray-600">{provider.npi}</span>
                </span>
                <button
                  type="button"
                  onClick={() => remove(provider.npi)}
                  aria-label={`Remove ${provider.name || provider.npi}`}
                  className="rounded border px-2 py-0.5 hover:bg-gray-50"
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="flex items-end gap-2">
          <div className="flex flex-col">
            <label htmlFor="audit-name" className="text-sm">
              Audit name
            </label>
            <input
              id="audit-name"
              value={name}
              maxLength={200}
              onChange={(event) => setName(event.target.value)}
              className="w-80 rounded border px-2 py-1"
            />
          </div>
          <button
            type="submit"
            disabled={!canCreate}
            className="rounded bg-blue-700 px-3 py-1.5 font-medium text-white hover:bg-blue-800 disabled:opacity-50"
          >
            Create audit
          </button>
        </div>
      </form>
    </div>
  );
}
